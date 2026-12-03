# Argo CD on VKS — VMware Argo CD Supervisor Service

**Target platform:** VMware Cloud Foundation (VCF) 9.1.1 · VKS 3.8 lab workflow · internet-connected deployment  
**Deployment model:** VMware/Broadcom-managed Argo CD **Supervisor Service** (not upstream Argo CD installed in a VKS workload cluster)  
**Scope:** New installation, service/application version updates, VKS registration, TLS, and TravelPortal GitOps integration

## 1. Overview

The VMware Argo CD Supervisor Service installs an Argo CD Operator **on the Supervisor**. A platform team creates an `ArgoCD` custom resource in a **vSphere Namespace**; the Operator installs and manages the Argo CD instance there. That instance reconciles applications in registered **VKS workload clusters** and can also manage Supervisor resources where explicitly permitted.

The Service, Argo CD instance package, and VKS Service have **different version numbers and independent lifecycles**. Tekton's VKS add-on installation is not the installation method for the Argo CD Supervisor Service.

### 1.1 Ownership

| Role | Responsibilities |
|---|---|
| VI / Supervisor administrator | Supervisor availability, Software Depot, service compatibility, register/install/upgrade the Supervisor Service, namespace policies |
| Platform / GitOps administrator | Argo CD custom resource, TLS/identity, repository credentials, target cluster registration, AppProjects and Applications |
| DevOps / application team | Application source, Tekton CI, Harbor artifacts, GitOps manifests, delivery verification |

## 2. Versions and compatibility

| Component | Version |
|---|---|
| VCF | **9.1.1** target |
| Supervisor | **9.1.x** target; verify actual running release |
| VKS Service | **3.8** for the related Tekton add-on lab; verify the service and target VKr independently |
| Argo CD Supervisor Service |  **1.3.0 candidate** listed for VCF 9.1.1; verify compatibility and artifact in the authorized depot. **1.2.0** is also documented in public release notes |
| Argo CD instance package (`spec.version`) |  **`3.5.3+vmware.1-vks.1`**, observed in the November 19 project deployment; verify it is advertised by this Operator |
| Argo CD CLI |  **Use `vcf argocd` plugin** bundled with Argo CD Supervisor Service 1.2+ and available through VCF CLI. Separate `argocd` binary installation is optional, not required. |
| Harbor |  Use existing approved registry; verify available version |
| cert-manager | Prior runbook omitted platform scope | **Supervisor-side** cert-manager for the Argo CD instance (not the separate VKS/Tekton add-on) |

**Three mandatory checks:**

1. [Broadcom Interoperability Matrix](https://interopmatrix.broadcom.com/) — Supervisor 9.1.x ↔ Argo CD Supervisor Service release.
2. Supervisor Service registration screen/Software Depot — selected 1.3.0 (or environment-approved) artifact is actually available.
3. `kubectl get argocdversion argocd-supported-versions -o yaml` — the intended **Argo CD instance package** is supported by the *installed* Operator.


## 3. Architecture

```text
Developer source repository (Gitea / GitHub)
            |
            | git push / webhook
            v
VKS cluster: Tekton CI --> BuildKit / Buildpacks --> Harbor image + Cosign/SBOM
            |
            | commit immutable image digest
            v
GitOps repository (Helm chart / values.yaml)
            |
            | poll / optional webhook
            v
VCF 9.1.1 Supervisor
  +-- Argo CD Supervisor Service (Operator / service lifecycle)
  |     |
  |     +-- vSphere Namespace: argocd-instance-1
  |             +-- ArgoCD/argocd-1
  |             +-- argocd-server / repo-server / application-controller
  |             +-- optional applicationSet and notifications components
  |             +-- Service: argocd-server (LoadBalancer or approved ingress)
  |                    |
  |                    +-- registered VKS destination (ManagedEntity preferred)
  +-- vSphere Namespace: ns01
        +-- Cluster/vks01 --> VKS workload cluster
                            +-- namespace: travelportal
                            +-- Deployment, Service, Gateway/HTTPRoute
```

**Control-plane distinction:** `ArgoCD/argocd-1` and `ManagedEntity` are **Supervisor resources**. Application Deployments, Services, and Gateway API objects for TravelPortal are **VKS workload-cluster resources**. Use the correct kubeconfig context for each.

## 4. Prerequisites

- VCF 9.1.1 Supervisor is healthy; the vSphere Namespace `argocd-instance-1` exists, with network, storage policy, quotas and identity assignments.
- An administrator can register and install Supervisor Services, and has appropriate namespace permissions.
- VCF Software Depot/system registry delivers Supervisor Service artifacts in **online VCF 9.1.x**. For an air-gapped deployment, use the published offline workflow and its **legacy/air-gapped** service manifest; do not substitute a public upstream Argo CD manifest.
- Reachability: workstation → Supervisor API and Argo CD UI; Argo CD → internal Git; Argo CD → VKS API; VKS → Harbor.
- A reachable approved GitOps repository and appropriate read credentials are available.
- The VKS cluster and its target application namespace are provisioned. The Argo CD namespace and VKS application namespace are separate.
- For automated HTTPS certificates: **Supervisor-side** cert-manager, an Issuer or ClusterIssuer, and functional DNS-01 credentials. Let's Encrypt requires a publicly delegated DNS zone even if the gateway VIP is private. A `.local` name is not eligible for a public Let's Encrypt certificate.

### 4.1 Identify contexts and service state

```bash
vcf version
vcf context list
vcf context use <SUPERVISOR_CONTEXT>
kubectl config current-context
kubectl cluster-info
kubectl get ns argocd-instance-1
kubectl get argocd -A
kubectl get packageinstall -A | grep -i argocd || true
kubectl get argocdversion -o yaml  # supported after a newer operator is installed
```

Keep the Supervisor and VKS context names explicitly recorded:

```bash
export SUP_CTX='<SUPERVISOR_CONTEXT>'
export ARGO_NS='argocd-instance-1'
export ARGO_NAME='argocd-1'
export VKS_CTX='<VKS_WORKLOAD_CONTEXT>'
export VKS_CLUSTER='<VKS_CLUSTER_NAME>'     # e.g., vks01
export VKS_SUP_NS='<VSPHERE_NAMESPACE>'    # e.g., ns01
```

## 5. Install or upgrade the Argo CD Supervisor Service

**This is a vCenter/Supervisor Service operation, not `vcf addon install` and not `kubectl apply` of upstream Argo CD.**

### 5.1 Select the correct service artifact

1. Open [Broadcom Support Portal](https://support.broadcom.com/) → **My Downloads** → **vSphere Supervisor Services** → **ArgoCD Service**.
2. Find the approved release (for this updated target, evaluate **1.3.0**), check release notes and the [Interoperability Matrix](https://interopmatrix.broadcom.com/).
3. For an **online VCF 9.1.1** deployment using VCF Software Depot, use the **standard/depot-compatible** service definition. Do **not** automatically reuse the old `supervisor-service-argocd-legacy-1.1.0-25100889.yml`.
4. For an air-gapped/legacy deployment use the matching **legacy/offline** artifact and official image relocation procedure. Retain signing metadata when relocating artifacts.
5. If the release has accompanying `values.yaml`, review the version-specific settings and supply those values through the supported service installation/upgrade workflow.

> Artifact availability is not proof of compatibility. If 1.3.0 is not supported/available for the specific Supervisor, stop at the latest **approved** service release (e.g., 1.2.0) and choose an instance package actually supported by that release.

### 5.2 Fresh installation using vSphere Client

1. **vSphere Client → Supervisor Management → Services → Add New Service**.
2. Upload the **selected version's** service YAML, unless that service version is already registered.
3. Select the registered ArgoCD Service → **Actions → Manage Service → Install on Supervisors**.
4. Select the target Supervisor; review compatibility pre-checks and service settings.
5. Finish and verify the service reports **Configured/Installed** in the vSphere Client.
6. In the **Supervisor context**, verify the related PackageInstall is reconciled and that the Argo CD CRD exists:

```bash
vcf context use "$SUP_CTX"
kubectl get packageinstall -A | grep -i argocd
kubectl get crd | grep -E 'argocds.argocd-service|managedentities.argocd-service|argocdversions.argocd-service'
kubectl explain argocd.spec
kubectl get argocdversion argocd-supported-versions -o yaml
```

If the CRD or package is not ready, check the relevant Supervisor Service namespace, PackageInstall details/events, repository access and approved image signatures. Do not create an `ArgoCD` instance yet.


## 6. Prepare the vSphere Namespace

In the vSphere Client, **Supervisor Management → Namespaces → New Namespace**, choose the Supervisor and create **`argocd-instance-1`** (or inspect and reuse it if already present). Configure the appropriate network, CPU/memory quota, permissions, and the storage policy (the earlier lab used `lab-gold-storage-policy`). The old README's VM class and content library requirements must be checked against the actual **Argo CD Supervisor Service** implementation; do not assume a VM class is mandatory merely because a VKS cluster uses one.

```bash
vcf context use "$SUP_CTX"
kubectl get ns argocd-instance-1
kubectl auth can-i create argocds.argocd-service.vsphere.vmware.com -n argocd-instance-1
kubectl get storageclass
```

## 7. Deploy or upgrade the Argo CD instance

### 7.1 Discover the actual supported instance packages

```bash
vcf context use "$SUP_CTX"
kubectl get argocdversion argocd-supported-versions -o yaml
kubectl get packages -A | grep -i argocd
kubectl explain argocd.spec.version
kubectl explain argocd.spec.server.tlsCert.secretRef
```

Use **`3.5.3+vmware.1-vks.1` only if it appears** in the supported versions offered by your installed Operator. It was observed in a November 19 project lab, but a new Supervisor may advertise a different version set.

### 7.2 Fresh instance manifest: `argocd-instance.yaml`

```yaml
apiVersion: argocd-service.vsphere.vmware.com/v1alpha1
kind: ArgoCD
metadata:
  name: argocd-1
  namespace: argocd-instance-1
spec:
  version: 3.5.3+vmware.1-vks.1
  enableLoadBalancer: true
  serverSideDiff: true
  # Set 'url' to your actual approved HTTPS hostname if configured:
  # url: https://argocd.k8slabs.com
  # Enable only if using notifications (previous project lab did):
  # notification:
  #   enabled: true
```

```bash
vcf context use "$SUP_CTX"
kubectl apply --dry-run=server -f argocd-instance.yaml
kubectl apply -f argocd-instance.yaml
kubectl get argocd argocd-1 -n argocd-instance-1 -o wide
kubectl describe argocd argocd-1 -n argocd-instance-1
kubectl get pods,svc,deploy,statefulsets -n argocd-instance-1
```

Expected: ArgoCD reaches the Ready/healthy condition; controller, repo-server, server and compatible cache components become ready; `argocd-server` has a LoadBalancer IP (when enabled). If ApplicationSet or Notifications are explicitly enabled, verify their deployments too. Never copy an IP from old lab screenshots as the expected IP.

### 7.3 Existing instance: application-version update

**Do not recreate or delete `ArgoCD/argocd-1`.** After confirming the Operator's supported versions and its documented upgrade path, edit the *source-controlled* `argocd-instance.yaml` to the **next supported** version, then apply it. Only use 3.5.3 as the desired version if the transition is supported.

```bash
vcf context use "$SUP_CTX"
kubectl get argocd argocd-1 -n argocd-instance-1 -o jsonpath='{.spec.version}{"\n"}'
kubectl get argocdversion argocd-supported-versions -o yaml
# Review/edit argocd-instance.yaml as an authorized change, then:
kubectl diff -f argocd-instance.yaml
kubectl apply -f argocd-instance.yaml
kubectl get argocd argocd-1 -n argocd-instance-1 -w
```

After reconciliation, verify previous AppProjects, repositories, Applications, registered clusters, SSO configuration, and Notifications are still intact. For downgrades/rollbacks, follow Broadcom's supported procedure; changing `spec.version` backward is **not** an assumed safe rollback.

## 8. HTTPS and DNS for the Argo CD UI

This procedure concerns **the Supervisor namespace `argocd-instance-1`**. Cert-manager installed as a VKS add-on for Tekton is **not** automatically usable on Supervisor.

### 8.1 Verify existing certificate and issuer first

```bash
vcf context use "$SUP_CTX"
kubectl get issuers,certificates -n "$ARGO_NS"
kubectl get clusterissuers
kubectl get secret argocd-tls-secret -n "$ARGO_NS"
```

If the certificate already exists and is valid, reuse it. If not, create a Cloudflare token Secret through your approved secret-management workflow, then create an `Issuer` and `Certificate` in `argocd-instance-1` **only when Supervisor-side cert-manager is installed**.

Example `argocd-issuer-certificate.yaml` (Secret `cloudflare-api-token-secret-argocd` must already exist in the same namespace):

```yaml
apiVersion: cert-manager.io/v1
kind: Issuer
metadata:
  name: letsencrypt-cloudflare
  namespace: argocd-instance-1
spec:
  acme:
    email: CHANGE_ME@EXAMPLE.COM
    server: https://acme-v02.api.letsencrypt.org/directory
    privateKeySecretRef:
      name: letsencrypt-cloudflare-account-key
    solvers:
      - dns01:
          cloudflare:
            apiTokenSecretRef:
              name: cloudflare-api-token-secret-argocd
              key: api-token
---
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: argocd-cloudflare-cert
  namespace: argocd-instance-1
spec:
  secretName: argocd-tls-secret
  issuerRef:
    name: letsencrypt-cloudflare
    kind: Issuer
  dnsNames:
    - argocd.k8slabs.com
```

Replace the example email/hostname; control a publicly delegated DNS zone for DNS-01. Do **not** commit tokens or private keys to Git.

```bash
kubectl apply --dry-run=server -f argocd-issuer-certificate.yaml
kubectl apply -f argocd-issuer-certificate.yaml
kubectl get issuer,certificate -n "$ARGO_NS"
kubectl describe certificate argocd-cloudflare-cert -n "$ARGO_NS"
kubectl get certificaterequests,orders,challenges -n "$ARGO_NS"
kubectl get secret argocd-tls-secret -n "$ARGO_NS"
```

**Previous lab troubleshooting:** Supervisor-side cert-manager encountered DNS-01 recursive resolution/timeouts (distinct from the VKS Tekton cert-manager configuration). Diagnose `Certificate` → `Order` → `Challenge`, DNS delegation and accessible DNS servers. Do not patch a VMware-managed Supervisor controller without change approval. For initial GitOps validation you can first use the Argo CD Operator-generated self-signed certificate or a pre-approved internal certificate, then implement trusted public TLS.

### 8.2 Configure TLS using a Secret reference (preferred over inline key)

The older README copied Base64 `tls.crt` and `tls.key` into `ArgoCD.spec.server.tlsCert`. The latest Broadcom API **deprecates** those inline fields in favor of `secretRef`.

After the TLS Secret is Ready, modify `argocd-instance.yaml` without changing the other desired settings:

```yaml
apiVersion: argocd-service.vsphere.vmware.com/v1alpha1
kind: ArgoCD
metadata:
  name: argocd-1
  namespace: argocd-instance-1
spec:
  version: 3.5.3+vmware.1-vks.1
  enableLoadBalancer: true
  serverSideDiff: true
  url: https://argocd.k8slabs.com
  server:
    tlsCert:
      secretRef:
        name: argocd-tls-secret
        namespace: argocd-instance-1
  notification:
    enabled: true  # keep only if notifications are required and already configured
```

Validate `tlsCert.secretRef` against the **installed** CRD and use the example only if the target package/version and certificate are actually ready:

```bash
kubectl explain argocd.spec.server.tlsCert.secretRef
kubectl apply --dry-run=server -f argocd-instance.yaml
kubectl apply -f argocd-instance.yaml
kubectl get svc argocd-server -n "$ARGO_NS"
curl -Iv https://argocd.k8slabs.com/
```

The old example `argocd.apps.company.local` is an **internal-only example**, not a viable name for publicly trusted Let's Encrypt issuance. Ensure the DNS record resolves to your assigned ingress/LB address and the certificate covers that hostname. Protect the UI behind approved authentication and network controls.

### 8.3 Admin credentials

```bash
kubectl get secret argocd-initial-admin-secret -n "$ARGO_NS" \
  -o jsonpath='{.data.password}' | base64 --decode
```

Use this only at the administrator's terminal; avoid recording the password in logs or screenshots. Configure enterprise SSO/OIDC and least-privilege RBAC for production.

## 9. Use the Argo CD plugin in VCF CLI (no standalone CLI installation required)

**Argo CD Supervisor Service 1.2.0 and later** bundles the upstream Argo CD CLI as a VCF CLI plugin. **Do not download or install the old VMware-customized `argocd` binary for the standard 1.2+ workflow.** The standalone binary is optional if there is an explicit operational need; it is not a prerequisite. The old 1.1.0 runbook used `argocd-cli-linux-amd64-v3.0.19-vcf.gz` and is a legacy procedure.

Ensure VCF CLI is installed and the correct Argo CD instance/namespace context is active. In VCF CLI 9.1.x, plugin discovery/synchronization occurs on `vcf context use` against a properly configured Supervisor/system Harbor plugin inventory. The exact context name and availability must be confirmed in your environment.

```bash
vcf version
vcf context list
vcf context use '<ARGOCD_INSTANCE_NAMESPACE_CONTEXT>'
vcf plugin list
vcf argocd --help
```

For a Supervisor-managed instance in `argocd-instance-1`, select the **namespace-scoped context displayed by `vcf context list`**; don't assume the VKS workload-cluster context provides the same Argo CD plugin settings.

If `vcf argocd` is unavailable, check the plugin inventory and synchronization before manually downloading a standalone CLI:

```bash
vcf plugin search
vcf plugin list
# Only if argocd is listed as an available standalone plugin and has not synced:
vcf plugin install argocd
```

Use the plugin for normal Argo CD management. Authenticate with local credentials in a lab or SSO when configured and authorized:

```bash
vcf argocd login argocd.k8slabs.com --username admin
# Or if SSO is configured and supported in your environment:
# vcf argocd login argocd.k8slabs.com --sso
vcf argocd cluster list
vcf argocd repo list
vcf argocd app list
```

**Important:** Argo CD CLI access is not required merely to install the Supervisor Service or create an `ArgoCD` custom resource. Those are managed through the vSphere Client, the Supervisor Kubernetes API, and the Argo CD Operator. The plugin is a convenient supported client for subsequent Argo CD management and verification. A declarative `ManagedEntity` can register VKS destinations without using the imperative `cluster add` command.

Official reference: [Argo CD Supervisor Service 1.2.0 release notes — Upstream ArgoCD CLI as VCF Plugin](https://vsphere-tmm.github.io/Supervisor-Services/argocd-service/release-notes-v1.2.0.html).

## 10. Register VKS destinations — choose one method

**Preferred on Argo CD Supervisor Service 1.2+**: declarative `ManagedEntity`, which the Operator uses to manage destination registration. **Legacy method:** the imperative `vcf argocd cluster add` CLI (or older standalone `argocd`). Use **one method per target** to avoid duplicate registrations and credential conflicts.

### 10.1 Declarative `ManagedEntity` (preferred for new installations)

First identify the VKS `Cluster` object in the **Supervisor**:

```bash
vcf context use "$SUP_CTX"
kubectl get cluster -A
kubectl get crd managedentities.argocd-service.vsphere.vmware.com
kubectl explain managedentity.spec --recursive
```

Example for the recent lab where VKS `vks01` is in Supervisor vSphere Namespace `ns01`, with `ManagedEntity` living in the Argo CD instance namespace:

`managedentity-vks01.yaml`:

```yaml
apiVersion: argocd-service.vsphere.vmware.com/v1alpha1
kind: ManagedEntity
metadata:
  name: vks01
  namespace: argocd-instance-1
spec:
  targetRef:
    apiGroup: cluster.x-k8s.io
    kind: Cluster
    name: vks01
    namespace: ns01
  # Empty namespaces grants access to all VKS namespaces. Scope this
  # in production where workload onboarding and RBAC permit:
  namespaces:
    - travelportal
```

```bash
kubectl apply --dry-run=server -f managedentity-vks01.yaml
kubectl apply -f managedentity-vks01.yaml
kubectl get managedentity -n argocd-instance-1
kubectl describe managedentity vks01 -n argocd-instance-1
vcf argocd cluster list
```

Expected: the ManagedEntity reaches **Ready**, creates a managed destination configuration and the VKS cluster is visible as a destination in Argo CD. Confirm the target and namespace RBAC before use. If your exact Operator requires additional RBAC/`ManagedEntity` configuration, refer to its installed CRD and release-specific documentation; **do not silently fall back to cluster-admin**.

For *Supervisor Namespace* management (provisioning CAPI `Cluster` objects), a different `ManagedEntity` targets `kind: Namespace` and uses an **in-cluster API destination**. Do not confuse that with registering the guest VKS cluster for deploying TravelPortal.

### 10.2 Legacy: register imperatively using the VCF Argo CD plugin

For an existing environment that uses the old process:

```bash
kubectl --kubeconfig ~/.kube/config config get-contexts
kubectl --context "$VKS_CTX" get nodes
vcf argocd login argocd.k8slabs.com --username admin
vcf argocd cluster add "$VKS_CTX" \
  --kubeconfig ~/.kube/config \
  --server argocd.k8slabs.com
vcf argocd cluster list
```

`vcf argocd cluster add` may create cluster-scoped `argocd-manager` RBAC/ServiceAccount privileges. Review exactly what it creates; prefer scoped credentials where supported. `Unknown` status in `vcf argocd cluster list` is **not evidence of healthy registration**—check reachability from the Argo CD controller to the VKS API, CA trust, token validity and permissions.

## 11. Connect the GitOps repository

This remains **continuous delivery**; Tekton is responsible for image build, SBOM/signing and updating the GitOps revision.

```bash
vcf argocd repo list
# Example only: supply the actual approved GitOps repository and credentials
vcf argocd repo add 'https://gitea.lab12.k8slabs.com/admin/k8s-manifests-lab11.git' \
  --username '<GIT_USERNAME>' \
  --password '<GIT_ACCESS_TOKEN>'
vcf argocd repo list
```

Do not put tokens in the repository or plaintext runbooks; use an approved secret-management mechanism and rotate lab tokens used in screenshots/logs. The repository must be reachable from the **Supervisor-resident Argo CD repo-server**.

## 12. Prepare the TravelPortal VKS workload

**Switch to the target VKS workload cluster** for all commands in this section:

```bash
kubectl config use-context "$VKS_CTX"
kubectl get ns travelportal || kubectl create ns travelportal
kubectl get gatewayclass
kubectl get storageclass
kubectl get pods -n travelportal
```

Confirm the workload cluster has the required cert-manager, Gateway API controller (Istio, Contour, or the environment-approved option), networking and registry trust. These **VKS add-ons** are independent of the **Argo CD Supervisor Service**. Before applying app manifests:

- Certificate/Issuer settings must reference the actual workload-cluster cert-manager instance and its Secret namespace.
- Gateway `gatewayClassName` must match the **available** GatewayClass; the previous README assumed `istio`.
- The `HTTPRoute.spec.parentRefs` must target the correct Gateway name and namespace; the old runbook used `travelportal-gateway` in `travelportal-lab11`.
- Don't label the entire `travelportal` namespace `pod-security.kubernetes.io/enforce=privileged` by default. First fix the workload to pass baseline/restricted admission; document exceptions where justified.

### 12.1 Example VKS Gateway (only if `GatewayClass/istio` is installed)

```yaml
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata:
  name: travelportal-gateway
  namespace: travelportal
spec:
  gatewayClassName: istio
  listeners:
    - name: https
      port: 443
      protocol: HTTPS
      hostname: travelportal.example.com
      tls:
        mode: Terminate
        certificateRefs:
          - kind: Secret
            name: travelportal-tls-cert
      allowedRoutes:
        namespaces:
          from: Same
```

A corresponding `Certificate/travelportal-tls` must issue `travelportal-tls-cert` in the **VKS workload namespace**, and the Helm-generated `HTTPRoute` must reference this Gateway with the same hostname. Do not install another Gateway if one already exists and is healthy.

## 13. Create and validate the Argo CD Application

The Application below is an **example**. Obtain the real repository path, revision and `destination.server` from the registered cluster; do not reuse the previous lab's VKS API IP.

### 13.1 UI workflow

1. Open `https://argocd.k8slabs.com` (or your actual hostname), log in and choose **Applications → NEW APP**.
2. Name `travelportal`; select an appropriate **AppProject** (use `default` only for a lab).
3. Source: approved GitOps repository, `main`, the `helm-charts` directory (or correct path).
4. Destination: **registered VKS cluster**, namespace `travelportal`.
5. Select manual or automated synchronization according to the environment's change-control policy.
6. Confirm `Synced` and `Healthy`; validate Deployment, Service, Gateway/HTTPRoute, correct image digest and application response in the **VKS context**.

### 13.2 CLI verification

```bash
vcf argocd cluster list
vcf argocd repo list
vcf argocd app list
vcf argocd app get travelportal
vcf argocd app diff travelportal
vcf argocd app sync travelportal    # only when authorized for this environment
vcf argocd app wait travelportal --health --sync

kubectl config use-context "$VKS_CTX"
kubectl get deployments,pods,services -n travelportal
kubectl get gateway,httproute -n travelportal
```

## Official references and verification sources

1. [Broadcom Argo CD Service API — current custom-resource schema](https://developer.broadcom.com/xapis/argocd-service-api/latest/api-docs.html) (for `ArgoCD`, `ArgoCDVersion`, `ManagedEntity`, TLS Secret reference and Notifications).
2. [vSphere Supervisor Services catalog / installation](https://vsphere-tmm.github.io/Supervisor-Services/) (service download, versioned/legacy YAML guidance and compatibility gate).
3. [ArgoCD Supervisor Service 1.2.0 release notes](https://vsphere-tmm.github.io/Supervisor-Services/argocd-service/release-notes-v1.2.0.html) (Supported bridge-version behavior, ManagedEntity and internal Supervisor connectivity).
4. [Broadcom Support Portal](https://support.broadcom.com/) (approved service YAML, release notes and VCF CLI/plugin bundles; entitlements may be required).
5. [Broadcom Interoperability Matrix](https://interopmatrix.broadcom.com/) (verify selected Supervisor Service release compatibility with actual Supervisor version).
