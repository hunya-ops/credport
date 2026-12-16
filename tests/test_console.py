"""Local HTTP integration checks using a temporary store and synthetic data."""
import http.client
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import console
import profiles
import vault


class Console(unittest.TestCase):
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
                                 (profiles, 'BASE', directory), (profiles, 'CONFIG', directory / 'profiles.json')):
            swap = patch.object(mod, name, value)
            swap.start()
            self.addCleanup(swap.stop)
        self.server = console.Server(0)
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
        for action in ('save', 'put', 'remove', 'verify',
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
            self.assertEqual(self.request('list'), restored['state'])

    def saved(self, service, values):
        state = self.request('save', dict(revision=self.login(), service=service, values=values))
        ref = state['rows'][0]['credentials'][0]['ref']
        with patch.object(vault, 'encrypt', return_value=b'ciphertext'):
            saved = self.request('put', dict(revision=state['revision'], ref=ref, value='fixture'))
        return dict(service=service, revision=saved['revision'], key=saved['rows'][0]['key'], kind='token')

    def test_verify_requires_confirmation_matching_revision_and_credential(self):
        row = self.saved('github', self.alice)
        request = dict(row, confirm=True, target='https://github.com/team/site')
        with patch('github.check') as check:
            for bad in [dict(confirm=False), dict(revision='stale'), dict(key='other'),
                        dict(kind='ssh_private_key'), dict(target='https://bad.invalid/team/site')]:
                self.request('verify', dict(request, **bad), expected=400)
            check.assert_not_called()
            self.assertEqual(self.request('verify', request), {'verified': True})
            self.assertEqual(check.call_args.args[0]['full_name'], 'team/site')
            self.assertFalse(check.call_args.kwargs['account_only'])
            self.request('verify', dict(row, confirm=True))
            self.assertTrue(check.call_args.kwargs['account_only'])

    def test_zone_verification_is_bound_to_selected_group(self):
        values = dict(account='a'*32, purpose='dev', zones='example.com ' + 'b'*32)
        request = dict(self.saved('cloudflare', values), confirm=True)
        with patch('cloudflare.check') as check:
            self.request('verify', dict(request, target='other.example'), expected=400)
            check.assert_not_called()
            self.request('verify', dict(request, target='example.com'))
            self.assertEqual(check.call_args.args[0]['zone_id'], 'b'*32)

    def test_remove_saved_credential_requires_explicit_confirmation(self):
        row = self.saved('gitlab', dict(profile='docs', user_id='42', project_id='88'))
        with patch('http_service.call') as call, patch.object(vault, 'read_token', return_value='fixture'):
            self.assertEqual(self.request('verify', dict(row, confirm=True)), {'verified': True})
            call.assert_called_once()
        self.request('remove', row, expected=400)
        self.assertEqual(len(list(vault.STORE.iterdir())), 1)
        self.assertEqual(self.request('remove', dict(row, delete_credentials=True))['rows'], [])
        self.assertFalse(list(vault.STORE.iterdir()))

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
