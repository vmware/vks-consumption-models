# cncf-developer-stack-on-vcf
Evolve VMware Cloud Foundation (VCF) from a pure infrastructure and Kubernetes-as-a-Service (K8s-aaS) offering into a comprehensive, developer-centric platform

<img width="1173" height="647" alt="cncf_developer_stack_on_vks" src="https://github-vcf.devops.broadcom.net/user-attachments/assets/7666069c-e8f6-4ea5-bcb4-bd54ffe2dedc" />



The goal of this initiative is to evolve VMware Cloud Foundation (VCF) from a pure infrastructure and Kubernetes-as-a-Service (K8s-aaS) offering into a comprehensive, developer-centric platform.
We aim to provide a "Golden Path" for developers—specifically targeting mid-market and enterprise customers who seek the productivity of a Public Cloud PaaS or Black-box solution like RedHat OpenShift within their own private data centers.

Our strategy focuses on stitching together disparate WCP and CNCF services into a "batteries-included" experience. By leveraging Kubernetes-native components and shared Custom Resource Definitions (CRDs), we ensure the stack is opinionated enough to provide immediate value but flexible enough to allow component swapping as the ecosystem evolves.

The Vision: From Infrastructure to Application
Currently, VCF sits at the SRE/DevOps level of the "service layer-cake". To compete effectively with Red Hat OpenShift (OCP) and hyperscaler offerings like AWS App Runner, we must move up the stack.

The desired developer experience is defined by a simple contract:
1. Developer Action: Push code to a platform endpoint (e.g., vcf app create).
2. Platform Outcome: The developer receives a production-ready URL with HTTPS enabled out-of-the-box.
3. How this is achieved—container builds, health checks, and geo-distribution—remains a "black box" managed by the platform, providing us the freedom to iterate on implementation details.

Proposed CNCF Opinionated Stack

We have curated a selection of CNCF-native tools to form the backbone of this platform. These choices align with modern DevOps practices and avoid the "plugin hell" of legacy CI/CD systems.

Selection Criteria for OSS Tools
1. Commercial Support: Must have a robust commercial vendor backing the CNCF project to ensure long-term stability.
2. Licensing: Must be distributed under non-restrictive, business-friendly open source licenses (e.g., MIT, Apache 2.0); GPL-licensed software is excluded.
3. Integration: Must be seamlessly packaged into VKS Addons to maintain consistency with our platform architecture.
