import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.home_patch = mock.patch('pathlib.Path.home', return_value=self.home)
        self.home_patch.start()

    def tearDown(self):
        self.home_patch.stop()
        self.tmp.cleanup()

    def test_load_missing_config(self):
        self.assertEqual(store.load_config(required=False), {'github': {}, 'cloudflare': {}})
        with self.assertRaises(store.CredPortError):
            store.load_config(required=True)

    def test_save_and_load_config_permissions(self):
        cfg = {'github': {'alice': {'host': 'github.com', 'name': 'Alice', 'email': 'alice@example.com'}}}
        store.save_config(cfg)
        self.assertEqual(store.config_path().stat().st_mode & 0o777, 0o600)
        loaded = store.load_config()
        self.assertEqual(loaded['github'], cfg['github'])
        self.assertEqual(loaded['cloudflare'], {})

    def test_reject_duplicate_json_keys_and_unknown_top_level(self):
        cdir = store.config_dir()
        cdir.mkdir(mode=0o700, parents=True)
        store.config_path().write_text('{"github": {}, "github": {}}', encoding='utf-8')
        store.config_path().chmod(0o600)
        with self.assertRaises(store.CredPortError):
            store.load_config()

        store.config_path().write_text('{"gitlab": {}}', encoding='utf-8')
        with self.assertRaises(store.CredPortError):
            store.load_config()

    def test_secret_write_read_status_and_permissions(self):
        path = store.write_secret('gh-alice.token', b'secret-tok\n')
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(store.secrets_dir().stat().st_mode & 0o777, 0o700)
        self.assertEqual(store.secret_status('gh-alice.token'), 'ok')
        self.assertEqual(store.read_token('gh-alice.token'), 'secret-tok')

        path.chmod(0o644)
        self.assertEqual(store.secret_status('gh-alice.token'), 'unsafe')
        with self.assertRaises(store.CredPortError):
            store.read_secret('gh-alice.token')

        path.chmod(0o600)
        self.assertTrue(store.delete_secret('gh-alice.token'))
        self.assertEqual(store.secret_status('gh-alice.token'), 'missing')

    def test_reject_symlink_secret(self):
        store.write_secret('gh-alice.token', b'tok')
        link = store.secrets_dir() / 'gh-bob.token'
        link.symlink_to(store.secret_path('gh-alice.token'))
        self.assertEqual(store.secret_status('gh-bob.token'), 'unsafe')
        with self.assertRaises(store.CredPortError):
            store.read_secret('gh-bob.token')

    def test_validate_token(self):
        self.assertEqual(store.validate_token(b'ghp_abc123\r\n'), 'ghp_abc123')
        for bad in (b'', b'   \n', b'tok with space', b'tok\x00bad'):
            with self.assertRaises(store.CredPortError):
                store.validate_token(bad)

    def test_clean_env_and_run_child_redaction(self):
        with mock.patch.dict(os.environ, {
            'GH_TOKEN': 'leak',
            'CLOUDFLARE_API_TOKEN': 'cf-leak',
            'SSH_AUTH_SOCK': '/tmp/leak.sock',
            'SSH_AGENT_PID': '12345',
            'KEEP_ME': '1',
        }):
            env = store.clean_env()
        self.assertNotIn('GH_TOKEN', env)
        self.assertNotIn('CLOUDFLARE_API_TOKEN', env)
        self.assertNotIn('SSH_AUTH_SOCK', env)
        self.assertNotIn('SSH_AGENT_PID', env)
        self.assertEqual(env['KEEP_ME'], '1')

        out, err = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdout', out), mock.patch('sys.stderr', err):
            code = store.run_child(
                [sys.executable, '-c', 'import sys; print("out tok123"); print("err tok123", file=sys.stderr)'],
                store.clean_env(),
                redact=('tok123',),
            )
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), 'out [REDACTED]\n')
        self.assertEqual(err.getvalue(), 'err [REDACTED]\n')


if __name__ == '__main__':
    unittest.main()
