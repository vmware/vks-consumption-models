# Open WebUI Retrieval-Augmented Chat Platform Detailed Design

## Overview

### What This Design Delivers

This design adds a governed, browser-based AI assistant to a VMware Cloud Foundation deployment.
Employees sign in at a single web address, chat with the organization's approved large language models,
and get answers grounded in their own documents. Users can upload a PDF, a slide deck or a spreadsheet,
or select a shared knowledge collection, and the assistant answers from that content. It cites the
passages it used, so users can verify every answer against the source.

The platform is built on [Open WebUI](https://docs.openwebui.com/), an open-source chat and
retrieval-augmented generation (RAG) application. It runs on a VMware vSphere Kubernetes Service (VKS)
cluster in a Supervisor namespace. The models are not hosted in this cluster. Open WebUI consumes any
OpenAI-compatible completion and embedding endpoint, primarily the model endpoints published through the
Private AI Services API gateway. GPU capacity, model lifecycle and model access policy therefore stay in
Private AI Services, and the chat experience runs on general-purpose CPU capacity. Because Open WebUI
uses standard OpenAI-compatible interfaces, the solution can also integrate with public cloud models or
other endpoints hosted outside Private AI Services.

### What Users Can Do

* **Chat with approved models.** Users get a familiar chat interface with streaming responses,
  conversation history and search across past chats. They can choose only from the models that an
  administrator exposes.

* **Ask questions about documents.** Users can attach files to a conversation or build knowledge
  collections that teams reuse. The platform converts each document to structured text, splits it into
  passages and indexes them. For each question, it retrieves the most relevant passages. Scanned pages,
  tables and multi-column layouts are converted faithfully, so answers can draw on the full content of
  complex documents.

* **Ask follow-up questions naturally.** A fast helper model rewrites follow-up questions such as "and what
  about last year?" into standalone search queries. This keeps retrieval accurate across a multi-turn
  conversation.

* **Integrate programmatically.** Authorized users can create API keys and call the same models and
  knowledge through an OpenAI-compatible API.

### Architectural Scope

This design is for a **general-purpose** RAG chat platform. Open WebUI applies its document extraction,
chunking, embedding and retrieval settings to the whole instance, and users cannot change them per request.
The design defaults therefore favor broad compatibility across mixed document types, operational stability
and predictable latency over peak performance for any single workload.

The deployment is organized into a dedicated VKS cluster that orchestrates the user experience and document processing, while delegating state persistence and model inference to external services. Incoming HTTPS and WebSocket traffic from browsers and API clients enters through a Supervisor layer-4 load balancer to a Contour/Envoy ingress controller, which terminates TLS and routes requests to Open WebUI. Inside the cluster, Open WebUI serves as the central control point. It manages user authentication, access control, chat orchestration, and RAG retrieval, while offloading layout-aware document conversion and OCR to docling-serve and keeping raw uploaded files on a shared persistent volume. In high-availability deployments, a Redis and Sentinel cluster synchronizes active user sessions and real-time UI events across multiple Open WebUI replicas. Finally, Open WebUI connects outbound to two external dependencies. It uses PostgreSQL with pgvector to persist relational application state and vector embeddings, and it calls the Private AI Services API gateway to invoke completion, query-rewriting, and embedding models without requiring GPU resources inside the cluster.

Deployers provide a small set of environment-specific inputs: the cluster name prefix, the hostname, the
storage classes, the model endpoints and model IDs, the database connection, and credentials. Everything
else is a design default that the deployment validates. Advanced deployments can tailor these defaults, for
example resource sizes or the certificate source. After deployment, administrators can also tune many
application settings in the Open WebUI Admin UI. This document mentions those settings where they matter,
but does not present them as primary design options.

```mermaid
flowchart LR
    Users["Users<br/>browser and API clients"]
    LB["Supervisor<br/>L4 load balancer"]
    PG[("PostgreSQL + pgvector<br/>external service")]
    PAIS["Private AI Services API gateway<br/>completion, task and embedding models"]

    subgraph VKS["VKS cluster in a Supervisor namespace"]
        Envoy["Contour / Envoy ingress<br/>TLS termination"]
        OW["Open WebUI<br/>chat, RAG, access control"]
        DS["docling-serve<br/>document conversion"]
        Redis[("Redis + Sentinel<br/>HA profile only")]
        Vol[("Upload volume")]
    end

    Users -- "HTTPS / WebSocket" --> LB --> Envoy --> OW
    OW -- "convert documents" --> DS
    OW -- "sessions and events" --> Redis
    OW -- "uploaded files" --> Vol
    OW -- "application data and vectors" --> PG
    OW -- "chat, query rewriting, embeddings" --> PAIS
```

| Layer | Components |
| --- | --- |
| Infrastructure | A dedicated VKS cluster per deployment, in a namespace managed by VCF Automation or directly by the Supervisor. |
| Ingress | The Contour ingress controller with Envoy, exposed through a Supervisor layer-4 load balancer, and cert-manager for the UI certificate. |
| Application | Open WebUI (chat, RAG orchestration and access control) and docling-serve (document conversion). |
| State | PostgreSQL with pgvector for application data and vectors, a shared volume for uploaded files, and Redis with Sentinel for cross-replica sessions and real-time events (HA profile only). |
| Operations | Validation Jobs that verify storage, ingress, the database, the model endpoints, document conversion and external HTTPS before the deployment is handed over to users. |

The following are out of scope:

* Model hosting and GPU capacity, which Private AI Services or another OpenAI-compatible endpoint provides.

* The PostgreSQL service, including its high availability, backup and patching.

* Document ingestion paths other than the Open WebUI interface and API. See
  [Design Options: Document Ingestion Path](#design-options-document-ingestion-path).

* Identity federation through OIDC or LDAP.

### Open WebUI Platform Attributes

| Attribute | Detail |
| --- | --- |
| Platform type | A self-hosted, multi-user chat and RAG web application, deployed as Kubernetes workloads on VKS. |
| User interaction | A web browser over HTTPS and WebSocket, and an OpenAI-compatible REST API with per-user API keys. |
| Target persona | Business users and knowledge workers for chat and document Q&A. |
| Model consumption | External OpenAI-compatible completion and embedding endpoints, such as the Private AI Services API gateway. |
| Content extraction | docling-serve in the cluster. It is the only extraction engine in this design. |
| Deployment profiles | HA and non-HA. |
| Out of scope | Model serving, GPU scheduling, the external PostgreSQL service, enterprise SSO integration and bulk ingestion pipelines. |

## Logical Design

A user's browser connects over HTTPS to the deployment's hostname. The Supervisor load balancer forwards
the connection to Envoy, which terminates TLS and routes HTTP and WebSocket traffic to Open WebUI. Open
WebUI authenticates the user, sends the chat request to the completion endpoint, and streams the response
back.

When a user uploads a document, Open WebUI stores the file on the shared upload volume and returns
immediately. It then extracts, chunks and indexes the document in the background. At question time, Open
WebUI retrieves the most relevant passages and adds them to the prompt.

```mermaid
sequenceDiagram
    actor User
    participant OW as Open WebUI
    participant DS as docling-serve
    participant EM as Embedding model
    participant PG as PostgreSQL + pgvector
    participant LLM as Task and chat models

    rect rgb(240, 245, 255)
    Note over User,PG: Ingestion (background)
    User->>OW: Upload document
    OW-->>User: Upload accepted
    OW->>DS: Convert file
    DS-->>OW: Markdown with headings and tables
    OW->>OW: Split by headings into passages
    OW->>EM: Embed passages in batches
    EM-->>OW: Vectors
    OW->>PG: Store passages and vectors
    end

    rect rgb(240, 255, 245)
    Note over User,LLM: Question answering
    User->>OW: Ask a question
    OW->>LLM: Rewrite into search queries (task model)
    OW->>EM: Embed queries
    OW->>PG: Retrieve the 10 most similar passages
    OW->>LLM: Question and passages (chat model)
    LLM-->>OW: Streamed answer
    OW-->>User: Answer with citations
    end
```

In the HA profile, Redis with Sentinel shares session revocation and real-time events between Open WebUI
replicas. Any replica can therefore serve any request.

## Design Options: Deployment Profile

**HA profile.** The cluster has three control plane nodes and three worker nodes. Each component runs on
separate worker nodes. Pod placement in the diagram is illustrative.

```mermaid
flowchart TB
    CP["3 control plane nodes"]
    subgraph W1["Worker node 1"]
        OW1["Open WebUI"]
        DS1["docling-serve"]
        R1[("Redis + Sentinel")]
    end
    subgraph W2["Worker node 2"]
        OW2["Open WebUI"]
        DS2["docling-serve"]
        R2[("Redis + Sentinel")]
    end
    subgraph W3["Worker node 3"]
        R3[("Redis + Sentinel")]
    end
    RWX[("Shared upload volume<br/>ReadWriteMany")]
    PG[("External PostgreSQL + pgvector")]
    OW1 & OW2 --> RWX
    OW1 & OW2 --> PG
    OW1 & OW2 --> DS1 & DS2
```

**Non-HA profile.** The cluster has one control plane node and two worker nodes. There is a single instance
of each component, and no Redis. The second worker adds capacity, not redundancy. Pod placement in the
diagram is illustrative.

```mermaid
flowchart TB
    CP["1 control plane node"]
    subgraph W1["Worker node 1"]
        OW["Open WebUI"]
    end
    subgraph W2["Worker node 2"]
        DS["docling-serve"]
    end
    RWO[("Upload volume<br/>ReadWriteOnce<br/>optional SQLite + Chroma")]
    PG[("PostgreSQL + pgvector<br/>optional")]
    OW --> DS
    OW --> RWO
    OW -.-> PG
```

| Option | Attributes | Benefits | Implications |
| --- | --- | --- | --- |
| HA | Three control plane nodes and three worker nodes (best-effort-xlarge: 4 vCPU, 32 GiB).<br><br>Two replicas each of Open WebUI and docling-serve.<br><br>Three Redis/Sentinel pods.<br><br>A ReadWriteMany (RWX) upload volume.<br><br>Requires external PostgreSQL with pgvector. | Survives the loss of one worker node or one instance of each component.<br><br>Updates and cluster upgrades occur without a full outage. | Requires vSAN File Services for RWX storage and an external PostgreSQL service.<br><br>A larger quota is recommended: 24 vCPU, 160 GiB memory and 750 GiB storage.<br><br>The RWX volume cannot be resized after creation. |
| Non-HA | One control plane node and two worker nodes (best-effort-xlarge: 4 vCPU, 32 GiB).<br><br>A single instance of each component, and no Redis.<br><br>A ReadWriteOnce (RWO) upload volume. | Smallest footprint, with a recommended quota of 16 vCPU, 112 GiB memory and 550 GiB storage.<br><br>The second worker provides capacity headroom for the larger reservations.<br><br>No RWX or external database dependency.<br><br>Suitable for a lab, a proof of concept or a single team. | No application redundancy, because each component still has a single instance.<br><br>A pod or node failure interrupts the service until Kubernetes or vSphere HA recovers it.<br><br>Without Redis, signing out does not revoke session tokens. |

## Design Options: Application Database

| Option | Attributes | Benefits | Implications |
| --- | --- | --- | --- |
| External PostgreSQL with pgvector (required for HA) | One database per deployment, named after the deployment and profile, stores the application data and the vectors. | The vector store maintained by the Open WebUI core team.<br><br>Supports multiple Open WebUI replicas. | The platform administrator owns the PostgreSQL service, its availability and its backups.<br><br>The vector type and capacity are fixed when the database is initialized (see PAIF-PL-RCMD-OWUI-004). |
| SQLite and local Chroma (non-HA only) | Embedded stores on the RWO upload volume, used when no database connection is provided.<br><br>Exactly one Open WebUI replica. | No external database dependency.<br><br>The fastest path to a working lab. | No database redundancy, and not supported for HA.<br><br>Open WebUI does not migrate data from SQLite to PostgreSQL. |

## Design Options: Document Ingestion Path

| Option | Attributes | Benefits | Implications |
| --- | --- | --- | --- |
| Through Open WebUI (supported) | Users upload files to chats or knowledge collections in the UI, or through the Open WebUI API.<br><br>All documents pass through the same extraction, chunking and embedding pipeline. | Fully automated and validated by this design.<br><br>Open WebUI enforces access control and knowledge sharing. | One pipeline profile applies to all content. |
| Custom pipeline that calls docling-serve directly (not supported by this design) | A customer-built job converts documents with the docling-serve API, using per-collection options.<br><br>It then imports the results into Open WebUI knowledge collections through the Open WebUI API. | Per-collection OCR and table settings.<br><br>Batch loading outside peak hours.<br><br>Isolation of bulk loads from interactive users. | No automation, configuration or validation is provided for this path.<br><br>docling-serve is reachable only inside the cluster and does not require authentication.<br><br>The platform admin must expose it, add authentication and network policy, size additional Docling capacity, and operate the pipeline. |

## Design Requirements

| ID | Design Requirement | Justification | Implication |
| --- | --- | --- | --- |
| PAIF-PL-REQD-OWUI-001 | Provide a Supervisor namespace with VKr v1.36.2+vmware.2, the best-effort-medium (2 vCPU, 8 GiB) VM class for control plane nodes and the best-effort-xlarge (4 vCPU, 32 GiB) VM class for worker nodes, and a quota of at least 24 vCPU, 160 GiB memory and 750 GiB storage (HA) or 16 vCPU, 112 GiB memory and 550 GiB storage (non-HA). | The cluster uses this Kubernetes release and these VM classes.<br><br>The 32 GiB workers leave room for the Open WebUI and Docling memory limits on one node.<br><br>The quota includes the temporary extra nodes that a rolling cluster upgrade creates. | If you need a larger upload volume or more worker nodes, add the difference to the quota. |
| PAIF-PL-REQD-OWUI-002 | Use docling-serve, deployed in the cluster, as the content extraction engine. | Docling's layout, table-structure and OCR models produce structured Markdown that heading-aware chunking can use.<br><br>This gives better retrieval from scanned, tabular and multi-column documents than lightweight text extractors do.<br><br>Documents never leave the cluster. | Docling is the most CPU- and memory-intensive component and limits ingestion throughput.<br><br>Other engines can suit specific cases. Apache Tika is lighter for collections of digitally generated, text-only documents, and cloud document-AI services can be more accurate on some layouts but send documents outside the environment.<br><br>This design neither configures nor validates these engines. |
| PAIF-PL-REQD-OWUI-003 | Provide a storage class with ReadWriteMany support (vSAN File Services) for HA, or with ReadWriteOnce support for non-HA. | All Open WebUI replicas must read and write the same uploaded files. | Size the RWX upload volume before installation, because it cannot be resized. |
| PAIF-PL-REQD-OWUI-004 | For HA, provide an external PostgreSQL service with the pgvector extension, reachable from the cluster over TLS.<br><br>Provide a PostgreSQL database role with privileges to create the target database and enable the pgvector extension. | Multiple Open WebUI replicas need a shared client-server database and vector store. | Database availability, backup, patching and PostgreSQL role management are outside this design. |
| PAIF-PL-REQD-OWUI-005 | Provide OpenAI-compatible completion and embedding endpoints, for example through the Private AI Services API gateway. | This design does not host models. | The deployment depends on external model-serving endpoints for chat and RAG functionality. |
| PAIF-PL-REQD-OWUI-006 | Select an embedding model that accepts at least 1,024 input tokens (2,048 or more is recommended) and produces at most 4,000 dimensions. | Passages are limited to 1,000 characters to preserve precise retrieval granularity while keeping sections and tables intact.<br><br>While standard prose produces about 250 tokens per 1,000-character passage, Markdown tables, numeric data and non-Latin scripts can approach one token per character.<br><br>Models with shorter context windows (such as 512-token models) cannot process these dense passages and will either reject the embedding request or silently truncate the text, degrading retrieval accuracy.<br><br>The pgvector indexes support up to 4,000 half-precision dimensions. | Long-context and higher-dimension embedding models typically require more GPU memory and compute on the model-serving tier, and produce larger vector indexes in PostgreSQL.<br><br>Changing the embedding model later requires reindexing all knowledge. |
| PAIF-PL-REQD-OWUI-007 | Provide a DNS A record that maps the deployment's hostname to the Envoy load balancer address.<br><br>The record must resolve from user networks and from the cluster pods. | Users and the post-validation Job reach the service by its fully qualified domain name. | A local DNS workaround is available for labs only. |
| PAIF-PL-REQD-OWUI-008 | Make the pinned container images available by digest, directly or through an approved registry mirror. | Images are referenced only by digest to guarantee immutability and supply-chain integrity. | Every image reference must be mirrored in air-gapped or restricted-egress environments before deployment. |
| PAIF-PL-REQD-OWUI-009 | If model endpoints or PostgreSQL use a private CA, provide the CA trust bundle. | The containers trust only public CAs by default. | The private CA certificates, including the full chain, must be supplied in PEM format before deployment. |

## Design Recommendations

The recommendations below state their alignment with the
[Open WebUI Scaling Guide](https://docs.openwebui.com/getting-started/advanced-topics/scaling/) and the
[Open WebUI Hardening Guide](https://docs.openwebui.com/getting-started/advanced-topics/hardening). A
recommendation marked Deviation departs from a guide, for the reason given.

### Platform and Topology

| ID | Design Recommendation | Justification | Implication |
| --- | --- | --- | --- |
| PAIF-PL-RCMD-OWUI-001 | Use the HA profile for any deployment that serves end users.<br><br>Reserve non-HA for labs, proofs of concept and single-team pilots. | HA tolerates the loss of a node or of one instance of each component, and allows updates without an outage. | HA requires RWX storage, an external PostgreSQL service and a larger quota (24 vCPU and 160 GiB memory, compared with 16 vCPU and 112 GiB memory for non-HA). |
| PAIF-PL-RCMD-OWUI-002 | In non-HA, use PostgreSQL with pgvector as well, unless the deployment is disposable. | Aligns with the Scaling Guide, which recommends an external relational database over SQLite to avoid file-locking contention and enable horizontal scaling.<br><br>Moving from SQLite to PostgreSQL later requires a manual data migration. | Even in a non-HA deployment, this introduces an external dependency on a PostgreSQL with pgvector database. |
| PAIF-PL-RCMD-OWUI-003 | Run at most one replica of each component per worker node.<br><br>(Design default: required pod anti-affinity for Open WebUI, docling-serve and Redis.) | Losing a single node removes at most one replica of each component, and the HA validation checks this placement. | A component cannot have more replicas than there are worker nodes; additional replicas remain pending.<br><br>Scaling out Open WebUI or Docling therefore also requires scaling the cluster to more worker nodes. |
| PAIF-PL-RCMD-OWUI-004 | Store half-precision vectors with a capacity of 4,000 dimensions.<br><br>If the embedding model is fixed, set the capacity to the model's dimension instead.<br><br>Decide both values before the database is first initialized.<br><br>(Design default: `PGVECTOR_USE_HALFVEC=true`, `PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH=4000`.) | Supports high-dimension embedding models, such as 3,072-dimension models, without a schema migration.<br><br>pgvector indexes full-precision vectors only up to 2,000 dimensions and half-precision vectors up to 4,000.<br><br>Half precision has a negligible effect on retrieval quality. | Open WebUI pads shorter embeddings with zeros to the configured capacity.<br><br>With a 768-dimension model, each stored vector and the index are about five times larger than necessary.<br><br>Changing either value later requires a data migration. |
| PAIF-PL-RCMD-OWUI-005 | Use a UI certificate issued by an enterprise CA before onboarding end users. | Managed browsers trust the certificate without user action.<br><br>A trusted certificate is also a prerequisite for HSTS. | This design defaults to a self-signed certificate issued by cert-manager, valid for 90 days and renewed automatically.<br><br>Every user must accept a browser warning until it is replaced.<br><br>The platform administrator owns the issuance and renewal of the enterprise certificate. |
| PAIF-PL-RCMD-OWUI-006 | Keep certificate verification enabled for the model endpoints and PostgreSQL. | Aligns with the Hardening Guide.<br><br>Protects model traffic and credentials against interception. | If model endpoints or PostgreSQL use a private CA, you must provide its CA bundle. |

### Document Extraction (docling-serve)

| ID | Design Recommendation | Justification | Implication |
| --- | --- | --- | --- |
| PAIF-PL-RCMD-OWUI-007 | OCR scanned regions, use accurate table recognition, and replace images with placeholders.<br><br>(Design default: `DOCLING_PARAMS={"do_ocr": true, "table_mode": "accurate", "image_export_mode": "placeholder"}`.) | These values equal docling-serve's current defaults, and Open WebUI already requests placeholder images.<br><br>Setting them explicitly pins this behavior against upstream changes.<br><br>OCR runs only on image regions, so Docling reads digital text directly.<br><br>Accurate table mode keeps column alignment in complex and borderless tables.<br><br>Placeholders keep encoded image data out of passages and embedding inputs. | Scanned documents convert considerably slower than digital ones.<br><br>Administrators can change these options in the Admin UI; doing so loads additional models on the first subsequent conversion. |
| PAIF-PL-RCMD-OWUI-008 | Use four inference threads and one conversion worker per Docling pod.<br><br>(Design default: `DOCLING_NUM_THREADS=4`, `OMP_NUM_THREADS=4`, `DOCLING_SERVE_ENG_LOC_NUM_WORKERS=1`.) | Four threads match the pod's CPU limit and are also docling-serve's own default.<br><br>With one thread, three of the four available CPUs sit idle during layout and table inference.<br><br>Each conversion worker loads its own copy of the models, so the number of workers times the threads per worker must fit within the CPU limit, and their model memory within the memory limit. | Each pod converts one document at a time, and further requests queue in the pod.<br><br>Additional replicas are the only way to add concurrency. |
| PAIF-PL-RCMD-OWUI-009 | Reserve 2 CPU and 4 GiB of memory for each Docling pod, with limits of 4 CPU and 8 GiB. | Realistic reservations stop the scheduler from packing Docling next to other CPU-intensive pods, where conversions would be starved.<br><br>The memory reservation covers the loaded models and a typical working set.<br><br>The limit absorbs large documents. | Only one Docling pod fits on a 4-vCPU best-effort-xlarge worker. |
| PAIF-PL-RCMD-OWUI-010 | Allow up to 30 minutes per conversion, and load the models at startup.<br><br>(Design default: `DOCLING_SERVE_MAX_SYNC_WAIT=1800`, `DOCLING_SERVE_MAX_DOCUMENT_TIMEOUT=1800`, `DOCLING_SERVE_LOAD_MODELS_AT_BOOT=true`.) | Large scanned documents can take more than 10 minutes on CPU.<br><br>Open WebUI waits for Docling without a timeout of its own, so the Docling wait is the effective limit.<br><br>A matching document timeout stops a conversion from occupying the worker after Open WebUI has stopped waiting.<br><br>Loading the models at startup removes the cold-start delay from the first upload. | Documents that need more than 30 minutes fail, and the file shows an error.<br><br>Time spent queued behind other conversions counts toward the limit.<br><br>A long wait also holds an Open WebUI worker thread (see PAIF-PL-RCMD-OWUI-020).<br><br>Pod startup is slower while the models load. |
| PAIF-PL-RCMD-OWUI-011 | Run at least two Docling replicas in HA.<br><br>(Design default: two in HA, one in non-HA.) | Parsing is slower than embedding and sets the ingestion rate.<br><br>Two replicas keep extraction available during node maintenance. | Scaling Docling beyond two replicas requires more worker nodes (see PAIF-PL-RCMD-OWUI-003), at about 2 vCPU per replica. |

### Embedding and Retrieval

| ID | Design Recommendation | Justification | Implication |
| --- | --- | --- | --- |
| PAIF-PL-RCMD-OWUI-012 | Send embedding requests in batches of 64 passages.<br><br>(Design default: `RAG_EMBEDDING_BATCH_SIZE=64`. Open WebUI's default is 1.) | One request per 64 passages instead of one per passage shortens ingestion considerably.<br><br>A batch of 64 passages of up to 1,000 characters stays within typical gateway request limits. | Confirm the endpoint's limit on inputs and tokens per request.<br><br>Some embedding servers default to 32 inputs, and the batch size must then be lowered. |
| PAIF-PL-RCMD-OWUI-013 | Send one embedding request at a time per document.<br><br>(Design default: `ENABLE_ASYNC_EMBEDDING=true`, `RAG_EMBEDDING_CONCURRENT_REQUESTS=1`. Open WebUI's default for concurrent requests is 0, which means unlimited.) | With no limit, Open WebUI sends all batches of a large document at once.<br><br>A limit of 1 protects embedding endpoints that have not been load-tested.<br><br>Administrators can raise it in the Admin UI after load testing. | The limit applies per document, not per pod or per deployment.<br><br>N documents processed at the same time can send N concurrent requests.<br><br>Size the embedding endpoint for the expected number of concurrent uploads. |
| PAIF-PL-RCMD-OWUI-014 | Split documents along their Markdown headings into passages of 1,000 characters, with a 100-character overlap.<br><br>(Design default: Open WebUI defaults.) | Splitting on Docling's headings first keeps sections and tables together.<br><br>Passages of 1,000 characters retrieve precisely and fit embedding input limits (see PAIF-PL-REQD-OWUI-006). | Changes apply only to documents indexed afterward.<br><br>Reindex existing knowledge to keep it consistent. |
| PAIF-PL-RCMD-OWUI-015 | Retrieve the 10 most similar passages for each question.<br><br>(Design default: `RAG_TOP_K=10`. Open WebUI's default is 3.) | Retrieving 10 passages provides broader coverage across multi-paragraph topics and cross-section answers, whereas the default of 3 passages frequently omits supporting context. | Ten passages add roughly 2,500 to 4,000 tokens of context per turn.<br><br>Chat models must therefore have a context window of at least 8,000 tokens to accommodate the retrieved context alongside conversation history and generation. |
| PAIF-PL-RCMD-OWUI-016 | Use vector similarity search only for passage retrieval.<br><br>(Design default: Open WebUI default.) | Vector-only search keeps query latency and memory consumption predictable regardless of knowledge collection size, and avoids requiring a separate reranking endpoint. | Exact-keyword lookups, such as part numbers or error codes, are weaker than with hybrid search.<br><br>Administrators can enable hybrid search in the Admin UI later, but doing so requires a reranking endpoint. |
| PAIF-PL-RCMD-OWUI-017 | Provide and configure a fast, non-reasoning chat model on the completion endpoint for background tasks: query rewriting, titles and tags.<br><br>(Design default: `ENABLE_RETRIEVAL_QUERY_GENERATION=true`, `TASK_MODEL_EXTERNAL` set to the task model ID.) | Query rewriting runs on every RAG turn and keeps retrieval accurate in multi-turn chats.<br><br>A dedicated fast, non-reasoning model ensures low, consistent latency regardless of whether users select slow reasoning models or small models.<br><br>Open WebUI requires `TASK_MODEL_EXTERNAL` for OpenAI-compatible endpoints (`TASK_MODEL` applies only to local models). | Adds a small model to the Private AI Services capacity plan. |
| PAIF-PL-RCMD-OWUI-018 | After the first boot, manage the RAG, model and access settings in the Admin UI. | Open WebUI saves these settings in its database on the first boot, and from then on the saved values take precedence over design defaults. | Changed design defaults apply only to newly initialized databases. |

### Workload Sizing and Concurrency

| ID | Design Recommendation | Justification | Implication |
| --- | --- | --- | --- |
| PAIF-PL-RCMD-OWUI-019 | Reserve 2 GiB of memory for each Open WebUI pod, with an 8 GiB limit. | Open WebUI holds active user sessions, extracted Markdown payloads, chunked passage arrays and in-flight embedding batches in memory without an internal memory cap.<br><br>Concurrent document uploads and multi-user chat streams require headroom above the base application footprint to prevent out-of-memory terminations. | Combined with the Docling pod limit (8 GiB), both pods consume up to 16 GiB, fitting within the allocatable memory of a 32 GiB worker (see PAIF-PL-REQD-OWUI-001).<br><br>On smaller worker classes, lower the Open WebUI limit to 6 GiB. |
| PAIF-PL-RCMD-OWUI-020 | Set the Open WebUI worker thread pool to 40 threads.<br><br>(Design default: `THREAD_POOL_SIZE=40`. Open WebUI leaves it unset.) | By default on a 4-vCPU worker, blocking document extraction and vector search queries share a small default thread pool (8 threads), while each active document extraction holds a thread until Docling finishes.<br><br>Raising the pool to 40 prevents a small batch of concurrent document uploads from exhausting the pool and stalling unrelated chat and retrieval requests, without pre-allocating idle threads. | Raising the pool increases the concurrency ceiling but does not eliminate saturation risk.<br><br>Because each extraction can hold a thread for up to 30 minutes (see PAIF-PL-RCMD-OWUI-010), a burst exceeding 40 slow uploads on one pod can still stall requests on that pod.<br><br>Lowering `DOCLING_SERVE_MAX_SYNC_WAIT` (for example, to 120–300 seconds) mitigates this by failing slow documents faster, at the cost of rejecting large scanned files. |
| PAIF-PL-RCMD-OWUI-021 | Leave the database connection pool settings at Open WebUI's defaults (`DATABASE_POOL_SIZE` and `DATABASE_POOL_MAX_OVERFLOW` unset). | Open WebUI defaults to a base pool of 5 connections with a max overflow of 10 (up to 15 connections per replica), which comfortably supports typical small-to-medium team concurrency without over-allocating idle PostgreSQL connections.<br><br>Optimal sizing above this depends on deployment-specific user counts, replica counts and shared PostgreSQL capacity. | Under heavy concurrent bursts, requests exceeding 15 active database operations per replica wait for a free connection.<br><br>Conversely, many replicas or deployments sharing one PostgreSQL server can exhaust its `max_connections` limit (15 × replicas × deployments).<br><br>If either occurs, tune both settings together to stay within the database's connection budget. |
| PAIF-PL-RCMD-OWUI-022 | Leave upload limits unset: file size, file count and allowed file types in Open WebUI, and page and size limits in Docling. | Document sizes and types depend on the use case and are not known in advance; fixed limits would reject legitimate content. | A very large file can exhaust the Open WebUI pod's memory and restart it, or occupy a Docling worker for the full 30 minutes.<br><br>Administrators can set limits in the Admin UI once usage patterns are known. |

### Security and Access

| ID | Design Recommendation | Justification | Implication |
| --- | --- | --- | --- |
| PAIF-PL-RCMD-OWUI-023 | Disable self-registration and require administrator approval for new users.<br><br>(Design default: `ENABLE_SIGNUP=false`, `DEFAULT_USER_ROLE=pending`.) | Aligns with the Hardening Guide to prevent unauthorized account creation. | Administrators must manually approve each new user, or integrate OIDC or LDAP. |
| PAIF-PL-RCMD-OWUI-024 | Provision the initial administrator account at deployment.<br><br>(Design default: `WEBUI_ADMIN_EMAIL` and credentials configured via deployment inputs.) | Aligns with the Hardening Guide by establishing administrative control before the UI is exposed. | Initial administrator credentials must be rotated or managed securely after deployment. |
| PAIF-PL-RCMD-OWUI-025 | Enforce password complexity validation for local accounts.<br><br>(Design default: `ENABLE_PASSWORD_VALIDATION=true`.) | Aligns with the Hardening Guide to mitigate weak local credentials. | Applies only to local accounts; enterprise password policies require OIDC or LDAP. |
| PAIF-PL-RCMD-OWUI-026 | Require secure cookies and shorten session lifetimes to 8 hours in HA and 2 hours in non-HA.<br><br>(Design default: `WEBUI_SESSION_COOKIE_SECURE=true`, `JWT_EXPIRES_IN=8h` in HA / `2h` in non-HA.) | Aligns with the Hardening Guide, which recommends short lifetimes (1–4 hours without Redis) instead of the 4-week upstream default. | Users must re-authenticate more frequently than with upstream defaults. |
| PAIF-PL-RCMD-OWUI-027 | Allow users to create knowledge collections and personal API keys.<br><br>(Design default: user knowledge and API key permissions enabled.) | Deviation (Hardening Guide): The guide recommends disabling user API keys unless needed, but self-service knowledge and programmatic access are core requirements of this platform. | Users can index any document they can upload, and their API keys can invoke any endpoint permitted by their role unless restricted by an administrator. |
| PAIF-PL-RCMD-OWUI-028 | Keep the model, tool, prompt and skill workspaces disabled for regular users. | Aligns with the Hardening Guide by preventing unprivileged users from altering model behavior or executing custom tool code. | Administrators must create and share curated models, prompts and tools centrally. |
| PAIF-PL-RCMD-OWUI-029 | Restrict CORS to the deployment's hostname and enable browser-hardening security headers.<br><br>(Design default: `CORS_ALLOW_ORIGIN=https://<hostname>`.) | Aligns with the Hardening Guide to prevent cross-origin request abuse and clickjacking. | External browser applications cannot call the Open WebUI API directly unless explicitly added to the allowed origin. |
| PAIF-PL-RCMD-OWUI-030 | Deploy the Content Security Policy (CSP) in report-only mode and defer HSTS until an enterprise certificate is installed. | Deviation (Hardening Guide): The guide recommends enforcing CSP and enabling HSTS, but CSP must first be validated against the pinned UI version, and HSTS requires a trusted certificate (see PAIF-PL-RCMD-OWUI-005). | CSP violations are logged rather than blocked. Although HTTPS is enforced by default, omitting HSTS prevents browsers from hard-blocking connections using the initial self-signed certificate until the enterprise certificate is installed and HSTS is enabled. |
| PAIF-PL-RCMD-OWUI-031 | Disable plugins, code execution, runtime package installation and local/private network web fetching.<br><br>(Design default: `ENABLE_RAG_LOCAL_WEB_FETCH=false`.) | Aligns with the Hardening Guide to eliminate untrusted code execution and server-side request forgery (SSRF) against internal services. | Users cannot ingest intranet URLs directly and must upload those documents as files instead. |
| PAIF-PL-RCMD-OWUI-032 | Enable offline mode.<br><br>(Design default: `OFFLINE_MODE=true`.) | Aligns with the Hardening Guide to prevent outbound runtime downloads from public model hubs or external registries. | All models, tokenizers and assets must be pre-packaged or served from approved internal endpoints. |
| PAIF-PL-RCMD-OWUI-033 | Run all pods as non-root with a restricted security profile and pin container images by digest. | Partially aligns with the Hardening Guide to enforce least privilege and image immutability at deployment time. | Deviation (Hardening Guide): While container images are immutable at pull time, the runtime root filesystem remains writable because Open WebUI and docling-serve write temporary files during execution. |
| PAIF-PL-RCMD-OWUI-034 | Write audit metadata and structured JSON logs to stdout. | Aligns with the Hardening Guide for centralized log collection and auditability. | Logs are ephemeral on the nodes unless forwarded to an external SIEM or log aggregator. |
| PAIF-PL-RCMD-OWUI-035 | Trust forwarded client IP headers from cluster ingress proxies. | Required because Envoy pod IP addresses are dynamic inside the VKS cluster. | Deviation (Hardening Guide): A pod inside the cluster can spoof client IP headers in audit logs. |

