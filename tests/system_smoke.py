"""Optional Linux test. All inputs are random, stored in a temporary HOME only."""
import argparse
import json
import os
from pathlib import Path
import pty
import resource
import secrets
import select
import subprocess
import sys
import tempfile
import termios


APP = Path(__file__).resolve().parents[1] / 'dist' / 'credport'


def transfer(app, env, password, *args):
    """Respond to hidden prompts on an isolated terminal, never pass a password in argv."""
    master, slave = pty.openpty()
    try:
        with subprocess.Popen([app, *args], cwd=env['HOME'], env=env, stdin=slave, stderr=slave,
                              stdout=subprocess.PIPE, start_new_session=True) as proc:
            try:
                prompts = ['输入隐藏） ']
                if args[0] == 'backup':
                    prompts.append('再次输入备份密码 ')
                for prompt in prompts:
                    seen = b''
                    while prompt.encode() not in seen:
                        if not select.select([master], [], [], 10)[0]:
                            sys.exit('Missing backup prompt')
                        seen += os.read(master, 4096)
                        if password in seen or len(seen) > 8192:
                            sys.exit('Unexpected backup terminal output')
                    if termios.tcgetattr(slave)[3] & termios.ECHO:
                        sys.exit('Backup prompt was not hidden')
                    os.write(master, password + b'\n')
                output, _ = proc.communicate(timeout=35)
                if proc.returncode or password in output:
                    sys.exit(f'{args[0]} failed or echoed the password')
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        os.close(master)
        os.close(slave)


def main():
    parser = argparse.ArgumentParser(description='Test fresh install and encrypted migration with temporary data.')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--probe', action='store_true', help='Report local sandbox capabilities without a provider')
    mode.add_argument('--from-app', type=Path, help='Use a trusted previous zipapp to write the backup')
    args = parser.parse_args()
    source = args.from_app
    if source:
        source = source.resolve(strict=True)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with tempfile.TemporaryDirectory() as root:
        env = {'PATH': '/usr/bin:/bin', 'HOME': root, 'LANG': 'C.UTF-8'}
        app = APP
        project = Path(root) / 'project'
        project.mkdir()

        def run(*args, data=b'', status=0, cwd=root):
            result = subprocess.run([app, *args], input=data, capture_output=True, env=env, cwd=cwd, timeout=35)
            if result.returncode != status:
                sys.exit(f'{args[0]} failed ({result.returncode}), expected {status}')
            if data and (data in result.stdout or data in result.stderr):
                sys.exit('Unexpected output')
            return result.stdout

        run('install')
        app = Path(root) / '.local/bin/credport'
        run('doctor', status=1)
        listing = json.loads(run('providers', 'list', '--json', cwd=project))
        for entry in listing['providers']:
            detail = json.loads(run('providers', 'describe', entry['id'], '--json', cwd=project))
            if not {'resolve', 'check'} <= detail['operations'].keys():
                sys.exit('Missing local target resolution')
        file = Path(root) / 'input.json'
        if source:
            app = source
        file.write_bytes(run('example'))
        run('import', file)
        profile = json.loads(run('github', 'resolve', '--repo', 'https://github.com/alice/site', cwd=project))
        if profile['user'] != 'alice':
            sys.exit('Unexpected GitHub identity')
        run('github', 'resolve', '--repo', 'https://github.com/team/site', cwd=project, status=1)
        if args.probe:
            zone = json.loads(run('cloudflare', 'resolve', '--domain', 'app.example.com', '--json', cwd=project))
            lab = json.loads(run('gitlab', 'resolve', '--profile', 'docs', '--json', cwd=project))
            if zone['root_domain'] != 'example.com' or lab['project_id'] != 88:
                sys.exit('Unexpected local match')
            report = json.loads(run('doctor', '--json', status=1))
            print(json.dumps(dict(scope='temporary_home', resolve=['github', 'cloudflare', 'gitlab'],
                                  systemd_creds=report['systemd_creds'], missing_tools=report['missing_tools'])))
            return
        # A missing credential or unregistered target must never start the requested command.
        marker = project / 'unexpected'
        def check_blocked(domain):
            run('cloudflare', 'run', '--domain', domain, '--', '/usr/bin/touch', str(marker),
                cwd=project, status=1)
            if marker.exists():
                sys.exit('Started a child without the required mapping and credential')

        check_blocked('app.example.com')
        # Runners may already trust github.com in the system-wide known_hosts.
        # Use a synthetic name so the test owns both the absent and present cases.
        ssh_fixture = json.loads(file.read_text())
        ssh_fixture['github']['git.example.invalid'] = ssh_fixture['github'].pop('github.com')
        ssh_mapping = Path(root) / 'ssh-fixture.json'
        ssh_mapping.write_text(json.dumps(ssh_fixture))
        run('import', ssh_mapping, '--replace')
        gh = 'github/git.example.invalid/alice'
        cf = next(iter(json.loads(file.read_text())['cloudflare']))
        value = secrets.token_hex(32).encode()
        run('put', gh, data=value)
        run('put', gh, data=value, status=1)
        run('put', gh, '--replace', data=secrets.token_hex(32).encode())
        run('put', cf, data=value)
        check_blocked('example.com.invalid')
        gitlab = json.loads(run('gitlab', 'resolve', '--profile', 'docs'))
        run('put', gitlab['token_ref'], data=value)
        ephemeral = subprocess.run(['/usr/bin/openssl', 'genrsa', '2048'], capture_output=True,
                                   env=env, cwd=root, timeout=10, check=True)
        run('put', 'ssh/git.example.invalid/alice', data=ephemeral.stdout)
        # Simulate a migrated installation with only a custom SSH file in the temporary HOME.
        ssh_dir = Path(root) / '.ssh'
        ssh_dir.mkdir(mode=0o700)
        subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', ssh_dir / 'test'],
                       env=env, check=True)
        custom = ssh_dir / 'custom_hosts'
        custom.write_text('git.example.invalid ' + (ssh_dir / 'test.pub').read_text())
        exporter = app
        app = Path(root) / '.local/bin/credport'
        report = json.loads(run('doctor', '--json', status=1))
        if report['github_ssh_hosts'] != {'not_found': 1} or not report['can_resolve'] or report['ready']:
            sys.exit('Missing known_hosts was not diagnosed')
        custom.rename(ssh_dir / 'known_hosts')
        print('PASS  GitHub SSH preflight distinguishes a custom host file from standard known_hosts')
        run('doctor')
        report = json.loads(run('doctor', '--json', cwd=project))
        if (not report['ready'] or report['credential_files'] != {'ok': 4}
                or report['github_ssh_hosts'] != {'present': 1} or report['systemd_creds'] != 'ok'):
            sys.exit('Unexpected diagnostics')
        files = list((Path(root) / '.config/credport/credentials').iterdir())
        if len(files) != 4 or any(f.stat().st_mode & 0o777 != 0o600 or value in f.read_bytes()
                                  or b'PRIVATE KEY' in f.read_bytes() for f in files):
            sys.exit('Unexpected vault contents')
        archive = Path(root) / 'transfer.cpbak'
        password = secrets.token_hex(24).encode()
        transfer(exporter, env, password, 'backup', archive)
        if source:
            print('PASS  previous build created the encrypted backup and mappings')
        if archive.stat().st_mode & 0o777 != 0o600 or any(
                marker in archive.read_bytes() for marker in (password, value, ephemeral.stdout, gh.encode())):
            sys.exit('Unexpected backup file content or permissions')
        destination = Path(root) / 'new-home'
        destination.mkdir(mode=0o700)
        migrated = dict(env, HOME=str(destination))
        transfer(app, migrated, password, 'restore', archive, '--check')
        if list(destination.iterdir()):
            sys.exit('Backup check changed the destination')
        transfer(app, migrated, password, 'restore', archive)
        target = destination / '.config/credport'
        if (json.loads((target / 'profiles.json').read_bytes()) != ssh_fixture
                or any((target / 'credentials' / f.name).read_bytes() == f.read_bytes() for f in files)):
            sys.exit('Restore did not recreate host ciphertext or preserve mappings')
        # Compare all four synthetic inputs in memory without printing or persisting them.
        compare = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import profiles, vault
values = {ref:vault.read_secret(ref) for ref in profiles.references(profiles.current())}
assert len(values) == 4
vault.STORE = Path(sys.argv[2])
assert all(vault.read_secret(ref) == value for ref, value in values.items())
"""
        check = subprocess.run([sys.executable, '-I', '-c', compare, app, files[0].parent], env=migrated, cwd=destination,
                               capture_output=True, timeout=35)
        if check.returncode or check.stdout or check.stderr:
            sys.exit('Restored credentials did not match')
        print('PASS  encrypted backup, read-only check and re-encryption of four credentials in a fresh HOME')
        run('import', file, '--replace')
        # Prove a stored value reaches only the intended child, without printing it.
        import hashlib
        digest = hashlib.sha256(value).hexdigest()
        child = ("import hashlib,os,sys; "
                 "sys.exit(hashlib.sha256(os.environ['CLOUDFLARE_API_TOKEN'].encode()).hexdigest() != "
                 + repr(digest) + ")")
        run('cloudflare', 'run', '--domain', 'app.example.com', '--', '/usr/bin/python3', '-I', '-c', child,
            cwd=project)
        print('PASS  fresh install, CLI discovery, cross-project routing and missing credentials')
        print('PASS  systemd-creds, rotation, single-key agent, ciphertext permissions, child injection')

        run('uninstall', '--purge', '--dry-run')
        run('uninstall')
        if app.exists():
            sys.exit('Uninstall left an executable behind')
        app = APP
        run('install')
        app = Path(root) / '.local/bin/credport'
        run('upgrade', '--dry-run')
        run('upgrade')
        run('cloudflare', 'run', '--domain', 'app.example.com', '--', '/usr/bin/python3', '-I', '-c', child,
            cwd=project)
        print('PASS  uninstall and reinstall preserve mappings and usable ciphertext')


if __name__ == '__main__':
    main()
