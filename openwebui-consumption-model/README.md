# Open WebUI HA and Non-HA Deployment on VKS

- Deploy Open WebUI and Docling on a new VKS cluster, in either HA or non-HA mode.
- The steps are written for a namespace managed by VCF Automation (a CCI namespace). The deployment is also supported on a namespace managed directly by the Supervisor, without VCF Automation.
- Traffic flows from the Supervisor's layer-4 load balancer to the Contour layer-7 ingress (Envoy), and then to the Open WebUI pods.
- HA and non-HA use the same deployment steps. Choose the corresponding folder first; its configuration supplies the differences.
- Run the steps in order. Each code block contains one command.
- Keep populated secrets and workload credentials out of Git. Sample outputs are illustrative.

## Prerequisites and setup

- Install the VCF CLI, kubectl and a text editor (the commands below use vi). No local Python is required.
  Use a kubectl version within one minor version of the cluster's Kubernetes API server, as described in the
  [Kubernetes version skew policy](https://kubernetes.io/releases/version-skew-policy/#kubectl).
  Rendering the manifests requires kubectl 1.32.9 or later.
- Obtain from your administrator the VCFA endpoint, tenant name, API token, and the CA certificate that trusts the VCFA endpoint.
  In a Supervisor-only environment (no VCF Automation), obtain instead the Supervisor endpoint and the credentials that give you access to your namespace.
- A namespace with enough quota for the cluster, using the recommended minimums below. The ClusterClass (builtin-generic-v3.7.0),
  Kubernetes release (VKr v1.36.2+vmware.2) and VM classes used by the cluster templates must be available in it.
  The templates use best-effort-large (4 vCPU, 16 GiB) for control plane nodes and best-effort-xlarge (4 vCPU, 32 GiB)
  for the node pool. You can change the VM classes in the cluster template (see step 1).

  | | HA | Non-HA |
  |---|---|---|
  | Nodes (control plane / node pool) | 3 / 3 | 1 / 2 |
  | Nominal vCPU capacity | 24 | 12 |
  | Nominal memory capacity | 144 GiB | 80 GiB |
  | Estimated VM disk capacity | 516 GiB | 324 GiB |
  | Application storage (PVCs) | 16 GiB (10 GiB data + 3 × 2 GiB Redis) | 10 GiB |
  | **Recommended namespace quota** | **32 vCPU, 192 GiB memory, 750 GiB storage** | **20 vCPU, 128 GiB memory, 550 GiB storage** |

  The recommended quota adds room for one extra control plane node and one extra node, which a rolling cluster upgrade
  creates temporarily. VM disk storage is 152 GiB per node-pool node (20 + 80 + 50 + 2 GiB disks) and
  20 GiB per control plane node. VM class sizes are the VKS defaults; confirm them in your environment, because
  administrators can redefine them.
- Storage:
  - **HA** requires ReadWriteMany (RWX) storage, provided by vSAN File Services. An RWX volume cannot be resized
    after creation, so choose the final application volume size before installation (see DATA_SIZE in step 1).
  - **Non-HA** does not require RWX; ReadWriteOnce (RWO) storage is sufficient. An RWO volume can be expanded later.
- **HA** requires an external PostgreSQL database with pgvector. **Non-HA** can use PostgreSQL/pgvector or, if DATABASE_URL is left empty, persistent SQLite and local Chroma on the application volume.

## 1. Choose HA or non-HA and edit configuration

Use **one** of these change directory (`cd`) commands from the repository root to
enter the folder for your mode. Run all remaining commands from that folder. Both alternatives use the selected namespace and
target the same cluster name, `<prefix>-openwebui-vks`; the folder selects the application mode.
Run only one alternative for a fresh deployment.

**HA:**

```bash
cd ha
```

**Non-HA (run this instead of the HA command):**

```bash
cd non-ha
```

| Selection | Cluster file | Control planes / nodes (fresh cluster) | Open WebUI / Docling | Redis | App storage |
|---|---|---|---|---|---|
| ha | ha/cluster-create.yaml | 3 / 3 | 2 / 2 replicas | 3 Redis/Sentinel pods | ReadWriteMany |
| non-ha | non-ha/cluster-create.yaml | 1 / 2 | 1 / 1 replicas | None | ReadWriteOnce |

Non-HA does not provide high availability. Its two nodes provide capacity headroom; it still runs a
single replica of each component and relies on
Kubernetes to reschedule a failed pod and on vSphere HA to restart the VMs of a failed host. HA runs multiple
replicas: three control planes and three Redis/Sentinel pods keep quorum, and three nodes let the
Redis/Sentinel pods run on separate nodes.

Edit the selected mode's settings. Replace placeholder values with your environment's
values, then save and close the editor before continuing:

```bash
vi settings.env
```

| Setting | What to enter |
|---|---|
| CLUSTER_NAME_PREFIX | Unique prefix for this deployment (1–40 lowercase letters, digits or hyphens; start and end with a letter or digit). For prefix team1, the cluster is named team1-openwebui-vks. The prefix is also part of the database name, so do not change it after the database is created. |
| OPENWEBUI_HOSTNAME | The hostname that clients use to connect to Open WebUI, without https://. Step 6 maps it to Envoy. |
| CLUSTER_STORAGE_CLASS | Assigned storage policy for cluster VM disks and both node volumes. This is separate from application PVC storage. |
| CLUSTER_REGISTRY_CA_BASE64 | Optional private registry CA: the PEM certificate body on one line, without BEGIN/END markers. Leave empty to use system trust. |
| STORAGE_CLASS | Storage class for the application volumes. Use the same value as CLUSTER_STORAGE_CLASS. For HA it must provide RWX (vSAN File Services); for non-HA, RWO. |
| OPENAI_API_BASE_URL / DEFAULT_MODELS | Optional. The completion model API URL (any OpenAI-compatible endpoint, for example the private AI Services API gateway) and the exact model ID. Leave the URL empty to configure it later in Admin Settings > Connections; validation then warns and skips the completion API checks. |
| RAG_OPENAI_API_BASE_URL / RAG_EMBEDDING_MODEL | Optional. The embedding model API URL (any OpenAI-compatible endpoint, for example the private AI Services API gateway) and the model ID. Leave the URL empty to configure it later in Admin Settings > Documents; validation then warns and skips the embedding API checks. |
| PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH | PostgreSQL/pgvector only. Maximum embedding dimensions the database can store. Empty defaults to 4000. Smaller model outputs are zero-padded; larger ones fail validation. |
| PGVECTOR_USE_HALFVEC | PostgreSQL/pgvector only. true stores half-precision vectors (up to 4000 indexed dimensions); false stores full-precision vectors (up to 2000). Empty defaults to true. Set both PGVECTOR values before the database is first initialized. |
| WEBUI_ADMIN_EMAIL / WEBUI_ADMIN_NAME | The initial administrator's email and display name. |
| AIOHTTP_CLIENT_SESSION_SSL / REQUESTS_VERIFY | Keep true when your endpoints use publicly trusted CAs. Private CAs are not trusted by this deployment by default, even if your organization trusts them; see [TLS and CA scenarios](#tls-and-ca-scenarios) for private CAs or lab bypass. |

Edit credentials in the same mode folder. Use plain KEY=value entries without export,
wrapping quotes or inline comments. Never commit populated credentials:

```bash
vi secrets.env
```

| Secret | What to enter |
|---|---|
| DATABASE_URL | postgresql://USER:PASSWORD@HOST:5432/NEW_DATABASE?sslmode=require. URL-encode special characters in the password. The actual database name becomes `<prefix>_<mode>_<NEW_DATABASE>` (see step 7). Required for HA. Optional for non-HA: leave it empty to use persistent SQLite and local Chroma. |
| WEBUI_SECRET_KEY | A stable random value of at least 32 characters. |
| WEBUI_ADMIN_PASSWORD | At least 8 characters including uppercase, lowercase, digit and special character. |
| OPENAI_API_KEY / RAG_OPENAI_API_KEY | Your model API tokens, or an empty value if authentication is not required. |
| REDIS_PASSWORD | HA only: at least 32 hexadecimal characters, different from WEBUI_SECRET_KEY. Non-HA does not use Redis. |

The selected kustomization.yaml defines the deployment itself: replica counts,
storage access mode, PVC sizes and pinned images. The defaults for each mode work
as provided, but the file is the place to tailor the deployment to your use case.
You can adjust the settings above and any other Kubernetes option it manages, such as
resource requests and limits, additional patches, or other deployment parameters. All such customizations
are supported. The cluster definition in cluster-create.yaml can be customized the same way, for example
to change the number of nodes in the node pool. Make these optional modifications before installation:

```bash
vi kustomization.yaml
```

Validate the settings keys before rendering the manifests.

```bash
bash ../tools/validate-settings.sh
```

**Application volume size:** DATA_SIZE sets the size of the application data volume. It defaults to 10 GiB,
which is a starting point and not a sized value. The volume stores the files users upload and, in non-HA mode with
SQLite/Chroma, the database and vector data as well. If you expect many or large uploads, increase DATA_SIZE before
installation, and add the same amount to the storage quota in [Prerequisites and setup](#prerequisites-and-setup).
HA volumes cannot be resized after creation; see the storage requirements in Prerequisites and setup.

Set CLUSTER_NAME_PREFIX in settings.env before creating a new cluster. Choose a
different prefix for another fresh test in the same namespace. Keep it unchanged
for a running deployment.

By default, cluster-create.yaml pins ClusterClass builtin-generic-v3.7.0, VKr v1.36.2+vmware.2 and the VM classes, and sets the
cluster size per mode as shown in the table above. CLUSTER_STORAGE_CLASS from settings.env sets the storage
policy for the cluster VM disks and both node volumes. A private registry CA is optional and is also supplied through settings.env.

Render the cluster manifest from the selected settings:

```bash
kubectl create configmap openwebui-cluster-input --from-env-file=settings.env --dry-run=client --allow-missing-template-keys=false -o go-template-file=cluster-create.yaml > openwebui-vks-cluster.yaml
```

## 2. Create and select the VCFA context

This step applies to namespaces managed by VCF Automation. In an environment without VCF Automation, or if you use a namespace managed directly by the
Supervisor, you can skip the VCFA endpoint and create the context by pointing the VCF CLI directly at the
Supervisor endpoint, then select your namespace context and continue at step 3.

Use your VCFA endpoint, tenant name and API token. Set YOUR_CA_CERTIFICATE_PATH to the path of
the CA certificate file that trusts your VCFA endpoint. A fresh environment uses the default kubeconfig.

```bash
vcf context create vcfa-example --type cci --endpoint https://vcfa.example.com --tenant-name example-org --ca-certificate "YOUR_CA_CERTIFICATE_PATH" --api-token "YOUR_API_TOKEN"
```

```bash
vcf context list --type cci --wide
```

Illustrative output:

```text
NAME                                             CURRENT  TYPE
vcfa-example                                     false    cloud-consumption-interface
vcfa-example:example-namespace:default-project   false    cloud-consumption-interface
```

Select your namespace context:

```bash
vcf context use "vcfa-example:example-namespace:default-project"
```

## 3. Create the cluster

The context targets your namespace. Create the cluster first; the next step
installs cert-manager and Contour on it:

```bash
kubectl apply -f openwebui-vks-cluster.yaml
```

```bash
kubectl wait -f openwebui-vks-cluster.yaml --for=jsonpath='{.status.conditions[?(@.type=="Available")].status}'=True --timeout=40m
```

```bash
kubectl wait -f openwebui-vks-cluster.yaml --for=jsonpath='{.status.conditions[?(@.type=="ControlPlaneMachinesReady")].status}'=True --timeout=40m
```

```bash
kubectl get -f openwebui-vks-cluster.yaml
```

Illustrative HA output; a fresh non-HA cluster uses the same name with one control plane and one node:

```text
NAME                      CLUSTERCLASS             AVAILABLE   CP DESIRED   CP AVAILABLE   W DESIRED   W AVAILABLE
openwebui-openwebui-vks    builtin-generic-v3.7.0   True        3            3              3           3
```

## 4. Install cert-manager, then Contour

Render the add-on manifest from the same prefix, then install cert-manager first:

```bash
kubectl create configmap openwebui-cluster-input --from-env-file=settings.env --dry-run=client --allow-missing-template-keys=false -o go-template-file=addons.yaml > addons-rendered.yaml
```

Apply only cert-manager from the rendered add-on file:

```bash
kubectl apply -f addons-rendered.yaml -l 'openwebui.example/addon=cert-manager'
```

```bash
kubectl wait --for=create "clusteraddon/$(kubectl get -f openwebui-vks-cluster.yaml -o jsonpath='{.metadata.name}')-cert-manager" --timeout=20m
```

```bash
kubectl wait --for=condition=Ready "clusteraddon/$(kubectl get -f openwebui-vks-cluster.yaml -o jsonpath='{.metadata.name}')-cert-manager" --timeout=30m
```

Apply the Contour values and AddonInstall together:

```bash
kubectl apply -f addons-rendered.yaml -l 'openwebui.example/addon=contour'
```

Inspect the add-on status. A successful installation reports Ready=True for both
cert-manager and Contour.

```bash
kubectl get clusteraddons -l "cluster.x-k8s.io/cluster-name=$(kubectl get -f openwebui-vks-cluster.yaml -o jsonpath='{.metadata.name}')"
```

Illustrative HA output:

```text
NAME                                   CLUSTER                  ADDON          READY
openwebui-openwebui-vks-cert-manager     openwebui-openwebui-vks   cert-manager   True
openwebui-openwebui-vks-contour          openwebui-openwebui-vks   contour        True
```

## 5. Connect to the workload cluster

After both add-ons have been installed, fetch the workload credentials and switch
to the workload cluster.

```bash
kubectl get secret "$(kubectl get -f openwebui-vks-cluster.yaml -o jsonpath='{.metadata.name}')-kubeconfig" -o jsonpath='{.data.value}' | base64 --decode > workload-kubeconfig
```

```bash
export KUBECONFIG="$PWD/workload-kubeconfig"
```

```bash
kubectl get nodes
```

Illustrative HA output (generated names vary; non-HA has one node of each role):

```text
NAME                                   STATUS   ROLES
openwebui-openwebui-vks-control-...      Ready    control-plane
openwebui-openwebui-vks-nodes-...        Ready    <none>
```

## 6. Obtain Envoy's address and configure hostname resolution

```bash
kubectl get service envoy -n tanzu-system-ingress
```

Illustrative output:

```text
NAME    TYPE           EXTERNAL-IP
envoy   LoadBalancer   <allocated-envoy-ip>
```

Complete **one** of the DNS options below for OPENWEBUI_HOSTNAME before step 7, and use the same hostname in your browser.

### Option A: Configure your DNS service yourself

Create an A record in your DNS service that maps OPENWEBUI_HOSTNAME to the Envoy external IP shown above.
The name must resolve from both the cluster pods and your browser. If you do this, skip Option B.

### Option B: Use the bundled commands (lab workaround only)

Use this option only when you cannot create the host record for the Open WebUI FQDN
on a DNS server. It is intended for a lab, to test the solution quickly. Do not use it
in production or in a proof of concept where end users will consume the solution; use
Option A instead. These commands require a Bash shell, and they add a dedicated CoreDNS hostname zone, save a backup and restart
CoreDNS. They do not publish an authoritative DNS record. Run from the selected mode folder
with the workload kubeconfig selected:

```bash
kubectl wait service/envoy -n tanzu-system-ingress --for=jsonpath='{.status.loadBalancer.ingress[0].ip}' --timeout=20m
```

```bash
bash ../tools/configure-dns.sh --settings settings.env --record access.env
```

If the browser runs on this deployment machine, update its local hosts mapping:

```bash
sudo bash ../tools/configure-dns.sh --hosts --record access.env
```

If the browser runs on another Linux/macOS machine, print a hosts-entry command here:

```bash
bash ../tools/configure-dns.sh --print-hosts-command --record access.env
```

Copy the printed command to the browser machine and run it there. Every machine that opens
Open WebUI needs either a DNS record or its own hosts entry.

## 7. Create the database

Apply any required [TLS preparation](#tls-and-ca-scenarios) before this step.
Continue in the same HA or non-HA folder:

Choose **one** database path below:

- **New database:** use this when the database does not exist yet. The Job creates an empty database for you.
- **Existing database:** use this when you already have a database with Open WebUI data that you want to keep.

For non-HA with an empty DATABASE_URL, the database creation Job only warns and skips PostgreSQL
creation; continue to step 8 using the same command sequence.

**New database:**

The database Job connects with DATABASE_URL (secrets.env), creates an empty database named
`<prefix>_<mode>_<NEW_DATABASE>` and enables pgvector. Hyphens in the prefix become underscores, and
mode is ha or non_ha. For example, prefix team1 and database openwebui give team1_ha_openwebui in HA
or team1_non_ha_openwebui in non-HA. Names longer than 63 bytes are rejected.

The PostgreSQL role in DATABASE_URL needs the CREATEDB privilege and permission to enable the
vector extension. The Job stops without changing anything if the database already contains data or
belongs to a different PostgreSQL role. The vector type and capacity come from the two PGVECTOR settings.

If DATABASE_URL is empty in non-HA, the Job only prints a warning and skips this step;
continue with the same commands, and bootstrap sets up SQLite and local Chroma on the application volume.
Run this only before the first bootstrap:

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,database)'
```

Follow the logs until the Job finishes:

```bash
kubectl logs -f -n openwebui job/openwebui-db-create
```

Confirm that the Job shows `Complete`:

```bash
kubectl get job -n openwebui openwebui-db-create
```

**Existing database:** skip the database creation commands above. Set DATABASE_URL to the existing
database, using the same prefix and mode that created it (or its full prefixed name). A database without the
prefixed name is not renamed or migrated. Keep the same Open WebUI image version and WEBUI_SECRET_KEY so the
existing data stays compatible. Then run:

```bash
kubectl apply -k . -l 'openwebui.example/stage=shared'
```

## 8. Run pre-check

Pre-check verifies that storage can be provisioned and written, that the ingress add-ons are working,
and that the database is reachable. In HA, PostgreSQL with pgvector must be configured and reachable. In
non-HA with an empty DATABASE_URL, pre-check warns and tests the SQLite/Chroma fallback instead. A
PostgreSQL URL that is set but invalid or unreachable fails the check; it never falls back silently.
Empty model URLs produce warnings and skip the model API checks.

Changing the database backend, vector type or vector capacity after deployment requires a planned data migration.

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,pre)'
```

Follow the logs until the Job finishes:

```bash
kubectl logs -f -n openwebui job/openwebui-pre-check
```

Confirm that the Job shows `Complete`:

```bash
kubectl get job -n openwebui openwebui-pre-check
```

## 9. Bootstrap and deploy the service

Bootstrap creates the database schema and the administrator account from your settings,
then deploys Open WebUI and Docling. Redis is deployed and checked only in HA mode.

In non-HA mode with SQLite/Chroma (empty DATABASE_URL), the data is stored on one
ReadWriteOnce volume that bootstrap and Open WebUI share, so they run on the same node.

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,stack)'
```

Follow the logs until the Job finishes:

```bash
kubectl logs -f -n openwebui job/openwebui-bootstrap
```

Confirm that the Job shows `Complete`:

```bash
kubectl get job -n openwebui openwebui-bootstrap
```

```bash
kubectl rollout status deployment/docling-serve -n openwebui --timeout=30m
```

```bash
kubectl rollout status deployment/openwebui -n openwebui --timeout=30m
```

## 10. Run post-validation

Post-validation checks replicas, dependencies, storage, Docling document conversion, DNS,
external HTTPS, redirects and WebSockets. In SQLite/Chroma mode it also checks database integrity:

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,post)'
```

Follow the logs until the Job finishes:

```bash
kubectl logs -f -n openwebui job/openwebui-post-check
```

Confirm that the Job shows `Complete`:

```bash
kubectl get job -n openwebui openwebui-post-check
```

```bash
kubectl get pods,services,ingress,pvc -n openwebui
```

Illustrative output (replica counts depend on the selected mode):

```text
NAME                         READY   STATUS
pod/openwebui-...             1/1     Running
pod/docling-serve-...         1/1     Running
...
NAME                         STATUS   ACCESS MODES
persistentvolumeclaim/openwebui-data   Bound   RWX (HA) / RWO (non-HA)
```

Open the HTTPS URL for OPENWEBUI_HOSTNAME from settings.env. Log in using
WEBUI_ADMIN_EMAIL from settings.env and WEBUI_ADMIN_PASSWORD from secrets.env.
The default UI certificate is self-signed and requires the browser's explicit
certificate exception.

The installation sequence ends here. Optional trust settings follow below.

## Optional reference

Use only the scenario that matches your situation. These are not required for every installation.
Run any TLS preparation from your HA or non-HA folder **before step 7**.

### TLS and CA scenarios

Open WebUI verifies the certificates of the model endpoints (completion and embedding) and, optionally, of PostgreSQL.
Container images trust only public CAs. If your endpoints use a private CA, give the deployment your CA certificates
before step 7. Edit the files in your HA or non-HA folder; no scripts are needed.

| Your situation | What to do |
|---|---|
| Model endpoints and PostgreSQL use public CAs | Nothing. The defaults already verify certificates. |
| Model endpoints use a private CA | [Scenario 1](#scenario-1-model-endpoints-use-a-private-ca) |
| PostgreSQL must also be verified (private CA) | Scenario 1, then [Scenario 2](#scenario-2-verify-the-postgresql-server-certificate) |
| Lab only, no CA available | [Scenario 3](#scenario-3-lab-only-disable-model-endpoint-verification) |

#### Scenario 1: Model endpoints use a private CA

1. Create a text file named `ca-bundle.pem` in your HA or non-HA folder, next to kustomization.yaml. Paste into it the
   public certificates of your CA chain (root and any intermediates), one after another, each in PEM format:

   ```text
   -----BEGIN CERTIFICATE-----
   ...
   -----END CERTIFICATE-----
   -----BEGIN CERTIFICATE-----
   ...
   -----END CERTIFICATE-----
   ```

   Never include private keys. The bundle replaces the container's default trust, so if you also use endpoints with
   public certificates, add their public CA certificates as well.

2. In kustomization.yaml, find the `openwebui-trust` entry under `configMapGenerator` and uncomment the two `files` lines:

   ```yaml
   - name: openwebui-trust
     files:
     - ca-bundle.pem
   ```

   Open WebUI and the validation Jobs then find the bundle at `/trust/ca-bundle.pem`.

3. In settings.env, uncomment these two lines and keep both verification switches `true`:

   ```text
   AIOHTTP_CLIENT_SESSION_SSL=true
   REQUESTS_VERIFY=true
   SSL_CERT_FILE=/trust/ca-bundle.pem
   REQUESTS_CA_BUNDLE=/trust/ca-bundle.pem
   ```

Then continue at step 7.

#### Scenario 2: Verify the PostgreSQL server certificate

**When:** Your policy requires verifying the database server's certificate and hostname. The default
`sslmode=require` encrypts the connection but does not verify the server.

1. Complete Scenario 1, adding the CA that signed the database server certificate to `ca-bundle.pem`.
2. In secrets.env, change the query string of DATABASE_URL from `sslmode=require` to:

   ```text
   sslmode=verify-full&sslrootcert=/trust/ca-bundle.pem
   ```

   The hostname or IP address in DATABASE_URL must match a name in the server certificate.

#### Scenario 3: Lab only, disable model endpoint verification

In settings.env, set both switches to `false`:

```text
AIOHTTP_CLIENT_SESSION_SSL=false
REQUESTS_VERIFY=false
```

Do not use this outside a lab.

The scenarios affect only connections to model endpoints and PostgreSQL. They do not change trust for the VCF CLI,
the Kubernetes API, the image registry (see CLUSTER_REGISTRY_CA_BASE64) or browsers.

### Browser trust for self-signed certificates

**When:** You use the default self-signed UI certificate.

**Solution:** Accept the browser's certificate warning for your Open WebUI hostname. DNS entries
and the CA bundle above do not make the browser trust this certificate.

## Rerun a failed Job

Check the failed Job's logs and correct settings.env, secrets.env or kustomization.yaml. Then delete
the Job and reapply its stage, because a Job cannot be modified once created. Run the pair of commands
below for the failed stage, then repeat that step's log and job status commands (steps 7–10).
Never rerun database creation against a database that already contains data; use the
existing-database path instead. Bootstrap needs a compatible database and the same WEBUI_SECRET_KEY.

**Database creation (only an empty target database):**

```bash
kubectl delete job openwebui-db-create -n openwebui --ignore-not-found --wait=true
```

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,database)'
```

**Pre-check:**

```bash
kubectl delete job openwebui-pre-check -n openwebui --ignore-not-found --wait=true
```

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,pre)'
```

**Bootstrap:**

```bash
kubectl delete job openwebui-bootstrap -n openwebui --ignore-not-found --wait=true
```

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,stack)'
```

**Post-validation:**

```bash
kubectl delete job openwebui-post-check -n openwebui --ignore-not-found --wait=true
```

```bash
kubectl apply -k . -l 'openwebui.example/stage in (shared,post)'
```
