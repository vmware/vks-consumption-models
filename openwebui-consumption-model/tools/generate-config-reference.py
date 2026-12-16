#!/usr/bin/env python3
"""Generate the curated user-tunable defaults table; never run kubectl."""

import argparse
import ast
from pathlib import Path
import sys

import yaml


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = "docs/configuration_reference.md"
# Deliberately curated: these are tuning defaults, not every configurable field.
SETTINGS = (
    "DOCLING_PARAMS", "RAG_EMBEDDING_BATCH_SIZE", "RAG_EMBEDDING_CONCURRENT_REQUESTS",
    "ENABLE_ASYNC_EMBEDDING", "RAG_TOP_K", "THREAD_POOL_SIZE", "TASK_MODEL_EXTERNAL",
    "PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH", "PGVECTOR_USE_HALFVEC",
    "AIOHTTP_CLIENT_SESSION_SSL", "REQUESTS_VERIFY",
)
MODE_DEFAULTS = ("DATA_SIZE", "REDIS_SIZE", "OPENWEBUI_REPLICAS", "DOCLING_REPLICAS", "CHECK_TIMEOUT",
                 "ENABLE_RAG_LOCAL_WEB_FETCH", "ENABLE_LOCAL_WEB_FETCH")
DOCLING_DEFAULTS = ("DOCLING_NUM_THREADS", "OMP_NUM_THREADS", "DOCLING_SERVE_ENG_LOC_NUM_WORKERS",
                    "DOCLING_SERVE_MAX_SYNC_WAIT", "DOCLING_SERVE_MAX_DOCUMENT_TIMEOUT",
                    "DOCLING_SERVE_LOAD_MODELS_AT_BOOT")


def env_file(path):
    values = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, separator, value = line.partition("=")
            if not separator or key in values:
                raise ValueError(f"Invalid or duplicate setting in {path.name}")
            values[key] = value
    return values


def code(value):
    mark = chr(96)
    return mark + str(value).replace("|", "&#124;") + mark


def generate(root):
    profiles = {}
    for mode in ("ha", "non-ha"):
        config = yaml.safe_load((root / mode / "kustomization.yaml").read_text())
        generator = next(item for item in config["configMapGenerator"] if item["name"] == "openwebui-settings")
        literals = dict(item.split("=", 1) for item in generator["literals"])
        values = env_file(root / mode / "settings.env")
        if literals.keys() & values.keys():
            raise ValueError(f"Duplicate ConfigMap input in {mode}")
        profiles[mode] = {**literals, **values}
    # Read the two blank-input defaults from code rather than repeat their values.
    tree = ast.parse((root / "base/check.py").read_text())
    helper = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "pgvector_settings")
    fallbacks = {node.targets[0].id: ast.literal_eval(node.value.values[-1])
                 for node in helper.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.BoolOp)}
    pg_defaults = dict(zip(("PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH", "PGVECTOR_USE_HALFVEC"),
                           (fallbacks["raw_dimensions"], fallbacks["raw_halfvec"])))

    def display(key, value):
        if key in pg_defaults and value == "":
            return "blank → " + pg_defaults[key] + " for PostgreSQL"
        return value if value != "" else "blank (optional)"

    rows = []
    for key in SETTINGS + MODE_DEFAULTS:
        ha = profiles["ha"].get(key, "not used")
        non_ha = profiles["non-ha"].get(key, "not used")
        default = display(key, ha) if ha == non_ha else f"HA: {display(key, ha)}; non-HA: {display(key, non_ha)}"
        filename = "settings.env" if key in SETTINGS else "kustomization.yaml"
        rows.append((key, default, f"Selected mode's {filename}"))
    stack = list(yaml.safe_load_all((root / "base/stack.yaml").read_text()))
    deployments = {doc["metadata"]["name"]: doc for doc in stack if doc and doc["kind"] == "Deployment"}
    containers = {name: doc["spec"]["template"]["spec"]["containers"][0] for name, doc in deployments.items()}
    docling = {item["name"]: item["value"] for item in containers["docling-serve"]["env"]}
    rows.extend((key, docling[key], "base/stack.yaml") for key in DOCLING_DEFAULTS)
    webui = {item["name"]: item["value"] for item in containers["openwebui"]["env"] if "value" in item}
    rows.append(("ENABLE_RETRIEVAL_QUERY_GENERATION", webui["ENABLE_RETRIEVAL_QUERY_GENERATION"], "base/stack.yaml"))
    redis = next(doc for doc in yaml.safe_load_all((root / "ha/ha-resources.yaml").read_text())
                 if doc and doc["kind"] == "StatefulSet")
    redis_container = next(c for c in redis["spec"]["template"]["spec"]["containers"] if c["name"] == "redis")
    maxmemory = next(item["value"] for item in redis_container["env"] if item["name"] == "REDIS_MAXMEMORY")
    rows.append(("REDIS_MAXMEMORY (HA)", maxmemory, "ha/ha-resources.yaml"))
    for name in ("docling-serve", "openwebui"):
        resources = containers[name]["resources"]
        for resource in ("cpu", "memory"):
            requested = resources.get("requests", {}).get(resource, "not set")
            limit = resources.get("limits", {}).get(resource, "not set")
            rows.append((name + " " + resource + " request / limit", requested + " / " + limit, "base/stack.yaml"))
    lines = [
        "# User-tunable defaults", "",
        "<!-- Agent-maintained: update the curated generator and regenerate when these defaults change. -->",
        "",
        "Defaults we supply for application tuning, capacity and endpoint TLS verification.",
        "Values below come from the HA and non-HA deployment profiles.",
        "",
        "| Setting | Default | Where to change |",
        "| --- | --- | --- |",
    ]
    lines += ["| " + " | ".join(code(value) for value in row) + " |" for row in rows]
    lines += ["",
        "- Confirm the embedding endpoint supports batch size 64 and its token volume.",
        "- Leave TASK_MODEL_EXTERNAL blank unless you have a dedicated task-model ID.",
        "- pgvector settings apply only with PostgreSQL; non-HA SQLite/Chroma ignores them.",
        "- Keep Open WebUI at one replica in non-HA; HA requires at least two application and Docling replicas.",
        "- THREAD_POOL_SIZE changes require an application rollout. Saved Admin settings can retain older values.",
        "- Change kustomization.yaml defaults in place; do not duplicate their keys in settings.env.", "",
        "CORS_ALLOW_ORIGIN is derived as https:// followed by OPENWEBUI_HOSTNAME; it is not a separate settings.env input.",
        "HA Redis applies REDIS_MAXMEMORY on restart, including existing PVC configuration. Its container limit remains 1Gi.",
        "Validate supported settings keys before rendering with bash ../tools/validate-settings.sh from the selected mode folder.", "",
        "Sources: [mode settings](../ha/settings.env), [mode defaults](../ha/kustomization.yaml),",
        "[shared workload defaults](../base/stack.yaml), [pgvector defaults](../base/check.py).",
        "The matching non-ha files define the non-HA values.", "",
        "Maintainer: regenerate with " + code("python3 tools/generate-config-reference.py") + ".",
        "Use " + code("--check") + " to detect changes to the defaults listed here. The maintainer tool uses PyYAML.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = generate(ROOT)
    target = ROOT / OUTPUT
    if args.check:
        if not target.is_file() or target.read_text() != content:
            print(f"{OUTPUT} is stale; regenerate it", file=sys.stderr)
            return 1
        print(f"{OUTPUT} is up to date")
    else:
        target.write_text(content)
        print(f"Generated {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
