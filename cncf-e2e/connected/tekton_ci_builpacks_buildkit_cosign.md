# Tekton Installation and Integration with Buildpacks, BuildKit, and Cosign on VKS

## 1. Introduction

- **VKS (vSphere Kubernetes Service):** A Kubernetes service provided by VMware Cloud Foundation for creating and managing Kubernetes clusters on vSphere infrastructure.
- **Tekton:** A Kubernetes-native CI/CD framework used to create and run automated pipelines as Kubernetes resources.
- **Cloud Native Buildpacks (CNB):** A technology that converts application source code into container images without requiring the developer to write a Dockerfile.
- **BuildKit:** A modern container image build engine used to build images from Dockerfiles efficiently and supports advanced build features such as caching and parallel builds.
- **Cosign:** A tool used to digitally sign and verify container images and other OCI artifacts. It helps confirm that an image came from a trusted source and has not been tampered with.
- **SBOM (Software Bill of Materials):** A detailed list of the software components, libraries, and dependencies contained in a container image. It helps with vulnerability tracking and software supply-chain security.
- **Harbor:** A private container registry used to store and manage the container images produced by the Tekton pipeline.
- **Tekton Triggers:** A Tekton component that listens for events (such as a repository webhook) and automatically creates PipelineRuns. It is made of an EventListener, a TriggerBinding and a TriggerTemplate.
- **Webhook:** An HTTP call the repository sends to the Tekton EventListener every time someone pushes code.
- **External DNS:** A Kubernetes component that automatically creates DNS records (here in Cloudflare) for exposed services, so the Tekton Dashboard is reached by a DNS name.
- **Istio + Kubernetes Gateway API:** Provides the HTTPS entry point (a Gateway and an HTTPRoute) used to reach the Tekton Dashboard.
- **cert-manager:** Issues the TLS certificate for the Dashboard hostname from the letsencrypt-prod ClusterIssuer.

### 1.1 Operational ownership

| Role| Ownership of services |
|---|---|
| VKS administrator| Supervisor cluster, Supervisor namespace, ArgoCD service |
| Platform/DevOps Engineer| Guest cluster & namespaces, Tekton Dashboard, Pipeline, Tasks, Auto-Trigger, Manifest repository, cert-manager, istio, externalDNS |
| Application Developer | Source code repository |

## 2. Architecture

### 2.1 Architecture Diagram and Flow

All of this — Tekton, BuildKit, Buildpacks, and Cosign — runs inside the VKS cluster itself. Nothing extra needs to be installed outside it. Everything after the developer's push happens automatically, with no manual steps.

```text
  Developer                              User (browser)
      │ git push origin main                  │ https://tekton.k8slabs.com
      ▼                                       ▼
  Git SourceCode Repository              Cloudflare DNS
  (TravelPortal-labx)
      │ webhook (POST)                        │ resolves to the Dashboard
      ▼                                       ▼
┌─────────────────────────────── VKS cluster ────────────────────────────────┐
│                                                                            │
│  ┌─ namespace: tekton-pipelines ────────────────────────────────────────┐  │
│  │ Tekton Pipelines     Tekton Triggers     Tekton Dashboard  ◄── User  │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                            │
│  ┌─ namespace: tanzu-system-service-discovery ──────────────────────────┐  │
│  │ External DNS ─► creates the Dashboard DNS record in Cloudflare       │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                            │
│  ┌─ namespace: cicd ────────────────────────────────────────────────────┐  │
│  │ EventListener ─► CEL filter ─► TriggerBinding / TriggerTemplate      │  │
│  │                       │ creates                                      │  │
│  │                       ▼                                              │  │
│  │ PipelineRun  (travelportal-pipeline-values-update)                   │  │
│  │  1. clone         git-clone-update                                   │  │
│  │  2. detect        detect-build-type (Dockerfile present?)            │  │
│  │         ┌──── yes ────┴──── no ────┐                                 │  │
│  │         ▼                          ▼                                 │  │
│  │     BuildKit                  Buildpacks                             │  │
│  │         └────────────┬─────────────┘                                 │  │
│  │                      ▼                                               │  │
│  │  3. sign          Syft SBOM ─► Cosign sign + attest (image digest)   │  │
│  │  4. update-values commit image digest to helm-charts/values.yaml     │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                            │
│  ArgoCD ─► watches the Git repository ─► deploys the signed image to VKS   │
└────────────────────────────────────────────────────────────────────────────┘
      │ image + signature + SBOM            │ values.yaml commit (GitOps)
      ▼                                     ▼
   Harbor                             Git Manifest Repository(k8s-manifest-labx)
```

| Step | What it means in plain words |
|---|---|
| Developer pushes code | The only thing a person actually has to do |
| Webhook | The repository's call to Tekton on every push |
| EventListener | Receives the webhook, filters it (main branch only, ignores the pipeline's own commits) and creates the PipelineRun |
| Self-trigger filter | Stops the values.yaml commit from the last step from starting the pipeline again |
| Tekton | The automation engine — runs the whole pipeline |
| Dockerfile check | The one decision point: which tool builds the image |
| BuildKit / Buildpacks | The two ways an image actually gets built (Dockerfile present → BuildKit, absent → Buildpacks) |
| SBOM (ingredients list) | A record of everything that went into the image, for security and audit |
| Cosign signing | Proves the image really came from our pipeline and hasn't been tampered with |
| Harbor | Where images and OCI security artifacts are stored and scanned; signature enforcement depends on the configured security policy |
| update-values (GitOps) | Writes the new image digest into the Helm values file in Git |
| ArgoCD | Takes the newly signed image and rolls it out to the running application |
| External DNS + Cloudflare | Publishes the DNS name used to open the Tekton Dashboard |

### 2.2 Namespaces

| Namespace | Contents |
|---|---|
| `tekton-operator` | VKS-managed Tekton Operator and webhook |
| `tekton-pipelines` | Operator-managed Tekton Pipelines, Triggers, Dashboard, Chains, Results, PostgreSQL; Gateway/TLS resources may be in other namespaces according to add-on values |
| `cicd` | Application Tasks, Pipelines, PipelineRuns and the Triggers objects (Sections 16 to 20) |
| `tanzu-system-service-discovery` | External DNS |
| `istio-system`, `istio-ingress` | Istio |
| `cert-manager` | cert-manager |

## 3. Why use BuildKit and Buildpacks with Tekton on VKS?

In plain terms, here's why this combination makes sense:

**One automatic process for everyone.** Whether or not a team wrote a Dockerfile, their code still gets built the same reliable way — Tekton decides which tool to use, so nobody has to remember or configure it manually.

**Nothing gets built by hand.** A person pushing code is the only manual step. Everything after that — building, checking for security issues, signing, publishing — happens on its own.

**Trust is built in, not bolted on.** Every image gets signed and gets an ingredients list (SBOM) the moment it's built — not added later as an afterthought. Harbor can be configured to enforce signature or artifact-security policies before images are promoted or deployed.

**It all runs on the same platform.** VKS already gives us the cluster, the storage, the networking, Harbor (image store), and ArgoCD (deployment) — Tekton just plugs into what's already there instead of needing its own separate servers.

**Works with no internet too.** Everything described here — BuildKit, Buildpacks, Tekton, and Cosign — can run fully offline, which matters for secure/air-gapped environments.

**One dashboard to watch it all.** Tekton's Dashboard shows every build, whether it succeeded or failed, and why — in a web page, not just log files.

**A push starts the build by itself.** The repository sends a webhook to Tekton Triggers, which creates the PipelineRun. Nobody has to start it manually, and commits made by the pipeline itself never start a second build.

## 4. Benefits

| Benefit | In simple words |
|---|---|
| No guesswork on how to build | Tekton always knows: Dockerfile present → BuildKit, absent → Buildpacks. |
| Less work for app teams | Teams don't need to write or maintain a Dockerfile if they don't want to — Buildpacks handles it for them. |
| Fully automatic | A code push is the only human action; the build, sign, and publish steps run by themselves. |
| Every image is signed | Cosign signs the image and its ingredients list (SBOM) right after it's built, so nothing unverified reaches production. |
| Safer builds | BuildKit and Buildpacks both run without needing root/admin access inside the cluster. |
| One place for images | Every built image lands in Harbor, where it's scanned, verified, and stored. |
| Same steps everywhere | The same pipeline can be used offline after all required artifacts and dependencies have been mirrored into the environment. |
| You can always prove what's running | Images are tracked by a fixed ID (a digest), not a name that can change, and each one has a matching signed ingredients list. |
| One dashboard for visibility | Anyone can open the Tekton Dashboard by its DNS name and see the status of every build, without needing cluster access. |
| Builds start on their own | A push to the main branch sends a webhook to Tekton Triggers, which creates the PipelineRun — no manual PipelineRun needed. |
| No endless build loops | The commit the pipeline makes to update values.yaml is filtered out, so it does not trigger another build. |

## 5. Prerequisites

### 5.1 Platform and components

| Component | Version | Requirement |
|---|---|---|
| VMware Cloud Foundation (VCF) | 9.1.1 | VCF 9.x environment available |
| VMware Kubernetes Service (VKS) | 3.8.0+v1.37 | Target VKS workload cluster available |
| Kubernetes | v1.37.1 | Kubernetes 1.37.1  |
| kubectl | v1.30.10 | Kubernetes CLI installed and configured to access the target cluster |
| Harbor | v2.15.2 | Harbor registry available as a Supervisor service |
| vks-standard-packages | 3.8.0 | VKS standard packages available for add-on installation |
| cert-manager | 1.19.2+vmware.1-vks.1 | Installed through VKS add-on package management |
| Istio | 1.28.2+vmware.1-vks.1 | Installed through VKS add-on package management |
| ClusterIssuer | Let's Encrypt (ACME) | cert-manager configured with a Let's Encrypt ClusterIssuer |
| ExternalDNS | 0.20.0+vmware.1-vks.1 | Installed through VKS add-on package management |
| DNS | Cloudflare | Cloudflare DNS zone and API credentials configured |
| Tekton Operator add-on | 0.80.0+vmware.1-vks.1 | Earlier lab release; verify available version on your Supervisor |
| Tekton components | Operator-managed | Pipelines, Triggers, Dashboard, Chains, and Results installed through `TektonConfig/config`; component versions are determined by the operator release |
| Cosign | v3.1.3 | Installed for container image signing and verification |
| Syft | v1.55.0 | Installed for Software Bill of Materials (SBOM) generation |
| Argo CD (Supervisor Service) | 1.3.0-25873627 | Argo CD Supervisor service available |
| Argo CD CLI | v3.0.19 | Installed and configured to access the Argo CD instance |


Dashboard DNS name: `tekton.k8slabs.com` is the actual hostname used in this document. If several VKS labs share the `k8slabs.com` zone, confirm the name does not collide with another lab (TO VERIFY).

### 5.2 Required CLI tools

```bash
vcf version
kubectl version --client
git --version
curl --version
```

## 6. Manifest Repository

The YAML manifests are not pasted inline. They are stored in the repository below. Each section names the exact file, lists its important arguments, and links to the YAML.

### 6.1 Repository Locations

| Item | Location |
|---|---|
| Tekton pipeline, External DNS and Triggers manifests | [manifest/tekton-catalyst/](manifest/tekton-catalyst/) |
| Smoke test Task / TaskRun manifests | [manifest/test-task/](manifest/test-task/) |

**Note:** The linked manifests are included in this repository. Access is required to clone the repository.

## 7. Cluster Pre-checks

### 7.1 Access the VKS cluster

```bash
vcf context list
vcf context use <TARGET_VKS_CLUSTER_NAME>
```

### 7.2 Validate cluster and permissions

```bash
kubectl config current-context        # confirm the right cluster
kubectl cluster-info
kubectl version
kubectl get nodes -o wide             # all nodes Ready

kubectl auth can-i create customresourcedefinitions   # expected: yes
kubectl auth can-i create clusterroles                # expected: yes
kubectl auth can-i create namespaces                  # expected: yes
```

### 7.3 Internet connectivity

A successful ping is not required and does not prove HTTPS access. Test the actual endpoints.

From your workstation:

```bash
curl -I https://infra.tekton.dev
curl -I https://registry-1.docker.io/v2/
curl -I https://ghcr.io/v2/
```

### 7.4 Install cert-manager

Install cert-manager Using VKS Package Management

Switch to supervisor namespace context
for eg : vcf context use sup:ns01 

#### 7.4.1 Retrieve details about the available cert-manager package:

```
vcf addon available list cert-manager
```

#### 7.4.2 Set the Package Version

The following version is from the source runbook. Confirm its availability in the target repository.
```bash
export CERT_MANAGER_VERSION=1.21.2+vmware.1-vks.1
export CERT_MANAGER_RELEASE_NAME=cert-manager.kubernetes.vmware.com.1.21.2-vmware.1-vks.1
```

#### 7.4.3 Generate and Review the Data Values

```bash
vcf addon available get cert-manager -v "$CERT_MANAGER_VERSION" -o cert-manager-data-values.yaml
```
verify: cert-manager-data-values.yaml
```
cat cert-manager-data-values.yaml
```

#### 7.4.4 Perform a Dry Run

```bash
vcf package install cert-manager \
  --package cert-manager.kubernetes.vmware.com \
  --version "${CERT_MANAGER_VERSION}" \
  -n vmware-system-tkg \
  --values-file cert-manager-data-values.yaml \
  --dry-run
```

#### 7.4.5 Install cert-manager

```bash
vcf addon install create cert-manager --cluster-name vks01 -n ns01 --addon-release-name  "$CERT_MANAGER_RELEASE_NAME" --values-config-file cert-manager-data-values.yaml -y
```

#### 7.4.6 Verify Installation

```bash
kubectl get packageinstall -n vmware-system-tkg
kubectl get namespaces
kubectl get all -n cert-manager
```

### 7.5 Install Istio Using VKS Package Management

Switch to supervisor namespace context
for eg : vcf context use sup:ns01 

#### 7.5.1 Check available releases

```bash
 vcf addon available list istio
```

#### 7.5.2 Set the Istio version


```
export ISTIO_VERSION=1.31.0+vmware.1-vks.1
export ISTIO_RELEASE_NAME=istio.kubernetes.vmware.com.1.31.0-vmware.1-vks.1
```

#### 7.5.4 Generate the data values file

```bash
vcf addon available get istio -v "$ISTIO_VERSION" -o istio-data-values.yaml
cat istio-data-values.yaml
```

#### 7.5.5 Enable the ingress gateway

Edit `istio-data-values.yaml` to include the following configuration while retaining other required package settings:

```yaml
istio:
  gateways:
    ingress:
      enabled: true
```

Review the updated file:

```bash
cat istio-data-values.yaml
```

#### 7.5.6 Perform a dry run

```bash
vcf package install istio \
  --package istio.kubernetes.vmware.com \
  --version "${ISTIO_VERSION}" \
  -n vmware-system-tkg \
  --values-file istio-data-values.yaml \
  --dry-run
```

#### 7.5.7 Install Istio


```bash
vcf addon install create istio --cluster-name vks01 -n ns01 --addon-release-name  "$ISTIO_RELEASE_NAME" --values-config-file istio-data-values.yaml -y


vcf package install istio \
  --package istio.kubernetes.vmware.com \
  --version "${ISTIO_VERSION}" \
  -n vmware-system-tkg \
  --values-file istio-data-values.yaml \
  --wait
```

#### 7.5.8 Verify installation

```bash
vcf addon install list --cluster-name vks01

Switch to vks01 cluster context


kubectl get namespaces
kubectl get all -n istio-ingress
kubectl get all -n istio-system
```

### 7.6 Confirm Istio and cert-manager are ready

```bash
kubectl get pods -n cert-manager
kubectl get pods -n istio-system
kubectl get pods -n istio-ingress
```
Expected result: all Pods `Running.


### 7.7 External DNS

#### 7.7.1 Create Namespace
Create the tanzu-system-service-discovery namespace to deploy, manage External DNS and cloudflare-secret.
```
kubectl create namespace tanzu-system-service-discovery
```
#### 7.7.2 Add label to tanzu-system-service-discovery

```
kubectl label namespace tanzu-system-service-discovery  pod-security.kubernetes.io/enforce=privileged --overwrite
```

#### 7.7.3 Cloudflare API token

File `cloudflare-secret.yaml`:

YAML: [manifest/tekton-catalyst/cloudflare-secret.yaml](manifest/tekton-catalyst/cloudflare-secret.yaml)

#### 7.7.4 Create Cloudflare Secret

```bash 
kubectl apply -f cloudflare-secret.yaml

```

#### 7.7.5 Install External DNS
 
##### 7.7.5.1 Define the ExternalDNS Version Variable
 
```bash
EXTERNAL_DNS_VERSION="0.22.0+vmware.1-vks.1"
EXTERNAL_DNS_PACKAGE="external-dns.kubernetes.vmware.com"
```
##### 7.7.5.2 Get the Available ExternalDNS Package
 
```bash
vcf package available get \
  external-dns.kubernetes.vmware.com \
  -n vmware-system-tkg
```
 
##### 7.7.5.3 Get Package Details in YAML Format
 
```bash
vcf package available get \
  external-dns.kubernetes.vmware.com \
  -n vmware-system-tkg \
  -o yaml
```
 
##### 7.7.5.4 Export Default Values to the Values File
 
```bash
vcf package available get \
  "external-dns.kubernetes.vmware.com/$EXTERNAL_DNS_VERSION" \
  -n vmware-system-tkg \
  --default-values-file-output external-dns-values.yaml
```
##### 7.7.5.5 Configure external-dns-values.yaml

File `external-dns-values.yaml`:
YAML: [manifest/tekton-catalyst/external-dns-values.yaml](manifest/tekton-catalyst/external-dns-values.yaml)

##### 7.7.5.6 Perform dry-run
```
vcf package install external-dns \
  -p external-dns.kubernetes.vmware.com \
  -v "$EXTERNAL_DNS_VERSION" \
  -n vmware-system-tkg \
  --values-file external-dns-values.yaml \
  --dry-run 
```

##### 7.7.5.7 Install the ExternalDNS Package
 
```bash
vcf package install external-dns \
  -p external-dns.kubernetes.vmware.com \
  -v "$EXTERNAL_DNS_VERSION" \
  -n vmware-system-tkg \
  --values-file external-dns-values.yaml \
  --wait
```

#### 7.7.6 Create the External DNS ClusterRole and ClusterRoleBinding

**Create the External DNS ClusterRole**

The ClusterRole provides External DNS with read-only permissions to discover Kubernetes resources such as Services, Ingresses, Gateways, and HTTPRoutes.

FILE: `external-dns-cluster-roles.yaml`

YAML: [manifest/tekton-catalyst/external-dns-cluster-roles.yaml](manifest/tekton-catalyst/external-dns-cluster-roles.yaml)

**Create the External DNS ClusterRoleBinding**

The ClusterRoleBinding assigns these permissions to the External DNS ServiceAccount so it can monitor these resources and manage the corresponding DNS records.

FILE: `external-dns-clusterrolebinding.yaml`

YAML: [manifest/tekton-catalyst/external-dns-clusterrolebinding.yaml](manifest/tekton-catalyst/external-dns-clusterrolebinding.yaml)

```bash
kubectl apply -f  external-dns-cluster-roles.yaml
kubectl apply -f external-dns-clusterrolebinding.yaml
```

#### 7.7.7 Restart external-dns and Monitor Logs

```bash
kubectl rollout restart deployment external-dns -n tanzu-system-service-discovery
kubectl rollout status deployment external-dns -n tanzu-system-service-discovery
kubectl get pods -n tanzu-system-service-discovery
kubectl logs -n tanzu-system-service-discovery  -l app=external-dns -f
```

#### 7.7.8 Confirm HTTPRoute permissions

```bash
kubectl auth can-i get httproutes.gateway.networking.k8s.io \
  --as=system:serviceaccount:tanzu-system-service-discovery:external-dns
kubectl auth can-i list httproutes.gateway.networking.k8s.io \
  --as=system:serviceaccount:tanzu-system-service-discovery:external-dns
kubectl auth can-i watch httproutes.gateway.networking.k8s.io \
  --as=system:serviceaccount:tanzu-system-service-discovery:external-dns
```

Expected result: `yes` for all three.

#### 7.7.9 Validation: External DNS

```bash
kubectl get pods -n tanzu-system-service-discovery
kubectl get packageinstall -n vmware-system-tkg      # run in the Supervisor context
kubectl logs -n tanzu-system-service-discovery  -l app=external-dns -f
```

Expected result: the Pod is `Running` and the logs show no errors. If the label returns nothing, check the real labels with `kubectl get pods -n tanzu-system-service-discovery --show-labels`. The old document used `app.kubernetes.io/name=external-dns` and the Istio runbook used `app=external-dns` (TO VERIFY).

## 8. Install Tekton using the VKS Tekton Operator add-on

**Installation boundary:** Use `vcf addon` against the Supervisor to manage the Tekton Operator lifecycle. Then use `kubectl` against the VKS workload cluster to create `TektonConfig/config`. Do **not** install Pipelines, Dashboard, Triggers, or Interceptors by directly applying upstream Tekton release manifests.

### 8.1 Discover the add-on release and export supported values

```bash
vcf context use "$SUP_CTX"
vcf addon repository-install list
vcf addon available list tekton-operator
vcf addon available get tekton-operator \
  -v '0.80.0+vmware.1-vks.1' \
  -o tekton-values.generated.yaml
```

`0.80.0+vmware.1-vks.1` is the release used in our VKS 3.8 lab, **not a promise that it is the latest or present on every Supervisor**. Use the add-on version and full `ADDON-RELEASE-NAME` reported by your environment. The exported values may be commented documentation; the file you pass for overrides must contain active YAML keys.

### 8.2 Create `tekton-values-addon-managed.yaml`

This is the **previously used add-on values layout**, subject to confirmation against the exact available add-on release:

```yaml
helmOptions:
  targetNamespace: tekton-operator
helmValues:
  installCRDs: true
  operator:
    autoInstallComponents: false
    defaultTargetNamespace: tekton-pipelines
  exposure:
    enabled: true
    gateway:
      create: true
      name: tekton-gateway
      className: istio
    dashboard:
      enabled: true
      hostname: tekton.k8slabs.com
      port: 9097
    pac:
      enabled: false
    tls:
      certManager:
        enabled: true
        secretName: tekton-tls-cert
        issuer:
          create: false
          name: letsencrypt-prod
          kind: ClusterIssuer
```

`autoInstallComponents: false` avoids creating components until **Section 9** applies `TektonConfig`. `exposure.enabled: true` delegates Gateway/HTTPRoute/TLS-resource creation to the add-on. `pac.enabled: false` disables public Pipelines-as-Code exposure because TravelPortal uses Tekton Triggers. Exact chart/issuer fields are version-sensitive; if the add-on rejects these settings, correct them using the exported chart defaults and add-on schema, not upstream release manifests.

### 8.3 Install the VKS add-on

```bash
vcf addon install create tekton-operator \
  --cluster-name "$VKS_CLUSTER" \
  -n "$SUP_NS" \
  --addon-release-name tekton-operator.0.80.0-vmware.1-vks.1 \
  --values-config-file tekton-values-addon-managed.yaml \
  -y
```

Change the release name when the Supervisor reports a different version. Do not mix the display version `0.80.0+vmware.1-vks.1` with the add-on release resource name `tekton-operator.0.80.0-vmware.1-vks.1`.

### 8.4 Validate Supervisor add-on reconciliation

```bash
vcf addon install list --cluster-name "$VKS_CLUSTER" -n "$SUP_NS"
vcf addon install get tekton-operator \
  --cluster-name "$VKS_CLUSTER" -n "$SUP_NS"
```

Expected: Tekton Operator add-on `READY=True`. This confirms add-on reconciliation, **not** readiness of Pipelines/Triggers/Dashboard.

### 8.5 Validate Operator in the workload cluster

```bash
kubectl config use-context "$VKS_CTX"
kubectl get deployments,pods -n tekton-operator
kubectl rollout status deployment/tekton-operator -n tekton-operator --timeout=300s
kubectl rollout status deployment/tekton-operator-webhook -n tekton-operator --timeout=300s
kubectl get crd | grep operator.tekton.dev
kubectl explain tektonconfig.spec --recursive
```

Expected: Operator and webhook ready; `tektonconfigs.operator.tekton.dev` registered. Because automatic component installation is disabled, do not expect Dashboard or Pipelines before Section 9.

## 9. Create a Tekton instance through TektonConfig

### 9.1 Confirm dynamic storage for Tekton Results

```bash
kubectl config use-context "$VKS_CTX"
kubectl get storageclass
kubectl get storageclass worker-storagepolicy
kubectl get csidrivers
```

The November 5 lab used `worker-storagepolicy`; **replace** this if the target VKS cluster has a different StorageClass. The Results PostgreSQL database below requires an RWO PVC of 10Gi. Evaluate quota, retention, backup/restore, and durability for production.

### 9.2 Create `tekton-config.yaml`

```yaml
apiVersion: operator.tekton.dev/v1alpha1
kind: TektonConfig
metadata:
  name: config
spec:
  profile: all
  targetNamespace: tekton-pipelines
  pruner:
    disabled: true
  result:
    disabled: false
    is_external_db: false
    options:
      deployments:
        tekton-results-watcher:
          spec:
            template:
              spec:
                containers:
                  - name: watcher
                    args:
                      - -completed_run_grace_period=2h
      statefulSets:
        tekton-results-postgres:
          spec:
            volumeClaimTemplates:
              - metadata:
                  name: postgredb
                spec:
                  storageClassName: worker-storagepolicy
                  accessModes:
                    - ReadWriteOnce
                  resources:
                    requests:
                      storage: 10Gi
```

This is based on the TektonConfig we used in the earlier VKS 3.8 installation. `profile: all` installs the available Tekton components; `result.disabled: false` deploys Results and managed PostgreSQL. The `postgredb` claim-template key reflects the earlier example. The 2-hour watcher value is an archive/cleanup setting, **not** a guarantee that the Dashboard retains logs for two hours. Validate component schemas and actual retention in your release.

### 9.3 Apply the TektonConfig

```bash
kubectl get crd tektonconfigs.operator.tekton.dev
kubectl apply --dry-run=server -f tekton-config.yaml
kubectl apply -f tekton-config.yaml
kubectl get tektonconfig config -w
```

Expected: `TektonConfig/config` eventually reports `READY=True`. If server-side validation fails, compare the custom resource against `kubectl explain tektonconfig.spec --recursive` from the installed Operator.

### 9.4 Validate Pipelines, Triggers, Dashboard, Chains, and Results

```bash
kubectl get tektonconfig config
kubectl describe tektonconfig config
kubectl get deployments,statefulsets,pods,svc -n tekton-pipelines
kubectl get pvc -n tekton-pipelines
kubectl get tektonpipeline,tektontrigger,tektondashboard,tektonchain,tektonresult -A
kubectl get crd | grep -E 'tekton.dev|triggers.tekton.dev'
```

Expected: Pipeline controller/webhook, Trigger controller/webhook/interceptors, Dashboard, Chains and Results components ready; `tekton-results-postgres-0` running and its claim `Bound`. The bundled component versions are operator-dependent; do not retain upstream hardcoded versions from the old README.

### 9.5 Dashboard backend-only verification

```bash
kubectl -n tekton-pipelines port-forward svc/tekton-dashboard 9097:9097
# On the same machine, open http://127.0.0.1:9097
```

This isolates Tekton component health from Gateway, TLS and DNS. Do not expose the Dashboard broadly without authentication and network restrictions.

 
## 10. Validate the Gateway and HTTPS resources managed by the add-on

Because `exposure.enabled: true`, **do not apply** the old `tekton-dashboard-certificate.yaml`, `tekton-dashboard-gateway.yaml`, or `tekton-dashboard-httproute.yaml` manifests. Inspect add-on-managed objects and use their observed namespaces:

```bash
kubectl get gateway,httproute,certificate -A
kubectl get svc -A | grep -Ei 'gateway|istio|tekton-dashboard'
kubectl get certificaterequests,orders,challenges -A
```

Inspect the Gateway, HTTPRoute and Certificate using the object names/namespaces returned above. Expected: Gateway `Programmed=True`; HTTPRoute `Accepted=True`/`ResolvedRefs=True` routing to `tekton-dashboard:9097`; Certificate `Ready=True` using the configured issuer and secret. Confirm that only one controller owns the route and its TLS Secret.

## 11. Validate ExternalDNS and DNS-01 reconciliation

ExternalDNS must watch the operator-managed HTTPRoute and publish `tekton.k8slabs.com` with the appropriate Cloudflare permissions and unique TXT ownership. `letsencrypt-prod` uses cert-manager DNS-01 to issue the Dashboard certificate.

```bash
kubectl get httproute -A
kubectl get gateway -A
kubectl get deployments -A | grep -i external-dns
kubectl get clusterissuer letsencrypt-prod
kubectl get certificates,orders,challenges -A
nslookup tekton.k8slabs.com
```

Look at the actual ExternalDNS namespace's logs if the record is absent. **A public DNS A record pointing at a private VIP does not make that VIP internet-accessible.** If Cloudflare proxying is enabled, external DNS responses might contain Cloudflare edge IPs instead of the Gateway VIP.

## 12. Access the Tekton Dashboard

Use the hostname from Section 8.2:

```text
https://tekton.k8slabs.com
```

<img width="1637" height="660" alt="image (3)" src="https://github.com/user-attachments/assets/bbea6d4e-1b6e-4349-aebe-3f35c1e5740b" />

**Production:** the Dashboard can act on the cluster. Add authentication, RBAC and network restrictions before wider use.


## 13. Create the cicd Namespace with its Security Label

All application-specific Tekton resources, including Tasks, Pipelines, TaskRuns, PipelineRuns, and related CI/CD resources, will be created in the cicd namespace unless explicitly configured otherwise. Tekton's core components, such as the Pipelines controller and webhook, remain in the tekton-pipelines namespace.

```bash
# 1. Check
kubectl get namespace cicd

# 2. Create only if it does not exist
kubectl create namespace cicd

# 3. Apply the label immediately
kubectl label namespace cicd \
  pod-security.kubernetes.io/enforce=privileged \
  --overwrite
```
### 13.1 Validation

```bash
kubectl get namespace cicd --show-labels 
kubectl get namespace cicd  -o jsonpath='{.metadata.labels.pod-security\.kubernetes\.io/enforce}{"\n"}'
```

Expected result:c`Active`, with `pod-security.kubernetes.io/enforce=privileged` in the labels. / privileged 

**Security note:** this label enables privileged capabilities for build workloads. In production, use the least-privilege settings your VKS, BuildKit and Buildpacks implementation and security policy support.


## 14. Smoke Test: Task and TaskRun

This minimal test proves Tekton itself works. Application Tasks (clone, build, sign, update) start in Section 16.

| File | Purpose |
|---|---|
| `test-task.yaml` | Task that prints a test message |
| `taskrun.yaml` | TaskRun `hello-taskrun` that executes the Task |

Task: [manifest/test-task/test-task.yaml](manifest/test-task/test-task.yaml)

TaskRun: [manifest/test-task/taskrun.yaml](manifest/test-task/taskrun.yaml)

```bash
kubectl apply -f test-task.yaml
kubectl apply -f taskrun.yaml
```

### 14.1 Validation

```bash
kubectl get task,taskrun -n cicd
kubectl logs -l tekton.dev/taskRun=hello-taskrun -n cicd
```

Screenshot from 2026-10-08 14-57-10

In the Dashboard: Namespace → `cicd`. The Task and TaskRun are visible.

<img width="1873" height="636" alt="Screenshot from 2026-10-08 14-57-10" src="https://github.com/user-attachments/assets/39199f3e-b49f-4af3-8c25-05d1ec498786" />


## 15. Installation Validation and Final Verification

Run once at the end. Every line must pass. **For a VKS 3.8 add-on installation, the authoritative management status is Supervisor `vcf addon install list/get` plus workload-cluster `TektonConfig/config`, not the old manual-release Pod list.**

| Area | Command | Expected |
|---|---|---|
| Cluster | `kubectl get nodes -o wide` | All nodes Ready |
| Tekton | `kubectl get tektonconfig config` and `kubectl get pods -n tekton-pipelines` | TektonConfig Ready; managed component Pods healthy |
| Tekton CRDs | `kubectl get crd \| grep tekton` | tekton.dev CRDs present |
| Namespace | `kubectl get namespace cicd --show-labels` | Active, enforce=privileged |
| Dashboard | `kubectl get pods,svc -n tekton-pipelines \| grep dashboard` | 1/1 Running, port 9097 |
| External DNS | `kubectl get deployments -A \| grep external-dns` | Add-on-managed deployment healthy in its actual namespace |
| Istio | `kubectl get certificate,gateway,httproute -A` | Managed resources Ready, Programmed, Accepted in observed namespaces |
| DNS | `dig +short tekton.k8slabs.com` | Correct DNS target (Gateway VIP unless proxied) |
| User access | Open `https://tekton.k8slabs.com` | Dashboard loads |


## 16. Tekton Pipeline Tasks

Create each Task below by applying its manifest from `manifest/tekton-catalyst` (Figure 1). Each Task lists its important arguments. A single validation at the end of this section checks all of them.

### 16.1 git-clone

`git-clone ` is a Tekton Task used to clone source code from a Git repository into a shared workspace. It cleans the workspace, clones the required branch/revision, and validates the Git repository. The cloned source code is then used by BuildKit or Buildpacks to build the container image.

File `git-clone-update-task.yaml`:

YAML: [manifest/tekton-catalyst/git-clone-update-task.yaml](manifest/tekton-catalyst/git-clone-update-task.yaml)

| Important argument | Meaning |
|---|---|
| Repository URL | Git repository to clone (`REPO_URL` from the TriggerBinding in Section 20.6.1) |
| Revision | Branch or revision to clone (`main`) |
| Workspace `source` | Shared workspace that receives the cloned code |
| Credentials | `username` and `token` keys of Secret `repo-git-credentials` (Section 17) |

```bash
kubectl apply -f git-clone-update-task.yaml
```

### 16.2 detect-build-type

`detect-build-type` is a Tekton Task that checks whether the source repository contains a Dockerfile. It selects BuildKit when a Dockerfile exists, otherwise it selects Cloud Native Buildpacks. The selected build type is stored as a Tekton result for the next pipeline task to use.

File `detect-build-type.yaml`:

YAML: [manifest/tekton-catalyst/detect-build-type.yaml](manifest/tekton-catalyst/detect-build-type.yaml)

| Important argument | Meaning |
|---|---|
| Workspace `source` | Cloned source code that is checked |
| Check | Dockerfile present → BuildKit, absent → Buildpacks |
| Result | Selected build type, read by the Pipeline `when` conditions (Section 18) |

```bash
kubectl apply -f detect-build-type.yaml
```

### 16.3 Buildpacks task

Buildpacks automatically detect an application's language and dependencies, build it without requiring a Dockerfile, and package it into a container image that Tekton can push to Harbor.

Prerequisites for Buildpacks Tasks: 
1. PersistentVolumeClaim (PVC) for source and buildpack working files
2. ServiceAccount
3. Harbor registry secret
4. Attach the secret to the ServiceAccount
5 `kubectl` access to the VKS cluster
6 The `cicd` namespace exists
7 Tekton Pipelines installed
8 vSphere CSI storage available
9 Harbor credentials with push access to the target project

```
VKS
 |
 v
Buildpacks
 |
 v
lab25-harbor.lab25.sunfire.lab/devops/myapp
```

#### 16.3.1 Create the PVC for Buildpacks

The official Buildpacks/Tekton guide uses a PVC to store the cloned source and buildpack working files. Its example uses `500Mi`; for a real application, start larger.

Check the StorageClass

Your VKS environment already has vSphere CSI storage. Confirm which StorageClass is available (and which is the default):

```bash
kubectl get storageclass
```

Look for the StorageClass using the provisioner:

```
csi.vsphere.vmware.com
```

#### 16.3.2 Apply the PVC manifest

File: [manifest/tekton-catalyst/buildpacks-source-pvc.yaml](manifest/tekton-catalyst/buildpacks-source-pvc.yaml)

Apply:
```
kubectl apply -f buildpacks-source-pvc.yaml
```

#### 16.3.3 Validate the PVC

```bash
kubectl get pvc -n cicd -w
```

Wait until the status shows:

```
NAME                    STATUS
buildpacks-source-pvc   Bound
```

---

#### 16.3.4 Create the ServiceAccount

```bash
kubectl create serviceaccount buildpacks-service-account -n cicd
```

Verify:

```bash
kubectl get sa buildpacks-service-account -n cicd
```

Expected:

```
NAME                         SECRETS   AGE
buildpacks-service-account   0         ...
```

---

#### 16.3.5 Create the Harbor Registry Secret

Since images are pushed to Harbor, create a "docker-registry" type secret in the `cicd` namespace.

Harbor URL: `lab25-harbor.lab25.sunfire.lab`

```bash
kubectl create secret docker-registry harbor-registry-secret \
  --docker-server=lab25-harbor.lab25.sunfire.lab \
  --docker-username='<HARBOR_USERNAME>' \
  --docker-password='<HARBOR_PASSWORD>' \
  -n cicd
```

Replace `<HARBOR_USERNAME>` and `<HARBOR_PASSWORD>` with your Harbor credentials (a robot account is recommended).

Verify:

```bash
kubectl get secret harbor-registry-secret -n cicd
```

---

#### 16.3.6 Attach the Harbor Secret to the ServiceAccount

```bash
kubectl patch serviceaccount buildpacks-service-account \
  -n cicd \
  -p '{"imagePullSecrets":[{"name":"harbor-registry-secret"}]}'
```

Verify:

```bash
kubectl get sa buildpacks-service-account -n cicd -o yaml
```

You should see:

```yaml
imagePullSecrets:
  - name: harbor-registry-secret
```

> **Tip:** `imagePullSecrets` covers *pulling* images. Tekton uses credentials from the ServiceAccount's `secrets` list to *push* to a registry. If the build fails to push to Harbor, also add the secret there:
>
> ```bash
> kubectl patch serviceaccount buildpacks-service-account \
>   -n cicd \
>   -p '{"secrets":[{"name":"harbor-registry-secret"}]}'
> ```

---

#### 16.3.7 Checklist

| Resource | Name | Namespace |
|---|---|---|
| PVC | `buildpacks-source-pvc` | `cicd` |
| ServiceAccount | `buildpacks-service-account` | `cicd` |
| Secret | `harbor-registry-secret` | `cicd` |
### 16.4 buildpacks-phases

A ready-made Tekton Task that builds an image from source code using Cloud Native Buildpacks. It builds the image when there is no Dockerfile.

File `buildpacks-phase-task.yaml`:

YAML: [manifest/tekton-catalyst/buildpacks-phase-task.yaml](manifest/tekton-catalyst/buildpacks-phase-task.yaml)

| Important argument | Meaning |
|---|---|
| Builder image | Buildpacks builder image, passed by the PipelineRun (Section 19) |
| Workspaces `source`, `cache` | Source code and per-run build cache PVCs |
| Result | `APP_IMAGE_DIGEST` |
| Digest file | `$(workspaces.source.path)/image-digest` |

```bash
kubectl apply -f buildpacks-phase-task.yaml -n cicd
```

### 16.5 buildkit-build

`buildkit-build` is a Tekton Task that runs when `detect-build-type` detects a Dockerfile, using BuildKit to build the application container image. It takes the source code from the shared workspace, builds the image from the Dockerfile, and pushes it to Harbor with the configured credentials.

File `buildkit-build-task-update.yaml`:

YAML: [manifest/tekton-catalyst/buildkit-build-task-update.yaml](manifest/tekton-catalyst/buildkit-build-task-update.yaml)

| Important argument | Meaning |
|---|---|
| Harbor image | Target image in Harbor, passed by the PipelineRun |
| Workspace `dockerconfig` | Harbor credentials (Secret `harbor-registry-secret`) |
| Harbor CA | ConfigMap `harbor-ca-cert` mounted through `taskRunSpecs` in the PipelineRun |
| Registry setting | References the Harbor CA. Does not use `registry.insecure=true` |
| Result | `IMAGE_DIGEST` |
| Digest file | `$(workspaces.source.path)/image-digest` |

```bash
kubectl apply -f buildkit-build-task-update.yaml
```

### 16.6 sign-image (Syft + Cosign)

#### 16.6.1 Install and Configure Cosign

##### 16.6.1.1 Check the Jumpbox Operating System

Before installing Cosign, verify the operating system and CPU architecture of your jumpbox.

```bash
cat /etc/os-release
uname -m
```

For an `x86_64`/`amd64` system, you can install Cosign using the official Sigstore release binary.

Official releases: [Cosign Releases](https://github.com/sigstore/cosign/releases)

##### 16.6.1.2 Download and Install Cosign

Download the latest Cosign binary and install it in `/usr/local/bin`.

```bash
cd /tmp

curl -fL \
https://github.com/sigstore/cosign/releases/download/v3.1.3/cosign-linux-amd64 \
  -o cosign

chmod +x cosign

sudo mv cosign /usr/local/bin/cosign
```

**Note:** We use Cosign v3.1.3 for compatibility with our current Harbor version. You can use a newer version of Cosign if it is compatible with your Harbor deployment. This command is for `x86_64`/`amd64` systems. For ARM64 systems, use the corresponding ARM64 release binary. Ensure `/usr/local/bin` is in your `PATH`.

Verify the installation:

```bash
cosign version
```

##### 16.6.1.3 Generate the Cosign Key Pair

Generate a public and private key pair for signing container images.

```bash
cosign generate-key-pair
```

Note: Please set password as per your requirement, We have not kept any password.

The command generates the following files in the current directory:

- `cosign.key` — Private key used to sign container images.
- `cosign.pub` — Public key used to verify image signatures.

Verify that both files exist:

```bash
ls -l cosign.key cosign.pub
```

##### 16.6.1.4 Protect the Private Key

Restrict access to the private key so that only its owner can read or modify it.

```bash
chmod 600 cosign.key
```

**Important:** Never commit `cosign.key` to Git or share it publicly. Store the key and its password securely.

#### 16.6.1.5 Cosign password Secret (cosign-password)

Password of the Cosign private key.

File `cosign-pass.yaml`:

YAML: [manifest/tekton-catalyst/cosign-pass.yaml](manifest/tekton-catalyst/cosign-pass.yaml)

| Important argument | Value |
|---|---|
| Secret name | `cosign-password` |
| Content | Password of the Cosign private key (placeholder in Git) |

Note: We have not kept any password while generating key-pair, so we have kept password as blank

```bash
kubectl apply -f cosign-pass.yaml
```

#### 16.6.1.6 Cosign key pair Secret (cosign-key)

Cosign private and public key. Create it from the generated key pair (no manifest file):

```bash
kubectl create secret generic cosign-key \
  -n cicd \
  --from-file=cosign.key=cosign.key \
  --from-file=cosign.pub=cosign.pub
```

##### 16.6.1.7 Validate the Kubernetes Secret

Check that the Secret was created successfully:

```bash
kubectl get secret cosign-key -n cicd
```

Expected output:

```text
NAME        TYPE     DATA   AGE
cosign-key  Opaque   2      ...
```

Verify the available keys without displaying their contents:

```bash
kubectl describe secret cosign-key -n cicd
```

The Secret should contain both `cosign.key` and `cosign.pub`.

##### 16.6.1.8 Integration with Tekton

Tekton tasks can mount the `cosign-key` Secret through a workspace or another supported Secret-mounting configuration. The signing task must also receive the private-key password securely.

The private key is used to sign the container image, while the public key can be used to verify its signature.

Syft generates the SBOM, and Cosign signs the container image and can attest to the SBOM. Together, they help you track what software is inside an image and verify its integrity and provenance.

This `sign-image` Task is the security/signing stage after BuildKit or Buildpacks. Its job is to generate an SBOM, sign the image with Cosign, attach the SBOM as an attestation, and return the image digest.

File `sign-image-task-update.yaml`:

YAML: [manifest/tekton-catalyst/sign-image-task-update.yaml](manifest/tekton-catalyst/sign-image-task-update.yaml)

| Important argument | Meaning |
|---|---|
| `COSIGN_TLOG_UPLOAD` | Defaults to `false` for the air-gapped/private-registry lab flow. Set to `true` only when the cluster can reach the approved Sigstore transparency-log service |
| Image digest | Digest from the build Task. The image is signed by digest, not by tag |
| Workspace `cosign-key` | Cosign key pair (Secret `cosign-key`) |
| Cosign password | Secret `cosign-password` |
| SBOM | Generated with Syft, stored in the `source` workspace, attached as an `spdxjson` attestation |
| Output | Image digest, passed to `update-values` |

```bash
kubectl apply -f sign-image-task-update.yaml
```
Note: Cosign signing and SBOM attestation are working. The issue is with Harbor's SBOM display/API behavior, not an established error in your Tekton Task.

### 16.7 update-values

`update-values` is the GitOps update stage of the Tekton pipeline. It updates the Helm chart's `values.yaml` with the newly built image and its digest, commits the change, and pushes it back to the repository.

File `update-values.yaml`:

YAML: [manifest/tekton-catalyst/update-values.yaml](manifest/tekton-catalyst/update-values.yaml)

| Important argument | Meaning |
|---|---|
| Image digest | Received from the `sign-image` Task |
| Target file | `helm-charts/values.yaml` |
| Commit message prefix | `ci: update TravelPortal image digest` (the EventListener CEL filter ignores commits with this prefix) |
| Credentials | `username` and `token` keys of Secret `repo-git-credentials` |

```bash
kubectl apply -f update-values.yaml
```

### 16.8 Validation – Tasks

```bash
kubectl get tasks -n cicd
```

Expected result (all six Tasks listed):

```text
git-clone-update
detect-build-type
buildpacks-phases
buildkit-build
sign-image
update-values
```

## 17. Pipeline Dependencies (Storage, ConfigMap, Secrets, Service Account)

Before triggering the Pipeline and PipelineRun, create the required storage, configuration, and credentials. A single validation at the end of this section checks everything.

### 17.1 Source and Build Cache Storage

The PipelineRun creates dedicated `source` and `cache` PVCs for each run using the `lab-gold-storage-policy` StorageClass. This prevents concurrent PipelineRuns from overwriting the same shared source workspace.

If the StorageClass has a different name in your VKS environment, replace `lab-gold-storage-policy` in the PipelineRun and TriggerTemplate workspace definitions.

### 17.2 Harbor CA ConfigMap

Create a ConfigMap named `harbor-ca-cert` in the `cicd` namespace from your Harbor / vCenter CA certificate (the key must be `ca.crt`):

```bash
kubectl create configmap harbor-ca-cert \
  -n cicd \
  --from-file=harbor-ca.crt
```

### 17.3 Secrets

The pipeline needs four secrets in the `cicd` namespace. Create them one by one. Replace every placeholder value with your real credentials before applying, and never commit real credentials to Git.

#### 17.3.1 Git credentials Secret (repo-git-credentials)

Follow the steps to generate the token:

##### 17.3.1.1 Steps to create a Gitea PAT

1. Log in to Gitea
Open your Gitea URL in a browser and sign in with your account.

2. Open Application settings
Click your profile icon → Settings → Applications.

3. Generate a new token
Under Manage Access Tokens, enter a token name, such as tekton-cicd-token, and click Generate Token.

4. Copy and save the token
Copy the generated PAT immediately and store it securely. You may not be able to view it again.



File `github-push-secret.yaml`:

YAML: [manifest/tekton-catalyst/github-push-secret.yaml](manifest/tekton-catalyst/github-push-secret.yaml)

```bash
kubectl apply -f github-push-secret.yaml
```

If you need to create the repository credentials directly instead of from the manifest:

```bash
kubectl create secret generic repo-git-credentials \
  -n cicd \
  --from-literal=username=admin \
  --from-literal=token='<REPO_TOKEN>'
```
The 'username' and 'token' keys from the 'repo-git-credentials' Secret are used by the 'update-values' task as environment variables, as shown below.

```bash
  steps:
    - name: update-and-push
      image: alpine/git:latest
      env:
        - name: GIT_USERNAME
          valueFrom:
            secretKeyRef:
              name: repo-git-credentials
              key: username
        - name: GIT_TOKEN
          valueFrom:
            secretKeyRef:
              name: repo-git-credentials
              key: token
```

#### 17.3.2 Harbor registry Secret (harbor-credentials)

Harbor credential "Opaque" type secret used to sign images.

File `harbor-credentials.yaml`:

YAML: [manifest/tekton-catalyst/harbor-credentials.yaml](manifest/tekton-catalyst/harbor-credentials.yaml)

```bash
kubectl apply -f harbor-credentials.yaml
```



### 17.4 ServiceAccount, role, and rolebinding for tekton-pipeline in cicd namespace

The TriggerTemplate and PipelineRun use the dedicated `tekton-pipeline-sa` ServiceAccount.

File `tekton-pipeline-sa.yaml`:

YAML: [manifest/tekton-catalyst/tekton-pipeline-sa.yaml](manifest/tekton-catalyst/tekton-pipeline-sa.yaml)

| Important argument | Value |
|---|---|
| ServiceAccount | `tekton-pipeline-sa` in `cicd` |
| Used by | PipelineRun and TriggerTemplate |

```bash
kubectl apply -f tekton-pipeline-sa.yaml
```

### 17.5 Validation – Dependencies

```bash
kubectl get storageclass lab-gold-storage-policy
kubectl get configmap harbor-ca-cert -n cicd
kubectl get secret repo-git-credentials harbor-registry-secret harbor-credentials cosign-password cosign-key -n cicd
kubectl get sa tekton-pipeline-sa -n cicd
```

Expected result: every object is found, with no `NotFound` errors.

## 18. Pipeline

Tasks are added to the Pipeline using `taskRef`, which references previously created Tekton Tasks. `params` pass required values to each Task, `workspaces` share files/credentials, and `runAfter`/`when` control the execution order and conditions. The Pipeline first clones the repository, then detects whether a Dockerfile exists and runs BuildKit or Buildpacks accordingly. After the image is built, the sign Task generates the SBOM and signs/attests the image. Finally, the `update-values` Task receives the image digest from the sign Task, updates `values.yaml`, commits the change, and pushes it back to the same Git repository—completing the GitOps update.

File `travelportal-pipeline-values-update.yaml`:

YAML: [manifest/tekton-catalyst/travelportal-pipeline-values-update.yaml](manifest/tekton-catalyst/travelportal-pipeline-values-update.yaml)

| Important argument | Meaning |
|---|---|
| Pipeline name | `travelportal-pipeline-values-update` |
| `taskRef` | The six Tasks from Section 16 |
| Order | clone → detect → (BuildKit or Buildpacks) → sign → update-values |
| `when` | Selects BuildKit or Buildpacks from the `detect-build-type` result |
| `runAfter` | Sets the order of the Tasks |
| Workspaces | `source`, `cache`, `dockerconfig`, `git-credentials`, `cosign-key` |

```bash
kubectl apply -f travelportal-pipeline-values-update.yaml
```

The Pipeline is validated together with the PipelineRun in Section 19.


## 19. PipelineRun

The PipelineRun is used to start and execute the `travelportal-pipeline-values-update` Pipeline. It provides the pipeline parameters, connects the required workspaces and secrets, and applies additional Pod configuration needed during the pipeline execution. The `pipelineRef` selects the `travelportal-pipeline-values-update` Pipeline, while `params` provide the Git repository, branch, Harbor image, and Buildpacks builder image that the Pipeline will use. The workspaces provide the required storage and credentials: the `source` and `cache` PVCs are created per PipelineRun, `dockerconfig` provides Harbor authentication, `git-credentials` provides repository push credentials, and `cosign-key` provides the image-signing key. The SBOM is stored in the `source` workspace, so no separate SBOM workspace is required. The `taskRunSpecs` customize the BuildKit TaskRun by adding the `harbor-ca` ConfigMap as a volume. This allows the BuildKit Pod to access the Harbor CA certificate. The BuildKit registry configuration references that CA and does not use `registry.insecure=true` for the Harbor HTTPS endpoint.

File `travelportal-pipelinerun-pack-values-update.yaml`:

YAML: [manifest/tekton-catalyst/travelportal-pipelinerun-pack-values-update.yaml](manifest/tekton-catalyst/travelportal-pipelinerun-pack-values-update.yaml)

| Important argument | Meaning |
|---|---|
| `pipelineRef` | `travelportal-pipeline-values-update` |
| `serviceAccountName` | `tekton-pipeline-sa` |
| `params` | Git repository, branch, Harbor image, Buildpacks builder image |
| Workspace `source`, `cache` | PVCs created per run from StorageClass `lab-gold-storage-policy` |
| Workspace `dockerconfig` | Secret `harbor-registry-secret` |
| Workspace `git-credentials` | Secret `repo-git-credentials` |
| Workspace `cosign-key` | Secret `cosign-key` |
| `taskRunSpecs` | Adds ConfigMap `harbor-ca-cert` as a volume to the BuildKit TaskRun |

```bash
kubectl create -f travelportal-pipelinerun-pack-values-update.yaml
```

### 19.1 Validation – Pipeline, PipelineRun, and output

Pipeline and run status:

```bash
kubectl get pipeline -n cicd
kubectl get pipelinerun -n cicd -w
kubectl get pvc -n cicd
```

Expected result: the Pipeline exists, the PipelineRun finishes with `SUCCEEDED=True`, and the `source` and `cache` PVCs are `Bound`. You can also follow the run in the Tekton Dashboard.

Image in Harbor (from a machine that can reach Harbor):

```bash
docker login lab25-harbor.lab25.sunfire.lab
docker pull lab25-harbor.lab25.sunfire.lab/cicd/travelportal:latest
```

Cosign signature and SBOM attestation:

```bash
cosign verify \
  --offline \
  --key cosign.pub \
  "lab25-harbor.lab25.sunfire.lab/cicd/travelportal@sha256:<IMAGE_DIGEST>"

cosign verify-attestation \
  --offline \
  --key cosign.pub \
  --type spdxjson \
  "lab25-harbor.lab25.sunfire.lab/cicd/travelportal@sha256:<IMAGE_DIGEST>"
```

Expected result: the image pulls, the signature verifies, and the SBOM attestation is associated with the image digest.

## 20. Automatic Pipeline Trigger with Tekton Triggers

Until now the PipelineRun was started by hand with `kubectl apply`. In this section a push to the repository starts it automatically. The repository server sits on the internal lab network, so it calls the Tekton EventListener NodePort directly.

### 20.1 Lab values used in this section

| Item | Value |
|---|---|
| Namespace | `cicd` |
| Pipeline | `travelportal-pipeline-values-update` |
| EventListener | `travelportal-gitea-listener` |
| EventListener Service | `el-travelportal-gitea-listener` (NodePort) |
| Webhook port | `8080 -> 31816` (observed lab mapping) |
| Node used for webhook | `10.10.92.2` |
| Webhook URL | `http://10.10.92.2:31816` (observed lab URL) |
| Repository server | `http://10.12.90.62` |
| Repository | `http://10.12.90.62/admin/TravelPortal-lab10.git` |
| Branch | `main` |

### 20.2 The Tekton Triggers objects created in this section

| Object | Name |
|---|---|
| ServiceAccount | `gitea-trigger-sa` |
| Role | `gitea-trigger-role` |
| RoleBinding | `gitea-trigger-rolebinding` |
| ClusterRole | `gitea-trigger-cluster-role` |
| ClusterRoleBinding | `gitea-trigger-cluster-rolebinding` |
| EventListener | `travelportal-gitea-listener` |
| CEL interceptor | `ClusterInterceptor` |
| TriggerBinding | `travelportal-gitea-binding` |
| TriggerTemplate | `travelportal-gitea-template` |

The EventListener/Trigger object names retain repository terminology. The names do not change EventListener functionality; the repository endpoint used by the binding is the internal repository server.

### 20.3 Verify the Operator-managed Tekton Triggers and Interceptors

Tekton Triggers and core Interceptors were installed by the `TektonConfig/config` reconciliation in Section 9. **Do not run** the previous upstream `infra.tekton.dev/.../triggers/release.yaml` or `interceptors.yaml` commands. Mixing unmanaged manifests with the VKS Operator can create ownership and lifecycle conflicts.

```bash
kubectl config use-context "$VKS_CTX"
kubectl get tektonconfig config
kubectl get tektontrigger -A
kubectl get deployments,pods -n tekton-pipelines \
  | grep -E 'tekton-triggers|interceptor'
kubectl get crd | grep triggers.tekton.dev
```

Expected: Trigger controller, webhook and core interceptors are ready, and the EventListener/TriggerBinding/TriggerTemplate CRDs exist. Our November 2026 lab observed **Tekton Triggers v0.36.0** as part of the managed components; do not pin upstream Triggers v0.34.0 independently. Continue with Section 20.4 to create the application-specific Git webhook Secret and EventListener resources in `cicd`.


### 20.4 Create the GitHub webhook secret

```
openssl rand -hex 32
```
"6addb375b90c7b68bbe9b1b5365ad6fbec8b1aedb2e87ca973849a5a589abb8c"      # Generate token from terminal using this command and use it while creating the gitea-webhook-secret
 
For example, suppose it returns:
YOUR_RANDOM_SECRET

File 'gitea-webhook-secret.yaml'

YAML: [manifest/tekton-catalyst/gitea-webhook-secret.yaml](manifest/tekton-catalyst/gitea-webhook-secret.yaml)

```
kubectl apply -f gitea-webhook-secret.yaml
```
### 20.5 EventListener ServiceAccount and RBAC

The EventListener runs with `serviceAccountName: repository-trigger-sa`. It needs permission to read the Triggers resources in `cicd`, read the cluster-scoped Triggers resources (`clusterinterceptors`, `clustertriggerbindings`), and create PipelineRuns.

#### 20.5.1 Create ServiceAccount rolebinding and RBAC
The EventListener needs permission to create PipelineRuns.

Service Account: 
File `gitea-trigger-sa.yaml`:

YAML: [manifest/tekton-catalyst/gitea-trigger-sa.yaml](manifest/tekton-catalyst/gitea-trigger-sa.yaml)

| Important argument | Value |
|---|---|
| ServiceAccount | `gitea-trigger-sa` in `cicd` |

```bash
kubectl apply -f gitea-trigger-sa.yaml
```

#### 20.5.2 Role, RoleBinding, ClusterRole and ClusterRoleBinding

Create : eventlistener-gitea-rbac.yaml

YAML: [manifest/tekton-catalyst/eventlistener-gitea-rbac.yaml](manifest/tekton-catalyst/eventlistener-gitea-rbac.yaml)

File `gitea-trigger-role.yaml` contains the Role (`repository-trigger-rol`), RoleBinding (`gitea-trigger-rolebinding.yaml`), ClusterRole (`gitea-trigger-cluster-role.yaml`) and ClusterRoleBinding (`gitea-trigger-cluster-rolebinding.yaml`).

| Important argument | Meaning |
|---|---|
| Role (namespace `cicd`) | Read `triggerbindings`, `triggertemplates`, `eventlisteners`; create `pipelineruns` |
| ClusterRole | Read `clusterinterceptors`, `clustertriggerbindings` |
| Subject | ServiceAccount `gitea-trigger-sa` |

```bash
kubectl apply -f eventlistener-gitea-rbac.yaml
```

#### 20.5.3 Validation – RBAC

```bash
kubectl get sa gitea-trigger-sa -n cicd
kubectl get role,rolebinding -n cicd | grep gitea-trigger
kubectl get clusterrole,clusterrolebinding | grep gitea-trigger

kubectl auth can-i list triggertemplates.triggers.tekton.dev \
  --as=system:serviceaccount:cicd:gitea-trigger-sa \
  -n cicd
 
kubectl auth can-i list triggerbindings.triggers.tekton.dev \
  --as=system:serviceaccount:cicd:gitea-trigger-sa \
  -n cicd
 
kubectl auth can-i list eventlisteners.triggers.tekton.dev \
  --as=system:serviceaccount:cicd:gitea-trigger-sa \
  -n cicd
 
kubectl auth can-i list clusterinterceptors.triggers.tekton.dev \
  --as=system:serviceaccount:cicd:gitea-trigger-sa -n cicd
 
kubectl auth can-i list clustertriggerbindings.triggers.tekton.dev \
  --as=system:serviceaccount:cicd:gitea-trigger-sa -n cicd
 
kubectl auth can-i create pipelineruns.tekton.dev \
  --as=system:serviceaccount:cicd:gitea-trigger-sa \
  -n cicd
```

Expected result: all objects exist and every `can-i` answers `yes`.

### 20.6 TriggerBinding, TriggerTemplate and EventListener

Create the three objects below, then validate them once at the end.

#### 20.6.1 TriggerBinding

File `travelportal-gitea-binding.yaml`:

YAML: [manifest/tekton-catalyst/travelportal-gitea-binding.yaml](manifest/tekton-catalyst/travelportal-gitea-binding.yaml)

| Important argument | Value |
|---|---|
| Name | `travelportal-gitea-binding` |
| `REPO_URL` | `http://10.12.90.62/admin/travelPortal-test-buildpack.git` |
| `REVISION` | `main` |
| Payload fields read | `body.ref`, `body.after`, `body.head_commit.message` |

```bash
kubectl apply -f travelportal-gitea-binding.yaml
```

#### 20.6.2 TriggerTemplate

File `travelportal-gitea-template.yaml`:

YAML: [manifest/tekton-catalyst/travelportal-gitea-template.yaml](manifest/tekton-catalyst/travelportal-gitea-template.yaml)

| Important argument | Value |
|---|---|
| Name | `travelportal-gitea-template` |
| `pipelineRef` | `travelportal-pipeline-values-update` |
| `serviceAccountName` | `tekton-pipeline-sa` |
| Repository URL | `http://10.12.90.62/admin/travelPortal-test-buildpack.git` |
| PipelineRun name | `travelportal-build-xxxxx` (generated) |
| Workspaces | Per-run `source` and `cache` PVCs from StorageClass `lab-gold-storage-policy` |

```bash
kubectl apply -f travelportal-gitea-template.yaml
```

#### 20.6.3 EventListener

File `travelportal-gitea-listener.yaml`:

YAML: [manifest/tekton-catalyst/travelportal-gitea-listener.yaml](manifest/tekton-catalyst/travelportal-gitea-listener.yaml)

| Important argument | Value |
|---|---|
| Name | `travelportal-gitea-listener` |
| `serviceAccountName` | `gitea-trigger-sa` |
| Interceptor | Cluster-scoped `cel` interceptor (main branch only, ignores CI commits) |
| Binding / Template | `travelportal-gitea-binding` / `travelportal-gitea-template` |
| `serviceType` | `NodePort` |
| Application port | `8080` (observed NodePort in this lab: `31877`) |

```bash
kubectl apply -f travelportal-gitea-listener.yaml
```

Because the manifest specifies only `serviceType: NodePort`, Kubernetes may assign a different NodePort in another environment, so always confirm the actual value in the validation below.

#### 20.6.4 Validation – TriggerBinding, TriggerTemplate and EventListener

Check the objects, the CEL interceptor, and the generated Service:

```bash
kubectl get triggerbinding -n cicd
kubectl get triggertemplate -n cicd
kubectl get eventlistener -n cicd
kubectl get clusterinterceptor cel
kubectl get svc,endpoints -n cicd
kubectl get pods -n cicd | grep -i listener
```

Expected result:

```text
EventListener   → AVAILABLE=True, READY=True
CEL interceptor → present
Service         → 8080:31877/TCP
Endpoint        → <pod-ip>:8080
```
### 20.7 Expose the EventListener externally and configure the Gitea webhook.
First check:
kubectl get svc -n cicd | grep travelportal-gitea-listener
kubectl get eventlistener travelportal-gitea-listener -n cicd
kubectl get pods -n cicd | grep travelportal-gitea-listener
 
If the EventListener is already externally reachable, configure the GitHub repository webhook with:
- Payload URL: your external EventListener URL
- Content type: application/json
- Secret: the value stored in github-webhook-secret
- Events: Just the push event
- Active: enabled
Then make a small commit/push to main.

1. Change the Service to NodePort

```

  
kubectl patch eventlistener travelportal-gitea-listener -n cicd \
  --type=merge \
  -p '{"spec":{"resources":{"kubernetesResource":{"serviceType":"NodePort"}}}}'
```
   
Then check:

```
kubectl get svc el-travelportal-gitea-listener -n cicd -w
```

Expected:

```
NAME                              TYPE       CLUSTER-IP      EXTERNAL-IP   PORT(S)
el-travelportal-gitea-listener   NodePort   198.54.22.125   <none>        8080:31234/TCP,9000:3xxxx/TCP
```

Url of eventlistner 

```
 http://<NODE-IP>:<NODEPORT>
 http://<NODE-IP>:31234
```

Verify the Eventlistener URL is reachable

``` 
curl -v  http://<NODE-IP>:<NODEPORT>
```

A working EventListener returns `HTTP/1.1 202 Accepted` with a Tekton event ID. This proves the path jumpbox → NodePort → EventListener works, and a new `travelportal-build-xxxxx` PipelineRun appears.

### 20.8 Add the webhook in the repository

Repository:

```text
http://10.12.90.62/admin/TravelPortal-lab10.git
 
```

Open:

```text
Repository
  -> Settings
  -> Webhooks
  -> Add Webhook
```

Use:

| Setting | Value |
|---|---|
| Target URL | `http://<NODE-IP>:<NODEPORT>` |
| Method | `POST` |
| Content type | `application/json` |
| Event | Push events |
| Branch | `main` |
| Secrets | `gitea-webhook-secret` |

Save the webhook.

Note: Make sure your git repository is reachable to target URL

Click the created webhook, navigate to **Recent Deliveries**, and click **Test Push Event** to verify that the webhook is working correctly and triggering the Tekton pipeline.

### 20.9 Pipeline changes for automatic runs

Push the changes to the source repository. This will automatically trigger the pipeline.

```
git add .
 
git commit -m "Your commit message"
 
git push origin <branch-name>
``` 

#### 20.9.1 Repository credentials for update-values

The clone and `update-values` Tasks read the repository credentials from the `username` and `token` keys of the `repo-git-credentials` Secret (created in Section 17.3.1). The token is a Personal Access Token created in the repository server.

## 21. Final Validation – End to End

Then watch the automation:

```bash
kubectl logs -f deployment/el-travelportal-gitea-listener -n cicd
kubectl get pipelineruns -n cicd -w
```

Expected result:

```text
Webhook delivery   → HTTP 202 Accepted
New PipelineRun    → travelportal-build-xxxxx
Build              → BuildKit if the repo has a Dockerfile, otherwise Buildpacks
Pipeline           → clone → detect → build → sign → update-values all succeed
Self-trigger       → no second PipelineRun after the CI commit
Harbor             → image digest signed, SBOM attestation present
```

## 22. Conclusion

This implementation provides a Kubernetes-native CI workflow on VKS using Tekton, BuildKit, Buildpacks, Syft, Cosign, and Harbor. The pipeline automatically selects BuildKit or Buildpacks based on the application source, generates an SBOM, signs the immutable image digest, and stores the resulting image and security artifacts in Harbor.

The architecture also separates the application source and internal CI/GitOps responsibilities across two repositories, providing a clear and controlled workflow for source management and deployment configuration.

Overall, the solution provides an automated, traceable, and security-focused CI process that can be operated in both connected and disconnected VKS environments, provided the required images, dependencies, credentials, and registry artifacts are available locally.
