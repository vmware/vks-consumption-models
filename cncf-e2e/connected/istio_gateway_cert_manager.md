
# Istio Gateway, HTTPRoute and cert-manager Implementation Runbook on VKS

[Home](./README.md) | [Argo CD application preparation](./argocd_vks.md#12-prepare-the-travelportal-vks-workload)

For this reference implementation, use the **application VKS cluster**, not the CI cluster. The GitOps Helm chart owns TravelPortal Deployment, Service and HTTPRoute. Use this guide for cluster add-ons, Certificate, Gateway and DNS; skip manual application Service/HTTPRoute creation unless deliberately running a standalone test.

**Implementation Runbook | Broadcom VCF / VKS**

**VCF CLI • VKS Add-on Management • VKS Standard Packages • Gateway API**

---

## Document Details

| Item | Value |
|---|---|
| Platform | VMware Cloud Foundation / Broadcom VKS |
| Scope | Install cert-manager add-on, install Istio standard package, configure Gateway and HTTPRoute |
| Routing Model | Kubernetes Gateway API `Gateway` + `HTTPRoute` |
| DNS Model | Manual or enterprise DNS entry for Gateway LoadBalancer IP |
| Excluded | Kubernetes Ingress resource, Istio VirtualService, external-dns, Tanzu package commands, Helm-based Istio install |

---

## 1. Implementation Components

| Implementation Component | Required Approach |
|---|---|
| CLI | Use VCF CLI and kubectl. |
| cert-manager | Install using VKS Add-on Management with VCF CLI. |
| Istio | Install using VKS Standard Package / Carvel package with VCF CLI. |
| Gateway API | Use Kubernetes Gateway API `Gateway` and `HTTPRoute`. |
| TLS | `ClusterIssuer` creates `Certificate`; `Certificate` creates TLS Secret; Gateway listener references TLS Secret. |
| Routing | `HTTPRoute` `backendRefs` route traffic to Kubernetes Service. |
| DNS | Create manual or enterprise DNS record for Gateway LoadBalancer IP. |
| Not Used | Kubernetes Ingress resource, Istio VirtualService, external-dns, Tanzu package commands, Helm-based Istio install. |

---

## 2. End-to-End Flow

```text
Client
  -> Enterprise DNS
  -> Gateway LoadBalancer IP
  -> Kubernetes Gateway API Gateway (gatewayClassName: istio)
  -> HTTPRoute
  -> Kubernetes Service
  -> Application Pods
```

---

## 3. Variables Used in This Runbook

```bash
export VKS_CLUSTER_NAME=<TARGET_VKS_CLUSTER_NAME>
export VKS_CLUSTER_NAMESPACE=<TARGET_VKS_CLUSTER_NAMESPACE>

export APP_NAMESPACE=travelportal
export APP_HOSTNAME=travelportal.example.com
export APP_SERVICE_NAME=travelportal-todo-app  # verify actual Helm-rendered Service
export APP_SERVICE_PORT=80  # match chart service.port

export TLS_SECRET_NAME=travelportal-tls-cert
export GATEWAY_NAME=travelportal-gateway
export HTTPROUTE_NAME=travelportal-route
```

---

## 4. Prerequisites

- VCF CLI installed and authenticated.
- kubectl configured through VCF CLI context.
- Target VKS cluster is available.
- VKS add-on repository is available for cert-manager.
- VKS package repository is available for Istio.
- Gateway API CRDs are present or approved for installation.
- For application routing verification, Deployment and Service are available after Argo CD sync; they are not required for Gateway preparation.
- Enterprise DNS team can create the application DNS record.

---

## 5. Validate VCF CLI and Cluster Access

```bash
vcf version
vcf context list
vcf cluster list -A

vcf context use wl:${VKS_CLUSTER_NAME}

kubectl config current-context
kubectl get nodes
kubectl get namespaces
```

Expected result:

```text
VKS cluster nodes must be visible and Ready.
```

---

## 6. Install cert-manager Using VKS Add-on Management

```bash
# Switch to Supervisor context for the VKS cluster namespace
vcf context use supervisor:${VKS_CLUSTER_NAMESPACE}

# Check available cert-manager add-on releases
vcf addon available list cert-manager

# Set values from repository output
export CERT_MANAGER_VERSION=<AVAILABLE_CERT_MANAGER_VERSION>
export CERT_MANAGER_RELEASE_NAME=<AVAILABLE_CERT_MANAGER_ADDON_RELEASE_NAME>

# Generate cert-manager data values
vcf addon available get cert-manager \
  -v ${CERT_MANAGER_VERSION} \
  -o cert-manager-data-values.yaml

# Review generated values
cat cert-manager-data-values.yaml

# Install cert-manager add-on
vcf addon install create cert-manager \
  --cluster-name ${VKS_CLUSTER_NAME} \
  -n ${VKS_CLUSTER_NAMESPACE} \
  --addon-release-name ${CERT_MANAGER_RELEASE_NAME} \
  --values-config-file cert-manager-data-values.yaml \
  -y

# Verify add-on installation
vcf addon install list \
  --cluster-name ${VKS_CLUSTER_NAME} \
  -n ${VKS_CLUSTER_NAMESPACE}
```

---

## 7. Validate cert-manager

```bash
vcf context use wl:${VKS_CLUSTER_NAME}

kubectl get pods -n cert-manager
kubectl get crd | grep cert-manager
kubectl get clusterissuer
```

---

## 8. Validate Gateway API CRDs

```bash
kubectl get crd gateways.gateway.networking.k8s.io
kubectl get crd httproutes.gateway.networking.k8s.io
kubectl get gatewayclass
```

If the Gateway API CRDs are missing, install the project-approved Gateway API CRD manifest that matches the VKS/VKr compatibility matrix.

```bash
kubectl apply --server-side -f <PROJECT_APPROVED_GATEWAY_API_CRD_MANIFEST>

kubectl get crd | grep gateway.networking.k8s.io
```

---

## 9. Install Istio Standard Package Using VCF CLI

```bash
vcf context use wl:${VKS_CLUSTER_NAME}

# Check available Istio package version
vcf package available get istio.kubernetes.vmware.com -n tkg-system

# Set version from repository output
export ISTIO_PACKAGE_VERSION=<AVAILABLE_ISTIO_PACKAGE_VERSION>

# Generate default Istio values
vcf package available get \
  istio.kubernetes.vmware.com/${ISTIO_PACKAGE_VERSION} \
  --default-values-file-output istio-data-values.yaml \
  -n tkg-system

# Edit values if required by platform team
vi istio-data-values.yaml

# Create package installation namespace
kubectl create namespace istio-installed

# Install Istio
vcf package install istio \
  -p istio.kubernetes.vmware.com \
  -v ${ISTIO_PACKAGE_VERSION} \
  --values-file istio-data-values.yaml \
  -n istio-installed

# Verify package installation
vcf package installed get istio -n istio-installed
```

---

## 10. Validate Istio and Gateway Controller

```bash
kubectl get pods -n istio-system
kubectl get pods -A | grep -i istio

kubectl get gatewayclass
kubectl describe gatewayclass istio
```

Expected result:

```text
istiod is Running and GatewayClass istio is available.
```

---

## 11. Create Application Namespace and Service

Create the namespace before scoped registration. For this reference implementation, defer Service checks until Argo CD creates it; do not create a second Service.

```bash
kubectl create namespace ${APP_NAMESPACE}
```

Apply or validate the application Deployment and Service. The `HTTPRoute` will map to this Kubernetes Service.

```bash
kubectl get deploy -n ${APP_NAMESPACE}
kubectl get svc ${APP_SERVICE_NAME} -n ${APP_NAMESPACE}
kubectl get endpoints ${APP_SERVICE_NAME} -n ${APP_NAMESPACE}
```

---

## 12. Create ClusterIssuer

Use the approved enterprise/public CA issuer for production. The self-signed bootstrap below is for non-production validation only; explicitly trust its certificate in your test client (e.g., `curl --cacert /path/to/approved-test-ca.pem`), not with a TLS bypass.

```bash
cat > clusterissuer.yaml <<'EOF'
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: internal-ca-issuer
spec:
  selfSigned: {}
EOF

kubectl apply -f clusterissuer.yaml
kubectl get clusterissuer internal-ca-issuer
```

For production, replace the `selfSigned` issuer with the approved enterprise CA issuer configuration.

---

## 13. Create Application TLS Certificate

```bash
cat > certificate.yaml <<EOF
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: ${TLS_SECRET_NAME}
  namespace: ${APP_NAMESPACE}
spec:
  secretName: ${TLS_SECRET_NAME}
  dnsNames:
    - ${APP_HOSTNAME}
  issuerRef:
    name: internal-ca-issuer
    kind: ClusterIssuer
    group: cert-manager.io
EOF

kubectl apply -f certificate.yaml

kubectl get certificate ${TLS_SECRET_NAME} -n ${APP_NAMESPACE}
kubectl get secret ${TLS_SECRET_NAME} -n ${APP_NAMESPACE}
```

---

## 14. Create Gateway

```bash
cat > gateway.yaml <<EOF
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata:
  name: ${GATEWAY_NAME}
  namespace: ${APP_NAMESPACE}
spec:
  gatewayClassName: istio
  listeners:
    - name: http
      hostname: ${APP_HOSTNAME}
      port: 80
      protocol: HTTP
      allowedRoutes:
        namespaces:
          from: Same

    - name: https
      hostname: ${APP_HOSTNAME}
      port: 443
      protocol: HTTPS
      tls:
        mode: Terminate
        certificateRefs:
          - kind: Secret
            name: ${TLS_SECRET_NAME}
      allowedRoutes:
        namespaces:
          from: Same
EOF

kubectl apply -f gateway.yaml

kubectl get gateway ${GATEWAY_NAME} -n ${APP_NAMESPACE} -o wide
kubectl describe gateway ${GATEWAY_NAME} -n ${APP_NAMESPACE}
```

---

## 15. Create HTTPRoute

**Skip this manual creation for the TravelPortal GitOps workflow.** Edit the HTTPRoute settings in the customer GitOps `helm-charts/values.yaml`. Argo CD creates the route. Use the following example only for a standalone test with its own Service.

```bash
cat > httproute.yaml <<EOF
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: ${HTTPROUTE_NAME}
  namespace: ${APP_NAMESPACE}
spec:
  parentRefs:
    - name: ${GATEWAY_NAME}
  hostnames:
    - ${APP_HOSTNAME}
  rules:
    - matches:
        - path:
            type: PathPrefix
            value: /
      backendRefs:
        - name: ${APP_SERVICE_NAME}
          port: ${APP_SERVICE_PORT}
EOF

kubectl apply -f httproute.yaml

kubectl get httproute ${HTTPROUTE_NAME} -n ${APP_NAMESPACE}
kubectl describe httproute ${HTTPROUTE_NAME} -n ${APP_NAMESPACE}
```

---

## 16. Get Gateway LoadBalancer IP and Configure DNS

```bash
kubectl get gateway ${GATEWAY_NAME} -n ${APP_NAMESPACE} -o wide
kubectl get svc -A | grep -E "${GATEWAY_NAME}|istio"
```

Create the DNS record using the Gateway LoadBalancer IP.

```text
${APP_HOSTNAME} A <GATEWAY_LOADBALANCER_IP>
```

---

## 17. Validate HTTPS Routing

```bash
nslookup ${APP_HOSTNAME}

curl -v https://${APP_HOSTNAME}

openssl s_client \
  -connect ${APP_HOSTNAME}:443 \
  -servername ${APP_HOSTNAME} \
  </dev/null
```

If DNS is not configured yet, test with the Gateway IP and Host header.

```bash
curl -v --resolve "${APP_HOSTNAME}:443:<GATEWAY_LOADBALANCER_IP>" "https://${APP_HOSTNAME}"
```

---

## 18. Validation Checklist

| Validation | Command | Expected Result |
|---|---|---|
| cert-manager add-on | `vcf addon install list --cluster-name ${VKS_CLUSTER_NAME} -n ${VKS_CLUSTER_NAMESPACE}` | cert-manager add-on installed |
| cert-manager pods | `kubectl get pods -n cert-manager` | Pods Running |
| Gateway API CRDs | `kubectl get crd \| grep gateway.networking.k8s.io` | Gateway/HTTPRoute CRDs present |
| Istio package | `vcf package installed get istio -n istio-installed` | Reconcile succeeded |
| GatewayClass | `kubectl get gatewayclass istio` | GatewayClass available |
| Certificate | `kubectl get certificate ${TLS_SECRET_NAME} -n ${APP_NAMESPACE}` | Ready=True |
| Gateway | `kubectl get gateway ${GATEWAY_NAME} -n ${APP_NAMESPACE}` | Accepted=True / Programmed=True |
| HTTPRoute | `kubectl get httproute ${HTTPROUTE_NAME} -n ${APP_NAMESPACE}` | Accepted=True |
| Application Service | `kubectl get endpoints ${APP_SERVICE_NAME} -n ${APP_NAMESPACE}` | Endpoints populated |
| Application Access | `curl -v https://${APP_HOSTNAME}` | Application response returned |

---

## 19. Troubleshooting

### 19.1 Certificate Not Ready

```bash
kubectl describe certificate ${TLS_SECRET_NAME} -n ${APP_NAMESPACE}
kubectl get certificaterequest -A
kubectl logs -n cert-manager deploy/cert-manager --tail=200
kubectl describe clusterissuer internal-ca-issuer
```

---

### 19.2 Gateway Not Programmed

```bash
kubectl describe gateway ${GATEWAY_NAME} -n ${APP_NAMESPACE}
kubectl get gatewayclass
kubectl describe gatewayclass istio
kubectl get pods -n istio-system
kubectl logs -n istio-system deploy/istiod --tail=200
```

---

### 19.3 HTTPRoute Not Accepted

```bash
kubectl describe httproute ${HTTPROUTE_NAME} -n ${APP_NAMESPACE}
kubectl get svc ${APP_SERVICE_NAME} -n ${APP_NAMESPACE}
kubectl get endpoints ${APP_SERVICE_NAME} -n ${APP_NAMESPACE}
```

---

### 19.4 DNS or LoadBalancer Issue

```bash
kubectl get gateway ${GATEWAY_NAME} -n ${APP_NAMESPACE} -o wide
kubectl get svc -A | grep -E "${GATEWAY_NAME}|istio"
nslookup ${APP_HOSTNAME}
dig ${APP_HOSTNAME}
```

---

## 20. Rollback / Cleanup

```bash
kubectl delete httproute ${HTTPROUTE_NAME} -n ${APP_NAMESPACE}
kubectl delete gateway ${GATEWAY_NAME} -n ${APP_NAMESPACE}
kubectl delete certificate ${TLS_SECRET_NAME} -n ${APP_NAMESPACE}

# Istio package removal only if approved by platform team:
vcf package installed delete istio -n istio-installed

# cert-manager add-on removal only if approved by platform team:
vcf addon install delete cert-manager \
  --cluster-name ${VKS_CLUSTER_NAME} \
  -n ${VKS_CLUSTER_NAMESPACE}
```

---

## 21. Official References

- **VMware by Broadcom Technical Documentation:** <https://techdocs.broadcom.com/>
- **VMware Cloud Foundation Documentation:** <https://techdocs.broadcom.com/us/en/vmware-cis/vcf.html>
- **vSphere Supervisor and VKS Documentation:** <https://techdocs.broadcom.com/us/en/vmware-cis/vsphere.html>
- **Kubernetes Gateway API Documentation:** <https://gateway-api.sigs.k8s.io/>
- **cert-manager Documentation:** <https://cert-manager.io/docs/>
- **Istio Documentation:** <https://istio.io/latest/docs/>
