"""Reproducible, source-only Python zipapp. Never traverse the user's config."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import gzip
import hashlib
import io
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'src'))
from providers import DEFINITIONS, NATIVE
from runtime import VERSION

MODULES = ('__main__', 'profiles', 'vault', 'agent', 'runtime', 'providers', 'commands', 'console',
           'http_service', 'agent_rules', 'agent_setup', 'diagnostics', 'installer', 'mcp_access', 'mcp_server',
           'mcp_client', 'onboarding', 'session_check', 'uninstaller', 'backup', 'backup_crypto',
           'shared', 'shared_access', 'shared_ops', 'shared_setup',
           *(provider.id for provider in NATIVE))
ASSETS = ('index.html', 'app.js', 'style.css')


def build(target):
    if len(set(MODULES)) != len(MODULES):
        raise ValueError('服务模块与核心模块重名。')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as file:
        path = Path(file.name)
        try:
            file.write(b'#!/usr/bin/python3 -I\n')
            with ZipFile(file, 'w') as app:
                app.comment = f'CredPort {VERSION}'.encode('ascii')
                for name in MODULES:
                    source = ROOT / 'src' / (name + '.py')
                    content = source.read_bytes()
                    compile(content, source.name, 'exec')
                    app.writestr(ZipInfo(source.name), content, compress_type=ZIP_DEFLATED)
                for name in ASSETS:
                    app.writestr(ZipInfo(name), (ROOT / 'web' / name).read_bytes(), compress_type=ZIP_DEFLATED)
                for name, data in DEFINITIONS.items():
                    app.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
            file.flush()
            path.chmod(0o755)
            path.replace(target)
        finally:
            path.unlink(missing_ok=True)


def release():
    root = f'credport-{VERSION}'
    target = ROOT / 'dist' / (root + '.tar.gz')
    names = ['.gitignore', '.python-version', 'README.md', 'USAGE-USER.md', 'USAGE-AI.md',
             'docs/provider-design.md', 'build.py',
             'dist/credport', 'dist/SHA256SUMS', 'tests/test_migration.py', 'tests/test_backup.py',
             'tests/test_routing.py', 'tests/test_providers.py', 'tests/test_http_service.py',
             'tests/test_diagnostics.py', 'tests/test_mcp.py', 'tests/test_agent_setup.py', 'tests/test_uninstall.py',
             'tests/test_shared.py', 'tests/system_smoke.py', 'tests/agent_smoke.py', 'tests/hub_smoke.py']
    names.extend(f'web/{asset}' for asset in ASSETS)
    names.extend(['tests/test_console.py', 'AGENTS.md'])
    names.extend(f'src/{module}.py' for module in MODULES)
    names.extend(f'src/{name}' for name in DEFINITIONS)
    with io.BytesIO() as stream:
        with tarfile.open(fileobj=stream, mode='w') as tar:
            for name in names:
                data = (ROOT / name).read_bytes()
                entry = tarfile.TarInfo(f'{root}/{name}')
                entry.mode = 0o755 if name == 'dist/credport' else 0o644
                entry.size = len(data)
                tar.addfile(entry, io.BytesIO(data))
        target.write_bytes(gzip.compress(stream.getvalue(), mtime=0))
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix('.gz.sha256').write_text(f'{digest}  {target.name}\n')
    print(f'{digest}  {target}')


if __name__ == '__main__':
    output = ROOT / 'dist' / 'credport'
    build(output)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_name('SHA256SUMS').write_text(f'{digest}  credport\n')
    print(f'{digest}  {output}')
    release()
