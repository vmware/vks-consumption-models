"""Create the configured empty database and pgvector; refuse existing application data."""
import os
import sys
from urllib.parse import quote, unquote, urlsplit

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict


def create_database(url):
    from check import pgvector_settings, prefixed_database_url
    dimensions, halfvec = pgvector_settings()
    vector_type = 'halfvec' if halfvec else 'vector'
    params = conninfo_to_dict(prefixed_database_url(url))
    target_name = params.get("dbname", "")
    if not target_name or target_name in {"postgres", "template0", "template1"}:
        raise ValueError("DATABASE_URL must name a fresh application database, not a maintenance database")
    if len(target_name.encode("utf-8")) > 63:
        raise ValueError("Database names must be at most 63 UTF-8 bytes")
    if not params.get("host") or not params.get("user"):
        raise ValueError("DATABASE_URL must specify the PostgreSQL server and role")
    params["connect_timeout"] = "15"
    params["options"] = "-c statement_timeout=120000 -c lock_timeout=15000"
    with psycopg.connect(**dict(params, dbname="postgres"), autocommit=True) as maintenance:
        owner = maintenance.execute("SELECT current_user").fetchone()[0]
        existing = maintenance.execute(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (target_name,)
        ).fetchone()
        if existing:
            if existing[0] != owner:
                raise ValueError("Refusing existing database owned by a different role")
            print(f"Database {target_name} exists; checking it is still empty", flush=True)
        else:
            maintenance.execute(
                sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0 ENCODING 'UTF8'").format(
                    sql.Identifier(target_name), sql.Identifier(owner)
                )
            )
            print(f"Created empty database {target_name}, owner {owner}", flush=True)
    with psycopg.connect(**params, autocommit=True) as target:
        populated = target.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n "
            "ON n.oid = c.relnamespace WHERE n.nspname <> 'information_schema' "
            "AND n.nspname NOT LIKE 'pg_%' AND c.relkind IN ('r','p','v','m','f','S'))"
        ).fetchone()[0]
        if populated:
            raise ValueError("Refusing populated database; no data was deleted or reset")
        target.execute("CREATE EXTENSION IF NOT EXISTS vector")
        version = target.execute(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        ).fetchone()
        if not version:
            raise RuntimeError("pgvector extension verification failed")
        # Check the selected type/capacity without creating application tables.
        # Open WebUI creates document_chunk and its indexes during bootstrap,
        # using the same settings supplied to this Job.
        target.execute(sql.SQL('SELECT NULL::{}({})').format(
            sql.Identifier(vector_type), sql.Literal(dimensions)))
        print(f"PASS: {target_name} is empty and pgvector {version[0]} is enabled", flush=True)
        print(f"PASS: vector storage {vector_type}({dimensions}); application tables/indexes initialize during bootstrap", flush=True)


def main():
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        if os.getenv('MODE') == 'ha':
            print('FAIL: HA requires DATABASE_URL for shared PostgreSQL; SQLite fallback is supported only in non-HA.', file=sys.stderr, flush=True)
            return 1
        print('WARNING: DATABASE_URL is empty; PostgreSQL creation skipped. Non-HA initializes persistent SQLite and local Chroma during bootstrap.', flush=True)
        return 0
    try:
        create_database(url)
    except Exception as exc:
        # Database client errors can contain connection information. Never log a DSN.
        message = str(exc)
        try:
            password = urlsplit(url).password or ""
        except ValueError:
            password = ""
        sensitive = {url, password, unquote(password), quote(unquote(password), safe="")}
        for value in sorted(sensitive, key=len, reverse=True):
            if value:
                message = message.replace(value, "[redacted]")
        print(f"FAIL: {type(exc).__name__}: {message}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
