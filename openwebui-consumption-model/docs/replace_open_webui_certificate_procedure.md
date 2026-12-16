# Replace the Default Open WebUI Certificate with a Custom Certificate

Contour/Envoy serves the Open WebUI HTTPS certificate from the `openwebui-tls` Secret in the `openwebui` namespace. By default, **cert-manager** issues and manages a self-signed certificate for this Secret using an internal `Issuer` (`openwebui-selfsigned`) and `Certificate` (`openwebui`).

This guide covers taking manual ownership of `openwebui-tls` and replacing the default self-signed certificate **after** completing a standard Open WebUI deployment.

> **Alternative Approach (Undocumented):** Because `cert-manager` is already installed on the cluster, another option is to integrate `cert-manager` directly with your private enterprise CA (for example, using a `CA`, `Vault`, or `ACME` `Issuer`/`ClusterIssuer`) so `cert-manager` continues to automate issuance and renewal. That integration is outside the scope of this guide.

> **Important Scope Note:** This procedure replaces the **browser-facing** TLS certificate only. It does not change the CA bundle used for outbound model or database connections (see the main `README.md` under *TLS and CA scenarios* if your model endpoints or PostgreSQL server use a private CA).

## Prerequisites & Certificate Generation

Store all CA files, server certificates, and private keys **outside your Git repository** (or ensure the `certs/` directory is excluded via `.gitignore` and never committed).

### Requirements

* **Certificate file (`certs/openwebui-server-certificate.pem`):** Must contain the server certificate followed by any intermediate/issuing CA certificates (full chain).

* **Subject Alternative Name (SAN):** Must include your `OPENWEBUI_HOSTNAME` (e.g., `webui.example.com`).

* **Private key file (`certs/openwebui-server-private-key.pem`):** Must be unencrypted and match the server certificate.

### Create a Local CA and Sign the Server Certificate with OpenSSL

If you do not already have a certificate issued by an enterprise CA, follow these steps to create a local `certs/` directory, generate a local CA, and use it to sign a certificate with SAN `webui.example.com`.

#### 1. Create the `certs/` Directory, Local CA Private Key, and Root Certificate

Create a local `certs/` directory and generate an unencrypted CA private key and self-signed CA root certificate inside it:

```bash
mkdir -p certs

openssl req -x509 -newkey rsa:4096 -sha256 -days 3650 -nodes \
  -keyout "certs/openwebui-ca-private-key.pem" \
  -out "certs/openwebui-ca-certificate.pem" \
  -subj "/CN=Open WebUI Example CA" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign"
```

#### 2. Generate the Server Private Key and Certificate Signing Request (CSR)

Generate an unencrypted private key for Open WebUI and a CSR containing the `webui.example.com` SAN:

```bash
openssl req -newkey rsa:4096 -sha256 -nodes \
  -keyout "certs/openwebui-server-private-key.pem" \
  -out "certs/openwebui-server.csr" \
  -subj "/CN=webui.example.com" \
  -addext "subjectAltName=DNS:webui.example.com"
```

#### 3. Sign the Server Certificate with the Local CA

Create a temporary OpenSSL extension file so the signed certificate includes the SAN and server authentication extensions, then sign the CSR using your local CA:

```bash
cat << 'EOF' > "certs/openwebui-server-ext.cnf"
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:webui.example.com
EOF

openssl x509 -req -in "certs/openwebui-server.csr" \
  -CA "certs/openwebui-ca-certificate.pem" \
  -CAkey "certs/openwebui-ca-private-key.pem" \
  -CAcreateserial \
  -out "certs/openwebui-server-leaf.pem" \
  -days 365 -sha256 \
  -extfile "certs/openwebui-server-ext.cnf"
```

#### 4. Assemble the Certificate Chain and Verify

Concatenate the signed server certificate followed by the issuing CA certificate into `certs/openwebui-server-certificate.pem`:

```bash
cat "certs/openwebui-server-leaf.pem" "certs/openwebui-ca-certificate.pem" > "certs/openwebui-server-certificate.pem"
```

Verify the Subject, Issuer, SAN, and chain trust against your local CA:

```bash
openssl x509 -in "certs/openwebui-server-certificate.pem" -noout -subject -issuer -ext subjectAltName

openssl verify -CAfile "certs/openwebui-ca-certificate.pem" "certs/openwebui-server-certificate.pem"
```

*(Optional)* Clean up the temporary CSR and extension files:

```bash
rm -f "certs/openwebui-server.csr" "certs/openwebui-server-ext.cnf" "certs/openwebui-server-leaf.pem" "certs/openwebui-ca-certificate.srl"
```

> **Tip for Browser Trust:** Because this certificate is signed by your local CA, you can import `certs/openwebui-ca-certificate.pem` into your browser or OS trust store so `https://webui.example.com` loads without a certificate warning.

## Post-Deployment Replacement Procedure

Run these steps in order from your deployment folder (`ha/` or `non-ha/`) against the workload cluster.

### 1. Edit the Kustomization File

Open the `kustomization.yaml` file for your deployment mode (`ha/kustomization.yaml` or `non-ha/kustomization.yaml`) and comment out `- ../base/certificates` under `resources:` (leave `base/certificates/kustomization.yaml` unchanged):

**HA (`ha/kustomization.yaml`)**

```yaml
resources:
- ../base
- ha-resources.yaml
# - ../base/certificates
```

**Non-HA (`non-ha/kustomization.yaml`)**

```yaml
resources:
- ../base
# - ../base/certificates
```

> **Why modify `kustomization.yaml` if we aren't re-applying immediately?**
> Editing `kustomization.yaml` is a preventive safeguard. If you (or an automation pipeline) ever run `kubectl apply -k .` in the future to update image digests, scale replicas, or modify `settings.env`, leaving `- ../base/certificates` active would recreate the `Certificate` and `Issuer` resources—causing `cert-manager` to immediately overwrite your custom `openwebui-tls` Secret with a self-signed certificate. Commenting it out transfers ownership of `openwebui-tls` to you permanently.

### 2. Delete the Existing Default Certificate Resources

Modifying `kustomization.yaml` only prevents future applies from creating the self-signed resources; it does not remove resources already running in the cluster. Delete the existing `Certificate` and `Issuer` from the `openwebui` namespace so `cert-manager` releases ownership of `openwebui-tls`:

```bash
kubectl delete certificate openwebui -n openwebui --ignore-not-found --wait=true
kubectl delete issuer openwebui-selfsigned -n openwebui --ignore-not-found
```

Confirm both resources have been removed:

```bash
kubectl get certificate,issuer -n openwebui
```

### 3. Replace the `openwebui-tls` Secret

Delete the existing TLS Secret and recreate it using your custom certificate chain and private key.

> **Note:** Expect a brief HTTPS interruption between running these two commands.

```bash
kubectl delete secret openwebui-tls -n openwebui --ignore-not-found

kubectl create secret tls openwebui-tls -n openwebui \
  --cert="certs/openwebui-server-certificate.pem" \
  --key="certs/openwebui-server-private-key.pem"
```

## Verification & Ongoing Certificate Rotation

### Verify the Active Certificate

1. Confirm the secret exists and has type `kubernetes.io/tls`:

   ```bash
   kubectl get secret openwebui-tls -n openwebui
   ```

2. Open `https://webui.example.com` (your `OPENWEBUI_HOSTNAME`) in a browser and inspect the certificate details to confirm that your custom certificate chain and SAN are being served.

### Future Certificate Rotation

Whenever your custom certificate is renewed or needs to be rotated, generate and sign a new certificate with your CA, update `certs/openwebui-server-certificate.pem`, and repeat **Step 3** (`kubectl delete secret` followed by `kubectl create secret tls`).
