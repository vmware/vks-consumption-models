#!/bin/sh
set -eu
umask 077
case "$REDIS_PASSWORD" in
  ''|*[!0-9a-fA-F]*) echo 'Set REDIS_PASSWORD to 32+ hexadecimal characters'; exit 1 ;;
esac
[ "${#REDIS_PASSWORD}" -ge 32 ] || exit 1
export REDISCLI_AUTH="$REDIS_PASSWORD"
self="${POD_NAME}.openwebui-redis-headless.${POD_NAMESPACE}.svc.${CLUSTER_DOMAIN:-cluster.local}"
first="openwebui-redis-0.openwebui-redis-headless.${POD_NAMESPACE}.svc.${CLUSTER_DOMAIN:-cluster.local}"
# Preserve Redis/Sentinel's rewritten role and election state on the PVC.
# New members first ask the existing Sentinels which primary to follow.
find_primary() {
  for ordinal in 0 1 2; do
    peer="openwebui-redis-${ordinal}.openwebui-redis-headless.${POD_NAMESPACE}.svc.${CLUSTER_DOMAIN:-cluster.local}"
    answer=$(timeout 3 redis-cli --raw -h "$peer" -p 26379 SENTINEL get-master-addr-by-name mymaster 2>/dev/null || true)
    candidate=$(printf '%s\n' "$answer" | head -n 1)
    port=$(printf '%s\n' "$answer" | sed -n '2p')
    if [ -n "$candidate" ] && [ "$port" = 6379 ]; then
      printf '%s\n' "$candidate"
      return
    fi
  done
  printf '%s\n' "$first"
}
matches_requirepass() {
  # Redis can quote the password when it rewrites the configuration.
  awk '
    { sub(/\r$/, "") }
    tolower($1) == "requirepass" {
      seen = 1
      value = $2
      if (value ~ /^".*"$/ || value ~ /^\047.*\047$/) value = substr(value, 2, length(value) - 2)
      # Force string comparison even for all-numeric hexadecimal passwords.
      if (NF != 2 || ("x" value) != ("x" ENVIRON["REDIS_PASSWORD"])) invalid = 1
    }
    END { exit !(seen && !invalid) }
  ' "$1"
}
for file in /data/redis.conf /data/sentinel.conf; do
  if [ -s "$file" ] && ! matches_requirepass "$file"; then
    echo "Redis password check failed for $file; verify requirepass and restore the original password."
    exit 1
  fi
done
if [ "$1" = redis ]; then
  maxmemory=${REDIS_MAXMEMORY:-768mb}
  if ! printf '%s\n' "$maxmemory" | grep -Eq '^[1-9][0-9]*(kb|mb|gb)?$'; then
    echo 'REDIS_MAXMEMORY must be a positive byte count, optionally followed by kb, mb or gb.'
    exit 1
  fi
  if [ ! -s /data/redis.conf ]; then
    primary=$(find_primary)
    cat > /data/redis.conf <<EOF
bind 0.0.0.0
port 6379
protected-mode yes
dir /data
appendonly yes
appendfsync everysec
save ""
maxmemory $maxmemory
maxmemory-policy noeviction
maxclients 10000
timeout 1800
requirepass $REDIS_PASSWORD
masterauth $REDIS_PASSWORD
replica-announce-ip $self
replica-announce-port 6379
min-replicas-to-write 1
min-replicas-max-lag 10
EOF
    if [ "$primary" != "$self" ]; then
      printf 'replicaof %s 6379\n' "$primary" >> /data/redis.conf
    fi
  fi
  # Apply the selected capacity on PVC reuse, retaining role/election state.
  temporary="/data/.redis-maxmemory.$$"
  awk -v limit="$maxmemory" '
    $1 == "maxmemory" {if (!seen++) print "maxmemory " limit; next}
    {print}
    END {if (!seen) print "maxmemory " limit}
  ' /data/redis.conf > "$temporary"
  if cmp -s "$temporary" /data/redis.conf; then
    rm -f "$temporary"
  else
    mv "$temporary" /data/redis.conf
  fi
  printf 'Redis maxmemory configured: %s\n' "$maxmemory"
  exec redis-server /data/redis.conf
fi
if [ ! -s /data/sentinel.conf ]; then
  primary=$(find_primary)
  until timeout 3 redis-cli -h "$primary" ping 2>/dev/null | grep -q PONG; do sleep 2; done
  cat > /data/sentinel.conf <<EOF
bind 0.0.0.0
port 26379
protected-mode yes
dir /data
requirepass $REDIS_PASSWORD
sentinel resolve-hostnames yes
sentinel announce-hostnames yes
sentinel announce-ip $self
sentinel announce-port 26379
sentinel monitor mymaster $primary 6379 2
sentinel auth-pass mymaster $REDIS_PASSWORD
sentinel sentinel-pass $REDIS_PASSWORD
sentinel down-after-milliseconds mymaster 10000
sentinel failover-timeout mymaster 60000
sentinel parallel-syncs mymaster 1
EOF
fi
exec redis-server /data/sentinel.conf --sentinel
