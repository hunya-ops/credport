"""Local HTTP integration checks using a temporary store and synthetic data."""
import http.client
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build
import console
import mcp_access
import profiles
import vault


class Console(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.app = Path(temp.name) / 'credport'
        build.build(cls.app)

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name)
        env = patch.dict(os.environ, {'HOME': root.name, 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(os.umask, os.umask(0o077))
        directory = self.home / '.config/credport'
        for mod, name, value in ((vault, 'BASE', directory), (vault, 'STORE', directory / 'credentials'),
                                 (mcp_access, 'POLICY', directory / 'mcp.json'),
                                 (profiles, 'BASE', directory), (profiles, 'CONFIG', directory / 'profiles.json')):
            swap = patch.object(mod, name, value)
            swap.start()
            self.addCleanup(swap.stop)
        self.server = console.Server(0)
        self.server.package = self.app.read_bytes()
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)
        self.session = ''
        self.alice = dict(host='github.com', user='alice', name='Alice', email='alice@example.com',
                          ssh_host='github-alice')

    def request(self, action, payload=None, expected=200, **headers):
        connection = http.client.HTTPConnection(self.server.address, timeout=5)
        try:
            connection.request('POST', '/api/' + action, json.dumps(payload or {}), {
                'Content-Type': 'application/json', 'Origin': 'http://' + self.server.address,
                'Authorization': 'Bearer ' + self.session, **headers})
            response = connection.getresponse()
            self.assertEqual(response.status, expected)
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            return json.loads(response.read())
        finally:
            connection.close()

    def login(self):
        self.session = self.request('login', {'code': self.server.code})['session']
        return self.request('list')['revision']

    def test_authentication(self):
        code = self.server.code
        self.request('list', expected=403)
        for action in ('overview', 'connect', 'permissions', 'test', 'observe', 'environment', 'verify',
                       'backup-code', 'backup', 'backup-preview', 'restore'):
            self.request(action, expected=403)
        self.request('login', {'code': code}, expected=403, Origin='https://example.com')
        self.request('login', {'code': code}, expected=403, Host='other.test')
        self.login()
        self.request('login', {'code': code}, expected=403)
        self.request('list', expected=403, Origin='null')
        self.request('exit')
        self.assertTrue(self.server.closed)
        self.request('list', expected=403)

    def test_expiry(self):
        self.login()
        self.server.deadline = time.monotonic() - 1
        self.request('list', expected=403)

    def test_shared_admin_is_separate_and_checks_revisions(self):
        self.request('shared-list', expected=403)
        self.register()
        self.request('shared-list', expected=404)
        self.request('shared-change', expected=404)
        self.server.shared = True
        self.request('connect', expected=404)
        self.request('permissions', expected=404)
        initial = self.request('shared-list')
        change = dict(mode='grant', agents=['fixture'], service='github', target=self.repo,
                      allow=['git-read'], revision=initial['revision'])
        with patch('shared_access.pwd') as pwd:
            pwd.getpwnam.return_value.pw_uid = 61220
            pwd.getpwuid.return_value.pw_name = 'fixture'
            self.request('shared-change', dict(change, allow=['run']), expected=400)
            current = self.request('shared-change', change)
            self.assertEqual(current['grants'][0]['allow'], ['git-read'])
            self.request('shared-change', dict(change, mode='revoke'), expected=400)
            removed = self.request('shared-change', dict(change, mode='revoke', revision=current['revision']))
            self.assertEqual(removed['grants'], [])
        self.assertFalse(mcp_access.POLICY.exists())

    def test_metadata_and_conflicts(self):
        create = dict(revision=self.login(), service='github', values=self.alice)
        first = self.request('save', create)
        self.request('save', create, expected=400)
        current = dict(revision=first['revision'], service='github', key=first['rows'][0]['key'])
        self.request('save', dict(current, values=dict(self.alice, user='other')), expected=400)
        self.request('save', dict(current, values=dict(self.alice, token='invalid')), expected=400)
        result = self.request('save', dict(current, values=dict(self.alice, name='Alice New')))
        self.assertEqual(result['rows'][0]['values']['name'], 'Alice New')
        current['revision'] = result['revision']
        self.assertEqual(self.request('remove', current)['rows'], [])

    def test_registered_form_and_credential_types(self):
        saved = self.request('save', dict(revision=self.login(), service='github', values=self.alice))
        services = saved['services']
        self.assertEqual(services['github']['fields']['host']['default'], 'github.com')
        self.assertTrue(services['github']['fields']['user']['fixed'])
        self.assertEqual(services['cloudflare']['fields']['purpose']['default'], 'dev')
        self.assertTrue(services['cloudflare']['fields']['zones']['multiline'])
        self.assertEqual([c['kind'] for c in saved['rows'][0]['credentials']], ['token', 'ssh_private_key'])
        self.request('put', dict(revision=saved['revision'], kind='token',
                                 ref='ssh/github.com/alice', value='invalid'), expected=400)

    def test_zone_group(self):
        fields = dict(account='a' * 32, purpose='dev', zones='example.com ' + 'b' * 32)
        group = dict(revision=self.login(), service='cloudflare', values=fields)
        saved = self.request('save', group)
        self.assertEqual(saved['rows'][0]['title'], 'example.com')
        group.update(revision=saved['revision'], key=saved['rows'][0]['key'])
        fields['zones'] += '\nEXAMPLE.com. ' + 'c' * 32
        self.request('save', group, expected=400)
        fields['zones'] = 'new.example.com ' + 'c' * 32
        self.assertEqual(self.request('save', group)['rows'][0]['title'], 'new.example.com')

    def test_declared_service_form_and_removal(self):
        values = dict(profile='docs', user_id='42', project_id='88')
        create = dict(revision=self.login(), service='gitlab', values=values)
        self.request('save', dict(create, values=dict(values, project_id=' 0 ')), expected=400)
        saved = self.request('save', create)
        self.assertEqual(saved['rows'][0]['values'], values)
        self.assertTrue(all(f['fixed'] for f in saved['services']['gitlab']['fields'].values()))
        self.assertEqual(json.loads(profiles.CONFIG.read_text())['gitlab']['docs']['project_id'], 88)
        edit = dict(revision=saved['revision'], service='gitlab', key='docs')
        self.request('save', dict(edit, values=dict(values, user_id='43')), expected=400)
        self.request('save', dict(edit, values=dict(values, project_id='89')), expected=400)
        self.request('remove', dict(edit, revision=create['revision']), expected=400)
        self.assertEqual(self.request('remove', edit)['rows'], [])
        self.assertEqual(json.loads(profiles.CONFIG.read_text()), {'version': 1})

    def test_secret_is_write_only(self):
        state = self.request('save', dict(revision=self.login(), service='github', values=self.alice))
        ref = state['rows'][0]['credentials'][0]['ref']
        value = secrets.token_hex(24)
        request = dict(ref=ref, revision=state['revision'], value=value)
        self.request('put', dict(request, ref='unknown'), expected=400)
        with patch.object(vault, 'encrypt', return_value=b'ciphertext'):
            saved = self.request('put', request)
            self.assertEqual(saved['rows'][0]['credentials'][0]['state'], 'saved')
            request.update(revision=saved['revision'])
            self.request('put', request, expected=400)
            self.request('put', dict(request, replace=True))
        self.assertFalse(value in json.dumps(self.request('list')))
        self.assertFalse(value in profiles.CONFIG.read_text())
        self.request('read', expected=404)

    def test_backup_requires_fresh_terminal_confirmation_and_restores_only_ciphertext(self):
        empty = self.login()
        saved = self.request('save', dict(revision=empty, service='gitlab',
                                        values=dict(profile='docs', user_id='42', project_id='88')))
        password = secrets.token_hex(24)
        value = secrets.token_hex(32).encode()
        request = dict(revision=saved['revision'], services=['gitlab'], password=password)
        with patch.object(vault, 'read_secret', return_value=value) as read:
            self.request('backup', request, expected=400)
            with patch('console.sys.stdout') as terminal:
                terminal.isatty.return_value = False
                self.request('backup-code', expected=400)
                terminal.isatty.return_value = True
                self.assertEqual(self.request('backup-code'), {})
                request['code'] = self.server.backup_code
                self.server.backup_deadline = 0
                self.request('backup', request, expected=400)
                self.request('backup-code')
                self.request('backup', request, expected=400)
                request['code'] = self.server.backup_code
            read.assert_not_called()
            result = self.request('backup', request)
            self.request('backup', request, expected=400)
            read.assert_called_once()
        for secret in (value.decode(), request['code'], password, 'docs'):
            self.assertNotIn(secret, json.dumps(result))
        self.request('remove', dict(revision=saved['revision'], service='gitlab', key='docs'))
        transfer = dict(archive=result['archive'], password=password, revision=empty)
        self.request('backup-preview', dict(transfer, password=password+'x'), expected=400)
        self.assertEqual(self.request('backup-preview', transfer), result['counts'])
        self.assertFalse(vault.STORE.exists())
        with patch.object(vault, 'encrypt', return_value=b'ciphertext') as encrypt:
            self.request('restore', dict(transfer, revision='stale'), expected=400)
            encrypt.assert_not_called()
            restored = self.request('restore', dict(transfer, services=['gitlab']))
            self.assertNotIn(value.decode(), json.dumps(restored))
            ref = restored['state']['rows'][0]['credentials'][0]['ref']
            encrypt.assert_called_once_with(ref, value)
            self.assertEqual((vault.STORE / vault.credential_name(ref)).read_bytes(), b'ciphertext')
            self.assertFalse(mcp_access.POLICY.exists())
            self.assertEqual(self.request('list'), restored['state'])

    def client(self, name):
        info = next(c for c in self.request('overview')['clients'] if c['id'] == name)
        self.assertNotIn('error', info)
        return dict(client=name, preview=info['preview'])

    def permissions(self, *changes, expected=200):
        revision = self.request('overview')['policy']['revision']
        self.request('permissions', dict(changes=changes, revision=revision), expected=expected)

    def register(self):
        self.request('save', dict(revision=self.login(), service='github', values=self.alice))
        self.scope = dict(kind='scope', service='github', name='alice', action='grant')
        self.repo = 'https://github.com/alice/site'

    def external_lookup(self, client, target):
        if client == 'codex':
            command = [self.home / '.local/bin/credport', 'mcp', 'serve']
        else:
            command = ['/usr/bin/python3', '-I', self.home / '.gemini/config/credport-mcp.pyz', 'mcp', 'serve']
        messages = [dict(id=1, method='initialize', params=dict(protocolVersion='2025-06-18')),
                    dict(method='notifications/initialized'),
                    dict(id=2, method='tools/call', params=dict(name='resolve_target',
                         arguments=dict(service='github', target=target)))]
        data = ''.join(json.dumps(dict(jsonrpc='2.0', **msg)) + chr(10) for msg in messages)
        result = subprocess.run(command, input=data, text=True, cwd=self.home, capture_output=True,
                                timeout=10, check=True)
        return json.loads(result.stdout.splitlines()[-1])['result']

    def test_onboard_both_clients_and_distinguish_a_real_lookup(self):
        self.register()
        for client in ('codex', 'antigravity'):
            self.request('connect', self.client(client))
        args = dict(self.client('antigravity'), service='github', target=self.repo)
        self.assertIn('未获授权', self.request('test', args, expected=400)['error'])
        self.permissions(self.scope)
        response = self.request('test', args)
        self.assertEqual(response['result']['user'], 'alice')
        self.assertFalse(response['result']['verified'])
        self.assertTrue(response['watching'])
        self.assertEqual(self.request('observe')['status'], 'waiting')
        self.external_lookup('codex', self.repo)
        self.external_lookup('antigravity', self.repo + '-other')
        self.assertEqual(self.request('observe')['status'], 'waiting')
        self.external_lookup('antigravity', self.repo)
        self.assertEqual(self.request('observe')['status'], 'observed')
        self.assertFalse(list(profiles.BASE.glob('.check-*')))
        args.update(self.client('codex'))
        self.request('test', args)
        self.server.observation.deadline = 0
        self.assertEqual(self.request('observe')['status'], 'expired')
        self.permissions(dict(self.scope, action='revoke'))
        self.assertTrue(self.external_lookup('codex', self.repo)['isError'])

    def test_cli_local_probe_fails_without_grant_and_is_not_external(self):
        self.register()
        self.request('connect', self.client('codex'))
        command = [self.app, 'agent', 'setup', 'codex', '--check', '--service', 'github', '--target', self.repo]
        def probe():
            return subprocess.run(command, cwd=self.home, capture_output=True, timeout=10).returncode
        self.assertEqual(probe(), 1)
        self.permissions(self.scope)
        self.request('test', dict(self.client('codex'), service='github', target=self.repo))
        self.assertEqual(probe(), 0)
        self.assertEqual(self.request('observe')['status'], 'waiting')

    def test_previews_are_required_and_conflicts_do_not_leak_config(self):
        self.register()
        args = self.client('antigravity')
        directory = self.home / '.gemini/config'
        directory.mkdir(parents=True)
        path = directory / 'mcp_config.json'
        path.write_text('{"other":"private-marker"}')
        self.request('connect', args, expected=400)
        self.request('connect', dict(client='antigravity'), expected=400)
        self.assertFalse((directory / 'credport-mcp.pyz').exists())
        path.write_text('{"mcpServers":{"credport":{"command":"private-marker"}}}')
        self.assertNotIn('private-marker', str(self.request('overview')))
        self.assertNotIn('private-marker', str(self.request('connect', args, expected=400)))
        self.assertIn('private-marker', path.read_text())

    def test_permissions_are_atomic_stale_safe_and_preserve_exclusions(self):
        self.register()
        revision = self.request('overview')['policy']['revision']
        self.permissions(self.scope, dict(self.scope, name='other'), expected=400)
        self.permissions(dict(self.scope, verify=True), expected=400)
        self.assertFalse(mcp_access.POLICY.exists())
        self.permissions(self.scope)
        self.request('permissions', dict(revision=revision, changes=[self.scope]), expected=400)
        target = dict(kind='target', service='github', name=self.repo, action='revoke')
        self.permissions(target)
        self.permissions(dict(self.scope, action='revoke'))
        self.permissions(self.scope)
        self.assertEqual(self.request('overview')['policy']['excluded'][0]['name'], self.repo)
        with self.assertRaises(mcp_access.Denied):
            mcp_access.query('github', self.repo, remote=False)
        self.permissions(dict(target, action='grant', user='alice'))
        self.assertFalse(self.request('overview')['policy']['excluded'])
        self.assertFalse(mcp_access.read_policy().grants['github', self.repo]['verify'])
        current = self.request('list')
        self.request('save', dict(revision=current['revision'], service='github', key=current['rows'][0]['key'],
                                  values=dict(self.alice, name='Alice New')))
        self.assertTrue(all(i['changed'] for i in self.request('overview')['policy']['items']))
        self.permissions(self.scope, expected=400)
        self.permissions(dict(self.scope, action='replace'))
        with self.assertRaises(mcp_access.Denied):
            mcp_access.query('github', self.repo, remote=False)

    def test_zones_and_gitlab_local_only(self):
        saved = self.request('save', dict(revision=self.login(), service='cloudflare', values={
            'account':'a'*32, 'purpose':'dev', 'zones':'example.com ' + 'b'*32}))
        self.request('save', dict(revision=saved['revision'], service='gitlab',
                                  values=dict(profile='docs', user_id='12', project_id='34')))
        self.request('connect', self.client('antigravity'))
        args = self.client('antigravity')
        self.permissions(dict(kind='scope', service='cloudflare', name='example.com', action='grant'),
                         dict(kind='target', service='gitlab', name='docs', action='grant'))
        for service, target in [('cloudflare', 'new.example.com'), ('gitlab', 'docs')]:
            answer = self.request('test', dict(args, service=service, target=target))
            self.assertEqual(answer['result']['target'], target)
            self.assertFalse(answer['result']['verified'])

    def test_explicit_verification_for_tested_target_only(self):
        self.register()
        self.request('connect', self.client('codex'))
        self.permissions(self.scope)
        args = dict(self.client('codex'), service='github', target=self.repo)
        verify = dict(args, mode='api', confirm=True)
        with patch.object(mcp_access, 'verify') as call:
            self.request('verify', verify, expected=400)
            self.request('test', args)
            self.request('verify', dict(verify, confirm=False), expected=400)
            self.request('verify', dict(verify, target=self.repo + 'new'), expected=400)
            self.request('verify', dict(verify, mode='other'), expected=400)
            call.assert_not_called()
            self.assertTrue(self.request('verify', verify)['verified'])
            call.assert_called_once()
        self.assertFalse(mcp_access.read_policy().grants)
        self.permissions(dict(self.scope, action='revoke'))
        self.request('verify', verify, expected=400)

    def test_ssh_needs_local_trust_and_verification_expires_on_policy_change(self):
        self.register()
        self.request('connect', self.client('antigravity'))
        self.permissions(self.scope)
        args = dict(self.client('antigravity'), service='github', target=self.repo)
        self.request('test', args)
        verify = dict(args, mode='ssh', confirm=True)
        with (patch('diagnostics.ssh_host_status', return_value='not_found') as trust,
              patch('github.mapped_ssh') as ssh, patch('github.verify_ssh') as login):
            self.assertIn('known_hosts', self.request('verify', verify, expected=400)['error'])
            ssh.assert_not_called()
            trust.return_value = 'present'
            self.assertTrue(self.request('verify', verify)['verified'])
            login.assert_called_once()
            policy = mcp_access.read_policy()
            policy.excluded.add(('github', self.repo + '-other'))
            mcp_access.save(policy)
            self.request('verify', verify, expected=400)
            ssh.assert_called_once()

    def test_assets(self):
        for name in ('/', '/app.js', '/style.css', '/profiles.json'):
            conn = http.client.HTTPConnection(self.server.address, timeout=4)
            try:
                conn.request('GET', name)
                response = conn.getresponse()
                self.assertEqual(response.status, 404 if name.endswith('json') else 200)
                self.assertIn("frame-ancestors 'none'", response.getheader('Content-Security-Policy'))
                self.assertTrue(response.read())
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()
