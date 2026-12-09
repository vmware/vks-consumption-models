#!/usr/bin/env bash
# Validate public settings before Kustomize can fail on duplicate ConfigMap keys.
set -eu

main() {
    local settings=settings.env profile=kustomization.yaml input
    while (($#)); do
        case "$1" in
            --settings) settings=${2:?Missing settings file}; shift 2;;
            --profile) profile=${2:?Missing profile file}; shift 2;;
            *) printf 'Usage: bash validate-settings.sh [--settings FILE] [--profile FILE]\n' >&2; return 1;;
        esac
    done
    # Public settings.env inputs; fixed profile/startup keys are validated separately.
    local -a supported_keys=(
AIOHTTP_CLIENT_SESSION_SSL
CLUSTER_NAME_PREFIX
CLUSTER_REGISTRY_CA_BASE64
CLUSTER_STORAGE_CLASS
DEFAULT_MODELS
DOCLING_PARAMS
ENABLE_ASYNC_EMBEDDING
OPENAI_API_BASE_URL
OPENWEBUI_HOSTNAME
PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH
PGVECTOR_USE_HALFVEC
RAG_EMBEDDING_BATCH_SIZE
RAG_EMBEDDING_CONCURRENT_REQUESTS
RAG_EMBEDDING_MODEL
RAG_OPENAI_API_BASE_URL
RAG_TOP_K
REQUESTS_CA_BUNDLE
REQUESTS_VERIFY
SSL_CERT_FILE
STORAGE_CLASS
TASK_MODEL_EXTERNAL
THREAD_POOL_SIZE
WEBUI_ADMIN_EMAIL
WEBUI_ADMIN_NAME
    )
    for input in "$profile" "$settings"; do
        [[ -r "$input" ]] || { printf 'Cannot read input: %s\n' "$input" >&2; return 1; }
    done
    awk -v supported_keys="${supported_keys[*]}" '
        BEGIN {
            count=split(supported_keys, keys, /[[:space:]]+/)
            for (i=1; i<=count; i++) if (keys[i] != "") allowed[keys[i]]=1
        }
        function fail(message) {
            printf "%s:%d: %s\n", FILENAME, FNR, message > "/dev/stderr"
            failed=1
        }
        FILENAME == ARGV[1] {
            if ($0 ~ /^- name:/) selected=($0 ~ /^- name: openwebui-settings[ \t]*$/)
            if ($0 ~ /^[A-Za-z][A-Za-z0-9_-]*:/) selected=0
            if (selected && $0 ~ /^[ \t]+-[ \t]+[\047"]?[A-Z][A-Z0-9_]*=/) {
                entry=$0
                sub(/^[ \t]+-[ \t]+[\047"]?/, "", entry)
                key=entry; sub(/=.*/, "", key)
                if (key in fixed) fail("Duplicate profile literal: " key)
                fixed[key]=1
                if (key == "MODE") {
                    mode=substr(entry, index(entry, "=")+1)
                    sub(/[\047"]?[ \t]*$/, "", mode)
                }
            }
            next
        }
        FILENAME == ARGV[2] {
            if ($0 ~ /^[ \t]*(#|$)/) next
            at=index($0, "=")
            if (!at) {fail("Expected plain KEY=value"); next}
            key=substr($0, 1, at-1)
            if (key !~ /^[A-Z][A-Z0-9_]*$/) {
                fail("Expected plain KEY=value"); next
            }
            if (key in seen) fail("Duplicate settings key: " key)
            seen[key]=1
            if (key in fixed)
                fail(key " is defined in kustomization.yaml; change its literal there")
            else if (!(key in allowed))
                fail("Unsupported or startup-managed settings key: " key "; see tools/validate-settings.sh")
            value=substr($0, at+1)
            if (value ~ /^[ \t]*[\047"]/)
                fail("Do not wrap the value in quotes: " key)
        }
        END {
            if (mode != "ha" && mode != "non-ha") {
                print "Profile MODE must be ha or non-ha" > "/dev/stderr"
                failed=1
            }
            if (failed) exit 1
            print "SUCCESS: Settings keys validated for profile " mode "!"
        }
    ' "$profile" "$settings"
}

main "$@"
