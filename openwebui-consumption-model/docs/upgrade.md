# Upgrade components on an existing VKS cluster

Choose the component you want to upgrade. Each procedure starts from the repository root and uses the profile already deployed. Stop if a command fails.

- [Open WebUI](#open-webui)
- [Docling](#docling)
- [Redis (HA only)](#redis-ha-only)

## Open WebUI

### Check the running Open WebUI version

From the repository root, run this against your existing cluster. For non-HA, use `non-ha/workload-kubeconfig` in place of `ha/workload-kubeconfig`.

```bash
kubectl --kubeconfig=ha/workload-kubeconfig -n openwebui exec deployment/openwebui -c openwebui -- \
  python -c 'import json; from pathlib import Path; from importlib.metadata import version; p = Path("/app/package.json"); print(json.loads(p.read_text())["version"] if p.is_file() else version("open-webui"))'
```

The HA and non-HA profiles target Open WebUI 0.12.4. If your package already targets the release you want to deploy, start at step 1. Stop if a command fails.

### Prepare a different target version

From the repository root, inspect the published image for the release you intend to test. For example, to look up the `v0.12.5` tag:

```bash
docker buildx imagetools inspect ghcr.io/open-webui/open-webui:v0.12.5
```

Copy the top-level `Digest:` value from the output. [Docker image inspection](https://docs.docker.com/reference/cli/docker/buildx/imagetools/inspect/)

```bash
vi ha/kustomization.yaml
```

```bash
vi non-ha/kustomization.yaml
```

Update the two existing Open WebUI entries under `images:`. Replace each `sha256:<digest>` below with the full digest you copied.

```yaml
- name: openwebui-image
  newName: ghcr.io/open-webui/open-webui
  digest: sha256:<digest>
- name: openwebui-validation-image
  newName: ghcr.io/open-webui/open-webui
  digest: sha256:<digest>
```

In the same files, add or update this entry under the `openwebui-settings` ConfigMap generator’s `literals` list:

```yaml
  - OPENWEBUI_EXPECTED_VERSION=0.12.5
```

Run the following steps on a staging copy of your data before upgrading production.

### 1. Select the existing deployment

From the target package root, choose the directory for the mode already deployed. Use the existing `settings.env`, `secrets.env`, workload kubeconfig and site overrides, including the database, PVC, TLS and `WEBUI_SECRET_KEY` settings. See [README step 5](../README.md#5-connect-to-the-workload-cluster) to retrieve the kubeconfig.

For HA, run

```bash
cd ha
```

For non-HA, run

```bash
cd non-ha
```

Continue from the selected directory.

```bash
export KUBECONFIG="$PWD/workload-kubeconfig"
```

```bash
kubectl config current-context
```

```bash
kubectl -n openwebui get deployment openwebui -o wide
```

```bash
kubectl -n openwebui get pvc openwebui-data
```

### 2. Run the target image pre-check

```bash
kubectl -n openwebui delete job openwebui-pre-check --ignore-not-found --wait=true
```

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,pre)'
```

```bash
kubectl -n openwebui wait --for=condition=complete job/openwebui-pre-check --timeout=40m
```

### 3. Stop Open WebUI

After the pre-check passes, stop all Open WebUI replicas so the old version cannot write to the database during the upgrade.

```bash
kubectl -n openwebui scale deployment/openwebui --replicas=0
```

```bash
kubectl -n openwebui wait --for=delete pod -l app=openwebui --timeout=10m
```

A current backup of your application data is recommended before starting the new version.

### 4. Start Open WebUI

The bootstrap Job updates the database as needed before the new replicas serve traffic.

```bash
kubectl -n openwebui delete job openwebui-bootstrap --ignore-not-found --wait=true
```

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,stack)'
```

```bash
kubectl -n openwebui wait --for=condition=complete job/openwebui-bootstrap --timeout=40m
```

```bash
kubectl -n openwebui rollout status deployment/openwebui --timeout=30m
```

### 5. Verify the upgrade

```bash
kubectl -n openwebui delete job openwebui-post-check --ignore-not-found --wait=true
```

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,post)'
```

```bash
kubectl -n openwebui wait --for=condition=complete job/openwebui-post-check --timeout=40m
```

```bash
kubectl -n openwebui logs job/openwebui-post-check
```

```bash
kubectl -n openwebui get deployment openwebui -o wide
```

If the rollout succeeds and the post-check passes, the upgrade is complete.

If a Job fails, replace `JOB_NAME` with its name to inspect the logs.

```bash
kubectl -n openwebui logs job/JOB_NAME
```

## Docling

### 1. Select the deployment and check the current image

From the repository root, enter the deployed profile. Use its existing settings, secrets, site overrides and workload kubeconfig. To retrieve the kubeconfig, see [README step 5](../README.md#5-connect-to-the-workload-cluster).

For HA, run

```bash
cd ha
```

For non-HA, run

```bash
cd non-ha
```

```bash
export KUBECONFIG="$PWD/workload-kubeconfig"
```

```bash
kubectl config current-context
```

```bash
kubectl -n openwebui get deployment/docling-serve -o jsonpath='{.spec.template.spec.containers[?(@.name=="docling")].image}{"\n"}'
```

### 2. Pin the target Docling image

Choose a CPU image release compatible with your Open WebUI version. Replace `TARGET_TAG` with its published tag. The command queries the registry and prints the top-level image digest to use for `docling-image`. If you use a mirror, use its repository name in the command. [Docling Serve releases](https://github.com/docling-project/docling-serve/releases)

```bash
docker buildx imagetools inspect ghcr.io/docling-project/docling-serve-cpu:TARGET_TAG \
  | awk '/^Digest:/ {print $2}'
```

Copy the entire output line beginning with `sha256:`. If the command prints no digest, check the repository name and tag before continuing.

```bash
vi kustomization.yaml
```

Under `images`, find the existing `docling-image` entry. Keep your configured `newName` and replace `sha256:<digest>` below with the value you copied.

```yaml
- name: docling-image
  newName: ghcr.io/docling-project/docling-serve-cpu
  digest: sha256:<digest>
```

In `vi`, press `Esc`. Type the first line below, replacing `sha256:<digest>` with the digest you copied, including its `sha256:` prefix. Press `Enter` to change the Docling digest, then type `:wq` and press `Enter` to save and exit.

```vim
:/^- name: docling-image$/+2s/sha256:.*/sha256:<digest>/
:wq
```

Apply the shared resources from this profile and read the pinned image from the generated PodTemplate.

```bash
kubectl apply -k . -l 'openwebui.example/stage=shared'
```

```bash
DOCLING_IMAGE=$(kubectl -n openwebui get podtemplate openwebui-image-references -o jsonpath='{.template.spec.containers[?(@.name=="docling")].image}')
```

### 3. Roll out Docling and verify a conversion

Let active conversions finish first. Non-HA has one Docling replica, so conversion requests are unavailable while its replacement starts.

```bash
kubectl -n openwebui set image deployment/docling-serve docling="${DOCLING_IMAGE:?missing Docling image}"
```

```bash
kubectl -n openwebui rollout status deployment/docling-serve --timeout=30m
```

From an Open WebUI pod, submit the bundled sample PDF to the Docling Service and check the returned Markdown.

```bash
kubectl -n openwebui exec deployment/openwebui -c openwebui -- \
  python -c 'import sys; sys.path.insert(0, "/ha"); import check; check.docling(True, "http://docling-serve:5001")'
```

The upgrade is complete when the rollout succeeds and the conversion prints `PASS: Docling PDF-to-Markdown conversion`.

## Redis (HA only)

### 1. Select the HA deployment and check Redis health

Check that the target release supports an upgrade from your current version. Upgrade the two replicas first, promote an upgraded replica, then upgrade the former primary. Plan for a brief interruption to writes during failover. [Redis upgrade guidance](https://redis.io/docs/latest/operate/oss_and_stack/management/admin/) · [Redis Sentinel](https://redis.io/docs/latest/operate/oss_and_stack/management/sentinel/)

From the repository root, enter the existing HA profile. Use the deployed settings, secrets (including the original `REDIS_PASSWORD`), site overrides and workload kubeconfig. To retrieve the kubeconfig, see [README step 5](../README.md#5-connect-to-the-workload-cluster).

```bash
cd ha
```

```bash
export KUBECONFIG="$PWD/workload-kubeconfig"
```

```bash
kubectl config current-context
```

```bash
kubectl -n openwebui rollout status statefulset/openwebui-redis --timeout=10m
```

Example output from a completed three-pod rollout

```text
partitioned roll out complete: 3 new pods have been updated...
```

```bash
kubectl -n openwebui exec openwebui-redis-0 -c redis -- redis-server --version
```

Example output before upgrading. The `v=` field shows the Redis version on pod `openwebui-redis-0`.

```text
Redis server v=7.4.12 sha=00000000:0 malloc=jemalloc-5.3.0 bits=64 build=a3bb3c7b72c4210a
```

Define this check in the current shell. It uses the running Open WebUI configuration to verify three Sentinels, quorum, one primary, two connected replicas and reads and writes on both application databases.

```bash
redis_health() {
  kubectl -n openwebui exec deployment/openwebui -c openwebui -- \
    python -c 'import sys; sys.path.insert(0, "/ha"); import check; check.configure(); check.redis_checks()'
}
```

```bash
redis_health
```

### 2. Pin the target Redis image

Look up the top-level image digest for your chosen Redis tag. This example queries Docker Hub for `8.2.12-alpine` and prints the value to use for `redis-image`. Substitute your target tag and, if you use a mirror, its repository name.

```bash
docker buildx imagetools inspect docker.io/library/redis:8.2.12-alpine \
  | awk '/^Digest:/ {print $2}'
```

Example output for this tag

```text
sha256:5e9ef054b1f251c142f0a53df4e3dba564aa7add60039bade65cf7e53cb8faa0
```

Copy the entire `sha256:` line from your own lookup. If the command prints no digest, check the repository name and tag before continuing.

```bash
vi kustomization.yaml
```

Under `images`, find the existing `redis-image` entry. Keep your configured `newName` and replace `sha256:<digest>` below with the value you copied.

```yaml
- name: redis-image
  newName: docker.io/library/redis
  digest: sha256:<digest>
```

The Redis and Sentinel containers both use this image.

```bash
kubectl apply -k . -l 'openwebui.example/stage=shared'
```

```bash
REDIS_IMAGE=$(kubectl -n openwebui get podtemplate openwebui-image-references -o jsonpath='{.template.spec.containers[?(@.name=="redis")].image}')
```

### 3. Identify the primary and upgrade the replicas

If you are resuming a partitioned rollout, start here after `redis_health` passes for the current pods. Use the same `REDIS_IMAGE` from step 2.

Define this command to show the version, role and replication status of each member.

```bash
redis_members() {
  local pod
  for pod in openwebui-redis-0 openwebui-redis-1 openwebui-redis-2; do
    echo "=== $pod ==="
    kubectl -n openwebui exec "$pod" -c redis -- sh -c \
      'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli --raw INFO server replication' |
      grep -E '^(redis_version|role|connected_slaves|master_host|master_link_status|master_sync_in_progress):' || return 1
  done
}
```

Switch the StatefulSet to manual pod replacement before setting the image. Each replacement reuses its existing PVC. [StatefulSet update strategies](https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/#update-strategies)

```bash
kubectl -n openwebui patch statefulset/openwebui-redis --type=merge \
  -p '{"spec":{"updateStrategy":{"type":"OnDelete","rollingUpdate":null}}}'
```

```bash
kubectl -n openwebui set image statefulset/openwebui-redis redis="${REDIS_IMAGE:?missing Redis image}" sentinel="$REDIS_IMAGE"
```

Define this helper to replace one pod. It skips a pod already using the target digest and checks its live Redis role before deletion.

```bash
replace_redis_replica() {
  local pod="$1" images
  images=$(kubectl -n openwebui get pod "$pod" \
    -o jsonpath='{.spec.containers[?(@.name=="redis")].image} {.spec.containers[?(@.name=="sentinel")].image}') || return 1
  if [ "$images" = "${REDIS_IMAGE:?missing Redis image} $REDIS_IMAGE" ]; then
    echo "$pod already has the target image"
    return 0
  fi
  if ! kubectl -n openwebui exec "$pod" -c redis -- sh -c \
    'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli --raw INFO replication' | grep -Eq '^role:slave[[:space:]]*$'; then
    echo "Stopped: could not confirm $pod is a replica" >&2
    return 1
  fi
  kubectl -n openwebui delete pod "$pod" --wait=true &&
    kubectl -n openwebui wait --for=create "pod/$pod" --timeout=2m &&
    kubectl -n openwebui wait --for=condition=Ready "pod/$pod" --timeout=10m
}
```

Identify the primary and the replicas that need upgrading. Choose a pod with `role:slave`, the old `redis_version`, and `master_link_status:up`.

```bash
redis_members
```

Example output before the first pod replacement. All three members run Redis 7.4.12.

```text
=== openwebui-redis-0 ===
redis_version:7.4.12
role:slave
master_link_status:up
=== openwebui-redis-1 ===
redis_version:7.4.12
role:master
=== openwebui-redis-2 ===
redis_version:7.4.12
role:slave
master_link_status:up
```

In this example, pod 1 is the primary. Pods 0 and 2 are connected replicas. Start with pod 0 and use the replica names from your own output if they differ.

```bash
replace_redis_replica openwebui-redis-0
```

```bash
redis_health
```

After the check passes, upgrade the second replica (pod 2 in this example). If the primary has changed, run `redis_members` again to identify the remaining old-version replica.

```bash
replace_redis_replica openwebui-redis-2
```

```bash
redis_health
```

Continue to step 4 after this check passes.

If the check reports `Redis replica link is down`, pause here. [Troubleshoot a Redis replica link failure](#troubleshoot-a-redis-replica-link-failure)

### 4. Switch the primary and upgrade the former primary

Read the current versions and roles to decide whether failover is needed.

```bash
redis_members
```

If all members are upgraded, continue to step 5. If an upgraded pod is already primary, replace any remaining old-version replica using step 3, then continue to step 5. If the primary is still on the old version, confirm both replicas run the target version with their links up and synchronization complete (`master_sync_in_progress:0`). Record the primary's pod name, pause application writes and request **one** failover.

```bash
kubectl -n openwebui exec statefulset/openwebui-redis -c sentinel -- sh -c \
  'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli -p 26379 SENTINEL FAILOVER mymaster'
```

`OK` means Sentinel accepted the request. Wait until exactly one upgraded pod reports `role:master`, the other upgraded pod is connected to it, and the former primary reports `role:slave`. If two pods report `role:master`, keep writes paused and repeat this check.

```bash
redis_members
```

Replace the former primary using the name you recorded. For example, if pod 1 was primary and now reports `role:slave`, run:

```bash
replace_redis_replica openwebui-redis-1
```

### 5. Verify all three members and restore rolling updates

```bash
kubectl -n openwebui get pods -l app=openwebui-redis \
  -o 'custom-columns=POD:.metadata.name,CONTAINERS:.spec.containers[*].name,IMAGES:.spec.containers[*].image,READY:.status.containerStatuses[*].ready'
```

Once both containers in every pod are ready and show the target digest, restore the profile's normal update strategy.

```bash
kubectl -n openwebui patch statefulset/openwebui-redis --type=merge \
  -p '{"spec":{"updateStrategy":{"type":"RollingUpdate","rollingUpdate":{"partition":0}}}}'
```

```bash
kubectl -n openwebui rollout status statefulset/openwebui-redis --timeout=10m
```

```bash
redis_health
```

The upgrade is complete when all three pods show the target digest for both containers, all six containers are ready and the final `redis_health` check passes. Resume application writes.

### Troubleshoot a Redis replica link failure

Use this section only when `redis_health` reports `Redis replica link is down`. A pod can answer the readiness probe's `PING` while replication is still synchronizing. Keep the upgrade paused and check the current links.

```bash
redis_members
```

If both replicas already show `master_link_status:up`, skip the logs. If a link stays down, read the pod name above the `master_link_status:down` line. For example, this output identifies `openwebui-redis-2`.

```text
=== openwebui-redis-2 ===
role:slave
master_link_status:down
```

For this example, inspect the logs with the following command. Use the pod name from your own output.

```bash
kubectl -n openwebui logs openwebui-redis-2 -c redis --since=15m
```

Once both replica links are up, rerun the health check.

```bash
redis_health
```

When it passes, resume immediately after the health check that failed. If it still fails, keep the rollout paused.
