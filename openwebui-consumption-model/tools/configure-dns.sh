#!/usr/bin/env bash
# One hostname mapping, preserving other CoreDNS zones and hosts aliases.
set -euo pipefail

setting() {
    awk -v key="$2" 'index($0,key "=")==1 {print substr($0,length(key)+2); exit}' "$1"
}
validate_record() {
    local label octet
    local -a labels octets
    [[ ${#hostname} -le 253 && $hostname == *.* && $hostname =~ ^[a-z0-9.-]+$ ]] || return 1
    [[ $hostname != *..* && $hostname != .* && $hostname != *. ]] || return 1
    IFS=. read -r -a labels <<< "$hostname"
    for label in "${labels[@]}"; do
        [[ ${#label} -le 63 && $label =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || return 1
    done
    [[ $address =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
    IFS=. read -r -a octets <<< "$address"
    for octet in "${octets[@]}"; do
        [[ ${#octet} == 1 || $octet != 0* ]] || return 1
        (( 10#$octet <= 255 )) || return 1
    done
}
corefile_with_record() {
    awk -v host="$hostname" -v ip="$address" '
    BEGIN {begin="# BEGIN openwebui " host; end="# END openwebui " host}
    $0==begin {begins++; if(inside) bad=1; inside=1; next}
    $0==end {ends++; if(!inside) bad=1; inside=0; next}
    !inside {
        text=$0; gsub(/[ \t]/,"",text)
        if(index(text,host ":53{")==1 || index(text,host "{")==1) conflict=1
        lines[++n]=$0
    }
    END {
        if(bad || inside || begins!=ends || begins>1 || conflict) {
            print "Invalid managed DNS block or conflicting unmanaged hostname zone" > "/dev/stderr"; exit 1
        }
        while(n>0 && lines[n] ~ /^[ \t]*$/) n--
        for(i=1;i<=n;i++) print lines[i]
        printf "\n%s\n%s:53 {\n    errors\n    hosts /dev/null {\n        %s %s\n        ttl 60\n        no_reverse\n    }\n}\n%s\n",begin,host,ip,host,end
    }' "$1"
}
hosts_with_record() {
    awk -v host="$hostname" -v ip="$address" '
    {
        entry=$0; at=index(entry,"#"); comment=""
        if(at) {comment=substr(entry,at); entry=substr(entry,1,at-1)}
        count=split(entry,parts,/[ \t]+/); size=0
        for(i=1;i<=count;i++) if(parts[i]!="") fields[++size]=parts[i]
        found=0; aliases=""
        for(i=2;i<=size;i++) {
            if(tolower(fields[i])==host) found=1
            else aliases=aliases (aliases=="" ? "" : " ") fields[i]
        }
        if(!found) print $0
        else if(aliases!="") print fields[1] "\t" aliases (comment!="" ? " " comment : "")
        else if(comment!="" && index(comment,"openwebui managed")==0) print comment
    }
    END {print ip "\t" host " # openwebui managed"}' "$1"
}
main() {
    local settings=ha/settings.env record=access.env hosts_mode=false print_hosts_command=false namespace version snapshot original updated patch backup temporary hosts_file=/etc/hosts
    while (($#)); do
        case $1 in
            --settings) settings=${2:?}; shift 2;;
            --record) record=${2:?}; shift 2;;
            --hosts) hosts_mode=true; shift;;
            --print-hosts-command) print_hosts_command=true; shift;;
            *) printf 'Invalid DNS argument: %s\n' "$1" >&2; return 1;;
        esac
    done
    umask 077
    if $hosts_mode || $print_hosts_command; then
        hostname=$(setting "$record" OPENWEBUI_HOSTNAME)
        address=$(setting "$record" ENVOY_IP)
        validate_record || { printf 'Invalid hostname or IPv4 Envoy address\n' >&2; return 1; }
        if $print_hosts_command; then
            # Values have passed DNS-name/IPv4 validation; this prints only.
            printf 'echo "%s %s" | sudo tee -a /etc/hosts\n' "$address" "$hostname"
            return
        fi
        [[ $EUID == 0 ]] || { printf 'Run hosts mode with sudo\n' >&2; return 1; }
        temporary=$(mktemp "${hosts_file}.openwebui.XXXXXX")
        OPENWEBUI_DNS_TEMP=$temporary
        trap 'rm -f "$OPENWEBUI_DNS_TEMP"' EXIT
        cp -p "$hosts_file" "$temporary"
        hosts_with_record "$hosts_file" > "$temporary"
        if ! cmp -s "$hosts_file" "$temporary"; then
            backup="${hosts_file}.before-openwebui-$(date +%s)-$$"
            cp -p "$hosts_file" "$backup"
            chmod 600 "$backup"
            mv -f "$temporary" "$hosts_file"
            printf 'Backup: %s\n' "$backup"
        fi
        printf 'Local mapping: %s -> %s\n' "$hostname" "$address"
        return
    fi
    hostname=$(setting "$settings" OPENWEBUI_HOSTNAME)
    namespace=tanzu-system-ingress
    [[ $namespace =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]]
    address=$(kubectl get service envoy -n "$namespace" -o 'jsonpath={.status.loadBalancer.ingress[0].ip}')
    validate_record || { printf 'Expected a valid application FQDN and allocated IPv4 Envoy address\n' >&2; return 1; }
    temporary=$(mktemp -d)
    OPENWEBUI_DNS_TEMP=$temporary
    trap 'rm -rf "$OPENWEBUI_DNS_TEMP"' EXIT
    snapshot=$temporary/snapshot
    original=$temporary/original
    updated=$temporary/updated
    patch=$temporary/patch.yaml
    kubectl get configmap coredns -n kube-system -o 'jsonpath={.metadata.resourceVersion}{"\n"}{.data.Corefile}' > "$snapshot"
    IFS= read -r version < "$snapshot"
    [[ $version =~ ^[0-9]+$ ]]
    sed '1d' "$snapshot" > "$original"
    test -s "$original"
    corefile_with_record "$original" > "$updated"
    if ! cmp -s "$original" "$updated"; then
        backup="coredns.Corefile.before-openwebui-$(date +%s)-$$"
        cp "$original" "$backup"
        printf 'Backup: %s\n' "$backup"
        { printf 'metadata:\n  resourceVersion: "%s"\ndata:\n  Corefile: |\n' "$version"; sed 's/^/    /' "$updated"; } > "$patch"
        kubectl patch configmap coredns -n kube-system --type=merge --patch-file "$patch"
        kubectl rollout restart deployment/coredns -n kube-system
    fi
    kubectl rollout status deployment/coredns -n kube-system --timeout=5m
    printf 'OPENWEBUI_HOSTNAME=%s\nENVOY_IP=%s\n' "$hostname" "$address" > "$record"
    printf 'Cluster mapping: %s -> %s; saved %s\n' "$hostname" "$address" "$record"
}
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main "$@"
fi
