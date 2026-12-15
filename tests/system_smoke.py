"""Optional Linux test. All inputs are random, stored in a temporary HOME only."""
import json
import os
from pathlib import Path
import resource
import secrets
import subprocess
import sys
import tempfile


APP = Path(__file__).resolve().parents[1] / 'dist' / 'credport'


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with tempfile.TemporaryDirectory() as root:
        env = {'PATH': '/usr/bin:/bin', 'HOME': root, 'LANG': 'C.UTF-8'}
        def run(*args, data=b'', status=0):
            result = subprocess.run([APP, *args], input=data, capture_output=True, env=env, cwd=root, timeout=35)
            if result.returncode != status:
                sys.exit(f'{args[0]} failed ({result.returncode}), expected {status}')
            if data and (data in result.stdout or data in result.stderr):
                sys.exit('Unexpected output')
            return result.stdout

        file = Path(root) / 'input.json'
        file.write_bytes(run('example'))
        run('import', file)
        gh = 'github/github.com/alice'
        cf = next(iter(json.loads(file.read_text())['cloudflare']))
        value = secrets.token_hex(32).encode()
        run('put', gh, data=value)
        run('put', gh, data=value, status=1)
        run('put', gh, '--replace', data=secrets.token_hex(32).encode())
        run('put', cf, data=value)
        ephemeral = subprocess.run(['/usr/bin/openssl', 'genrsa', '2048'], capture_output=True,
                                   env=env, cwd=root, timeout=10, check=True)
        run('put', 'ssh/github.com/alice', data=ephemeral.stdout)
        run('doctor')
        files = list((Path(root) / '.config/credport/credentials').iterdir())
        if len(files) != 3 or any(f.stat().st_mode & 0o777 != 0o600 or value in f.read_bytes()
                                  or b'PRIVATE KEY' in f.read_bytes() for f in files):
            sys.exit('Unexpected vault contents')
        # Prove a stored value reaches only the intended child, without printing it.
        import hashlib
        digest = hashlib.sha256(value).hexdigest()
        child = ("import hashlib,os,sys; "
                 "sys.exit(hashlib.sha256(os.environ['CLOUDFLARE_API_TOKEN'].encode()).hexdigest() != "
                 + repr(digest) + ")")
        run('cloudflare', 'run', '--domain', 'example.com', '--', '/usr/bin/python3', '-I', '-c', child)
        print('PASS  systemd-creds, rotation, single-key agent, ciphertext permissions, child injection')


if __name__ == '__main__':
    main()
