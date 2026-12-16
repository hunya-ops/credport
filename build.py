"""Reproducible, source-only Python zipapp. Never traverse the user's config."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import hashlib
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'src'))
from providers import DEFINITIONS, NATIVE
from runtime import VERSION

MODULES = ('__main__', 'profiles', 'vault', 'ssh_identity', 'runtime', 'providers', 'commands', 'console',
           'http_service', 'diagnostics', 'installer', 'files', 'backup', 'backup_crypto',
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


if __name__ == '__main__':
    output = ROOT / 'dist' / 'credport'
    build(output)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_name('SHA256SUMS').write_text(f'{digest}  credport\n')
    print(f'{digest}  {output}')
