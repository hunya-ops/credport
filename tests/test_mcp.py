"""Exercise the packaged MCP transport and fixed read-only verification with synthetic data."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build
import http_service
import mcp_access
import mcp_server
import profiles
import vault


REPO = 'https://github.com/alice/site'
DOMAIN = 'api.example.com'


def message(method, params=None, rid=1):
    result = dict(method=method, jsonrpc='2.0', params=params or {})
    if rid is not None:
        result['id'] = rid
    return result


START = [message('initialize', dict(protocolVersion='2025-06-18', capabilities={},
                                   clientInfo=dict(name='check', version='1'))),
         message('notifications/initialized', rid=None)]


def query(service='github', target=REPO, name='resolve_target', **kwargs):
    return message('tools/call', dict(name=name, arguments=dict(service=service, target=target, **kwargs)))


def value(result):
    return json.loads(result['content'][0]['text'])


class MCP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.app = Path(tmp.name) / 'credport'
        build.build(cls.app)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(HOME=tmp.name, PATH='/usr/bin:/bin', LANG='C.UTF-8')
        self.base = self.home / '.config/credport'
        self.policy = self.base / 'mcp.json'
        self.doc = json.loads(self.cli('example'))
        self.mapping = self.home / 'input.json'
        self.mapping.write_text(json.dumps(self.doc))
        self.cli('import', self.mapping)
        for obj, name, data in [(profiles, 'CONFIG', self.base / 'profiles.json'), (profiles, 'BASE', self.base),
                                (mcp_access, 'POLICY', self.policy)]:
            swap = patch.object(obj, name, data)
            swap.start()
            self.addCleanup(swap.stop)

    def cli(self, *args, data=b'', status=0):
        response = subprocess.run([self.app, *args], input=data, capture_output=True,
                                  env=self.env, cwd=self.home, timeout=15)
        self.assertEqual(response.returncode, status, response.stderr)
        if not status:
            self.assertFalse(response.stderr)
        return response.stdout.decode()

    def serve(self, *messages, remote=False):
        data = b''.join((msg if isinstance(msg, bytes) else json.dumps(msg).encode()) + b'\n' for msg in messages)
        args = ['--enable-verify'] if remote else []
        out = self.cli('mcp', 'serve', *args, data=data)
        self.assertNotIn(str(self.home), out)
        self.assertNotIn('token_ref', out)
        return [json.loads(line) for line in out.splitlines()]

    def test_protocol_lifecycle_recovery_and_bounds(self):
        out = self.serve(message('ping', rid='hello'), query(), START[0], message('tools/list'), START[1],
                         message('tools/list'), b'{', b'{"id":0,"id":1}', b'\xff',
                         b'x' * (mcp_server.LIMIT * 2), [1], message('unknown'), message('ping', rid=0))
        self.assertEqual(out[0]['id'], 'hello')
        self.assertEqual(out[1]['error']['code'], -32002)
        self.assertEqual(out[2]['result']['protocolVersion'], '2025-06-18')
        self.assertEqual(out[2]['result']['serverInfo']['version'], build.VERSION)
        self.assertEqual(out[3]['error']['code'], -32002)
        self.assertEqual([t['name'] for t in out[4]['result']['tools']], ['resolve_target'])
        self.assertEqual([r['error']['code'] for r in out[5:-1]],
                         [-32700, -32700, -32700, -32600, -32600, -32601])
        self.assertEqual(out[-1]['id'], 0)
        self.assertFalse(self.policy.exists())

    def test_initialize_guidance_matches_enabled_tools(self):
        for enabled in (False, True):
            init, listing = self.serve(*START, message('tools/list'), remote=enabled)
            hint = init['result']['instructions']
            self.assertIn('resolve_target', hint)
            self.assertEqual('verify_target' in hint, enabled)
            self.assertTrue(all(tool['name'] in hint for tool in listing['result']['tools']))
            self.assertNotIn('example.com', hint)
            self.assertFalse(self.policy.exists())

    def test_packaged_service_limits_fields_and_targets(self):
        self.assertTrue(self.serve(*START, query())[-1]['result']['isError'])
        for service, target in [('github', REPO), ('cloudflare', DOMAIN), ('gitlab', 'docs')]:
            self.cli('mcp', 'grant', service, target)
        self.assertEqual(0o600, self.policy.stat().st_mode & 0o777)
        self.assertEqual(self.cli('mcp', 'list').count('本地匹配'), 3)
        replies = self.serve(*START, query(target='git@github.com:Alice/Site.git'),
                             query('cloudflare', 'API.Example.COM.'), query('gitlab', 'docs'),
                             query('cloudflare', 'www.example.com'), query('github', REPO + '-other'),
                             query(name='run'), query(name='verify_target'), query(user='alice'),
                             query(target=['wrong']), query('gitlab', 'other'), query(name='grant'))
        results = [reply['result'] for reply in replies[1:]]
        self.assertEqual(value(results[0]), dict(service='github', target=REPO, verified=False, user='alice',
                                                 name='Alice Example', email='alice@example.com'))
        self.assertEqual(value(results[1]), dict(service='cloudflare', target=DOMAIN, verified=False,
                                                 root_domain='example.com', zone_id='b' * 32))
        self.assertEqual(value(results[2])['project_id'], 88)
        self.assertTrue(all(r['isError'] for r in results[3:]))
        self.cli('export', self.home / 'export.json')
        self.assertEqual(json.loads((self.home / 'export.json').read_text()), self.doc)

    def test_revocation_and_identity_changes_apply_to_running_session(self):
        session = mcp_server.Session(True)
        for msg in START:
            session.respond(msg)
        self.cli('mcp', 'grant', 'github', REPO)
        with patch.object(vault, 'read_token', side_effect=AssertionError):
            self.assertEqual(value(session.respond(query())['result'])['user'], 'alice')
            self.assertTrue(session.respond(query(name='verify_target'))['result']['isError'])
            self.doc['github']['github.com']['alice']['email'] = 'new@example.com'
            self.mapping.write_text(json.dumps(self.doc))
            self.cli('import', self.mapping, '--replace')
            self.assertTrue(session.respond(query())['result']['isError'])
            self.cli('mcp', 'grant', 'github', REPO, status=1)
            self.cli('mcp', 'grant', 'github', REPO, '--replace')
            self.assertEqual(value(session.respond(query())['result'])['email'], 'new@example.com')
            self.cli('mcp', 'revoke', 'github', REPO)
            self.assertTrue(session.respond(query())['result']['isError'])

    def test_invalid_policy_and_path_are_not_overwritten(self):
        self.policy.symlink_to(self.mapping)
        self.cli('mcp', 'grant', 'github', REPO, status=1)
        self.assertTrue(self.policy.is_symlink())
        self.policy.unlink()
        self.cli('mcp', 'grant', 'github', REPO)
        self.policy.chmod(0o644)
        self.assertTrue(self.serve(*START, query())[-1]['result']['isError'])
        self.policy.chmod(0o600)
        self.policy.write_text('{"version":1,"grants":[],"grants":[]}')
        self.cli('mcp', 'grant', 'github', REPO, status=1)
        self.assertTrue(self.serve(*START, query())[-1]['result']['isError'])

    def test_organization_requires_fixed_account(self):
        target = 'https://github.com/team/project'
        self.cli('mcp', 'grant', 'github', target, status=1)
        self.cli('mcp', 'grant', 'github', target, '--user', 'alice')
        self.assertEqual(value(self.serve(*START, query(target=target))[-1]['result'])['user'], 'alice')

    def test_verification_requires_both_grants_and_fixed_destinations(self):
        cases = [
            ('github', REPO, [{'login': 'alice'}, {'full_name': 'alice/site'}],
             [('api.github.com', '/user'), ('api.github.com', '/repos/alice/site')]),
            ('cloudflare', DOMAIN, [{'success': True, 'result': {'id': 'b' * 32, 'name': 'example.com',
                                                                  'account': {'id': 'a' * 32}}}],
             [('api.cloudflare.com', '/client/v4/zones/' + 'b' * 32)]),
            ('gitlab', 'docs', [{'id': 42}, {'id': 88, 'path_with_namespace': 'untrusted upstream text'}],
             [('gitlab.com', '/api/v4/user'), ('gitlab.com', '/api/v4/projects/88')]),
        ]
        for service, target, replies, endpoints in cases:
            with self.subTest(service=service), patch.object(vault, 'read_token', return_value='test-secret') as read, \
                    patch.object(http_service, 'request_json', side_effect=replies) as http:
                params = query(service, target, 'verify_target')['params']
                self.cli('mcp', 'grant', service, target)
                self.assertTrue(mcp_server.call(params, True)['isError'])
                self.cli('mcp', 'grant', service, target, '--verify', '--replace')
                self.assertTrue(mcp_server.call(params, False)['isError'])
                read.assert_not_called()
                http.assert_not_called()
                result = mcp_server.call(params, True)
                self.assertTrue(value(result)['verified'])
                read.assert_called_once()
                self.assertEqual([c.args[:2] for c in http.call_args_list], endpoints)
                self.assertNotIn('test-secret', str(result))
                self.assertNotIn('untrusted upstream text', str(result))

    def test_identity_failure_stops_before_repository_and_redacts_errors(self):
        self.cli('mcp', 'grant', 'github', REPO, '--verify')
        with patch.object(vault, 'read_token', return_value='test-secret'), \
                patch.object(http_service, 'request_json', return_value={'login': 'test-secret'}) as http:
            result = mcp_server.call(query(name='verify_target')['params'], True)
            self.assertTrue(result['isError'])
            self.assertNotIn('test-secret', str(result))
            self.assertEqual(http.call_count, 1)
        with patch.object(mcp_access, 'query', side_effect=RuntimeError('test-secret')):
            src = io.BytesIO(b''.join(json.dumps(msg).encode() + b'\n' for msg in [*START, query()]))
            out = io.StringIO()
            mcp_server.serve(src, out)
            self.assertIn('-32603', out.getvalue())
            self.assertNotIn('test-secret', out.getvalue())

    def test_zone_must_match_domain_account_and_id(self):
        self.cli('mcp', 'grant', 'cloudflare', DOMAIN, '--verify')
        params = query('cloudflare', DOMAIN, 'verify_target')['params']
        good = dict(id='b' * 32, name='example.com', account=dict(id='a' * 32))
        for wrong in (dict(name='unrelated.invalid'), dict(id='f' * 32), dict(account=dict(id='f' * 32))):
            response = dict(success=True, result=dict(good, **wrong))
            with self.subTest(wrong=wrong), patch.object(vault, 'read_token', return_value='test-secret'), \
                    patch.object(http_service, 'request_json', return_value=response):
                self.assertTrue(mcp_server.call(params, True)['isError'])

    def test_changed_zone_invalidates_remote_grant_before_token_use(self):
        self.cli('mcp', 'grant', 'cloudflare', DOMAIN, '--verify')
        item = next(iter(self.doc['cloudflare'].values()))
        item['zones']['example.com'] = 'c' * 32
        self.mapping.write_text(json.dumps(self.doc))
        self.cli('import', self.mapping, '--replace')
        with patch.object(vault, 'read_token', side_effect=AssertionError):
            params = query('cloudflare', DOMAIN, 'verify_target')['params']
            self.assertTrue(mcp_server.call(params, True)['isError'])
            self.assertTrue(mcp_server.call(query('cloudflare', DOMAIN)['params'], False)['isError'])

    def test_config_only_prints_client_snippets(self):
        self.assertIn('credport/resolve_target', self.cli('mcp', 'config', '--help'))
        self.assertIn('[mcp_servers.credport]', self.cli('mcp', 'config', 'codex'))
        hub = json.loads(self.cli('mcp', 'config', 'antigravity-hub', '--enable-verify'))
        self.assertEqual(hub['mcpServers']['credport'], dict(command=str(self.home / '.local/bin/credport'),
                                                           args=['mcp', 'serve', '--enable-verify']))
        self.assertFalse((self.home / '.codex').exists())
        self.assertFalse((self.home / '.gemini').exists())


if __name__ == '__main__':
    unittest.main()
