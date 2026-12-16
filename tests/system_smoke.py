"""Optional Linux test. All inputs are random, stored in a temporary HOME only."""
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
        for client in ('codex', 'antigravity'):
            run('agent', 'install', client, '--dry-run')
            run('agent', 'setup', client, '--dry-run')
            run('agent', 'setup', client)
            run('agent', 'setup', client, '--check', cwd=project)
            run('agent', 'status', client, cwd=project)
        listing = json.loads(run('providers', 'list', '--json', cwd=project))
        for entry in listing['providers']:
            detail = json.loads(run('providers', 'describe', entry['id'], '--json', cwd=project))
            if 'resolve' not in detail['operations']:
                sys.exit('Missing local target resolution')
        file = Path(root) / 'input.json'
        file.write_bytes(run('example'))
        run('import', file)
        profile = json.loads(run('github', 'resolve', '--repo', 'https://github.com/alice/site', cwd=project))
        if profile['user'] != 'alice':
            sys.exit('Unexpected GitHub identity')
        run('github', 'resolve', '--repo', 'https://github.com/team/site', cwd=project, status=1)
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
        legacy = ssh_dir / 'custom_hosts'
        legacy.write_text('git.example.invalid ' + (ssh_dir / 'test.pub').read_text())
        report = json.loads(run('agent', 'doctor', '--json', status=1))
        if report['github_ssh_hosts'] != {'not_found': 1} or not report['can_resolve'] or report['ready']:
            sys.exit('Missing known_hosts was not diagnosed')
        if b'known_hosts' not in run('agent', 'setup', 'antigravity', '--check'):
            sys.exit('Missing Hub SSH warning')
        legacy.rename(ssh_dir / 'known_hosts')
        print('PASS  GitHub SSH preflight distinguishes a custom host file from standard known_hosts')
        run('doctor')
        report = json.loads(run('agent', 'doctor', '--json', cwd=project))
        if (not report['ready'] or report['credential_files'] != {'ok': 4}
                or report['github_ssh_hosts'] != {'present': 1} or report['systemd_creds'] != 'ok'):
            sys.exit('Unexpected agent diagnostics')
        files = list((Path(root) / '.config/credport/credentials').iterdir())
        if len(files) != 4 or any(f.stat().st_mode & 0o777 != 0o600 or value in f.read_bytes()
                                  or b'PRIVATE KEY' in f.read_bytes() for f in files):
            sys.exit('Unexpected vault contents')
        archive = Path(root) / 'transfer.cpbak'
        password = secrets.token_hex(24).encode()
        transfer(app, env, password, 'backup', archive)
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
        if ((target / 'mcp.json').exists() or json.loads((target / 'profiles.json').read_bytes()) != ssh_fixture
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
        # Exercise the installed stdio server and real vault, substituting only the HTTPS endpoint.
        run('mcp', 'grant', 'cloudflare', 'app.example.com')
        # Use the actual protected copy registered by setup. The fixture cannot request remote verification.
        config = Path(root) / '.gemini/config/mcp_config.json'
        server = json.loads(config.read_text())['mcpServers']['credport']
        requests = [
            dict(id=1, method='initialize', params=dict(protocolVersion='2025-06-18')),
            dict(method='notifications/initialized'),
            *[dict(id=i, method='tools/call', params=dict(name='resolve_target',
                   arguments=dict(service='cloudflare', target=domain)))
              for i, domain in enumerate(['app.example.com', 'denied.example.com'], 2)],
        ]
        payload = ''.join(json.dumps(dict(jsonrpc='2.0', **msg)) + '\n' for msg in requests)
        call = subprocess.run([server['command'], *server['args']], input=payload.encode(), cwd=project, env=env,
                              capture_output=True, check=True, timeout=15)
        _, allowed, denied = map(json.loads, call.stdout.splitlines())
        zone = json.loads(allowed['result']['content'][0]['text'])
        if (zone['verified'] or zone['root_domain'] != 'example.com' or not denied['result']['isError']
                or value in call.stdout or call.stderr):
            sys.exit('Unexpected setup MCP results')
        print('PASS  Hub setup copy, authorized local resolution and rejection of an ungranted target')
        run('mcp', 'grant-scope', '--github', 'alice', '--cloudflare', 'example.com')
        for service, target, key, expected in [
            ('github', 'https://github.com/alice/new-site', 'user', 'alice'),
            ('cloudflare', 'new.example.com', 'root_domain', 'example.com'),
        ]:
            requests[2]['params']['arguments'] = dict(service=service, target=target)
            payload = ''.join(json.dumps(dict(jsonrpc='2.0', **msg)) + '\n' for msg in requests[:3])
            call = subprocess.run([server['command'], *server['args']], input=payload.encode(), cwd=project,
                                  env=env, capture_output=True, check=True, timeout=15)
            result = json.loads(call.stdout.splitlines()[-1])['result']
            if result['isError'] or value in call.stdout or call.stderr:
                sys.exit('Hub scoped resolution failed')
            data = json.loads(result['content'][0]['text'])
            if data.get(key) != expected or data['verified']:
                sys.exit('Unexpected scoped identity')
        run('mcp', 'revoke-scope', '--github', 'alice', '--cloudflare', 'example.com')
        print('PASS  Hub resolves new repositories and subdomains within approved local scopes')
        run('mcp', 'grant', 'cloudflare', 'app.example.com', '--verify', '--replace')
        verify = """
import hashlib, json, sys
sys.path.insert(0, sys.argv[1])
import http_service, mcp_server
def fake_zone(host, path, headers):
    assert host == 'api.cloudflare.com' and path == '/client/v4/zones/' + 'b' * 32
    token = headers['Authorization'].removeprefix('Bearer ')
    assert hashlib.sha256(token.encode()).hexdigest() == sys.argv[2]
    return dict(success=True, result=dict(account=dict(id='a'*32), id='b'*32, name='example.com', ignored=token))
http_service.request_json = fake_zone
mcp_server.serve(sys.stdin.buffer, sys.stdout, True)
"""
        messages = [
            dict(id=1, method='initialize', params=dict(protocolVersion='2025-11-25')),
            dict(method='notifications/initialized'),
            dict(id=2, method='tools/call', params=dict(name='verify_target',
                 arguments=dict(service='cloudflare', target='app.example.com'))),
        ]
        request = ''.join(json.dumps(dict(jsonrpc='2.0', **msg)) + '\n' for msg in messages)
        check = subprocess.run([sys.executable, '-I', '-c', verify, app, digest], input=request.encode(),
                               cwd=project, env=env, capture_output=True, timeout=35)
        if check.returncode or check.stderr or value in check.stdout:
            sys.exit('MCP credential isolation failed')
        result = json.loads(check.stdout.splitlines()[-1])['result']
        if result['isError'] or not json.loads(result['content'][0]['text'])['verified']:
            sys.exit('MCP synthetic Zone verification failed')
        print('PASS  MCP stdio with host decryption and simulated HTTPS')
        child = ("import hashlib,os,sys; "
                 "sys.exit(hashlib.sha256(os.environ['CLOUDFLARE_API_TOKEN'].encode()).hexdigest() != "
                 + repr(digest) + ")")
        run('cloudflare', 'run', '--domain', 'app.example.com', '--', '/usr/bin/python3', '-I', '-c', child,
            cwd=project)
        print('PASS  fresh install, both clients, discovery, cross-project routing and missing credentials')
        print('PASS  systemd-creds, rotation, single-key agent, ciphertext permissions, child injection')

        policy = run('mcp', 'list')
        run('uninstall', '--purge', '--dry-run')
        run('uninstall')
        if app.exists() or (config.parent / 'credport-mcp.pyz').exists():
            sys.exit('Uninstall left an executable behind')
        app = APP
        run('install')
        app = Path(root) / '.local/bin/credport'
        if run('mcp', 'list') != policy:
            sys.exit('Uninstall changed local grants')
        run('cloudflare', 'run', '--domain', 'app.example.com', '--', '/usr/bin/python3', '-I', '-c', child,
            cwd=project)
        print('PASS  uninstall and reinstall preserve mappings, MCP grants and usable ciphertext')


if __name__ == '__main__':
    main()
