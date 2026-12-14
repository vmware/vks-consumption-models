# Part 1 — Continuous Integration with Tekton on VKS

[Home](./README.md) | **Part 1 — CI** | [Part 2 — CD](./argocd_vks.md)

## Implementation overview

Install and configure Tekton on the dedicated **CI VKS cluster (Cluster 1)**. Before configuring the application pipeline, complete [application Git repository preparation](./README.md#prepare-the-application-git-repositories) and record the [shared environment settings](./README.md#shared-environment-configuration). All runtime deployment happens on the separate application VKS cluster through Supervisor-hosted Argo CD. This guide uses direct YAML edits, not a templating framework.

## Implementation roadmap

| Phase | Sections | Outcome |
|---|---|---|
| Prepare CI infrastructure | [5–7](#5-prerequisites) | CI VKS, storage and supporting add-ons ready |
| Install and validate Tekton | [8–15](#8-install-tekton-using-the-vks-tekton-operator-add-on) | Tekton Operator, components and Dashboard ready |
| Configure application CI | [16–19](#16-tekton-pipeline-tasks) | First build signs and publishes image; writes GitOps digest |
| Automate CI | [20–21](#20-automatic-pipeline-trigger-with-tekton-triggers) | Source webhook triggers pipeline |
| Handoff | [CI-to-CD handoff](#handoff-to-continuous-delivery) | Application image and Git revision ready for delivery |

If Tekton already exists, validate Sections 8–15 and resume at Section 16. Do not apply all YAML files in `manifest/tekton-catalyst/` as a directory: some are optional examples or supporting configuration rather than resources for direct apply.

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

The full [two-cluster logical architecture](./README.md#solution-architecture) separates CI and runtime. Tekton and build/signing Tasks run on Cluster 1. Harbor and Argo CD are Supervisor Services. Cluster 2 runs TravelPortal.

```text
Customer source repo (travelportal-source)
    | authenticated push webhook                Platform engineer -> Dashboard HTTPS
    v
CI VKS Cluster 1 / cicd: EventListener -> PipelineRun
    | clone source -> detect Dockerfile -> BuildKit OR Buildpacks
    | push image -> Harbor Supervisor Service
    | read immutable digest -> Syft SBOM + Cosign sign and attest -> Harbor
    | update-values clones separate GitOps repository, commits Helm values
    v
Customer GitOps repo (travelportal-gitops)
    ^ read Git / render Helm by Argo CD instance on Supervisor
    | Argo CD reconciles resources via application cluster Kubernetes API
    v
Application VKS Cluster 2 / travelportal: Deployment -> Pods
    | worker nodes pull image by digest from Harbor
    | User HTTPS -> Istio Gateway -> Service -> ready Pods
```

| Step | Responsibility |
|---|---|
| Source webhook | Authenticated Gitea push on main from the configured source repository |
| Build selection | Dockerfile at source root selects BuildKit; otherwise Buildpacks |
| Security artifacts | Syft SBOM, Cosign signature and attestation against published digest |
| GitOps update | Clone and push `helm-charts/values.yaml` to the separate GitOps repository |
| Delivery | Supervisor-hosted Argo CD reconciles resources on application VKS |

GitOps writes must not start application builds. This implementation builds the current `main` branch head, not necessarily the exact triggering commit SHA. Run builds serially because they share a source PVC and a mutable image tag.

### 2.2 Namespaces

All namespaces below are on the CI cluster. TravelPortal runs in `travelportal` on the separate application cluster.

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

**Automated after onboarding.** A source push triggers building, SBOM generation, signing, publication and the GitOps update. Separate vulnerability scanning and verification enforcement require their own configuration.

**Supply-chain evidence.** The pipeline signs the published immutable digest and attaches an SBOM attestation. Enforcement and vulnerability scanning require additional controls.

**It all runs on the same platform.** VCF supplies the VKS clusters and underlying storage/networking; Harbor and Argo CD are separately configured Supervisor Services.

**Works with no internet too.** The core tools can work in disconnected environments when required artifacts and dependencies are mirrored; this guide is the connected implementation only.

**One dashboard to watch it all.** Tekton's Dashboard shows every build, whether it succeeded or failed, and why — in a web page, not just log files.

**A push starts the build by itself.** The repository sends a webhook to Tekton Triggers, which creates the PipelineRun. Nobody has to start it manually, and configure the source webhook only; GitOps commits do not trigger this build listener.

## 4. Benefits

| Benefit | In simple words |
|---|---|
| No guesswork on how to build | Tekton always knows: Dockerfile present → BuildKit, absent → Buildpacks. |
| Less work for app teams | Teams don't need to write or maintain a Dockerfile if they don't want to — Buildpacks handles it for them. |
| Fully automatic | A code push is the only human action; the build, sign, and publish steps run by themselves. |
| Signing evidence | Cosign signs the image and attests its SBOM; admission enforcement requires separate verification policy. |
| Safer builds | The supplied build namespace permits privileged build operations. Review least-privilege alternatives for production. |
| One place for images | Built images and signature/SBOM evidence are stored in Harbor; scanning and verification are separately configured. |
| Same steps everywhere | The same pipeline can be used offline after all required artifacts and dependencies have been mirrored into the environment. |
| You can always prove what's running | Images are tracked by a fixed ID (a digest), not a name that can change, and each one has a matching signed ingredients list. |
| One dashboard for visibility | Authorized users can access the Dashboard subject to configured authentication and RBAC. |
| Builds start on their own | A push to the main branch sends a webhook to Tekton Triggers, which creates the PipelineRun — no manual PipelineRun needed. |
| No endless build loops | Only the intended source repository and main branch are accepted by the configured listener; configure no build webhook on GitOps. |

## 5. Prerequisites

Ensure the dedicated CI VKS cluster is provisioned before proceeding. If required, follow the [VKS cluster provisioning](./README.md#provision-vks-clusters) instructions in the main README.

### 5.1 Platform and components

| Component | Version | Requirement |
|---|---|---|
| VMware Cloud Foundation (VCF) | 9.1.1 | VCF 9.x environment available |
| vSphere Kubernetes Service (VKS) | 3.8 target | Verify installed service and actual VKr separately; two clusters available |
| Kubernetes | v1.37.1 | Kubernetes 1.37.1  |
| kubectl | Compatible with API server | Use a client within supported version skew for each cluster. |
| Harbor | v2.15.2 | Harbor registry available as a Supervisor service |
| vks-standard-packages | 3.8.0 | VKS standard packages available for add-on installation |
| cert-manager | 1.21.2+vmware.1-vks.1 (example; verify) | Installed through VKS add-on package management |
| Istio | 1.31.0+vmware.1-vks.1 (example; verify) | Installed through VKS add-on package management |
| ClusterIssuer | Let's Encrypt (ACME) | cert-manager configured with a Let's Encrypt ClusterIssuer |
| ExternalDNS | 0.22.0+vmware.1-vks.1 (example; verify) | Installed through VKS add-on package management |
| DNS | Cloudflare | Cloudflare DNS zone and API credentials configured |
| Tekton Operator add-on | 0.80.0+vmware.1-vks.1 | Earlier lab release; verify available version on your Supervisor |
| Tekton components | Operator-managed | Pipelines, Triggers, Dashboard, Chains, and Results installed through `TektonConfig/config`; component versions are determined by the operator release |
| Cosign | v2.4.1 Task image (verify client compatibility) | Installed for container image signing and verification |
| Syft | `anchore/syft:latest` (original Task image; pin a verified release before production) | Installed for Software Bill of Materials (SBOM) generation |
| Argo CD (Supervisor Service) | Environment-approved release | Required for CD; verify candidate release with official docs |
| Argo CD CLI | VCF plugin for Service 1.2+ | See Part 2; not required for CI |


Dashboard DNS name: `tekton.example.com` is an example. Replace it with your actual unique hostname. Use an available issuer, and confirm it is Ready before installing Dashboard exposure.

### 5.2 Required CLI tools

```bash
vcf version
kubectl version --client
git --version
curl --version
```

### 5.3 Initialize environment settings

Both application repositories must already be seeded as described in the [README](./README.md#prepare-the-application-git-repositories). The Git and Harbor values in this guide are direct-edit examples. For context selection only, replace these placeholders with actual values:

```bash
export CI_SUP_CTX='<CI_SUPERVISOR_NAMESPACE_CONTEXT>'
export CI_SUP_NS='<CI_VSPHERE_NAMESPACE>'
export CI_VKS_CLUSTER='<CI_CLUSTER_NAME>'
export CI_VKS_CTX='<CI_WORKLOAD_CONTEXT>'
export APP_VKS_CTX='<APPLICATION_WORKLOAD_CONTEXT>'
kubectl --context "$CI_VKS_CTX" config view --minify -o jsonpath='{.clusters[0].cluster.server}{"\n"}'
kubectl --context "$APP_VKS_CTX" config view --minify -o jsonpath='{.clusters[0].cluster.server}{"\n"}'
```

Confirm distinct cluster identities (compare Supervisor Cluster objects or `kube-system` namespace UIDs if authorized). Use CI Supervisor namespace context for VKS add-on lifecycle and CI workload context for all Task/Pipeline/Secret/namespace operations. Never apply CI manifests to the application context.

## 6. Reference Implementation Manifests

The YAML manifests are not pasted inline. They are stored in the repository below. Each section names the exact file, lists its important arguments, and links to the YAML.

### 6.1 Repository Locations

| Item | Location |
|---|---|
| Tekton pipeline, External DNS and Triggers manifests | [manifest/tekton-catalyst/](manifest/tekton-catalyst/) |
| Smoke test Task / TaskRun manifests | [manifest/test-task/](manifest/test-task/) |

Run all root-relative manifest commands from `connected/`. The sample source and GitOps repositories are separate checkouts, not the reference manifest directory. Inspect each file and edit the examples before use. Do not apply the entire manifest directory. Secret templates contain placeholders only; create actual Secrets using your approved process. See Section 18 for the repository and image customization map.

## 7. Cluster Pre-checks

### 7.1 Access the VKS cluster

```bash
vcf context list
kubectl config use-context "$CI_VKS_CTX"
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

Switch to the CI Supervisor namespace context: `vcf context use "$CI_SUP_CTX"`. 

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

#### 7.4.4 Optional package dry run

The package dry run is not a substitute for validating the Supervisor add-on release and exported values.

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
vcf addon install create cert-manager --cluster-name "$CI_VKS_CLUSTER" -n "$CI_SUP_NS" --addon-release-name  "$CERT_MANAGER_RELEASE_NAME" --values-config-file cert-manager-data-values.yaml -y
```

#### 7.4.6 Verify Installation

Check add-on state through VCF CLI, then switch to the CI workload cluster.

```bash
vcf addon install list --cluster-name "$CI_VKS_CLUSTER" -n "$CI_SUP_NS"
kubectl config use-context "$CI_VKS_CTX"
kubectl get packageinstall -n vmware-system-tkg
kubectl get namespaces
kubectl get all -n cert-manager
```

### 7.5 Install Istio Using VKS Package Management

Switch to the CI Supervisor namespace context: `vcf context use "$CI_SUP_CTX"`. 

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


#### 7.5.6 Install Istio


```bash
vcf addon install create istio --cluster-name "$CI_VKS_CLUSTER" -n "$CI_SUP_NS" --addon-release-name  "$ISTIO_RELEASE_NAME" --values-config-file istio-data-values.yaml -y
```

#### 7.5.7 Verify installation

```bash
vcf addon install list --cluster-name "$CI_VKS_CLUSTER" -n "$CI_SUP_NS"

Switch to CI workload context: `kubectl config use-context "$CI_VKS_CTX"`.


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
Expected result: required Pods Running and Ready.


### 7.7 External DNS

Use the CI workload context for package, Secret and RBAC operations. The original workflow uses the package lifecycle path; verify this is appropriate for your release and do not duplicate an existing managed add-on. Edit `external-dns-values.yaml` directly: domain filter must match your DNS zone, TXT owner ID must be unique. Before installing Dashboard TLS, create the required cert-manager Cloudflare Secret in the ClusterIssuer's secret namespace (normally `cert-manager`), customize `manifest/tekton-catalyst/cluster-issuer.yaml` with your contact email, apply and verify `kubectl get clusterissuer letsencrypt-prod`. Use the approved issuer if different. For the provided Cloudflare ACME example, run after cert-manager is ready:

```bash
kubectl create secret generic external-dns-cloudflare -n cert-manager \
  --from-file=api-token=/secure/path/cloudflare-acme-token
kubectl apply -f manifest/tekton-catalyst/cluster-issuer.yaml
kubectl get clusterissuer letsencrypt-prod
```

Use actual least-privilege DNS credentials, and a publicly delegated domain for public ACME (not `example.com`).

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
kubectl create secret generic external-dns-cloudflare -n tanzu-system-service-discovery \
  --from-file=api-token=/secure/path/cloudflare-dns-token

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
kubectl apply -f  manifest/tekton-catalyst/external-dns-cluster-roles.yaml
kubectl apply -f manifest/tekton-catalyst/external-dns-clusterrolebinding.yaml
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
kubectl get packageinstall -n vmware-system-tkg      # inspect package-managed resources in the workload context
kubectl logs -n tanzu-system-service-discovery  -l app=external-dns -f
```

Expected result: the Pod is `Running` and the logs show no errors. If the label returns nothing, check the real labels with `kubectl get pods -n tanzu-system-service-discovery --show-labels`. The old document used `app.kubernetes.io/name=external-dns` and the Istio runbook used `app=external-dns` (TO VERIFY).

## 8. Install Tekton using the VKS Tekton Operator add-on

**Installation boundary:** Use `vcf addon` against the Supervisor to manage the Tekton Operator lifecycle. Then use `kubectl` against the VKS workload cluster to create `TektonConfig/config`. Do **not** install Pipelines, Dashboard, Triggers, or Interceptors by directly applying upstream Tekton release manifests.

### 8.1 Discover the add-on release and export supported values

```bash
vcf context use "$CI_SUP_CTX"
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
      hostname: tekton.example.com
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
  --cluster-name "$CI_VKS_CLUSTER" \
  -n "$CI_SUP_NS" \
  --addon-release-name tekton-operator.0.80.0-vmware.1-vks.1 \
  --values-config-file tekton-values-addon-managed.yaml \
  -y
```

Change the release name when the Supervisor reports a different version. Do not mix the display version `0.80.0+vmware.1-vks.1` with the add-on release resource name `tekton-operator.0.80.0-vmware.1-vks.1`.

### 8.4 Validate Supervisor add-on reconciliation

```bash
vcf addon install list --cluster-name "$CI_VKS_CLUSTER" -n "$CI_SUP_NS"
vcf addon install get tekton-operator \
  --cluster-name "$CI_VKS_CLUSTER" -n "$CI_SUP_NS"
```

Expected: Tekton Operator add-on `READY=True`. This confirms add-on reconciliation, **not** readiness of Pipelines/Triggers/Dashboard.

### 8.5 Validate Operator in the workload cluster

```bash
kubectl config use-context "$CI_VKS_CTX"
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
kubectl config use-context "$CI_VKS_CTX"
kubectl get storageclass
kubectl get storageclass your-results-storage-class
kubectl get csidrivers
```

Replace `your-results-storage-class` with the actual CI workload StorageClass. The Results PostgreSQL database below requires an RWO PVC of 10Gi. Evaluate quota, retention, backup/restore, and durability for production.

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
                  storageClassName: your-results-storage-class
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

ExternalDNS must watch the operator-managed HTTPRoute and publish `tekton.example.com` with the appropriate Cloudflare permissions and unique TXT ownership. `letsencrypt-prod` uses cert-manager DNS-01 to issue the Dashboard certificate.

```bash
kubectl get httproute -A
kubectl get gateway -A
kubectl get deployments -A | grep -i external-dns
kubectl get clusterissuer letsencrypt-prod
kubectl get certificates,orders,challenges -A
nslookup tekton.example.com
```

Look at the actual ExternalDNS namespace's logs if the record is absent. **A public DNS A record pointing at a private VIP does not make that VIP internet-accessible.** If Cloudflare proxying is enabled, external DNS responses might contain Cloudflare edge IPs instead of the Gateway VIP.

## 12. Access the Tekton Dashboard

Use the actual hostname configured in Section 8.2 (example below):

```text
https://tekton.example.com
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

Expected result: `Active`, with `pod-security.kubernetes.io/enforce=privileged` in the labels. 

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
kubectl apply -f manifest/test-task/test-task.yaml
kubectl apply -f manifest/test-task/taskrun.yaml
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
| DNS | `dig +short tekton.example.com` | Correct DNS target (Gateway VIP unless proxied) |
| User access | Open `https://tekton.example.com` | Dashboard loads |


## 16. Tekton Pipeline Tasks

Create each Task below by applying its manifest from `manifest/tekton-catalyst` (Figure 1). Each Task lists its important arguments. A single validation at the end of this section checks all of them.

### 16.1 git-clone

The `git-clone-update` Task reads the customer application source repository (`travelportal-source`). The Pipeline passes its `REPO_URL` to Task parameter `url`, and `REVISION` to `revision` (main branch). It does not clone the reference repository or GitOps chart. It uses `repo-git-credentials` (keys `username` and `token`) via transient Git askpass before cloning. Use an HTTPS clone URL with valid CA trust; credentials must not be in the URL. The shared `source` PVC is cleaned, so run one build at a time.

YAML: [git-clone-update-task.yaml](manifest/tekton-catalyst/git-clone-update-task.yaml)

```bash
kubectl apply -f manifest/tekton-catalyst/git-clone-update-task.yaml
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
kubectl apply -f manifest/tekton-catalyst/detect-build-type.yaml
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
harbor.example.com/cicd/travelportal:latest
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

Edit `spec.storageClassName` from `your-storage-class` to the actual CI StorageClass before applying. The supplied shared PVC is 1Gi; size it for the source and artifacts, and serialize builds.

Apply:
```
kubectl apply -f manifest/tekton-catalyst/buildpacks-source-pvc.yaml
```

#### 16.3.3 Validate the PVC

```bash
kubectl get pvc -n cicd -w
```

For Immediate binding, expect `Bound`. For WaitForFirstConsumer, `Pending` can be expected until the first build Pod is scheduled. Do not block installation waiting for binding before a consumer exists.

---

#### 16.3.4 Prepare the Pipeline ServiceAccount

Both manual and triggered runs use `tekton-pipeline-sa`. Apply the existing ServiceAccount/Role/RoleBinding in Section 17.4; no separate Buildpacks ServiceAccount is required for the supplied pipeline.

#### 16.3.5 Create the Harbor Registry Secret

Since images are pushed to Harbor, create a "docker-registry" type secret in the `cicd` namespace.

Harbor URL: `harbor.example.com`

```bash
kubectl create secret generic harbor-registry-secret -n cicd \
  --type=kubernetes.io/dockerconfigjson \
  --from-file=.dockerconfigjson=/secure/path/ci-docker-config.json
```

Prepare a protected Docker config for your Harbor authority using an approved CI credential (a scoped robot account is recommended). Never commit the Docker config.

Verify:

```bash
kubectl get secret harbor-registry-secret -n cicd
```

---

#### 16.3.6 Registry credential consumption

Both PipelineRun manifests mount `harbor-registry-secret` as `dockerconfig`, projecting `.dockerconfigjson` to `config.json`. BuildKit, Buildpacks and signing use that workspace; Cosign also reads `harbor-credentials`. Do not attach the CI push credential to application workloads. If task images are pulled from a private registry, configure separately scoped `imagePullSecrets` on the actual `tekton-pipeline-sa` as required.

#### 16.3.7 Checklist

| Resource | Name | Namespace |
|---|---|---|
| PVC | `buildpacks-source-pvc` | `cicd` |
| ServiceAccount | `tekton-pipeline-sa` (Section 17.4) | `cicd` |
| Secret | `harbor-registry-secret` | `cicd` |

### 16.4 buildpacks-phases

A ready-made Tekton Task that builds an image from source code using Cloud Native Buildpacks. It builds the image when there is no Dockerfile.

File `buildpacks-phase-task.yaml`:

YAML: [manifest/tekton-catalyst/buildpacks-phase-task.yaml](manifest/tekton-catalyst/buildpacks-phase-task.yaml)

| Important argument | Meaning |
|---|---|
| Builder image | Buildpacks builder image, passed by the PipelineRun (Section 19) |
| Workspaces `source`, `cache` | Shared source PVC and per-Task temporary cache (`emptyDir`) |
| Result | `APP_IMAGE_DIGEST` |
| Digest file | `$(workspaces.source.path)/image-digest` |

```bash
kubectl apply -f manifest/tekton-catalyst/buildpacks-phase-task.yaml -n cicd
```

### 16.5 buildkit-build

`buildkit-build` is a Tekton Task that runs when `detect-build-type` detects a Dockerfile, using BuildKit to build the application container image. It takes the source code from the shared workspace, builds the image from the Dockerfile, and pushes it to Harbor with the configured credentials.

File `buildkit-build-task-update.yaml`:

Edit the literal `[registry."harbor.example.com"]` in the BuildKit script to match your Harbor authority (host or host:port). Use the approved CA and registry Secret, not a hardcoded username/password or insecure registry flags.

YAML: [manifest/tekton-catalyst/buildkit-build-task-update.yaml](manifest/tekton-catalyst/buildkit-build-task-update.yaml)

| Important argument | Meaning |
|---|---|
| Harbor image | Target image in Harbor, passed by the PipelineRun |
| Workspace `dockerconfig` | Harbor credentials (Secret `harbor-registry-secret`) |
| Harbor CA | ConfigMap `harbor-ca-cert` key `ca.crt`, mounted by the BuildKit Task volume and volumeMount |
| Registry setting | References the Harbor CA. Does not use `registry.insecure=true` |
| Result | `IMAGE_DIGEST` |
| Digest file | `$(workspaces.source.path)/image-digest` |

```bash
kubectl apply -f manifest/tekton-catalyst/buildkit-build-task-update.yaml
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

Download the compatible pinned Cosign binary and install it in `/usr/local/bin`.

```bash
cd /tmp

curl -fL \
https://github.com/sigstore/cosign/releases/download/v2.4.1/cosign-linux-amd64 \
  -o cosign

chmod +x cosign

sudo mv cosign /usr/local/bin/cosign
```

**Note:** The Task retains Cosign v2.4.1; verify the client and registry compatibility, and verify the release binary integrity. This command is for `x86_64`/`amd64` systems. For ARM64 systems, use the corresponding ARM64 release binary. Ensure `/usr/local/bin` is in your `PATH`.

Verify the installation:

```bash
cosign version
```

##### 16.6.1.3 Generate the Cosign Key Pair

Generate a public and private key pair for signing container images.

```bash
cosign generate-key-pair
```

Use an approved password and protect the generated key; do not commit it.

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

Create this Secret with the actual key password using the approved secret workflow. Never commit it.

```bash
kubectl create secret generic cosign-password -n cicd --from-file=password=/secure/path/cosign-password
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

The updated Task resolves the image reference from the builder digest file before generating the SBOM, signing and attesting. Validate installed Tekton step-result support (already used by Buildpacks). The connected workflow requires trusted HTTPS in the Syft/Cosign images. Private CA distribution to those images and Buildpacks must be configured separately if needed. No admission policy is installed by this workflow.

YAML: [manifest/tekton-catalyst/sign-image-task-update.yaml](manifest/tekton-catalyst/sign-image-task-update.yaml)

| Important argument | Meaning |
|---|---|
| Cosign transparency log | Supplied Task uses `--tlog-upload=false` for private key signing. This provides no public transparency-log evidence. |
| Image digest | Digest from the build Task. The image is signed by digest, not by tag |
| Workspace `cosign-key` | Cosign key pair (Secret `cosign-key`) |
| Cosign password | Secret `cosign-password` |
| SBOM | Generated with Syft, stored in the `source` workspace, attached as an `spdxjson` attestation |
| Output | Image digest, passed to `update-values` |

```bash
kubectl apply -f manifest/tekton-catalyst/sign-image-task-update.yaml
```
Note: Verify signature and SBOM attestation with the actual digest; Harbor UI display is not a substitute for cryptographic verification. display/API behavior, not an established error in your Tekton Task.

### 16.7 update-values

The `update-values` Task clones the **separate GitOps repository** (`travelportal-gitops`). The Pipeline maps `MANIFEST_REPO_URL` to its Task parameter `REPO_URL`, and `REVISION` to `GIT_BRANCH`. This Task receives the signed digest and updates `image.repository`, `image.tag` and `image.digest` in `helm-charts/values.yaml`. It commits and pushes the change using HTTPS askpass authentication. It must not push to the source or reference repository.

YAML: [update-values.yaml](manifest/tekton-catalyst/update-values.yaml)

Edit the example `REPO_URL` and `IMAGE` defaults to match the actual GitOps and Harbor settings; the Pipeline explicitly overrides them. The shared source workspace is reused and cleaned after signing. Do not overlap builds.

```bash
kubectl apply -f manifest/tekton-catalyst/update-values.yaml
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

Create these resources on the CI VKS cluster in `cicd`. Secret YAML files are examples; populate a local copy or use the approved secret-management process. Do not commit credentials. If you used the credential previously embedded in the original BuildKit Task, rotate it.

### 17.1 Source and Build Cache Storage

The manual and triggered runs use the existing `buildpacks-source-pvc` claim from Section 16.3, and a Task-local temporary `cache` workspace (`emptyDir`) for Buildpacks. They do not create per-run source PVCs. The `sbom` workspace is removed because the SBOM is stored in the source workspace. **Run one PipelineRun at a time**; shared source and mutable image tag are not concurrency-safe. Per-run isolated source PVCs and immutable build tags are separate hardening work.

### 17.2 Harbor CA ConfigMap

Obtain the approved Harbor CA chain through the platform administrator. Create the ConfigMap with key `ca.crt`; do not fetch and blindly trust an endpoint certificate.

```bash
kubectl create configmap harbor-ca-cert -n cicd --from-file=ca.crt=/path/to/approved-harbor-ca.pem
```

BuildKit uses this CA and the Docker config Secret; the application node runtime, Buildpacks, Syft, Cosign and Git clients require their own appropriate TLS trust. The example assumes public or already trusted CA chains for these other consumers.

### 17.3 Secrets

| Secret | Purpose |
|---|---|
| `repo-git-credentials` | Shared Git identity for source clone and GitOps clone/push |
| `harbor-registry-secret` | Docker registry auth; created in Section 16.3.5 |
| `harbor-credentials` | Cosign registry username/password |
| `cosign-key`, `cosign-password` | Signing key and password; created in Section 16.6 |

#### 17.3.1 Git credentials Secret (repo-git-credentials)

In Gitea, use an approved service account and access token with read access to the source repository and read/write access to GitOps. Profile → Settings → Applications is the usual PAT creation path; exact screens/scopes depend on Gitea release. The configured identity must be allowed to push to the GitOps `main` branch under repository policy. Both clone and update Tasks read the same Secret; a future separate-identity design can further limit privileges.

YAML: [repo-git-credentials.yaml](manifest/tekton-catalyst/repo-git-credentials.yaml) (replaces the old GitHub-specific Secret template). Create the actual Secret securely; for example from a restricted local directory containing files `username` and `token` (no trailing newline):

```bash
kubectl create secret generic repo-git-credentials -n cicd \
  --from-file=username=/secure/path/username \
  --from-file=token=/secure/path/token
```

The Tasks configure a transient `GIT_ASKPASS` helper before clone and preserve HTTPS for push/fetch. Verify the Git CA is trusted inside the Git Task image. Do not use `http://` or disable Git SSL verification.

#### 17.3.2 Harbor credentials (harbor-credentials)

YAML: [harbor-credentials.yaml](manifest/tekton-catalyst/harbor-credentials.yaml). Supply the approved CI registry username and password securely; scope access to the application project. `harbor-registry-secret` must be type `kubernetes.io/dockerconfigjson`; the PipelineRuns map `.dockerconfigjson` to `config.json` so tools can consume it. No embedded registry credentials are used by BuildKit. Create the Opaque Secret with `username` and `password` keys from restricted files (no trailing newlines):

```bash
kubectl create secret generic harbor-credentials -n cicd \
  --from-file=username=/secure/path/harbor-username \
  --from-file=password=/secure/path/harbor-password
```

### 17.4 ServiceAccount, role and rolebinding

YAML: [tekton-pipeline-sa.yaml](manifest/tekton-catalyst/tekton-pipeline-sa.yaml). Both updated run manifests use `taskRunTemplate.serviceAccountName: tekton-pipeline-sa`. Review its existing permissions before production use.

```bash
kubectl apply -f manifest/tekton-catalyst/tekton-pipeline-sa.yaml
```

### 17.5 Validation – Dependencies

```bash
kubectl get pvc buildpacks-source-pvc -n cicd
kubectl get configmap harbor-ca-cert -n cicd
kubectl get secret repo-git-credentials harbor-registry-secret harbor-credentials cosign-password cosign-key -n cicd
kubectl get sa tekton-pipeline-sa -n cicd
```

Do not display Secret contents. The PVC must bind when a consumer is scheduled if the StorageClass uses WaitForFirstConsumer.

## 18. Pipeline

The existing Pipeline definition and parameter names are retained. The clone Task reads `REPO_URL` (source) while the update Task reads `MANIFEST_REPO_URL` (GitOps). The build and signing stages consume the tagged `IMAGE` and the selected builder's immutable digest. Edit the example defaults directly in [travelportal-pipeline-values-update.yaml](manifest/tekton-catalyst/travelportal-pipeline-values-update.yaml).

| Existing parameter | Example — replace environment-specific values |
|---|---|
| `REPO_URL` | `https://git.example.com/devops/travelportal-source.git` |
| `MANIFEST_REPO_URL` | `https://git.example.com/devops/travelportal-gitops.git` |
| `REVISION` | `main` (both repositories) |
| `IMAGE` | `harbor.example.com/cicd/travelportal:latest` |
| `BUILDER_IMAGE` | `paketobuildpacks/builder-jammy-base` (verify compatibility) |

There is no automatic substitution. Directly customize these files with matching values:

| File | Fields to edit |
|---|---|
| `travelportal-pipeline-values-update.yaml` | `REPO_URL`, `MANIFEST_REPO_URL`, `IMAGE` defaults |
| `travelportal-pipelinerun-pack-values-update.yaml` | `REPO_URL`, `MANIFEST_REPO_URL`, `IMAGE` values |
| `travelportal-gitea-template.yaml` | Generated PipelineRun `MANIFEST_REPO_URL`, `IMAGE`; source extracted by binding |
| `travelportal-gitea-listener.yaml` | Exact source `body.repository.clone_url` in CEL filter |
| `update-values.yaml` | Task example `REPO_URL` (GitOps) and `IMAGE` defaults |
| `buildkit-build-task-update.yaml` | Literal Harbor authority in `[registry."harbor.example.com"]` |
| `buildpacks-source-pvc.yaml` | Actual CI StorageClass |
| `external-dns-values.yaml` / `cluster-issuer.yaml` | DNS zone, unique TXT owner, ACME contact; configure Secrets separately |
| Customer GitOps `helm-charts/values.yaml` | Registry repository, Gateway/namespace, hostname and runtime pull Secret |

The workspaces are `source`, `cache`, `dockerconfig`, `cosign-key`. The six Tasks are clone → detect → BuildKit or Buildpacks → sign → update-values. Apply after Tasks and dependencies are ready.

```bash
kubectl config use-context "$CI_VKS_CTX"
kubectl apply --dry-run=server -f manifest/tekton-catalyst/travelportal-pipeline-values-update.yaml
kubectl apply -f manifest/tekton-catalyst/travelportal-pipeline-values-update.yaml
```

## 19. PipelineRun

Edit [travelportal-pipelinerun-pack-values-update.yaml](manifest/tekton-catalyst/travelportal-pipelinerun-pack-values-update.yaml). Explicitly set both repository URLs and image rather than relying on defaults. Example parameter section:

```yaml
params:
  - name: REPO_URL
    value: https://git.example.com/devops/travelportal-source.git
  - name: MANIFEST_REPO_URL
    value: https://git.example.com/devops/travelportal-gitops.git
  - name: REVISION
    value: main
  - name: IMAGE
    value: harbor.example.com/cicd/travelportal:latest
  - name: BUILDER_IMAGE
    value: paketobuildpacks/builder-jammy-base
```

Use `kubectl create`, since the manifest uses `generateName`. Ensure no other build is active. This first successful build populates the GitOps digest needed for the initial Argo CD application sync.

```bash
kubectl create --dry-run=server -f manifest/tekton-catalyst/travelportal-pipelinerun-pack-values-update.yaml
kubectl create -f manifest/tekton-catalyst/travelportal-pipelinerun-pack-values-update.yaml
```

### 19.1 Validation – Pipeline, PipelineRun, and output

Pipeline and run status:

```bash
kubectl get pipeline -n cicd
kubectl get pipelinerun -n cicd -w
kubectl get pvc -n cicd
```

Expected result: the Pipeline exists, the PipelineRun finishes with `SUCCEEDED=True`, and the shared source PVC is Bound and the temporary Buildpacks cache is available. You can also follow the run in the Tekton Dashboard.

Image in Harbor (from a machine that can reach Harbor):

```bash
docker login harbor.example.com
docker pull harbor.example.com/cicd/travelportal@sha256:<IMAGE_DIGEST>
```

Cosign signature and SBOM attestation (Cosign v2.4.1 key-based verification with no transparency-log upload; this does not verify a transparency-log inclusion proof):

```bash
cosign verify \
  --insecure-ignore-tlog=true \
  --key cosign.pub \
  "harbor.example.com/cicd/travelportal@sha256:<IMAGE_DIGEST>"

cosign verify-attestation \
  --insecure-ignore-tlog=true \
  --key cosign.pub \
  --type spdxjson \
  "harbor.example.com/cicd/travelportal@sha256:<IMAGE_DIGEST>"
```

Replace the example host and `<IMAGE_DIGEST>` with the actual digest hex (without a second `sha256:` prefix). Authenticate Cosign using approved registry credentials. Expected: image pulls, signature verifies, and the SBOM attestation verifies against that digest.

## 20. Automatic Pipeline Trigger with Tekton Triggers

Until now the PipelineRun was started by hand with `kubectl apply`. In this section a push to the repository starts it automatically. The repository server sits on the internal lab network, so it calls the Tekton EventListener NodePort directly.

### 20.1 Environment values

Use your customer source repository only for webhooks. The supplied Gitea integration uses the GitHub ClusterInterceptor with a Gitea-compatible push event. Verify actual headers, authentication and JSON payload before relying on provider compatibility. Never configure a build webhook on the GitOps repository.

| Item | Value |
|---|---|
| Namespace | `cicd` on the CI cluster |
| Pipeline | `travelportal-pipeline-values-update` |
| EventListener | `travelportal-gitea-listener` |
| Source clone URL | `https://git.example.com/devops/travelportal-source.git` |
| GitOps clone URL | `https://git.example.com/devops/travelportal-gitops.git` |
| Webhook | Actual reachable CI EventListener HTTPS endpoint or restricted lab NodePort |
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

The EventListener/Trigger object names retain repository terminology. The names do not change EventListener functionality; the repository endpoint used by the binding is the customer source repository.

### 20.3 Verify the Operator-managed Tekton Triggers and Interceptors

Tekton Triggers and core Interceptors were installed by the `TektonConfig/config` reconciliation in Section 9. **Do not run** the previous upstream `infra.tekton.dev/.../triggers/release.yaml` or `interceptors.yaml` commands. Mixing unmanaged manifests with the VKS Operator can create ownership and lifecycle conflicts.

```bash
kubectl config use-context "$CI_VKS_CTX"
kubectl get tektonconfig config
kubectl get tektontrigger -A
kubectl get deployments,pods -n tekton-pipelines \
  | grep -E 'tekton-triggers|interceptor'
kubectl get crd | grep triggers.tekton.dev
```

Expected: Trigger controller, webhook and core interceptors are ready, and the EventListener/TriggerBinding/TriggerTemplate CRDs exist. Our November 2026 lab observed **Tekton Triggers v0.36.0** as part of the managed components; do not pin upstream Triggers v0.34.0 independently. Continue with Section 20.4 to create the application-specific Git webhook Secret and EventListener resources in `cicd`.


### 20.4 Create the Gitea webhook secret

Generate a fresh random secret using `openssl rand -hex 32`; store securely and configure the same value on the Git server and in `Secret/gitea-webhook-secret` key `secretToken` in `cicd`. Use [gitea-webhook-secret.yaml](manifest/tekton-catalyst/gitea-webhook-secret.yaml) as an example, not a place to commit the real token. Rotate any previously shared webhook secret.

### 20.5 EventListener ServiceAccount and RBAC

The EventListener runs with `serviceAccountName: gitea-trigger-sa`. It needs permission to read the Triggers resources in `cicd`, read the cluster-scoped Triggers resources (`clusterinterceptors`, `clustertriggerbindings`), and create PipelineRuns.

#### 20.5.1 Create ServiceAccount rolebinding and RBAC
The EventListener needs permission to create PipelineRuns.

Service Account: 
File `gitea-trigger-sa.yaml`:

YAML: [manifest/tekton-catalyst/gitea-trigger-sa.yaml](manifest/tekton-catalyst/gitea-trigger-sa.yaml)

| Important argument | Value |
|---|---|
| ServiceAccount | `gitea-trigger-sa` in `cicd` |

```bash
kubectl apply -f manifest/tekton-catalyst/gitea-trigger-sa.yaml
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
kubectl apply -f manifest/tekton-catalyst/eventlistener-gitea-rbac.yaml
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

#### 20.6.1 TriggerBinding

YAML: [travelportal-gitea-binding.yaml](manifest/tekton-catalyst/travelportal-gitea-binding.yaml). `REPO_URL` comes from `$(body.repository.clone_url)` (source repository), `REVISION` is `main`, and commit message/SHA are captured. The SHA is not used for checkout by the present Pipeline. Do not replace the binding expression with the GitOps URL.

```bash
kubectl apply -f manifest/tekton-catalyst/travelportal-gitea-binding.yaml
```

#### 20.6.2 TriggerTemplate

YAML: [travelportal-gitea-template.yaml](manifest/tekton-catalyst/travelportal-gitea-template.yaml). Edit generated PipelineRun parameters `MANIFEST_REPO_URL` and `IMAGE` directly. Keep `REPO_URL: $(tt.params.REPO_URL)` and `REVISION: $(tt.params.REVISION)`. Uses `tekton-pipeline-sa`, shared source PVC, temporary cache and registry/signing Secrets. One build at a time.

```bash
kubectl apply -f manifest/tekton-catalyst/travelportal-gitea-template.yaml
```

#### 20.6.3 EventListener

YAML: [travelportal-gitea-listener.yaml](manifest/tekton-catalyst/travelportal-gitea-listener.yaml). Edit CEL `body.repository.clone_url` comparison to exactly match the source repository URL in the actual webhook payload. The Git server must advertise a reachable trusted HTTPS clone URL. The filter requires main branch and the intended source repository. The manifest configures NodePort for lab connectivity; restrict access to the Git server and use approved HTTPS ingress for production.

```bash
kubectl apply -f manifest/tekton-catalyst/travelportal-gitea-listener.yaml
```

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
Service         → 8080:<assigned-node-port>/TCP
Endpoint        → <pod-ip>:8080
```
### 20.7 Expose the EventListener and validate reachability

The provided EventListener uses NodePort. Discover the assigned port rather than copying a lab IP. Restrict network access to the Git server; prefer approved TLS ingress for non-lab use.

```bash
kubectl get svc el-travelportal-gitea-listener -n cicd
kubectl get eventlistener travelportal-gitea-listener -n cicd
kubectl get nodes -o wide
```

Use the actual endpoint reachable from Gitea. A GET request is only a connectivity probe; only a valid authenticated push event can validate triggering. Ensure the webhook endpoint and the repository clone URL are not confused.

### 20.8 Add the webhook in the source repository

Open `travelportal-source` (the repository created in the README), Settings → Webhooks → Add Webhook. Choose the Gitea workflow compatible with the configured interceptor. Configure the actual EventListener endpoint, POST JSON push events for main, and the exact secret value from `gitea-webhook-secret` (not the Secret resource name). Save and inspect Recent Deliveries. Do not configure a CI webhook on `travelportal-gitops`.

### 20.9 Validate automatic runs

Wait for any manual build to finish. Use the existing local source checkout from the README or clone the actual source repository into a fresh directory. For example:

```bash
git clone https://git.example.com/devops/travelportal-source.git
cd travelportal-source
# Make a visible change to web/index.html or web/login.html.
git add web/index.html web/login.html
git commit -m "Validate automated TravelPortal build"
git push origin main
```

Check Gitea delivery status and the new PipelineRun. A 202 response is acceptance, not build success. Verify the pipeline completes successfully before making another change.

#### 20.9.1 Verify the GitOps update

Use your existing GitOps checkout (or clone your actual GitOps URL), pull the latest changes and inspect the commit. Example:

```bash
git clone https://git.example.com/devops/travelportal-gitops.git
cd travelportal-gitops
git log -1 --oneline
git show HEAD -- helm-charts/values.yaml
```

The successful update changes image repository/tag/digest if the digest differs. A no-op run may produce no new Git commit. Source is not modified by `update-values`.

## 21. Continuous Integration – End-to-End Validation

Verify the PipelineRun succeeded, the build engine matched the source, Harbor contains the digest, and the signature and SBOM attestation verify against that digest. See Section 19.1. Confirm the GitOps repository's `helm-charts/values.yaml` contains that immutable digest. The supplied sample uses Buildpacks by default. Verify one source push does not cause an unintended recursive build. This validates CI, not application delivery.

## Handoff to Continuous Delivery

- [ ] First manual PipelineRun (or authorized triggered run) succeeds.
- [ ] Harbor contains the image and security artifacts; signature and attestation verify.
- [ ] Customer GitOps repository contains a valid image digest and actual Gateway/hostname/pull Secret settings.
- [ ] Application cluster has Harbor pull access and trusted CA.
- [ ] Record PipelineRun, image digest and GitOps commit.

Continue to [Part 2 — Argo CD](./argocd_vks.md). Argo CD consumes the same GitOps clone URL configured as `MANIFEST_REPO_URL`. The application cluster is a separate destination and CI does not need its deployment credentials. Return to the [README end-to-end validation](./README.md#end-to-end-validation) after initial deployment.

## 22. Conclusion

This implementation provides a Kubernetes-native CI workflow on VKS using Tekton, BuildKit, Buildpacks, Syft, Cosign, and Harbor. The pipeline automatically selects BuildKit or Buildpacks based on the application source, generates an SBOM, signs the immutable image digest, and stores the resulting image and security artifacts in Harbor.

The architecture also separates the application source and internal CI/GitOps responsibilities across two repositories, providing a clear and controlled workflow for source management and deployment configuration.

Overall, the solution provides an automated, traceable, and security-focused CI process that can be operated in both connected and disconnected VKS environments, provided the required images, dependencies, credentials, and registry artifacts are available locally.
