"""Reproducible, source-only Python zipapp."""
import hashlib
from pathlib import Path
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'src'))
from store import VERSION

MODULES = ('__main__', 'store', 'ssh', 'github', 'cloudflare')


def build(target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as file:
        path = Path(file.name)
        try:
            file.write(b'#!/usr/bin/env -S python3 -I\n')
            with ZipFile(file, 'w') as app:
                app.comment = f'CredPort {VERSION}'.encode('ascii')
                for name in MODULES:
                    source = ROOT / 'src' / (name + '.py')
                    content = source.read_bytes()
                    compile(content, source.name, 'exec')
                    app.writestr(ZipInfo(source.name), content, compress_type=ZIP_DEFLATED)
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
