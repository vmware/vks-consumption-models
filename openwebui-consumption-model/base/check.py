import asyncio
import json
import math
import ipaddress
import socket
import os
from pathlib import Path
import re
import ssl
import sys
import subprocess
import tempfile
import time
from urllib.parse import quote, unquote, urlsplit, urlunsplit
from urllib.request import Request, urlopen
import uuid

def require(value, message):
    if not value:
        raise RuntimeError(message)

def passed(message):
    print('PASS: ' + message, flush=True)

def enabled(name):
    return os.getenv(name, '').lower() == 'true'

def warning(message):
    if message not in NOTES:
        NOTES.append(message)
        print('WARNING: ' + message, flush=True)

def sqlite_url():
    return 'sqlite:///' + str(Path(os.getenv('DATA_DIR', '/app/backend/data')) / 'webui.db')

def deployment_mode():
    # Accept the old input without changing existing non_ha database names.
    value = os.getenv('MODE', '')
    return 'non-ha' if value == 'standalone' else value

def local_database():
    return deployment_mode() == 'non-ha' and os.getenv('DATABASE_URL', '').strip() in ('', sqlite_url())

def local_backend_probe(directory=None):
    """Exercise both embedded stores across separate processes, without model downloads."""
    folder = Path(directory or os.getenv('DATA_DIR', '/app/backend/data'))
    folder.mkdir(parents=True, exist_ok=True)
    code = '''
import sqlite3, sys
from pathlib import Path
import chromadb
root, phase = Path(sys.argv[1]), sys.argv[2]
with sqlite3.connect(root / 'probe.db') as db:
    if phase == 'write':
        db.execute('CREATE TABLE probe (value TEXT)')
        db.execute('INSERT INTO probe VALUES (?)', ('persistent',))
    else:
        assert db.execute('SELECT value FROM probe').fetchone()[0] == 'persistent'
client = chromadb.PersistentClient(path=str(root / 'vectors'),
    settings=chromadb.Settings(anonymized_telemetry=False))
if phase == 'write':
    collection = client.create_collection('openwebui-storage-probe', embedding_function=None)
    collection.add(ids=['probe'], embeddings=[[1.0, 0.0, 0.0]], documents=['persistent'])
else:
    collection = client.get_collection('openwebui-storage-probe', embedding_function=None)
    result = collection.query(query_embeddings=[[1.0, 0.0, 0.0]], n_results=1)
    assert result['ids'] == [['probe']]
    assert result['documents'] == [['persistent']]
'''
    with tempfile.TemporaryDirectory(prefix='.openwebui-db-probe-', dir=folder) as temporary:
        for phase in ('write', 'read'):
            result = subprocess.run([sys.executable, '-c', code, temporary, phase],
                env=dict(os.environ, ANONYMIZED_TELEMETRY='False', OMP_NUM_THREADS='1',
                         OPENBLAS_NUM_THREADS='1', RAYON_NUM_THREADS='1'),
                capture_output=True, text=True, timeout=120)
            require(result.returncode == 0, 'SQLite/Chroma persistence probe failed: ' + result.stderr[-4000:])
    passed('SQLite and local Chroma write/read/search across process restarts')

def verify_local_database(directory=None):
    """Inspect the live persistent stores read-only, without another Chroma writer."""
    import sqlite3
    root = Path(directory or os.getenv('DATA_DIR', '/app/backend/data'))
    for path in (root / 'webui.db', root / 'vector_db' / 'chroma.sqlite3'):
        require(path.is_file(), f'Persistent database missing: {path}; inspect bootstrap and PVC mounts')
        with sqlite3.connect('file:' + quote(str(path), safe='/') + '?mode=ro', uri=True, timeout=10) as db:
            require(db.execute('PRAGMA quick_check').fetchone()[0] == 'ok', f'SQLite integrity check failed: {path}')
            if path.name == 'webui.db':
                require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='user'").fetchone(),
                        'Persistent Open WebUI database has not been bootstrapped')
    passed('Persistent SQLite application schema and Chroma database integrity')

def pgvector_settings():
    """Resolve the deployment defaults before importing Open WebUI configuration."""
    raw_dimensions = os.getenv('PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH', '').strip() or '4000'
    raw_halfvec = os.getenv('PGVECTOR_USE_HALFVEC', '').strip().lower() or 'true'
    require(raw_halfvec in ('true', 'false'), 'PGVECTOR_USE_HALFVEC must be true or false')
    try:
        dimensions = int(raw_dimensions)
    except ValueError:
        raise RuntimeError('PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH must be an integer') from None
    halfvec = raw_halfvec == 'true'
    maximum = 4000 if halfvec else 2000
    require(0 < dimensions <= maximum,
            f'PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH must be 1..{maximum} for indexed '
            + ('halfvec' if halfvec else 'vector') + ' storage')
    return dimensions, halfvec

def prefixed_database_url(url):
    """Scope database names to the cluster prefix and mode, without changing credentials."""
    url = url.strip()
    prefix = os.getenv('CLUSTER_NAME_PREFIX', '').strip()
    if not url or not prefix:
        return url
    require(len(prefix) <= 40 and re.fullmatch(r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?', prefix),
            'CLUSTER_NAME_PREFIX must be 1..40 lowercase letters, digits or hyphens, starting/ending alphanumeric')
    mode = deployment_mode()
    require(mode in ('ha', 'non-ha'), 'MODE must be ha or non-ha for database naming')
    parsed = urlsplit(url)
    if parsed.scheme not in ('postgres', 'postgresql', 'postgresql+psycopg', 'postgresql+psycopg2'):
        raise ValueError('DATABASE_URL must be a PostgreSQL URL')
    name = unquote(parsed.path.removeprefix('/'))
    if not name or name in ('postgres', 'template0', 'template1'):
        raise ValueError('DATABASE_URL must name an application database, not a maintenance database')
    # Cluster prefixes cannot contain underscores, so this conversion preserves
    # distinct valid prefixes while making conventional PostgreSQL names.
    scope = prefix.replace('-', '_') + ('_ha_' if mode == 'ha' else '_non_ha_')
    if not name.startswith(scope):
        name = scope + name
    if len(name.encode('utf-8')) > 63:
        raise ValueError('Prefixed database name exceeds PostgreSQL limit of 63 UTF-8 bytes; shorten the prefix or database name')
    return urlunsplit(parsed._replace(path='/' + quote(name, safe='')))

def retry(name, action):
    for attempt in range(30):
        try:
            return action()
        except Exception:
            if attempt == 29:
                raise
            print(f'Waiting for {name} ({attempt + 1}/30)...', flush=True)
            time.sleep(5)

def http(url, payload=None, headers=None, timeout=60, verify_name="AIOHTTP_CLIENT_SESSION_SSL"):
    if os.getenv(verify_name, 'true').lower() == 'false':
        context = ssl._create_unverified_context()
    else:
        context = ssl.create_default_context(
            cafile=(os.getenv('REQUESTS_CA_BUNDLE') if verify_name == 'REQUESTS_VERIFY'
                    else os.getenv('AIOHTTP_CLIENT_SSL_CERT_FILE')) or os.getenv('SSL_CERT_FILE') or None)
    headers = dict(headers or {})
    data = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(payload).encode()
    with urlopen(Request(url, data=data, headers=headers), context=context,
                 timeout=timeout) as response:
        return json.load(response)

def engine_for(url):
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    parsed = make_url(url)
    require(parsed.get_backend_name() == 'postgresql', 'Expected a PostgreSQL URL')
    return create_engine(parsed.set(drivername='postgresql+psycopg'),
                         connect_args={'connect_timeout': 10}, pool_pre_ping=True)

def validate_hostname():
    hostname = os.getenv('OPENWEBUI_HOSTNAME', '')
    require(hostname and 'SET_' not in hostname and 'CHANGE_ME' not in hostname,
            'Fill in OPENWEBUI_HOSTNAME in settings.env')
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        require(len(hostname) <= 253 and '.' in hostname and all(
            re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
            for label in hostname.split('.')), 'OPENWEBUI_HOSTNAME must be a DNS FQDN')
        return hostname
    raise RuntimeError('OPENWEBUI_HOSTNAME must be a DNS FQDN, never an IP address')


def openwebui_version():
    # The official container copies the backend source and /app/package.json;
    # it does not need an installed open-webui Python distribution. Read the
    # same version file as open_webui.env without importing application modules
    # (which can initialize caches/configuration during a pre-check).
    manifest = Path('/app/package.json')
    if manifest.is_file():
        try:
            value = json.loads(manifest.read_text(encoding='utf-8'))['version']
        except (OSError, ValueError, KeyError, TypeError):
            raise RuntimeError('Cannot read the Open WebUI version from /app/package.json') from None
        require(isinstance(value, str) and bool(value), 'Invalid Open WebUI version in /app/package.json')
        return value
    # Support images that install the application as a Python distribution.
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version('open-webui')
    except PackageNotFoundError:
        raise RuntimeError('Cannot determine Open WebUI version: /app/package.json and installed package metadata are both absent') from None


def validate():
    validate_hostname()
    require(deployment_mode() in ('ha', 'non-ha'), 'MODE must be ha or non-ha')
    require(os.getenv('MODE') != 'ha' or os.getenv('DATABASE_URL', '').strip(),
            'HA requires DATABASE_URL for shared PostgreSQL; SQLite fallback is supported only in non-HA')
    require(os.getenv('STORAGE_PROVIDER') == 'local', 'Uploads must use the local PVC')
    required = ['WEBUI_SECRET_KEY',
                'WEBUI_ADMIN_EMAIL', 'WEBUI_ADMIN_NAME', 'WEBUI_ADMIN_PASSWORD', 'STORAGE_CLASS']
    if os.getenv('OPENAI_API_BASE_URL', '').strip():
        required.extend(['OPENAI_API_BASE_URL', 'DEFAULT_MODELS'])
    if os.getenv('RAG_OPENAI_API_BASE_URL', '').strip():
        required.extend(['RAG_OPENAI_API_BASE_URL', 'RAG_EMBEDDING_MODEL'])
    if os.getenv('DATABASE_URL', '').strip():
        required.append('DATABASE_URL')
    if os.environ['MODE'] == 'ha':
        required.append('REDIS_PASSWORD')
        require(re.fullmatch(r'[0-9a-fA-F]{32,}', os.getenv('REDIS_PASSWORD', '')),
                'REDIS_PASSWORD must be 32+ hexadecimal characters')
        require(os.getenv('REDIS_PASSWORD') != os.getenv('WEBUI_SECRET_KEY'), 'Use different Redis and signing secrets')
    for name in required:
        value = os.getenv(name, '')
        require(value and 'CHANGE_ME' not in value and 'SET_' not in value, 'Fill in ' + name)
        require(not value.startswith(('"', "'")), 'Do not wrap env-file values in quotes: ' + name)
    optional = [] if local_database() else ['PGVECTOR_DB_URL']
    if os.getenv('OPENAI_API_BASE_URL', '').strip():
        optional.append('OPENAI_API_KEY')
    if os.getenv('RAG_OPENAI_API_BASE_URL', '').strip():
        optional.append('RAG_OPENAI_API_KEY')
    for name in optional:
        require(not any(x in os.getenv(name, '') for x in ('CHANGE_ME', 'SET_')), 'Fill in ' + name + ' or leave it blank')
    require(len(os.environ['WEBUI_SECRET_KEY']) >= 32, 'WEBUI_SECRET_KEY must be 32+ characters')
    if local_database():
        require(int(os.getenv('OPENWEBUI_REPLICAS', '1')) == 1, 'SQLite fallback requires exactly one Open WebUI replica')
        import sqlite3, chromadb, aiosqlite
    else:
        pgvector_settings()
    detected_version = openwebui_version()
    expected_version = os.getenv('OPENWEBUI_EXPECTED_VERSION', '0.12.4')
    require(detected_version == expected_version,
            f'Expected Open WebUI {expected_version}; detected {detected_version}')
    require('@' in os.environ['WEBUI_ADMIN_EMAIL'], 'Set a valid WEBUI_ADMIN_EMAIL')
    require(re.fullmatch(os.getenv('PASSWORD_VALIDATION_REGEX_PATTERN', r'(?s).{8,}'), os.environ['WEBUI_ADMIN_PASSWORD']), 'WEBUI_ADMIN_PASSWORD does not meet the configured password policy')
    for flag in ('REQUESTS_VERIFY', 'AIOHTTP_CLIENT_SESSION_SSL'):
        require(os.getenv(flag, 'true').lower() in ('true', 'false'), 'Use true or false for ' + flag)
    import aiohttp, sqlalchemy, psycopg, redis, requests
    passed('Configuration and bundled Python dependencies')


def database(bootstrap):
    if local_database():
        warning('DATABASE_URL is empty; non-HA uses persistent SQLite and local Chroma on the application PVC. '
                'This fallback provides no database replica redundancy; pgvector settings are not used.')
        local_backend_probe()
        return
    require(os.getenv('DATABASE_URL', '').strip(), 'HA requires DATABASE_URL for shared PostgreSQL')
    from sqlalchemy import text
    dimensions, halfvec = pgvector_settings()
    vector_type = 'halfvec' if halfvec else 'vector'
    app = engine_for(os.environ['DATABASE_URL'])
    with app.connect() as conn:
        db, user = conn.execute(text('SELECT current_database(), current_user')).one()
        passed(f'PostgreSQL connection: database={db}, user={user}')
    app.dispose()
    vector = engine_for(os.getenv('PGVECTOR_DB_URL') or os.environ['DATABASE_URL'])
    with vector.begin() as conn:
        version = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar()
        if not version:
            available = conn.execute(text("SELECT 1 FROM pg_available_extensions WHERE name='vector'")).scalar()
            require(available, 'Install pgvector on the PostgreSQL server first')
            if not bootstrap and enabled('BOOTSTRAP_CREATE_VECTOR_EXTENSION'):
                CHECKED_LATER.append(('bootstrap', 'pgvector extension creation (explicitly enabled)'))
                return
            require(bootstrap and enabled('BOOTSTRAP_CREATE_VECTOR_EXTENSION'),
                    'Enable the vector extension in the selected database first')
            conn.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
            version = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar()
        require(conn.execute(text(f"SELECT '[1,2,3]'::{vector_type} <-> '[1,2,3]'::{vector_type}")).scalar() == 0,
                'pgvector distance operator failed')
        conn.execute(text(f'SELECT NULL::{vector_type}({dimensions})'))
        column = conn.execute(text("SELECT format_type(atttypid, atttypmod) FROM pg_attribute WHERE attrelid=to_regclass('document_chunk') AND attname='vector' AND NOT attisdropped")).scalar()
        expected = f'{vector_type}({dimensions})'
        require(column is None or column == expected,
                f'Existing vector column {column} differs from configured {expected}; migration is required')
        passed(f'pgvector {version}, distance operator, dimensions={expected}')
    vector.dispose()

def redis_checks():
    import redis
    from redis.sentinel import Sentinel
    password = os.environ['REDIS_PASSWORD']
    hosts = [(host, 26379) for host in os.environ['REDIS_SENTINEL_HOSTS'].split(',')]
    sentinel = Sentinel(hosts, sentinel_kwargs={'password': password,
        'socket_connect_timeout': 3, 'socket_timeout': 5}, password=password,
        socket_connect_timeout=3, socket_timeout=5)
    try:
        primary = sentinel.discover_master('mymaster')
        for peer in sentinel.sentinels:
            require(peer.ping(), 'Sentinel ping failed')
            require('OK' in str(peer.execute_command('SENTINEL', 'CKQUORUM', 'mymaster')),
                    'Sentinel quorum failed')
        roles = []
        for host, _ in hosts:
            client = redis.Redis(host=host, port=6379, password=password,
                decode_responses=True, socket_connect_timeout=3, socket_timeout=5)
            try:
                info = client.info('replication')
                roles.append(info['role'])
                if info['role'] == 'slave':
                    require(info['master_link_status'] == 'up', 'Redis replica link is down')
            finally:
                client.close()
        require(roles.count('master') == 1 and roles.count('slave') == 2,
                'Expected one Redis primary and two healthy replicas')
        for db in (0, 1):
            client = sentinel.master_for('mymaster', db=db, decode_responses=True)
            key = 'openwebui-ha-check:' + uuid.uuid4().hex
            try:
                client.set(key, 'ok', ex=60)
                require(client.get(key) == 'ok', 'Redis read/write failed')
            finally:
                client.delete(key)
                client.close()
            passed(f'Redis database {db} read/write/delete')
        passed(f'3 Sentinels, quorum, 1 primary + 2 replicas; primary={primary[0]}:{primary[1]}')
    finally:
        for peer in sentinel.sentinels:
            peer.close()

def models():
    embedding_url = os.getenv('RAG_OPENAI_API_BASE_URL', '').strip()
    chat_url = os.getenv('OPENAI_API_BASE_URL', '').strip()
    if embedding_url:
        headers = {}
        if os.getenv('RAG_OPENAI_API_KEY'):
            headers['Authorization'] = 'Bearer ' + os.environ['RAG_OPENAI_API_KEY']
        result = http(embedding_url.rstrip('/') + '/embeddings',
            payload={'model': os.environ['RAG_EMBEDDING_MODEL'],
                     'input': ['Open WebUI VKS verification'], 'encoding_format': 'float'},
            headers=headers, timeout=120, verify_name='REQUESTS_VERIFY')
        vector = result['data'][0]['embedding']
        require(isinstance(vector, list) and vector and
                all(isinstance(v, (int, float)) and math.isfinite(v) for v in vector),
                'Embedding API returned an invalid vector')
        if local_database():
            passed(f'Embedding model {os.environ["RAG_EMBEDDING_MODEL"]}: {len(vector)} dimensions (local Chroma)')
        else:
            capacity, _ = pgvector_settings()
            require(len(vector) <= capacity,
                    f'Embedding output has {len(vector)} dimensions, exceeding pgvector capacity {capacity}; '
                    'select a compatible model or database configuration to avoid truncation')
            passed(f'Embedding model {os.environ["RAG_EMBEDDING_MODEL"]}: {len(vector)} dimensions '
                   f'(pgvector capacity {capacity}; shorter vectors are zero-padded)')
    else:
        warning('RAG_OPENAI_API_BASE_URL is empty; embedding API checks were skipped. '
                'Configure an embedding provider in Admin Settings > Documents before using RAG.')
    if chat_url:
        headers = {}
        if os.getenv('OPENAI_API_KEY'):
            headers['Authorization'] = 'Bearer ' + os.environ['OPENAI_API_KEY']
        result = http(chat_url.rstrip('/') + '/models', headers=headers)
        require(os.environ['DEFAULT_MODELS'] in [m['id'] for m in result['data']],
                'DEFAULT_MODELS must exactly match an ID returned by the chat endpoint /models')
        passed('Chat endpoint /models and configured model ID')
    else:
        warning('OPENAI_API_BASE_URL is empty; chat API checks were skipped. '
                'Configure a model provider in Admin Settings > Connections before chatting.')

def docling(convert, base=None):
    base = (base or os.environ['DOCLING_SERVER_URL']).rstrip('/')
    http(base + '/health')
    if convert:
        import requests
        with open('/ha/sample-document.pdf', 'rb') as pdf:
            response = requests.post(base + '/v1/convert/file',
                files={'files': ('ha-check.pdf', pdf, 'application/pdf')},
                data={'to_formats': 'md'}, timeout=1860)
        response.raise_for_status()
        result = response.json()
        require('VKS-DOCLING-7429' in (result.get('document') or {}).get('md_content', ''),
                'Docling did not extract the sample PDF marker')
        passed('Docling PDF-to-Markdown conversion')
    else:
        passed('Docling health')

def configured_values():
    values = {'rag.content_extraction_engine': 'docling',
        'rag.docling_server_url': os.environ['DOCLING_SERVER_URL'],
        'task.query.retrieval.enable': True,
        # Keep the external embedding engine selected so an empty endpoint never
        # causes a local model download during startup.
        'rag.embedding_engine': 'openai',
        'rag.embedding_model': os.getenv('RAG_EMBEDDING_MODEL', '') if os.getenv('RAG_OPENAI_API_BASE_URL') else '',
        'rag.openai.api_base_url': os.getenv('RAG_OPENAI_API_BASE_URL', ''),
        'rag.openai.api_key': os.getenv('RAG_OPENAI_API_KEY', '') if os.getenv('RAG_OPENAI_API_BASE_URL') else '',
        'openai.enable': True,
        'openai.api_base_urls': [os.environ['OPENAI_API_BASE_URL']] if os.getenv('OPENAI_API_BASE_URL') else [],
        'openai.api_keys': [os.getenv('OPENAI_API_KEY', '')] if os.getenv('OPENAI_API_BASE_URL') else []}
    return values

async def initialize():
    # Import runs the version-pinned application's Alembic migrations ONCE.
    from open_webui.config import seed_registered_defaults
    await seed_registered_defaults()
    from open_webui.models.config import Config
    # Seed missing rows only; preserve settings changed in the Admin UI.
    await Config.seed_defaults(configured_values())
    if local_database():
        from open_webui.retrieval.vector.dbs.chroma import ChromaClient
        ChromaClient().client.heartbeat()
    else:
        from open_webui.retrieval.vector.dbs.pgvector import PgvectorClient
        PgvectorClient()
    from open_webui.utils.auth import create_admin_user
    await create_admin_user(os.environ['WEBUI_ADMIN_EMAIL'], os.environ['WEBUI_ADMIN_PASSWORD'], os.environ['WEBUI_ADMIN_NAME'])
    if local_database():
        verify_local_database()
    passed('Application migrations, saved configuration and ' + ('persistent SQLite/Chroma' if local_database() else 'pgvector tables/indexes'))

async def runtime():
    from open_webui.config import Config
    for key, expected in configured_values().items():
        if await Config.get(key) != expected:
            warning('Database-persisted setting differs from the input seed: ' + key)
    require(not enabled('ENABLE_DB_MIGRATIONS'), 'Replica schema migrations must be disabled')
    expected = 'chroma' if local_database() else 'pgvector'
    require(os.getenv('VECTOR_DB') == expected, 'VECTOR_DB must be ' + expected)
    if local_database():
        verify_local_database()
    require(os.getenv('STORAGE_PROVIDER') == 'local', 'Unexpected storage provider')
    if os.environ['MODE'] == 'ha':
        require(os.getenv('WEBSOCKET_MANAGER') == 'redis', 'Redis websocket manager is missing')
    else:
        require(not os.getenv('REDIS_URL'), 'Non-HA must not use Redis')
    require(os.getenv('UVICORN_WORKERS') == '1', 'Each pod must use one worker')
    http('http://127.0.0.1:8080/health')
    passed('Running replica health, saved configuration and application environment')


# Shared implementation for pre-check, bootstrap, post-check and application launch.
# This file runs in the supplied Open WebUI image, never on the customer's laptop.
NOTES = []
VERIFIED = []
CHECKED_LATER = []
INFO = []
UI_ACCESS = []
TOKEN_DIR = Path('/var/run/secrets/kubernetes.io/serviceaccount')


def configure():
    """Set derived application values before importing any Open WebUI modules."""
    os.environ['MODE'] = deployment_mode()
    defaults = {
        'DATA_DIR': '/app/backend/data', 'CACHE_DIR': '/app/backend/data/cache',
        'HOME': '/runtime', 'STATIC_DIR': '/runtime/static', 'UVICORN_WORKERS': '1',
        'ENABLE_DB_MIGRATIONS': 'False', 'WEBUI_AUTH': 'True', 'ENABLE_OLLAMA_API': 'False',
        'ENABLE_OPENAI_API': 'True', 'RAG_EMBEDDING_ENGINE': 'openai', 'VECTOR_DB': 'pgvector',
        'PGVECTOR_CREATE_EXTENSION': 'False',
        'CONTENT_EXTRACTION_ENGINE': 'docling', 'DOCLING_SERVER_URL': 'http://docling-serve:5001',
        'ENABLE_RETRIEVAL_QUERY_GENERATION': 'true',
        'STORAGE_PROVIDER': 'local', 'ENABLE_WEBSOCKET_SUPPORT': 'True',
        'SCARF_NO_ANALYTICS': 'True', 'DO_NOT_TRACK': 'True',
    }
    os.environ.update(defaults)
    # The ingress serves the UI and API from this HTTPS origin. Set it before
    # Open WebUI imports its HTTP and Socket.IO CORS configuration.
    os.environ['CORS_ALLOW_ORIGIN'] = 'https://' + os.getenv('OPENWEBUI_HOSTNAME', '').strip()
    for name in ('DATABASE_URL', 'OPENAI_API_BASE_URL', 'RAG_OPENAI_API_BASE_URL'):
        os.environ[name] = os.getenv(name, '').strip()
    if local_database():
        os.environ['DATABASE_URL'] = sqlite_url()
        os.environ['VECTOR_DB'] = 'chroma'
        os.environ['PGVECTOR_DB_URL'] = ''
        os.environ['CHROMA_HTTP_HOST'] = ''
        os.environ['ANONYMIZED_TELEMETRY'] = 'False'
        # Open WebUI parses these even with Chroma selected; omit unused inputs
        # so empty or irrelevant pgvector settings cannot prevent SQLite startup.
        os.environ.pop('PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH', None)
        os.environ.pop('PGVECTOR_USE_HALFVEC', None)
    else:
        dimensions, halfvec = pgvector_settings()
        os.environ['PGVECTOR_INITIALIZE_MAX_VECTOR_LENGTH'] = str(dimensions)
        os.environ['PGVECTOR_USE_HALFVEC'] = str(halfvec)
        os.environ['DATABASE_URL'] = prefixed_database_url(os.environ['DATABASE_URL'])
        os.environ['PGVECTOR_DB_URL'] = prefixed_database_url(os.getenv('PGVECTOR_DB_URL', '')) or os.environ['DATABASE_URL']
    if not os.environ['RAG_OPENAI_API_BASE_URL']:
        os.environ['RAG_EMBEDDING_MODEL'] = ''
    if os.getenv('MODE') == 'ha':
        hosts = ','.join(f'openwebui-redis-{i}.openwebui-redis-headless.{namespace()}.svc.'
                         + os.getenv('CLUSTER_DOMAIN', 'cluster.local') for i in range(3))
        os.environ.update(WEBSOCKET_MANAGER='redis', REDIS_SENTINEL_HOSTS=hosts,
            WEBSOCKET_SENTINEL_HOSTS=hosts, REDIS_SENTINEL_PORT='26379',
            WEBSOCKET_SENTINEL_PORT='26379', REDIS_SOCKET_CONNECT_TIMEOUT='5',
            WEBSOCKET_REDIS_OPTIONS='{"socket_connect_timeout":5}',
            REDIS_URL=f'redis://:{os.getenv("REDIS_PASSWORD", "")}@mymaster:6379/0',
            WEBSOCKET_REDIS_URL=f'redis://:{os.getenv("REDIS_PASSWORD", "")}@mymaster:6379/1')
    else:
        for key in ('REDIS_URL', 'WEBSOCKET_REDIS_URL', 'REDIS_SENTINEL_HOSTS',
                    'WEBSOCKET_SENTINEL_HOSTS', 'WEBSOCKET_MANAGER'):
            os.environ.pop(key, None)
    # Open WebUI's aiohttp helper accepts an explicit CA file. The shared bundle
    # also supplies requests and libpq through their documented settings/URL.
    if os.getenv('SSL_CERT_FILE'):
        os.environ['AIOHTTP_CLIENT_SSL_CERT_FILE'] = os.environ['SSL_CERT_FILE']


def namespace():
    return os.getenv('POD_NAMESPACE') or (TOKEN_DIR / 'namespace').read_text().strip()


def api(path, method='GET', body=None, missing=False):
    from urllib.error import HTTPError
    token_dir = Path('/ha-token') if Path('/ha-token/token').exists() else TOKEN_DIR
    host = os.environ['KUBERNETES_SERVICE_HOST']
    if ':' in host:
        host = '[' + host + ']'
    url = f'https://{host}:{os.getenv("KUBERNETES_SERVICE_PORT_HTTPS", "443")}{path}'
    headers = {'Authorization': 'Bearer ' + (token_dir / 'token').read_text().strip()}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers['Content-Type'] = 'application/json'
    try:
        with urlopen(Request(url, data=data, method=method, headers=headers),
                     context=ssl.create_default_context(cafile=str(token_dir / 'ca.crt')),
                     timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        if missing and exc.code == 404:
            return None
        # Kubernetes errors may echo submitted Secrets or Pod environment values.
        raise RuntimeError(f'Kubernetes API {method} {path.split("?")[0]} returned HTTP {exc.code}') from None


def wait_for(description, action):
    deadline = time.monotonic() + int(os.getenv('CHECK_TIMEOUT', '1800'))
    while time.monotonic() < deadline:
        result = action()
        if result:
            return result
        time.sleep(5)
    raise RuntimeError('Timed out waiting for ' + description + '; inspect Pod events with kubectl describe')


def record(message):
    VERIFIED.append(message)
    passed(message)


def pod_security():
    return {'runAsNonRoot': True, 'runAsUser': 1000, 'runAsGroup': 1000,
            'fsGroup': 1000, 'seccompProfile': {'type': 'RuntimeDefault'}}


def storage_probe(access_mode, suffix):
    """Temporary consumer also handles StorageClasses with WaitForFirstConsumer."""
    prefix = '/api/v1/namespaces/' + namespace()
    name = 'openwebui-storage-check-' + uuid.uuid4().hex[:10]
    labels = {'openwebui.example/probe': 'true'}
    pod_created = pvc_created = False
    try:
        api(prefix + '/persistentvolumeclaims', 'POST', {
            'apiVersion': 'v1', 'kind': 'PersistentVolumeClaim',
            'metadata': {'name': name, 'labels': labels}, 'spec': {
                'accessModes': [access_mode], 'storageClassName': os.environ['STORAGE_CLASS'],
                'resources': {'requests': {'storage': '1Gi'}}}})
        pvc_created = True
        pod = {'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': name, 'labels': labels},
               'spec': {'restartPolicy': 'Never', 'automountServiceAccountToken': False,
                   'securityContext': pod_security(), 'activeDeadlineSeconds': 600,
                   'containers': [{'name': 'probe', 'image': os.environ['CHECK_IMAGE'],
                       'command': ['python', '-c',
                           'from pathlib import Path; p=Path("/probe/test"); p.write_text("ok"); '
                           'assert p.read_text()=="ok"; p.unlink(); print("Storage I/O OK")'],
                       'securityContext': {'allowPrivilegeEscalation': False, 'capabilities': {'drop': ['ALL']}},
                       'resources': {'requests': {'cpu': '50m', 'memory': '64Mi'},
                                     'limits': {'cpu': '250m', 'memory': '128Mi'}},
                       'volumeMounts': [{'name': 'probe', 'mountPath': '/probe'}]}],
                   'volumes': [{'name': 'probe', 'persistentVolumeClaim': {'claimName': name}}]}}
        if os.getenv('IMAGE_PULL_SECRET'):
            pod['spec']['imagePullSecrets'] = [{'name': os.environ['IMAGE_PULL_SECRET']}]
        if local_database():
            container = pod['spec']['containers'][0]
            container['command'][2] += '; import sys; sys.path.insert(0,"/ha"); import check; check.local_backend_probe("/probe")'
            container['volumeMounts'].append({'name': 'scripts', 'mountPath': '/ha', 'readOnly': True})
            container['resources'] = {'requests': {'cpu': '100m', 'memory': '256Mi'},
                                      'limits': {'cpu': '1', 'memory': '1Gi'}}
            pod['spec']['volumes'].append({'name': 'scripts', 'configMap': {'name': os.environ['CHECK_SCRIPTS']}})
        api(prefix + '/pods', 'POST', pod)
        pod_created = True
        def done():
            item = api(prefix + '/pods/' + name)
            phase = item.get('status', {}).get('phase')
            require(phase != 'Failed', 'Storage probe failed: inspect pod/' + name)
            return phase == 'Succeeded'
        wait_for(access_mode + ' storage probe', done)
        claim = api(prefix + '/persistentvolumeclaims/' + name)
        require(claim.get('status', {}).get('phase') == 'Bound', 'Storage test PVC did not bind')
        record(access_mode + ' PVC provisioning and non-root read/write/delete (' + suffix + ')')
        if local_database():
            record('SQLite and Chroma persistence/search on provisioned ReadWriteOnce storage')
    finally:
        if pod_created:
            api(prefix + '/pods/' + name, 'DELETE', {'propagationPolicy': 'Foreground'}, missing=True)
        if pvc_created:
            api(prefix + '/persistentvolumeclaims/' + name, 'DELETE', {}, missing=True)
        # Wait for consumer finalizers; a hard Job interruption needs the documented cleanup.
        if pod_created or pvc_created:
            wait_for('temporary storage resource cleanup', lambda:
                not api(prefix + '/pods/' + name, missing=True) and
                not api(prefix + '/persistentvolumeclaims/' + name, missing=True))


INGRESS_CLASS = 'contour'


def ingress_check():
    contour_namespace = 'tanzu-system-ingress'
    cls = api('/apis/networking.k8s.io/v1/ingressclasses/' + INGRESS_CLASS)
    require(cls.get('spec', {}).get('controller') == 'projectcontour.io/ingress-controller',
            'Contour ingress class missing or wrong controller; check Supervisor AddonInstall')
    minimum = 2 if os.environ['MODE'] == 'ha' else 1
    controller = api('/apis/apps/v1/namespaces/' + contour_namespace + '/deployments/contour')
    status = controller.get('status', {})
    require(status.get('observedGeneration', 0) >= controller['metadata']['generation'] and
            status.get('availableReplicas', 0) >= minimum,
            f'Contour requires {minimum} available replicas; check its AddonInstall configuration')
    lb = api('/api/v1/namespaces/' + contour_namespace + '/services/envoy')
    require(lb.get('spec', {}).get('type') == 'LoadBalancer', 'Envoy must be a LoadBalancer Service; configure through the supported add-on settings')
    ports = {(p['port'], p.get('protocol', 'TCP')) for p in lb['spec'].get('ports', [])}
    require({(80, 'TCP'), (443, 'TCP')} <= ports, 'Envoy requires TCP ports 80 and 443')
    require(lb.get('status', {}).get('loadBalancer', {}).get('ingress'), 'Envoy LoadBalancer address pending; check L4 provider/address pool')
    slices = api('/apis/discovery.k8s.io/v1/namespaces/' + contour_namespace + '/endpointslices?labelSelector=kubernetes.io%2Fservice-name%3Denvoy')['items']
    nodes = {ep['nodeName'] for item in slices for ep in item.get('endpoints', [])
             if ep.get('nodeName') and ep.get('conditions', {}).get('ready') and not ep.get('conditions', {}).get('terminating')}
    require(len(nodes) >= minimum, f'Envoy requires Ready endpoints on {minimum} distinct nodes')
    for crd in ('certificates.cert-manager.io', 'issuers.cert-manager.io', 'clusterissuers.cert-manager.io'):
        item = api('/apis/apiextensions.k8s.io/v1/customresourcedefinitions/' + crd)
        require(any(c['type'] == 'Established' and c['status'] == 'True' for c in item.get('status', {}).get('conditions', [])), 'cert-manager CRD not Established: ' + crd)
    cert = api('/apis/apps/v1/namespaces/cert-manager/deployments/cert-manager')
    require(cert.get('status', {}).get('observedGeneration', 0) >= cert['metadata']['generation'] and cert.get('status', {}).get('availableReplicas', 0) >= 1,
            'cert-manager controller is not available; check its Supervisor AddonInstall')
    record('Contour, Envoy L4 LoadBalancer, node spread and cert-manager controller/CRDs ready')
    return lb


def dns_check(lb, strict):
    expected = set()
    addresses = lb['status']['loadBalancer']['ingress']
    for item in addresses:
        if item.get('ip'):
            expected.add(str(ipaddress.ip_address(item['ip'])))
        elif item.get('hostname'):
            expected.update(x[4][0] for x in socket.getaddrinfo(item['hostname'], None))
    hostname = validate_hostname()
    try:
        actual = {x[4][0] for x in socket.getaddrinfo(hostname, None)}
        require(actual and actual <= expected, f'DNS for {hostname} must resolve only to Envoy address(es): {", ".join(sorted(expected))}; got {", ".join(sorted(actual))}')
    except (OSError, RuntimeError) as exc:
        message = f'DNS for {hostname}: {exc}. Set DNS to Envoy: {", ".join(sorted(expected))}'
        if strict:
            raise RuntimeError(message) from None
        warning(message)
    record('Envoy LoadBalancer address(es): ' + ', '.join(sorted(expected)))


async def websocket_check(ui, context):
    """Check a TLS WebSocket upgrade and Engine.IO open packet, without user credentials."""
    import aiohttp
    require(ui.startswith('https://'), 'WebSocket verification requires HTTPS')
    url = 'wss://' + ui[len('https://'):] + '/ws/socket.io/?EIO=4&transport=websocket'
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        async with asyncio.timeout(30):
            async with session.ws_connect(url, ssl=context, origin=ui) as ws:
                message = await ws.receive(timeout=20)
                require(message.type == aiohttp.WSMsgType.TEXT and message.data.startswith('0'),
                        'WebSocket upgrade did not return an Engine.IO open packet')
                opened = json.loads(message.data[1:])
                require(isinstance(opened, dict) and bool(opened.get('sid')),
                        'Invalid Engine.IO session response')
    record('TLS WebSocket upgrade and Engine.IO handshake through ingress')


def validate_image_references(own):
    """Inspect inert PodTemplate images without starting or pulling those images."""
    image_template = api('/api/v1/namespaces/' + namespace() + '/podtemplates/openwebui-image-references')
    containers = image_template['template']['spec'].get('containers', [])
    expected = {'openwebui', 'docling'} | ({'redis'} if os.environ['MODE'] == 'ha' else set())
    require(len(containers) == len(expected) and {c.get('name') for c in containers} == expected,
            'Pre-check image references do not match the deployment mode')
    for container in containers:
        name, image = container['name'], container.get('image', '')
        require(not any(token in image for token in ('SET_', 'CHANGE_ME', '$', '{', '}')) and
                re.fullmatch(r'[^\s@]+@sha256:[0-9a-f]{64}', image),
                f'Invalid image reference for {name}: set a full repository@sha256:<64 lowercase hex characters> in kustomization.yaml images:')
    own_image = own['spec']['containers'][0]['image']
    require(own_image.rsplit('@', 1)[-1] == next(c['image'] for c in containers if c['name'] == 'openwebui').rsplit('@', 1)[-1],
            'Pre-check and application Open WebUI digests differ; align openwebui-validation-image and openwebui-image in images:')
    record('Digest image references valid: ' + ', '.join(sorted(expected)) + ' (image pulling is checked during deployment)')


def pre_check():
    validate()
    own = api('/api/v1/namespaces/' + namespace() + '/pods/' + os.environ['POD_NAME'])
    validate_image_references(own)
    os.environ['CHECK_IMAGE'] = own['spec']['containers'][0]['image']
    if local_database():
        os.environ['CHECK_SCRIPTS'] = next(v['configMap']['name'] for v in own['spec']['volumes'] if v['name'] == 'scripts')
    configured_pull = os.getenv('IMAGE_PULL_SECRET')
    require(not configured_pull or configured_pull in [s['name'] for s in own['spec'].get('imagePullSecrets', [])],
            'Add the configured pull Secret to all Pod templates; see README.md')
    require(os.environ['STORAGE_CLASS'] != 'SET_STORAGE_CLASS',
            'Set STORAGE_CLASS in settings.env')
    app_replicas, doc_replicas = int(os.environ['OPENWEBUI_REPLICAS']), int(os.environ['DOCLING_REPLICAS'])
    require(doc_replicas >= 1, 'Docling needs at least one replica')
    if os.environ['MODE'] == 'ha':
        require(app_replicas >= 2, 'HA requires at least two Open WebUI replicas')
        require(doc_replicas >= 2, 'HA requires at least two Docling replicas')
        nodes = api('/api/v1/nodes')['items']
        eligible = [n for n in nodes if not n['spec'].get('unschedulable')
            and n['metadata'].get('labels', {}).get('kubernetes.io/os') == 'linux'
            and any(c['type'] == 'Ready' and c['status'] == 'True' for c in n.get('status', {}).get('conditions', []))
            and not any(t['effect'] in ('NoSchedule', 'NoExecute') for t in n['spec'].get('taints', []))]
        hosts = {n['metadata']['labels'].get('kubernetes.io/hostname') for n in eligible} - {None}
        require(len(hosts) >= max(3, app_replicas, doc_replicas), 'Insufficient eligible worker hostnames for HA spreading')
        record(f'{len(hosts)} eligible worker hostnames')
    else:
        require(app_replicas == 1, 'Non-HA requires exactly one Open WebUI replica')
    if os.getenv('IMAGE_PULL_SECRET'):
        item = api('/api/v1/namespaces/' + namespace() + '/secrets/' + os.environ['IMAGE_PULL_SECRET'])
        require(item.get('type') in ('kubernetes.io/dockerconfigjson', 'kubernetes.io/dockercfg'), 'Invalid pull Secret type')
        record('Referenced image pull Secret exists')
    dns_check(ingress_check(), strict=False)
    database(False)
    models()
    api('/apis/storage.k8s.io/v1/storageclasses/' + os.environ['STORAGE_CLASS'])
    expected = 'ReadWriteMany' if os.environ['MODE'] == 'ha' else 'ReadWriteOnce'
    require(os.environ['DATA_ACCESS_MODE'] == expected, 'DATA_ACCESS_MODE does not match deployment mode')
    storage_probe(expected, 'application data')
    if os.environ['MODE'] == 'ha':
        storage_probe('ReadWriteOnce', 'Redis')
    CHECKED_LATER.extend([
        ('deployment', 'application image pulls, scheduling and Pod admission'),
        ('bootstrap', 'schema migrations and dependency initialization'),
        ('post-validation', 'ingress HTTPS/WebSocket access and persistent data across replicas'),
    ])


async def exec_python(pod, code):
    """Run a command over the Kubernetes exec WebSocket without opening stdin."""
    import aiohttp
    from urllib.parse import urlencode
    host = os.environ['KUBERNETES_SERVICE_HOST']
    if ':' in host:
        host = '[' + host + ']'
    query = urlencode([('container', 'openwebui'), ('stdout', 'true'), ('stderr', 'true'),
                       ('command', 'python'), ('command', '-c'), ('command', code)])
    url = f'wss://{host}:{os.getenv("KUBERNETES_SERVICE_PORT_HTTPS", "443")}/api/v1/namespaces/{namespace()}/pods/{pod}/exec?{query}'
    headers = {'Authorization': 'Bearer ' + (TOKEN_DIR / 'token').read_text().strip()}
    context = ssl.create_default_context(cafile=str(TOKEN_DIR / 'ca.crt'))
    status = None
    stdout = []
    protocols = ('v5.channel.k8s.io', 'v4.channel.k8s.io')
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=900)) as session:
        async with session.ws_connect(url, ssl=context, protocols=protocols) as ws:
            require(ws.protocol in protocols, 'Kubernetes exec protocol negotiation failed')
            async with asyncio.timeout(900):
                async for message in ws:
                    if message.type == aiohttp.WSMsgType.BINARY and message.data:
                        channel, payload = message.data[0], message.data[1:].decode(errors='replace')
                        if channel == 3:
                            status = json.loads(payload)
                        elif channel in (1, 2):
                            text = redact(payload)
                            print(text, end='', flush=True)
                            if channel == 1:
                                stdout.append(text)
                    elif message.type == aiohttp.WSMsgType.ERROR:
                        raise RuntimeError('Kubernetes exec websocket failed')
    require(status is not None and status.get('status') == 'Success', 'Replica command failed: ' + pod)
    # Replica verification prints its own summary. Carry actual warnings into
    # the parent post-check result, including lines split across exec frames.
    for line in ''.join(stdout).splitlines():
        if line.startswith('  Warning: '):
            message = line.removeprefix('  Warning: ')
            if message not in NOTES:
                NOTES.append(message)


def ready_pods(app, count, spread):
    from urllib.parse import quote
    def ready():
        items = api('/api/v1/namespaces/' + namespace() + '/pods?labelSelector=' + quote('app=' + app))['items']
        items = [p for p in items if not p['metadata'].get('deletionTimestamp')]
        if len(items) != count or not all(any(c['type'] == 'Ready' and c['status'] == 'True'
                for c in p.get('status', {}).get('conditions', [])) for p in items):
            return False
        return items
    pods = wait_for(app + ' Ready replicas', ready)
    if spread:
        require(len({p['spec']['nodeName'] for p in pods}) == count, app + ' replicas must use distinct nodes')
    record(f'{app}: {count}/{count} Ready' + (' across distinct nodes' if spread else ''))
    return pods


def cors_check(ui, context):
    request = Request(ui + '/health', method='OPTIONS', headers={
        'Origin': ui, 'Access-Control-Request-Method': 'GET',
    })
    with urlopen(request, context=context, timeout=30) as response:
        require(response.status == 200, 'CORS preflight failed for the configured HTTPS origin')
        require(response.headers.get('Access-Control-Allow-Origin') == ui,
                'CORS must allow the configured HTTPS origin explicitly')
        require(response.headers.get('Access-Control-Allow-Credentials') == 'true',
                'CORS must allow credentials for the configured HTTPS origin')
    record('CORS permits the configured HTTPS origin with credentials')


def access_check():
    lb = ingress_check()
    dns_check(lb, strict=True)
    hostname = validate_hostname()
    def ingress_ready():
        item = api('/apis/networking.k8s.io/v1/namespaces/' + namespace() + '/ingresses/openwebui')
        require(item['spec'].get('ingressClassName') == INGRESS_CLASS, 'Deployed Ingress must use Contour')
        require(any(rule.get('host') == hostname for rule in item['spec'].get('rules', [])), 'Ingress hostname differs from settings.env')
        require(any(hostname in tls.get('hosts', []) and tls.get('secretName') == 'openwebui-tls' for tls in item['spec'].get('tls', [])), 'Ingress must reference openwebui-tls for the hostname')
        annotations = item['metadata'].get('annotations', {})
        require(annotations.get('ingress.kubernetes.io/force-ssl-redirect') == 'true', 'Contour HTTPS redirect is required')
        return item.get('status', {}).get('loadBalancer', {}).get('ingress', [])
    wait_for('application Ingress address allocation', ingress_ready)
    ui = 'https://' + hostname
    # Deliberate scope: only these app-owned HTTPS/WSS probes skip certificate
    # verification for the default self-signed certificate. External services and
    # Kubernetes API requests retain their own verification settings.
    context = ssl._create_unverified_context()
    with urlopen('http://' + hostname + '/health', context=context, timeout=30) as response:
        require(response.geturl().startswith(ui + '/'), 'HTTP must redirect to the configured HTTPS URL')
    with urlopen(ui + '/health', context=context, timeout=30) as response:
        require(response.geturl().startswith(ui + '/') and json.load(response).get('status') is True, 'External HTTPS health failed')
    cors_check(ui, context)
    asyncio.run(websocket_check(ui, context))
    record('FQDN HTTPS health, redirect and WebSocket handshake (UI certificate trust not validated)')
    UI_ACCESS.append(ui)


def post_check():
    validate()
    ns = namespace()
    def bootstrap_done():
        item = api('/apis/batch/v1/namespaces/' + ns + '/jobs/openwebui-bootstrap')
        conditions = item.get('status', {}).get('conditions', [])
        require(not any(c['type'] in ('Failed', 'FailureTarget') and c['status'] == 'True' for c in conditions), 'Bootstrap Job failed')
        return any(c['type'] == 'Complete' and c['status'] == 'True' for c in conditions)
    wait_for('bootstrap completion', bootstrap_done)
    record('Bootstrap completed')
    ha = os.environ['MODE'] == 'ha'
    counts = {'openwebui': int(os.environ['OPENWEBUI_REPLICAS']), 'docling-serve': int(os.environ['DOCLING_REPLICAS'])}
    if ha:
        counts['openwebui-redis'] = 3
    pod_groups = {}
    for app, count in counts.items():
        kind = 'statefulsets' if app == 'openwebui-redis' else 'deployments'
        def rolled():
            item = api(f'/apis/apps/v1/namespaces/{ns}/{kind}/{app}')
            spec, status = item['spec'], item.get('status', {})
            require(spec.get('replicas', 1) == count, app + ' replica count differs from configuration')
            return (status.get('observedGeneration', 0) >= item['metadata']['generation'] and
                    status.get('updatedReplicas', 0) == count and status.get('readyReplicas', 0) == count and
                    (kind != 'deployments' or status.get('availableReplicas', 0) == count))
        wait_for(app + ' rollout', rolled)
        pod_groups[app] = ready_pods(app, count, ha)
    webui = pod_groups['openwebui']
    # Detect a stale deployment after an apply with an old completed Job.
    this_job = api('/apis/batch/v1/namespaces/' + ns + '/jobs/openwebui-post-check')
    expected_refs = this_job['spec']['template']['spec']['containers'][0]['envFrom']
    for pod in webui:
        container = next(c for c in pod['spec']['containers'] if c['name'] == 'openwebui')
        require(container['envFrom'] == expected_refs, 'Replica uses a different configuration revision')
        require(container['image'] == this_job['spec']['template']['spec']['containers'][0]['image'],
                'Replica image differs from the post-check image')
        asyncio.run(exec_python(pod['metadata']['name'],
            "import sys; sys.path.insert(0,'/ha'); import check; check.entry('verify')"))
    record('Application dependencies and saved settings verified from every Open WebUI replica')
    for pods in pod_groups.values():
        for pod in pods:
            for volume in pod['spec'].get('volumes', []):
                if 'persistentVolumeClaim' in volume:
                    claim = api('/api/v1/namespaces/' + ns + '/persistentvolumeclaims/' + volume['persistentVolumeClaim']['claimName'])
                    require(claim.get('status', {}).get('phase') == 'Bound', 'Application/Redis PVC is not Bound')
    services = {'openwebui': counts['openwebui'], 'docling-serve': counts['docling-serve']}
    if ha:
        services['openwebui-redis-headless'] = 3
    for service, count in services.items():
        slices = api(f'/apis/discovery.k8s.io/v1/namespaces/{ns}/endpointslices?labelSelector=kubernetes.io%2Fservice-name%3D{service}')['items']
        targets = {ep.get('targetRef', {}).get('name') for s in slices for ep in s.get('endpoints', [])
                   if ep.get('conditions', {}).get('ready') and not ep.get('conditions', {}).get('terminating')} - {None}
        require(len(targets) == count, service + ' has unexpected Ready endpoint count')
    # Validate the mode's persistent application-data PVC across replicas.
    marker = '/app/backend/data/.post-check-' + uuid.uuid4().hex
    content = uuid.uuid4().hex
    first = webui[0]['metadata']['name']
    try:
        asyncio.run(exec_python(first, f'from pathlib import Path; Path({marker!r}).write_text({content!r})'))
        for pod in webui:
            asyncio.run(exec_python(pod['metadata']['name'],
                f'from pathlib import Path; assert Path({marker!r}).read_text()=={content!r}'))
    finally:
        asyncio.run(exec_python(first, f'from pathlib import Path; Path({marker!r}).unlink(missing_ok=True)'))
    record('Persistent data write/read/delete across all application replicas')
    docling(True)  # Exercise the stable Service path.
    for pod in pod_groups['docling-serve']:
        address = pod['status']['podIP']
        if ':' in address:
            address = '[' + address + ']'
        docling(True, 'http://' + address + ':5001')
    record('Docling conversion through the Service and from every Ready backend')
    require(http('http://openwebui:8080/health').get('status') is True, 'Open WebUI Service health failed')
    record('Service endpoints, Open WebUI HTTP health and Docling PDF conversion')
    access_check()
    if counts['docling-serve'] == 1:
        INFO.append('Docling configured with one replica in non-HA mode')


def redact(message):
    from urllib.parse import urlsplit
    sensitive = {name: value for name, value in os.environ.items() if value and
                 any(part in name for part in ('PASSWORD', 'SECRET', 'API_KEY', 'DATABASE_URL', 'PGVECTOR_DB_URL'))}
    # Setting names must stay readable, even when a secret is a substring of one.
    names = set(sensitive) | {'REDIS_PASSWORD', 'WEBUI_SECRET_KEY', 'WEBUI_ADMIN_PASSWORD'}
    pieces = re.split(r'(\b(?:' + '|'.join(re.escape(n) for n in sorted(names)) + r')\b)', str(message))
    values = set(sensitive.values())
    for name, value in sensitive.items():
        if name in ('DATABASE_URL', 'PGVECTOR_DB_URL'):
            try:
                password = urlsplit(value).password
                if password:
                    values.update((password, unquote(password)))
            except ValueError:
                pass
    for i in range(0, len(pieces), 2):
        for value in sorted(values, key=len, reverse=True):
            pieces[i] = pieces[i].replace(value, '<redacted>')
    return ''.join(pieces)


def entry(mode):
    configure()
    if mode == 'serve':
        validate()
        if local_database():
            verify_local_database()
        os.chdir('/app/backend')
        os.execvp('python', ['python', '-m', 'uvicorn', 'open_webui.main:app',
                            '--host', '0.0.0.0', '--port', '8080', '--workers', '1',
                            '--forwarded-allow-ips', '*'])
    failed = None
    start = time.monotonic()
    try:
        if mode == 'verify':
            # Importing config copies static assets; keep verification separate
            # from the live server's static directory.
            os.environ['STATIC_DIR'] = '/runtime/verification-static'
        if mode == 'pre':
            pre_check()
        elif mode == 'post':
            post_check()
        else:
            require(mode in ('bootstrap', 'verify'), 'Use pre, bootstrap, post, verify or serve')
            bootstrap = mode == 'bootstrap'
            os.environ['ENABLE_DB_MIGRATIONS'] = str(bootstrap)
            validate()
            retry('PostgreSQL/pgvector', lambda: database(bootstrap))
            if os.environ['MODE'] == 'ha':
                retry('Redis', redis_checks)
            models()
            retry('Docling', lambda: docling(False))
            if bootstrap:
                docling(True)
                asyncio.run(initialize())
            else:
                asyncio.run(runtime())
            record('Bootstrap initialization' if bootstrap else 'Replica dependency verification')
    except Exception as exc:
        failed = redact(str(exc))
    finally:
        print('\n' + mode.upper() + ' VALIDATION SUMMARY')
        print('Result: ' + ('FAIL' if failed else ('PASS WITH WARNINGS' if NOTES else 'PASS')))
        print('Mode: ' + os.getenv('MODE', '<unset>'))
        print(f'Elapsed: {int(time.monotonic() - start)}s')
        for item in VERIFIED:
            print('  OK: ' + item)
        if failed:
            print('  Failed: ' + failed)
            print('  Not verified: remaining checks after this failure')
        for item in NOTES:
            print('  Warning: ' + item)
        for item in INFO:
            print('  Info: ' + item)
        if mode == 'pre' and not failed:
            print('Pre-check passed. Additional checks run during later stages:')
            for stage, item in CHECKED_LATER:
                print(f'  Checked later ({stage}): {item}')
        if mode == 'post' and not failed:
            print('Open WebUI UI:')
            for address in UI_ACCESS:
                print('  ' + address)
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    entry(sys.argv[1] if len(sys.argv) == 2 else '')
