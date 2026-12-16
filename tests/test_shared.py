"""Cross-user broker tests. Only temporary homes, synthetic accounts and local transports."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import socket
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build
import agent_setup
import github
import http_service
import mcp_access
import mcp_server
import profiles
import providers
from runtime import ConfigError, VERSION
import shared
import shared_access
import shared_ops
import shared_setup
import vault


REPO = 'https://github.com/alice/site'
USERS = {'first':61220, 'second':61221}


class Shared(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.home = self.root / 'client'
        self.home.mkdir()
        self.base = self.root / 'service'
        self.env = dict(PATH='/usr/bin:/bin', HOME=str(self.home), LANG='C.UTF-8', GIT_CONFIG_NOSYSTEM='1')
        self.addCleanup(os.umask, os.umask(0o077))
        self.app = self.root / 'credport'
        build.build(self.app)
        users = {name:SimpleNamespace(pw_name=name, pw_uid=uid) for name, uid in USERS.items()}
        lookup = SimpleNamespace(getpwnam=users.__getitem__, getpwuid={u.pw_uid:u for u in users.values()}.__getitem__)
        for swap in (patch.dict(os.environ, self.env, clear=True), patch.object(shared_access, 'pwd', lookup),
                     patch.object(profiles, 'BASE', self.base), patch.object(profiles, 'CONFIG', self.base/'profiles.json'),
                     patch.object(vault, 'BASE', self.base), patch.object(vault, 'STORE', self.base/'credentials'),
                     patch.object(shared_setup, 'PROGRAM', self.app)):
            swap.start()
            self.addCleanup(swap.stop)
        self.doc = json.loads(json.dumps({'version':1, **{k:p.example for k,p in providers.REGISTRY.items()}}))
        with profiles.locked():
            profiles.write(self.doc, profiles.CONFIG)

    def manage(self, *argv):
        with redirect_stdout(StringIO()):
            shared_access.manage(shared.parser().parse_args(argv))

    def grant(self, *args):
        self.manage('grant', 'github', REPO, '--agent', 'first', *args)

    def authorize(self, op, agent='first', **extra):
        return shared_access.authorize(USERS[agent], dict(service='github',target=REPO,op=op,**extra))

    def exchange(self, payload, user='first'):
        client, server = socket.socketpair()
        with client, server:
            self.assertEqual(shared.peer(server), os.getuid())
            shared.send(client, payload, shared.LIMIT)
            with patch.object(shared, 'peer', return_value=USERS[user]):
                shared.serve_one(server)
            return shared.receive(client, shared.RESPONSE)

    def test_uid_target_binding_and_revocation(self):
        self.grant('--agent', 'second')
        req = dict(service='github', target=REPO, op='resolve')
        for user in USERS:
            self.assertEqual(self.exchange(req, user)['ok']['user'], 'alice')
        self.assertEqual((self.base/'shared.json').stat().st_mode & 0o777, 0o600)
        self.assertFalse((self.base/'mcp.json').exists())
        self.manage('revoke','github', REPO, '--agent','first')
        self.assertIn('error', self.exchange(req))
        self.assertIn('error', self.exchange(dict(req, uid=USERS['second'])))
        self.assertIn('error', self.exchange(dict(req, target=REPO+'x'), 'second'))
        with patch.object(vault, 'read_token', side_effect=AssertionError) as read:
            for op in ('verify','grant','backup','run','git-push','admin'):
                self.assertIn('error', self.exchange(dict(req, op=op), 'second'))
            read.assert_not_called()
        self.doc['github']['github.com']['alice']['name'] = 'Different'
        profiles.write(self.doc, profiles.CONFIG, True)
        self.assertIn('error', self.exchange(req, 'second'))

    def test_scoped_api_verification_and_deploy(self):
        path = '/repos/{owner}/{repo}/issues'
        self.grant('--api','POST',path,'--deploy','publish.yml','main')
        req = dict(service='github', target=REPO, op='api', method='POST', path=path, data={'title':'Test'})
        deploy = dict(service='github', target=REPO, op='deploy', workflow='publish.yml', ref='main')
        with (patch.object(vault,'read_token',return_value='fixture') as read,
              patch.object(http_service,'request_json') as verify, patch.object(shared_ops,'send_api') as send):
            for denied in (dict(req, method='GET'), dict(req, path=path+'/2'), dict(req, path='/repos/alice/other'),
                           dict(req, path=path+'/%2e%2e/other'), dict(req, path='//other.test/'),
                           dict(deploy, ref='other'), dict(deploy, workflow='other.yml'), dict(deploy, data={})):
                self.assertIn('error', self.exchange(denied))
            self.assertIn('error', self.exchange(req, 'second'))
            read.assert_not_called()
            verify.return_value = {'login':'wrong'}
            self.assertIn('error', self.exchange(req))
            send.assert_not_called()
            verify.side_effect = [{'login':'Alice'}, {'full_name':'Alice/site'}]*2
            send.return_value = {'status':204}
            self.assertEqual(self.exchange(req)['ok']['status'],204)
            self.assertEqual(send.call_args.args[:3], ('api.github.com','POST','/repos/alice/site/issues'))
            self.assertEqual(self.exchange(deploy)['ok']['status'],204)
            self.assertEqual(send.call_args.args[2], '/repos/alice/site/actions/workflows/publish.yml/dispatches')
            self.assertEqual(json.loads(send.call_args.args[3]), {'ref':'main'})
            self.assertEqual(read.call_count, 3)

    def test_api_errors_and_sensitive_responses_rejected(self):
        with patch('http.client.HTTPSConnection') as connect:
            response = connect.return_value.getresponse.return_value
            for status, raw in [(302,b'{}'),(403,b'failure'),(200,b'{"echo":"sample-token"}')]:
                response.status, response.read.return_value = status, raw
                with self.assertRaises(ConfigError):
                    shared_ops.send_api('api.github.com','GET','/test',None,{},'sample-token')

    def test_cloudflare_gitlab_and_unauthorized_user(self):
        path = '/zones/{zone_id}/dns_records'
        with self.assertRaises(ConfigError):
            self.manage('grant','cloudflare','www.example.com','--agent','first','--api','POST',path)
        self.manage('grant','cloudflare','example.com','--agent','first','--api','POST',path)
        self.manage('grant','gitlab','docs','--agent','second','--allow','project')
        req = dict(op='api',service='cloudflare',target='example.com',method='POST',path=path,data={'type':'TXT'})
        with (patch.object(vault, 'read_token', return_value='fixture'),
              patch.object(http_service, 'request_json', return_value=dict(success=True,result=dict(
                  id='b'*32,name='example.com',account=dict(id='a'*32)))),
              patch.object(shared_ops, 'send_api',return_value={'success':True}) as send):
            self.assertTrue(self.exchange(req)['ok']['success'])
            self.assertEqual(send.call_args.args[2], '/client/v4/zones/'+'b'*32+'/dns_records')
            self.assertIn('error', self.exchange(dict(req,path='/accounts/{account_id}/tokens')))
            with patch.object(http_service,'call',return_value={'id':88}):
                req = dict(op='project', service='gitlab',target='docs')
                self.assertIn('error', self.exchange(req))
                self.assertEqual(self.exchange(req,'second')['ok']['id'],88)

    def test_git_handshake_and_ssh_pinning(self):
        self.grant('--allow','git-read')
        target, binding = self.authorize('resolve')
        digest = mcp_access.fingerprint(binding)
        self.authorize('git-read', binding=digest)
        for action, key in [('git-push',digest),('git-read','wrong')]:
            with self.assertRaises(ConfigError):
                self.authorize(action, binding=key)
        with (patch('agent.mapped_ssh') as mapped, patch.object(github,'verify_ssh') as verify,
              patch('subprocess.run') as run, socket.socket() as sock):
            mapped.return_value.__enter__.return_value = ['/usr/bin/ssh']
            shared_ops.serve_git(sock,binding,'git-read',lambda:None)
            verify.assert_called_once()
            self.assertEqual(run.call_args.args[0][-2:], ['git@github-alice',"git-upload-pack 'alice/site.git'"])
        args = shared.parser().parse_args(['transport','git-read',target,digest,'github-alice','git@github-alice',
                                           "git-upload-pack 'alice/other.git'"])
        with self.assertRaises(ConfigError):
            shared_ops.git_request(args)

    def test_mcp_only_returns_public_fields_and_never_falls_back(self):
        self.grant()
        params = dict(name='resolve_target', arguments=dict(service='github',target=REPO))
        with patch.object(shared, 'request', side_effect=lambda req:self.exchange(req)['ok']):
            output = mcp_server.call(params, False, shared.query)
        self.assertEqual(set(json.loads(output['content'][0]['text'])),
                         {'service','target','verified','name','email','user'})
        with (patch.object(shared, 'request', side_effect=mcp_access.Denied('拒绝')),
              patch.object(mcp_access,'query') as local):
            self.assertTrue(mcp_server.call(params, False, shared.query)['isError'])
            local.assert_not_called()

    def test_both_clients_use_one_executable_and_do_not_install_user_copies(self):
        with patch.object(shared,'request',return_value={'version':VERSION}),redirect_stdout(StringIO()):
            for client in ('codex','antigravity'):
                shared.main(['setup',client,'--dry-run'])
                shared.main(['setup',client])
                shared.main(['setup',client,'--check'])
                shared.main(['setup',client,'--switch','--enable-verify'])
                shared.main(['setup',client,'--enable-verify','--check'])
        for path in (self.home/'.codex/config.toml',self.home/'.gemini/config/mcp_config.json'):
            self.assertIn(str(self.app), path.read_text())
        self.assertFalse((self.home/'.local/bin/credport').exists())
        self.assertFalse((self.home/'.gemini/config/credport-mcp.pyz').exists())
        self.assertFalse((self.home/'.config/credport').exists())

    def test_explicit_switch_preserves_user_install_and_refuses_custom_config(self):
        old = self.app.read_bytes()
        agent_setup.connect('codex',old)
        config = self.home/'.codex/config.toml'
        initial = config.read_bytes()
        with patch.object(shared,'request',return_value={'version':VERSION}), redirect_stdout(StringIO()):
            with self.assertRaises(ConfigError):
                shared.main(['setup','codex'])
            self.assertEqual(initial,config.read_bytes())
            shared.main(['setup','codex','--switch'])
            self.assertIn(str(self.app),config.read_text())
            self.assertEqual((self.home/'.local/bin/credport').read_bytes(),old)
            config.write_bytes(b'[mcp_servers.credport]\ncommand="other"\n')
            with self.assertRaises(ConfigError):
                shared.main(['setup','codex','--switch'])

    def test_install_dry_run_and_admin_separation(self):
        for mode in ('install','upgrade'):
            result = subprocess.run([self.app,'shared',mode,'--dry-run'],env=self.env,capture_output=True)
            self.assertEqual(result.returncode,0)
        with patch.object(shared_setup,'service_account',return_value=None), self.assertRaises(ConfigError):
            shared.main(['grant','github',REPO,'--agent','first'])
        self.assertFalse((self.base/'shared.json').exists())

    def test_install_and_upgrade_in_private_staging_root(self):
        directory = self.root / 'staging'
        directory.mkdir()
        units = directory / 'units'
        units.mkdir()
        home, program = directory / 'service', directory / 'credport'
        account = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with (patch.object(shared_setup, 'UNITS', units), patch.object(shared_setup,'HOME',home),
              patch.object(shared_setup,'PROGRAM',program), patch.object(shared_setup,'service_account',return_value=account),
              patch.object(shared_setup,'system') as system, patch.object(shared,'request',return_value={'version':VERSION}),
              patch.object(sys,'argv',[str(self.app)]), redirect_stdout(StringIO()),
              patch.object(shared_setup,'os',wraps=os) as platform):
            platform.geteuid.return_value = 0
            shared.main(['install'])
            self.assertEqual(program.read_bytes(), self.app.read_bytes())
            self.assertEqual(home.stat().st_mode & 0o777, 0o700)
            self.assertEqual(program.stat().st_mode & 0o777, 0o755)
            self.assertEqual((units/'credport.socket').read_bytes(),shared_setup.SOCKET)
            self.assertIn(b'User=credport', (units/'credport@.service').read_bytes())
            self.assertEqual(system.call_count,2)
            (home/'marker').write_bytes(b'unchanged')
            shared.main(['upgrade'])
            self.assertEqual((home/'marker').read_bytes(), b'unchanged')
            (units/'credport.socket').write_bytes(b'custom')
            with self.assertRaises(ConfigError):
                shared.main(['upgrade'])
            self.assertEqual((units/'credport.socket').read_bytes(), b'custom')

    def test_real_git_client_and_socket_transfer_against_local_bare_repo(self):
        self.grant('--allow','git-read','--allow','git-push')
        repo = self.root/'remote.git'
        subprocess.run(['/usr/bin/git','init','--quiet','--bare',repo],env=self.env,check=True)
        path = str(self.root/'test.sock')
        bridge = self.root/'bridge'
        # The fake listener belongs to the test user. Only this temporary client trusts it.
        bridge.write_text(f"""#!/usr/bin/python3 -I
import sys
sys.path.insert(0, {str(self.app)!r})
import shared
shared.SOCKET={path!r}
shared.peer=lambda sock:0
sys.exit(shared.main(sys.argv[2:]))
""")
        bridge.chmod(0o700)
        def local(sock,binding,op,ready):
            program = 'git-upload-pack' if op=='git-read' else 'git-receive-pack'
            sock.settimeout(None)
            ready()
            subprocess.run(['/usr/bin/'+program,repo],stdin=sock,stdout=sock,env=self.env,timeout=10)
        with (socket.socket(socket.AF_UNIX) as listener, patch.object(shared_ops,'serve_git',side_effect=local),
              patch.object(shared,'peer',return_value=USERS['first'])):
            listener.bind(path)
            listener.listen()
            listener.settimeout(0.1)
            stop = threading.Event()
            def run():
                while not stop.is_set():
                    try:
                        conn,_ = listener.accept()
                    except TimeoutError:
                        continue
                    with conn:
                        shared.serve_one(conn)
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            def git(directory, *command):
                return subprocess.run([bridge,'shared','git','--repo',REPO,'--','git',*command],
                                      env=self.env,cwd=directory,capture_output=True,timeout=12)
            work = self.home/'work'
            try:
                clone = git(self.home,'clone','work')
                self.assertEqual(clone.returncode,0,clone.stderr)
                commit = git(work,'commit','--allow-empty','-m','fixture')
                self.assertEqual(commit.returncode,0,commit.stderr)
                push = git(work,'push','origin','HEAD:refs/heads/test')
                self.assertEqual(push.returncode,0,push.stderr)
                self.assertTrue((repo/'refs/heads/test').is_file())
                self.assertEqual(git(work,'fetch','origin').returncode,0)
                self.grant('--replace','--allow','git-read')
                self.assertNotEqual(git(work,'push','origin','HEAD:refs/heads/denied').returncode,0)
                self.assertFalse((repo/'refs/heads/denied').exists())
            finally:
                stop.set()
                worker.join(timeout=3)
