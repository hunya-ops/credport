import io
import json
from pathlib import Path
import ssl
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import cloudflare
import store


class CloudflareTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.home_patch = mock.patch('pathlib.Path.home', return_value=self.home)
        self.home_patch.start()
        self.acc = 'a' * 32
        self.zone_root = 'b' * 32
        self.zone_sub = 'c' * 32
        store.save_config({
            'cloudflare': {
                'prod': {'account_id': self.acc, 'zones': {'example.com': self.zone_root}},
                'sub': {'account_id': self.acc, 'zones': {'app.example.com': self.zone_sub}},
            }
        })
        store.write_secret('cf-prod.token', b'cf-tok-prod')
        store.write_secret('cf-sub.token', b'cf-tok-sub')

    def tearDown(self):
        self.home_patch.stop()
        self.tmp.cleanup()

    def test_longest_label_match_and_rejections(self):
        r1 = cloudflare.resolve('api.app.example.com')
        self.assertEqual(r1['profile'], 'sub')
        self.assertEqual(r1['zone_id'], self.zone_sub)

        r2 = cloudflare.resolve('blog.example.com')
        self.assertEqual(r2['profile'], 'prod')
        self.assertEqual(r2['zone_id'], self.zone_root)

        with self.assertRaises(store.CredPortError):
            cloudflare.resolve('demo.workers.dev')
        with self.assertRaises(store.CredPortError):
            cloudflare.resolve('unknown.org')

    def test_cf_api_path_guardrails_and_expansion(self):
        with self.assertRaises(store.CredPortError):
            cloudflare.cli_cf(['api', 'blog.example.com', 'GET', '/zones/' + 'd' * 32])
        with self.assertRaises(store.CredPortError):
            cloudflare.cli_cf(['api', 'blog.example.com', 'GET', '/zones/../user'])

        called = {}

        def fake_https(method, path, token, body=None):
            called.update(method=method, path=path, token=token)
            return 200, '{"success": true}', {'success': True}

        buf = io.StringIO()
        with mock.patch('cloudflare.https_json', side_effect=fake_https), mock.patch('sys.stdout', buf):
            code = cloudflare.cli_cf(['api', 'blog.example.com', 'GET', '/zones/{zone_id}/dns_records'])
        self.assertEqual(code, 0)
        self.assertEqual(called['path'], f'/client/v4/zones/{self.zone_root}/dns_records')
        self.assertEqual(called['token'], 'cf-tok-prod')

    def test_cf_run_env_and_redaction(self):
        out = io.StringIO()
        with mock.patch('sys.stdout', out):
            code = cloudflare.cli_cf([
                'run', 'app.example.com', '--',
                sys.executable, '-c',
                'import os; print(os.environ["CLOUDFLARE_ZONE_ID"], os.environ["CLOUDFLARE_API_TOKEN"])',
            ])
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().strip(), f'{self.zone_sub} [REDACTED]')

    def test_cf_add_set_token_and_rm(self):
        with mock.patch('sys.stdin', io.TextIOWrapper(io.BytesIO(b'cf-tok-new\n'))):
            self.assertEqual(cloudflare.cli_cf([
                'add', 'staging', '--account', '1' * 32, '--zone', 'staging.org=' + '2' * 32,
            ]), 0)
            self.assertEqual(cloudflare.cli_cf(['set-token', 'staging']), 0)
        self.assertEqual(store.read_token('cf-staging.token'), 'cf-tok-new')
        self.assertEqual(cloudflare.cli_cf(['rm', 'staging']), 0)
        self.assertEqual(store.secret_status('cf-staging.token'), 'missing')

    def test_case_insensitive_profile_collision_and_lookup(self):
        with self.assertRaises(store.CredPortError):
            cloudflare.parse_profiles({
                'Dev': {'account_id': self.acc, 'zones': {'one.example.org': 'd' * 32}},
                'dev': {'account_id': self.acc, 'zones': {'two.example.org': 'e' * 32}},
            })

        with self.assertRaises(store.CredPortError):
            cloudflare.cli_cf([
                'add', 'PROD', '--account', self.acc, '--zone', 'other.org=' + 'd' * 32,
            ])

        with mock.patch('sys.stdin', io.TextIOWrapper(io.BytesIO(b'cf-tok-updated\n'))):
            self.assertEqual(cloudflare.cli_cf(['set-token', 'PROD']), 0)
        self.assertEqual(store.read_token('cf-prod.token'), 'cf-tok-updated')

        self.assertEqual(cloudflare.cli_cf(['rm', 'PROD']), 0)
        self.assertEqual(store.secret_status('cf-prod.token'), 'missing')
        self.assertNotIn('prod', store.load_config()['cloudflare'])

    def test_https_tls_cert_error(self):
        conn = mock.MagicMock()
        conn.request.side_effect = ssl.SSLCertVerificationError('cert fail')
        with mock.patch('http.client.HTTPSConnection', return_value=conn):
            with self.assertRaises(store.CredPortError) as ctx:
                cloudflare.https_json('GET', '/client/v4/user/tokens/verify', 'tok')
        self.assertIn('TLS 证书校验失败', str(ctx.exception))
        conn.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
