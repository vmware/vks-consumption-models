#!/usr/bin/env bash
# Prepare canonical Kustomize inputs using Bash, awk and optional OpenSSL.
set -euo pipefail

update_settings() {
    awk -v profile="$1" '
    /^(AIOHTTP_CLIENT_SESSION_SSL|REQUESTS_VERIFY|SSL_CERT_FILE|REQUESTS_CA_BUNDLE|AIOHTTP_CLIENT_SSL_CERT_FILE)=/ {next}
    {print}
    END {
        value=(profile=="dev" ? "false" : "true")
        print "AIOHTTP_CLIENT_SESSION_SSL=" value
        print "REQUESTS_VERIFY=" value
        if(profile=="private-ca") {
            print "SSL_CERT_FILE=/trust/ca-bundle.pem"
            print "REQUESTS_CA_BUNDLE=/trust/ca-bundle.pem"
        }
    }' "$2"
}
trust_generator() {
    awk '
    {lines[NR]=$0}
    END {
        first=0; last=NR+1; files=0; present=0
        for(i=1;i<=NR;i++) if(lines[i] ~ /^- name: openwebui-trust[ \t]*$/) {first=i; break}
        if(!first) {print "Cannot find openwebui-trust generator" > "/dev/stderr"; exit 1}
        for(i=first+1;i<=NR;i++) if(lines[i] ~ /^(- name:|[A-Za-z][A-Za-z0-9]*:)/) {last=i; break}
        for(i=first+1;i<last;i++) {
            if(lines[i] ~ /^  files:[ \t]*(\[\])?[ \t]*$/) files=i
            else if(lines[i] ~ /^  files:/) {print "Unsupported trust.files format" > "/dev/stderr"; exit 1}
            if(lines[i] ~ /^  - ca-bundle\.pem[ \t]*$/) present=1
        }
        for(i=1;i<=NR;i++) {
            if(i==files) {
                print "  files:"
                if(!present) print "  - ca-bundle.pem"
            } else print lines[i]
            if(i==first && !files) {print "  files:"; print "  - ca-bundle.pem"}
        }
    }' "$1"
}
verified_database_urls() {
    awk '
    /^(DATABASE_URL|PGVECTOR_DB_URL)=/ {
        at=index($0,"="); key=substr($0,1,at-1); url=substr($0,at+1)
        if(url=="") {print; next}
        if(url !~ /^postgresql(\+[A-Za-z0-9_]+)?:\/\// || index(url,"#")) {
            print "Expected a populated PostgreSQL URL in " key > "/dev/stderr"; bad=1; next
        }
        at=index(url,"?"); base=url; query=""
        if(at) {base=substr(url,1,at-1); query=substr(url,at+1)}
        n=split(query,parts,"&"); query=""
        for(i=1;i<=n;i++) {
            split(parts[i],param,"=")
            if(parts[i]!="" && param[1]!="sslmode" && param[1]!="sslrootcert") query=query parts[i] "&"
        }
        print key "=" base "?" query "sslmode=verify-full&sslrootcert=/trust/ca-bundle.pem"
        if(key=="DATABASE_URL") database=1
        next
    }
    {print}
    END {if(bad || !database) exit 1}' "$1"
}
main() {
    local folder=ha profile= ca= verify=false file backup
    local -a files
    while (($#)); do
        case $1 in
            --mode) folder=${2:?}; shift 2;;
            --profile) profile=${2:?}; shift 2;;
            --ca-bundle) ca=${2:?}; shift 2;;
            --verify-database) verify=true; shift;;
            *) printf 'Invalid TLS argument: %s\n' "$1" >&2; return 1;;
        esac
    done
    case $profile in public|private-ca|dev) ;; *) printf 'Choose public, private-ca or dev\n' >&2; return 1;; esac
    if $verify && [[ $profile != private-ca ]]; then
        printf 'Database verification requires private-ca and an explicit CA bundle\n' >&2
        return 1
    fi
    umask 077
    OPENWEBUI_TLS_TEMP=$(mktemp -d "$folder/.tls.XXXXXX")
    trap 'rm -rf "$OPENWEBUI_TLS_TEMP"' EXIT
    files=(settings.env)
    update_settings "$profile" "$folder/settings.env" > "$OPENWEBUI_TLS_TEMP/settings.env"
    if [[ $profile == private-ca ]]; then
        test -n "$ca"
        test -f "$ca"
        if grep -q 'PRIVATE KEY' "$ca"; then
            printf 'The CA bundle must contain public certificates only\n' >&2
            return 1
        fi
        grep -q -- '-----BEGIN CERTIFICATE-----' "$ca"
        openssl crl2pkcs7 -nocrl -certfile "$ca" -out /dev/null
        cp "$ca" "$OPENWEBUI_TLS_TEMP/ca-bundle.pem"
        trust_generator "$folder/kustomization.yaml" > "$OPENWEBUI_TLS_TEMP/kustomization.yaml"
        files+=(ca-bundle.pem kustomization.yaml)
    fi
    if $verify; then
        verified_database_urls "$folder/secrets.env" > "$OPENWEBUI_TLS_TEMP/secrets.env"
        files+=(secrets.env)
    fi
    for file in "${files[@]}"; do
        if [[ -f $folder/$file ]]; then
            if cmp -s "$folder/$file" "$OPENWEBUI_TLS_TEMP/$file"; then
                continue
            fi
            backup="$folder/$file.before-tls-$(date +%s)-$$"
            cp "$folder/$file" "$backup"
            chmod 600 "$backup"
        fi
        chmod 600 "$OPENWEBUI_TLS_TEMP/$file"
        mv -f "$OPENWEBUI_TLS_TEMP/$file" "$folder/$file"
    done
    printf 'Prepared outbound HTTP TLS profile: %s\n' "$profile"
    if $verify; then
        printf 'Prepared PostgreSQL verify-full; its configured host must match the server certificate\n'
    else
        printf 'Database connection settings preserved\n'
    fi
    printf 'Inputs only; run the documented validation and deployment stages to apply them\n'
}
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main "$@"
fi
