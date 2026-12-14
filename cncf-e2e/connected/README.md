# CNCF Developer Stack on VMware Cloud Foundation — Connected

An integrated reference implementation of a CNCF-based developer platform on VMware Cloud Foundation (VCF) using vSphere Kubernetes Service (VKS). TravelPortal demonstrates the developer golden path from a source code change to an updated application HTTPS endpoint.

**Reference baseline:** VCF 9.1.1 / VKS 3.8, internet-connected deployment. Verify actual Supervisor, VKr, add-on and Supervisor Service compatibility before installation. The example hostnames and cluster names throughout these guides must be replaced with your environment's values. This is a reference implementation, not a production certification.


## Start here

| Step | Guide | Expected outcome |
|---|---|---|
| 0 | [Prerequisites](#prerequisites) | Supervisor, Harbor and two distinct VKS clusters ready |
| 1 | [Prepare Git Server](#prepare-git-server) | Gitea or an existing compatible Git server is available. |
| 2 | [Prepare the application Git repositories](#prepare-the-application-git-repositories) | Customer-owned source and GitOps repositories seeded from the samples |
| 3 | [Part 1 — Tekton CI](./tekton_ci_builpacks_buildkit_cosign.md) | First manual build, signing, Harbor publication and GitOps digest update; configure the source webhook |
| 4 | [Part 2 — Argo CD](./argocd_vks.md) | Argo CD installed or reused; separate application cluster registered and prepared; initial application deployed |
| 5 | [End-to-end validation](#end-to-end-validation) | Source push results in the expected deployed revision |

Tekton, Argo CD platform setup and application infrastructure preparation may proceed independently. The first application sync requires a valid published image digest committed to GitOps. If Tekton is installed, validate existing components before [pipeline configuration](./tekton_ci_builpacks_buildkit_cosign.md#16-tekton-pipeline-tasks). If Argo CD is installed, use its [implementation roadmap](./argocd_vks.md#implementation-roadmap).

## What you will build

A developer pushes TravelPortal source code. Tekton builds the application using Cloud Native Buildpacks (the provided sample has no Dockerfile) or BuildKit (if a compatible root Dockerfile is present), pushes the image to Harbor, generates an SBOM using Syft, signs and attests its immutable digest using Cosign, and updates GitOps Helm values. Supervisor-hosted Argo CD reads the GitOps repository and reconciles resources to a **separate application VKS cluster**. The application cluster pulls the artifact from Harbor. Istio/Gateway API, DNS and TLS expose the application.

## Solution architecture

<img width="1173" height="647" alt="cncf_developer_stack_on_vks" src="https://github.com/user-attachments/assets/c26b85c6-4e44-41c9-84b6-8375e9765bbe" />


CI and application Kubernetes namespaces are not vSphere Namespaces. The clusters may share a vSphere Namespace or use separate ones; the two workload clusters themselves must be distinct. DNS resolves the respective endpoints and is not in the application request path. Argo CD does not transfer images or invoke Tekton. **Git is the CI/CD integration boundary; Harbor is the artifact boundary.** Signing and attestation alone do not enforce admission policy. Independent clusters isolate build privileges and resource contention, but may share physical infrastructure and platform dependencies.

## Technology stack

| Component | Supervisor | CI VKS cluster | Application VKS cluster |
|---|---|---|---|
| VKS Service | Cluster lifecycle | Managed cluster | Managed cluster |
| Harbor | Registry | Push/read/sign | Pull |
| Argo CD Operator / instance | Installed | — | Registered destination |
| Tekton Operator, Pipelines, Triggers, Dashboard, Results, Chains | Add-on lifecycle | Installed | — |
| BuildKit / Buildpacks / Syft / Cosign | — | Tasks | — |
| Istio / Gateway API | — | Dashboard ingress | Application ingress |
| cert-manager / DNS | As needed for Argo CD | Dashboard | Application; manual or automated DNS |
| TravelPortal | — | Builds | Runtime |

## Prerequisites

- Operational Supervisor, two healthy distinct VKS clusters, suitable storage and network access. Use the provided `manifest/vks_cluster_file.yaml` only as a provisioning example: check ClusterClass, VKr, storage policies, CIDRs, VM classes and availability design; create two separate Cluster resources. Do not reuse lab topology blindly.
- VCF CLI and compatible kubectl; Git, Helm (for local chart inspection), curl and approved registry/signature tooling. See [kubectl version skew](https://kubernetes.io/releases/version-skew-policy/).
- Harbor Supervisor Service available and a project for the application, CI push/read access, runtime pull access. Use your application registry, not automatically the Supervisor system registry. See the [Supervisor Services catalog](https://vsphere-tmm.github.io/Supervisor-Services/).
- Git server reachable by CI and Argo CD; permission to create two empty repositories and a source push webhook. Gitea is the reference provider; other providers may require changes to webhook authentication and bindings.
- Approved TLS trust for Git and Harbor from every relevant consumer (including Task container images and application worker nodes). For this connected example, use CA-trusted HTTPS endpoints; private CA integration for all build/signing images must be validated separately. Network access to public build dependencies and task images or approved mirrors.
- DNS zone, certificate issuer and permissions for Dashboard/application/Argo CD hostnames. Lab-only privileged build namespace requires security review; do not copy it to the runtime cluster.
- Verify approved Argo CD Service version via [official setup references](./argocd_vks.md#argo-cd-setup-and-documentation).

### Provision VKS Clusters

This reference implementation requires two separate VKS clusters:

- **CI Cluster (`vks-ci`):** Hosts Tekton and the container build and signing workflows.
- **Application Cluster (`vks-app`):** Hosts the TravelPortal application deployed through Argo CD.

If the clusters are not already available, use the provided [VKS cluster definition](./manifest/vks_cluster_file.yaml) as a starting point.

Create two copies of the manifest and customize the cluster name, vSphere Namespace, Kubernetes version, ClusterClass, VM class, storage policy, networking and node sizing according to your environment.

Apply each customized manifest from its respective Supervisor namespace context.

Verify that both clusters are provisioned and their nodes are Ready before proceeding.

### Prepare Git Server

This reference implementation uses Gitea to host the application source
and GitOps repositories.

If a suitable Git server is not already available, follow the
[Gitea Installation on VKS](./gitea_installation_vks.md) guide.

Ensure the Git server is reachable from the CI VKS cluster, Argo CD
Supervisor Service and developer workstations. The Git server must
also be able to reach the Tekton EventListener for automated CI.

Once the Git server is available, proceed with preparing the
application source and GitOps repositories.

### Shared environment configuration

Record the following once; **edit the relevant manifests directly** as described in each guide. There is no configuration rendering step or new parameterization framework. The shell variables used for kubectl contexts below are conveniences for selecting the correct cluster, not YAML substitution.

| Setting | Example / actual value to record |
|---|---|
| CI vSphere Namespace and VCF context | `ci-ns`, `CI_SUP_CTX` |
| CI cluster and kubeconfig context | `vks-ci`, `CI_VKS_CTX` |
| Application vSphere Namespace and VCF context | `app-ns`, `APP_SUP_CTX` |
| Application cluster and kubeconfig context | `vks-app`, `APP_VKS_CTX` |
| Supervisor context for Argo CD | `SUP_CTX` |
| Argo CD namespace / instance | `argocd-instance-1` / `argocd-1` |
| Kubernetes namespaces | `cicd` (CI), `travelportal` (application) |
| Source Git clone URL | `https://git.example.com/devops/travelportal-source.git` |
| GitOps Git clone URL | `https://git.example.com/devops/travelportal-gitops.git` |
| Both branches | `main` (existing Pipeline shares REVISION) |
| GitOps chart and values | `helm-charts` / `helm-charts/values.yaml` |
| Harbor host / project | `harbor.example.com` / `cicd` |
| Harbor application image | `harbor.example.com/cicd/travelportal:latest` (no https:// prefix) |
| Buildpacks builder | `paketobuildpacks/builder-jammy-base` (existing example; verify version and Go/CGO compatibility) |
| CI StorageClasses | Actual CI source PVC and Tekton Results StorageClasses |
| Dashboard / Argo CD / app | `tekton.example.com`, `argocd.example.com`, `travelportal.example.com` |
| Gateway and TLS Secret | `travelportal-gateway`, `travelportal-tls-cert` in application namespace |
| Git webhook | Actual reachable CI EventListener endpoint |

All `example.com` names are illustrative. Both Git URLs must be actual clone URLs, not GitHub `/tree/` links. Confirm the two Kubernetes contexts map to different cluster identities before applying resources.

## Prepare the application Git repositories

The reference repository supplies the reusable pipeline manifests and two independent seed directories. The pipeline must not write to the reference repository. The customer creates and owns the two operational repositories.

| Seed directory | Suggested Git repository | Consumer |
|---|---|---|
| [samples/travelportal/source/](./samples/travelportal/source/) | `travelportal-source` | Tekton reads source; developer pushes changes |
| [samples/travelportal/gitops/](./samples/travelportal/gitops/) | `travelportal-gitops` | Tekton updates Helm values; Argo CD reads desired state |

### 1. Clone the reference implementation

Clone this repository using the clone URL shown by its Git host. Navigate to the `connected/` directory (where this README is located). Replace the example URL below with the actual reference repository clone URL.

```bash
git clone https://git.example.com/platform/cncf-developer-stack-on-vcf.git
cd cncf-developer-stack-on-vcf/connected
```

If already in a checkout, skip the clone. Run the rest of the reference manifest commands from `connected/`. If downloading a ZIP, extract it and navigate to `connected/`.

### 2. Create two empty Git repositories

In Gitea (or your approved Git server), create `travelportal-source` and `travelportal-gitops` under your organization. Use private repositories where appropriate, with `main` as the branch. Do not initialize with an additional README or license remotely. Copy the actual HTTPS clone URLs from the Git server. Use an approved workstation Git credential mechanism; do not embed credentials in URLs.

### 3. Populate the source repository

Run from `connected/`. Create fresh local directories outside the reference Git working tree. Adjust the clone URL and destination path for your environment. The example assumes `../..` is outside the reference checkout; otherwise choose another directory.

```bash
REFERENCE_DIR="$(pwd)"
mkdir -p ../../travelportal-source
cd ../../travelportal-source
# Confirm this directory is new/empty and not inside another repository.
cp -R "$REFERENCE_DIR/samples/travelportal/source/." .
git init -b main
git add .
git status
git commit -m "Initialize TravelPortal source"
git remote add origin https://git.example.com/devops/travelportal-source.git
git push -u origin main
```

The sample is Go-based, with no Dockerfile. Buildpacks is the initial path. Do not add a duplicate Helm chart to the source repository. The reference sample retains its upstream Go module path and license.

### 4. Populate the GitOps repository and customize the Helm chart

From the reference `connected/` directory:

```bash
cd "$REFERENCE_DIR"
mkdir -p ../../travelportal-gitops
cd ../../travelportal-gitops
cp -R "$REFERENCE_DIR/samples/travelportal/gitops/." .
```

Edit `helm-charts/values.yaml` directly before committing:

| Field | What to set |
|---|---|
| `image.repository` | Your Harbor hostname/project/travelportal, without tag or scheme |
| `image.tag` | `latest` (existing example) |
| `image.digest` | Leave `""` initially; CI writes the actual digest |
| `imagePullSecrets` | Name of runtime pull Secret; default `harbor-pull-secret` |
| `httpRoute.parentRefs[0].name` / `.namespace` | Actual Gateway name and application namespace |
| `httpRoute.hostnames` | Actual TravelPortal hostname |

Do not put an application password in `values.yaml`. The Deployment expects a separately created `travelportal-auth` Secret with key `todopassword` on the application cluster (see CD Section 12). The empty initial digest is intentionally not deployable. Wait for the first successful CI run before synchronization.

```bash
git init -b main
git add .
git status
git commit -m "Initialize TravelPortal GitOps configuration"
git remote add origin https://git.example.com/devops/travelportal-gitops.git
git push -u origin main
```

### 5. Verify repository access and chart structure

Replace the example URLs in the following commands. Use read/write access according to your role.

```bash
git ls-remote https://git.example.com/devops/travelportal-source.git refs/heads/main
git ls-remote https://git.example.com/devops/travelportal-gitops.git refs/heads/main
helm lint helm-charts
```

Run `helm lint` from the GitOps checkout; chart lint is not proof of a deployable image. Verify both branches exist, and check the repository root contains `go.mod` (source) or `helm-charts/Chart.yaml` (GitOps). Review staged files for credentials before pushing. The reference Tasks use a shared `repo-git-credentials` Secret with source read and GitOps read/write access; Argo CD uses separate GitOps read credentials. Use only source repository push webhooks; GitOps writes must not trigger another build.

### 6. Continue to CI

Return to the reference `connected/` directory (`cd "$REFERENCE_DIR"`). Proceed to [Part 1 — Tekton CI](./tekton_ci_builpacks_buildkit_cosign.md). The CI guide explicitly identifies the YAML fields that must be edited. Retain the existing parameter names `REPO_URL`, `MANIFEST_REPO_URL`, `IMAGE`, `REVISION` and `BUILDER_IMAGE`.

## Repository structure

```text
connected/
├── README.md
├── tekton_ci_builpacks_buildkit_cosign.md
├── argocd_vks.md
├── istio_gateway_cert_manager.md
├── modern_application_ci_cd_stack_vks.md
├── manifest/
│   ├── vks_cluster_file.yaml
│   ├── tekton-catalyst/
│   └── test-task/
└── samples/
    └── travelportal/
        ├── source/           # Go application seed
        └── gitops/
            └── helm-charts/ # Authoritative deployment chart
```

Supporting guides: [Application networking and TLS](./istio_gateway_cert_manager.md) (application cluster; use only infrastructure sections before deployment), [Modern applications architecture](./modern_application_ci_cd_stack_vks.md). The prior sample lab folders and unused duplicate charts are not part of the operational seeds.

## Connectivity requirements

| Source | Destination | Purpose |
|---|---|---|
| Git server | CI EventListener | Authenticated source push webhook |
| CI Tasks | Source repository | Clone |
| CI Tasks | GitOps repository | Clone and commit digest |
| CI Tasks | Harbor | Push/read/sign/attest |
| Argo CD repo-server | GitOps repository | Read/render |
| Argo CD application-controller | Application VKS API | Reconcile |
| Application nodes | Harbor | Pull image by digest |
| Platform engineer | Dashboard and Argo CD | Monitor/operate |
| Application user | Application gateway | HTTPS |

No direct CI-to-application-cluster deployment access is needed. This is not a complete VCF firewall specification.

## End-to-end validation

After the first manual CI run and initial CD synchronization, make a visible source change and push it. The current shared source PVC and mutable build tag require **one build at a time**. Wait for the previous PipelineRun to finish before pushing again or retrying; concurrent builds are outside this reference workflow.

- [ ] Confirm CI and application contexts are different clusters.
- [ ] Source webhook triggers exactly the intended CI PipelineRun.
- [ ] Build succeeds, Harbor contains the image, and signature and SBOM attestation verify for the published digest.
- [ ] GitOps repository receives the updated `helm-charts/values.yaml` commit; source repository is not modified by the update Task.
- [ ] Argo CD detects the GitOps revision and synchronizes to the application cluster (automated or authorized manual sync).
- [ ] Application Deployment uses the expected digest, Pods are ready, HTTPRoute/Gateway accepted and HTTPS endpoint works with trusted TLS.
- [ ] The source change is visible in TravelPortal; no unintended extra build is triggered by GitOps writes.

Capture source revision (the present pipeline builds the current branch head, not necessarily the triggering SHA), PipelineRun, image digest, GitOps revision, Argo CD synced revision and endpoint. See [CI handoff](./tekton_ci_builpacks_buildkit_cosign.md#handoff-to-continuous-delivery) and [CD verification](./argocd_vks.md#13-create-and-validate-the-argo-cd-application).

## Vision: From infrastructure to application

The goal of this initiative is to evolve VMware Cloud Foundation (VCF) from a pure infrastructure and Kubernetes-as-a-Service (K8s-aaS) offering into a comprehensive, developer-centric platform.
We aim to provide a "Golden Path" for developers—specifically targeting mid-market and enterprise customers who seek the productivity of a Public Cloud PaaS or Black-box solution like RedHat OpenShift within their own private data centers.

Our strategy focuses on stitching together disparate WCP and CNCF services into a "batteries-included" experience. By leveraging Kubernetes-native components and shared Custom Resource Definitions (CRDs), we ensure the stack is opinionated enough to provide immediate value but flexible enough to allow component swapping as the ecosystem evolves.

Currently, VCF sits at the SRE/DevOps level of the "service layer-cake". To compete effectively with Red Hat OpenShift (OCP) and hyperscaler offerings like AWS App Runner, we must move up the stack.

The desired developer experience is defined by a simple contract:
1. Developer Action: Push code to a platform endpoint (e.g., vcf app create).
2. Platform Outcome: The developer receives a production-ready URL with HTTPS enabled out-of-the-box.
3. How this is achieved—container builds, health checks, and geo-distribution—remains a "black box" managed by the platform, providing us the freedom to iterate on implementation details.

The `vcf app create` contract above is a future vision, not an implemented command in this repository. This reference implementation demonstrates the Git-push-to-URL path after platform onboarding.

## Proposed CNCF opinionated stack and selection criteria

We have curated a selection of CNCF-native tools to form the backbone of this platform. These choices align with modern DevOps practices and avoid the "plugin hell" of legacy CI/CD systems.

### Selection criteria for OSS tools
1. Commercial Support: Must have a robust commercial vendor backing the CNCF project to ensure long-term stability.
2. Licensing: Must be distributed under non-restrictive, business-friendly open source licenses (e.g., MIT, Apache 2.0); GPL-licensed software is excluded.
3. Integration: Must integrate with platform lifecycle using VKS add-ons or Supervisor Services where appropriate; build and signing tools execute as Tekton Tasks. This is a design criterion, not a support claim.
