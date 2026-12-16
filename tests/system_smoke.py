"""End-to-end offline smoke test against the built single-file dist/credport."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / 'dist' / 'credport'


def run(args, *, env, cwd=None, stdin_data=None, check=True):
    return subprocess.run(
        [str(BIN), *args],
        env=env,
        cwd=cwd,
        input=stdin_data,
        capture_output=True,
        check=check,
    )


def main():
    if not BIN.is_file():
        raise SystemExit(f'Missing {BIN}; run python3 -I build.py first.')
    assert BIN.read_bytes().startswith(b'#!/usr/bin/env -S python3 -I\n')

    with tempfile.TemporaryDirectory(prefix='credport-smoke-') as tmp:
        home = Path(tmp) / 'home'
        home.mkdir()
        env = os.environ.copy()
        env['HOME'] = str(home)
        env['PATH'] = os.environ.get('PATH', '/usr/bin:/bin')

        # Generate an ephemeral SSH keypair for testing set-ssh and ssh-agent validation.
        key_file = Path(tmp) / 'id_ed25519'
        subprocess.run(['ssh-keygen', '-t', 'ed25519', '-N', '', '-f', str(key_file), '-q'], check=True)
        pub_line = key_file.with_suffix('.pub').read_text(encoding='utf-8').strip()
        ssh_dir = home / '.ssh'
        ssh_dir.mkdir(mode=0o700)
        (ssh_dir / 'known_hosts').write_text(f'github.com {pub_line}\n', encoding='utf-8')

        ver = run(['--version'], env=env)
        assert ver.stdout.decode().strip().startswith('credport '), ver.stdout

        run(['gh', 'add', 'alice', '--name', 'Alice Smoke', '--email', 'alice@example.com'], env=env)
        run(['gh', 'set-token', 'alice'], env=env, stdin_data=b'ghp_smoke_token_123\n')
        run(['gh', 'set-ssh', 'alice'], env=env, stdin_data=key_file.read_bytes())

        resolved_gh = json.loads(run(['gh', 'resolve', '-r', 'git@github.com:alice/demo.git'], env=env).stdout.decode())
        assert resolved_gh['user'] == 'alice'
        assert resolved_gh['ssh_url'] == 'git@github.com:alice/demo.git'

        # Org repo without -u must fail.
        org_fail = run(['gh', 'resolve', '-r', 'git@github.com:some-org/demo.git'], env=env, check=False)
        assert org_fail.returncode != 0

        # Git commit inside a repo with origin remote.
        repo = Path(tmp) / 'demo'
        repo.mkdir()
        subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(repo), 'remote', 'add', 'origin', 'git@github.com:alice/demo.git'],
                       check=True, capture_output=True)
        (repo / 'hello.txt').write_text('hello\n', encoding='utf-8')
        run(['git', 'add', 'hello.txt'], env=env, cwd=repo)
        run(['git', 'commit', '-m', 'smoke'], env=env, cwd=repo)
        ident = subprocess.run(['git', '-C', str(repo), 'show', '-s', '--format=%an <%ae>'],
                               check=True, capture_output=True, text=True).stdout.strip()
        assert ident == 'Alice Smoke <alice@example.com>', ident

        # Cloudflare add / set-token / resolve / run (with redaction).
        run(['cf', 'add', 'dev', '--account', 'a' * 32, '--zone', 'example.com=' + 'b' * 32], env=env)
        run(['cf', 'set-token', 'dev'], env=env, stdin_data=b'cf_smoke_secret_999\n')
        resolved_cf = json.loads(run(['cf', 'resolve', 'api.example.com'], env=env).stdout.decode())
        assert resolved_cf['profile'] == 'dev'

        cf_out = run([
            'cf', 'run', 'api.example.com', '--',
            sys.executable, '-c',
            'import os; print(os.environ["CLOUDFLARE_ACCOUNT_ID"], os.environ["CLOUDFLARE_API_TOKEN"])',
        ], env=env).stdout.decode().strip()
        assert cf_out == ('a' * 32) + ' [REDACTED]', cf_out

        ls_data = json.loads(run(['ls', '--json'], env=env).stdout.decode())
        assert ls_data['github'][0]['token'] == 'ok' and ls_data['github'][0]['ssh'] == 'ok'
        assert ls_data['cloudflare'][0]['token'] == 'ok'

        doc = json.loads(run(['doctor', '--json'], env=env).stdout.decode())
        assert doc['config'] == 'ok'
        assert all(v == 'ok' for v in doc['secrets'].values())
        assert doc['known_hosts'] == {'github.com': True}
        assert doc['tools']['/usr/bin/ssh-keygen'] is True

    print('system_smoke.py: OK')


if __name__ == '__main__':
    main()
