# User-tunable defaults

<!-- Agent-maintained: update the curated generator and regenerate when these defaults change. -->

Defaults we supply for application tuning, capacity and endpoint TLS verification.
Values below come from the HA and non-HA deployment profiles.

| Setting | Default | Where to change |
| --- | --- | --- |
| `DOCLING_PARAMS` | `{"do_ocr":true,"table_mode":"accurate","image_export_mode":"placeholder"}` | `Selected mode's settings.env` |
| `RAG_EMBEDDING_BATCH_SIZE` | `64` | `Selected mode's settings.env` |
| `RAG_EMBEDDING_CONCURRENT_REQUESTS` | `1` | `Selected mode's settings.env` |
| `ENABLE_ASYNC_EMBEDDING` | `true` | `Selected mode's settings.env` |
| `RAG_TOP_K` | `10` | `Selected mode's settings.env` |
| `THREAD_POOL_SIZE` | `40` | `Selected mode's settings.env` |
| `TASK_MODEL_EXTERNAL` | `blank (optional)` | `Selected mode's settings.env` |
| `PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH` | `blank → 4000 for PostgreSQL` | `Selected mode's settings.env` |
| `PGVECTOR_USE_HALFVEC` | `blank → true for PostgreSQL` | `Selected mode's settings.env` |
| `AIOHTTP_CLIENT_SESSION_SSL` | `true` | `Selected mode's settings.env` |
| `REQUESTS_VERIFY` | `true` | `Selected mode's settings.env` |
| `DATA_SIZE` | `10Gi` | `Selected mode's kustomization.yaml` |
| `REDIS_SIZE` | `HA: 2Gi; non-HA: not used` | `Selected mode's kustomization.yaml` |
| `OPENWEBUI_REPLICAS` | `HA: 2; non-HA: 1` | `Selected mode's kustomization.yaml` |
| `DOCLING_REPLICAS` | `HA: 2; non-HA: 1` | `Selected mode's kustomization.yaml` |
| `CHECK_TIMEOUT` | `1800` | `Selected mode's kustomization.yaml` |
| `ENABLE_RAG_LOCAL_WEB_FETCH` | `false` | `Selected mode's kustomization.yaml` |
| `ENABLE_LOCAL_WEB_FETCH` | `false` | `Selected mode's kustomization.yaml` |
| `DOCLING_NUM_THREADS` | `4` | `base/stack.yaml` |
| `OMP_NUM_THREADS` | `4` | `base/stack.yaml` |
| `DOCLING_SERVE_ENG_LOC_NUM_WORKERS` | `1` | `base/stack.yaml` |
| `DOCLING_SERVE_MAX_SYNC_WAIT` | `1800` | `base/stack.yaml` |
| `DOCLING_SERVE_MAX_DOCUMENT_TIMEOUT` | `1800` | `base/stack.yaml` |
| `DOCLING_SERVE_LOAD_MODELS_AT_BOOT` | `true` | `base/stack.yaml` |
| `ENABLE_RETRIEVAL_QUERY_GENERATION` | `true` | `base/stack.yaml` |
| `REDIS_MAXMEMORY (HA)` | `768mb` | `ha/ha-resources.yaml` |
| `docling-serve cpu request / limit` | `2 / 4` | `base/stack.yaml` |
| `docling-serve memory request / limit` | `4Gi / 8Gi` | `base/stack.yaml` |
| `openwebui cpu request / limit` | `500m / not set` | `base/stack.yaml` |
| `openwebui memory request / limit` | `2Gi / 8Gi` | `base/stack.yaml` |

- Confirm the embedding endpoint supports batch size 64 and its token volume.
- Leave TASK_MODEL_EXTERNAL blank unless you have a dedicated task-model ID.
- pgvector settings apply only with PostgreSQL; non-HA SQLite/Chroma ignores them.
- Keep Open WebUI at one replica in non-HA; HA requires at least two application and Docling replicas.
- THREAD_POOL_SIZE changes require an application rollout. Saved Admin settings can retain older values.
- Change kustomization.yaml defaults in place; do not duplicate their keys in settings.env.

CORS_ALLOW_ORIGIN is derived as https:// followed by OPENWEBUI_HOSTNAME; it is not a separate settings.env input.
HA Redis applies REDIS_MAXMEMORY on restart, including existing PVC configuration. Its container limit remains 1Gi.
Validate supported settings keys before rendering with bash ../tools/validate-settings.sh from the selected mode folder.

Sources: [mode settings](../ha/settings.env), [mode defaults](../ha/kustomization.yaml),
[shared workload defaults](../base/stack.yaml), [pgvector defaults](../base/check.py).
The matching non-ha files define the non-HA values.

Maintainer: regenerate with `python3 tools/generate-config-reference.py`.
Use `--check` to detect changes to the defaults listed here. The maintainer tool uses PyYAML.
