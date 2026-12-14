# Install Gitea on VKS — Internet-Connected Environment

[Home](./README.md)

Gitea is the reference Git provider for this CI/CD stack. If a suitable Git server is already available, skip installation and proceed to repository preparation in the main README. Alternative providers may require changes to the Tekton webhook integration.

This guide uses the public Gitea Helm chart (12.7.0, Gitea 1.27.0, as in the original runbook). Verify approved chart and image versions before use. This is a reference lab installation, not a production availability or security design.

## 1. Prerequisites

- A healthy VKS cluster with a default StorageClass or an approved storage class, `kubectl` access and Helm 3.
- Internet access to the chart repository and container registries, including from the VKS nodes for image pulls.
- A stable HTTPS hostname reachable by developers, Tekton and the Supervisor-hosted Argo CD repo-server. Gitea must be able to reach the Tekton EventListener for automated CI.
- For Istio exposure, an operational Gateway API controller, cert-manager and a ready issuer on the cluster hosting Gitea. Follow the applicable networking and TLS steps in [Istio Gateway and cert-manager](./istio_gateway_cert_manager.md), using the correct cluster context.

Gitea can run on an existing shared-services cluster or on the CI VKS cluster for a lab. It is not required to run on the application cluster.

```bash
export GITEA_CTX='<GITEA_VKS_KUBECONFIG_CONTEXT>'
export GITEA_CHART_VERSION='12.7.0'
kubectl --context "$GITEA_CTX" get nodes
kubectl --context "$GITEA_CTX" get storageclass
helm version
```

## 2. Prepare Helm configuration

```bash
helm repo add gitea-charts https://dl.gitea.com/charts/
helm repo update
helm show chart gitea-charts/gitea --version "$GITEA_CHART_VERSION"
helm show values gitea-charts/gitea --version "$GITEA_CHART_VERSION" > gitea-default-values.yaml
kubectl --context "$GITEA_CTX" create namespace gitea --dry-run=client -o yaml | \
  kubectl --context "$GITEA_CTX" apply -f -
```

Create a Secret named `gitea-admin-secret` in namespace `gitea` using your approved secret-management mechanism. The 12.7.0 chart expects keys `username` and `password`. Use a unique strong password and a non-reserved username (for example, `gitea_admin`). Do not commit credentials or generated Secret manifests.

Create `gitea-values.yaml` and replace the example hostname and storage class:

```yaml
service:
  http:
    type: ClusterIP

global:
  storageClass: <STORAGE_CLASS>

persistence:
  enabled: true
  size: 20Gi

gitea:
  admin:
    existingSecret: gitea-admin-secret
    email: operator@example.com
    passwordMode: initialOnlyRequireReset
  config:
    server:
      DOMAIN: git.example.com
      ROOT_URL: https://git.example.com/
    service:
      DISABLE_REGISTRATION: true
```

This example retains the chart's default PostgreSQL HA and Valkey Cluster dependencies, as in the air-gap runbook. Review their storage, capacity and credentials in the exported chart values, including any PostgreSQL, repmgr, Pgpool and Valkey authentication defaults. Supply unique credentials via supported Secret references or a protected local override file (`gitea-private-values.yaml`) outside source control. Do not deploy with published default passwords. The private override file must exist before using the commands below; use an empty YAML mapping (`{}`) only if all required credential overrides are already securely configured through other supported means.

If the Tekton EventListener uses a private address, configure `gitea.config.security.ALLOWED_HOST_LIST` with the specific approved destination hostname/IP (and any other required destinations) for the deployed Gitea version. Do not allow all hosts or broadly allow the entire private network. Leave the final webhook configuration and delivery test to the Tekton guide.

## 3. Install Gitea

Render the chart for review first, checking referenced images, storage, Service configuration and Pod Security compatibility. Rendered output can contain credentials; protect it and do not commit it.

```bash
helm template gitea gitea-charts/gitea \
  --version "$GITEA_CHART_VERSION" --namespace gitea \
  -f gitea-values.yaml -f gitea-private-values.yaml
```

Install using the public chart:

```bash
helm upgrade --install gitea gitea-charts/gitea \
  --version "$GITEA_CHART_VERSION" \
  --kube-context "$GITEA_CTX" --namespace gitea \
  -f gitea-values.yaml -f gitea-private-values.yaml \
  --wait --timeout 15m
```

No Harbor image relocation, local chart archive, OpenBao or blanket privileged namespace label is required for this connected installation. If Pod Security Admission rejects a rendered workload, review the specific requirements and use approved least-privilege remediation.

## 4. Expose Gitea over HTTPS

Use an existing approved HTTPS ingress or follow the [Istio Gateway and cert-manager guide](./istio_gateway_cert_manager.md) to prepare a Gateway, Certificate and HTTPRoute on the Gitea hosting cluster. Do not apply the sample application's Deployment or Service from that guide. Use these Gitea-specific settings:

| Resource | Configuration |
|---|---|
| Namespace | `gitea` |
| Certificate | `git.example.com` (replace), approved issuer, Secret `gitea-tls-cert` |
| Gateway | `gitea-gateway`, available GatewayClass (e.g. `istio`), HTTPS port 443, TLS termination using `gitea-tls-cert` |
| HTTPRoute | `gitea-httproute`, hostname matching `ROOT_URL`, parent `gitea-gateway`, backend `gitea-http:3000` (confirm actual Service name and port) |
| DNS | Record pointing to the Gateway endpoint; use manual DNS or existing ExternalDNS automation |

For a publicly trusted ACME certificate, use an eligible domain and approved issuer; a private-only domain requires an appropriate internal CA trusted by all Git clients. Configure the actual hostname in Gitea before cloning. A local port-forward may be used for diagnosis but is not a suitable repository endpoint for Argo CD and Tekton.

## 5. Validate and continue

```bash
helm status gitea -n gitea --kube-context "$GITEA_CTX"
kubectl --context "$GITEA_CTX" -n gitea get pods,pvc,svc
kubectl --context "$GITEA_CTX" -n gitea get certificate,gateway,httproute
curl -I https://git.example.com/
```

For the Istio route, confirm Certificate Ready, Gateway Programmed, HTTPRoute Accepted and ResolvedRefs. Confirm required Pods are ready and PVCs are Bound. Sign in using the administrator account, change the initial password if prompted, and verify that an authorized user can create private repositories. Validate DNS, TLS trust and reachability from the CI cluster and the Argo CD repo-server, not only your workstation. Restrict access to intended users and networks.

Return to the [main README](./README.md) to create and populate `travelportal-source` and `travelportal-gitops`. Configure repository credentials and the source repository webhook in the appropriate implementation guides. The CI and CD consumers must use the actual clone URLs from the new repositories.

## References

- [Gitea Helm chart](https://artifacthub.io/packages/helm/gitea/gitea/12.7.0)
- [Gitea 1.27 configuration reference](https://docs.gitea.com/1.27/administration/config-cheat-sheet/)
