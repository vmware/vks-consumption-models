import json
import os
from pathlib import Path
import shutil
import ssl
import time
from urllib.request import Request, urlopen

def seed_cache(source, destination):
    # copytree/copy2 preserve read-only image permissions. An interrupted
    # init then cannot overwrite those files on its next attempt. The
    # emptyDir root may be owned by root and writable through fsGroup;
    # repair only directories owned by this UID, and replace files without
    # inheriting source modes or following old
    # destination symlinks. The app starts only after the whole copy succeeds.
    source, destination = Path(source), Path(destination)
    if destination.is_symlink():
        raise RuntimeError(f'Cache destination directory is a symlink: {destination}')
    destination.mkdir(parents=True, exist_ok=True)
    info = destination.stat()
    if info.st_uid == os.geteuid():
        destination.chmod(info.st_mode | 0o700)
    for item in source.iterdir():
        target = destination / item.name
        if item.is_dir():
            seed_cache(item, target)
        else:
            # Unlink also handles read-only files left by the old copier.
            if target.is_symlink() or target.exists():
                target.unlink()
            shutil.copyfile(item, target)
            target.chmod(0o600)

def main():
    from check import api, namespace, require, wait_for, local_database, verify_local_database
    own = api('/api/v1/namespaces/' + namespace() + '/pods/' + os.environ['POD_NAME'])
    expected = own['spec']['initContainers'][0]['envFrom']
    scripts = next(v['configMap']['name'] for v in own['spec']['volumes'] if v['name'] == 'scripts')
    def ready():
        job = api('/apis/batch/v1/namespaces/' + namespace() + '/jobs/openwebui-bootstrap', missing=True)
        if not job:
            return False
        spec = job['spec']['template']['spec']
        # A previous successful Job must not release pods with new configuration/scripts.
        if spec['containers'][0]['image'] != own['spec']['initContainers'][0]['image']:
            return False
        if spec['containers'][0]['envFrom'] != expected:
            return False
        if next(v['configMap']['name'] for v in spec['volumes'] if v['name'] == 'scripts') != scripts:
            return False
        conditions = job.get('status', {}).get('conditions', [])
        require(not any(c['type'] in ('Failed', 'FailureTarget') and c['status'] == 'True' for c in conditions),
                'Bootstrap failed; inspect job/openwebui-bootstrap logs')
        return any(c['type'] == 'Complete' and c['status'] == 'True' for c in conditions)
    wait_for('bootstrap for this configuration', ready)
    if local_database():
        # The non-HA init container mounts the same data PVC as bootstrap/server.
        verify_local_database('/bootstrap-data')
    source = Path('/app/backend/data/cache')
    if source.is_dir():
        seed_cache(source, '/ha-cache')
    print('Bootstrap complete; private cache initialized', flush=True)


if __name__ == '__main__':
    main()
