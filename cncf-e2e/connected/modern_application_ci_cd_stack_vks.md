## Modern Applications CI/CD Stack on VKS

[Start here — implementation roadmap](./README.md)

The connected reference design uses two separate VKS clusters: CI and application runtime, with Supervisor-hosted Harbor and Argo CD. The customer prepares independent source and GitOps repositories from the samples. See the README logical view for the concrete topology. 
This Architecture and Design Document defines the continuous integration and continuous 
delivery (CI/CD) software delivery stack for modern microservice applications running on 
vSphere Kubernetes Service (VKS). 
The primary objective of this architecture is to establish a Kubernetes-native, secure, and 
declarative delivery pipeline. By decoupling artifact generation, pipeline orchestration, artifact 
governance, continuous deployment, and ingress routing into specialized Cloud Native 
Computing Foundation (CNCF) projects, this design provides a foundation for modern 
application development teams. 

## Objectives 
● Kubernetes-Native Build Automation: Standardize the code-to-artifact workflow using 
native Kubernetes abstractions that scale dynamically with workloads. 
● Declarative Continuous Delivery (GitOps): Ensure the running state of Kubernetes 
clusters continuously reconciles with the desired state declared in Git repositories. 
● Reduced Developer Overhead: Support Dockerfile-less builds via Cloud Native 
Buildpacks while allowing fallback to BuildKit for explicit Dockerfile requirements. 
● Enterprise-Grade Governance and Security: Enable artifact security evidence and evaluate vulnerability scanning and verification policies separately; 
container image signing, automated TLS certificate management, and dynamic DNS 
registration prior to deployment. 
● Gateway API Alignment: Align L7 ingress traffic routing with Kubernetes Gateway API 
standards, integrating Istio, cert-manager, and external-dns

## High-Level Architecture Diagram
<img width="991" height="547" alt="e2e_cncf_foundation_workflow" src="https://github.com/user-attachments/assets/7f4765ad-af8c-4dd4-a66e-c560b0a334af" />


## Implementation

1. Tekton installation and integration with buildpack/buildkit - [link](tekton_ci_builpacks_buildkit_cosign.md)
2. Istio setup and configuration - [link](istio_gateway_cert_manager.md)
3. Setup & Configure ArgoCD - [link](argocd_vks.md)

 
