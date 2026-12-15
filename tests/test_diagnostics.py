"""Only local visibility is knowable from inside a client sandbox."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import diagnostics
import profiles
import vault


class Diagnostics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / 'profiles.json'
        self.store = self.root / 'credentials'
        self.config.write_text(json.dumps({'version': 1, 'gitlab': {'private_name': {
            'user_id': 22, 'project_id': 73}}}))
        self.enter = contextlib.ExitStack()
        self.addCleanup(self.enter.close)
        self.enter.enter_context(patch.object(profiles, 'CONFIG', self.config))
        self.enter.enter_context(patch.object(vault, 'STORE', self.store))
        self.enter.enter_context(patch.object(vault, 'read_secret', side_effect=AssertionError))
        self.encrypt = self.enter.enter_context(patch.object(vault, 'encrypt', return_value=b'fixture'))

    def report(self, status=1):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(diagnostics.doctor(agent=True, as_json=True), status)
        raw = stream.getvalue()
        for marker in ('private_name', str(self.root), 'fixture'):
            self.assertNotIn(marker, raw)
        return json.loads(raw)

    def test_hidden_and_denied_paths_do_not_trigger_initialization_advice(self):
        for error, expected in [(FileNotFoundError(), 'not_found'), (PermissionError(), 'permission_denied'),
                                (OSError(), 'unreadable')]:
            with self.subTest(status=expected), patch.object(Path, 'read_text', side_effect=error):
                with self.assertRaisesRegex(profiles.MappingAccessError, '沙箱'):
                    profiles.current()
                result = self.report()
                self.assertEqual(result['mapping'], expected)
                self.assertIn('resolve_target', ' '.join(result['hints']))
                self.assertFalse(result['can_resolve'])
                self.assertIsNone(result['credential_files'])
                self.assertIsNone(result['missing_tools'])
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(diagnostics.doctor(), 1)
                for text in ('尚未导入', 'credport import', 'credport put'):
                    self.assertNotIn(text, output.getvalue())

    def test_crypto_failure_does_not_block_local_lookup(self):
        for error, expected in [(FileNotFoundError(), 'not_found'), (PermissionError(), 'permission_denied'),
                                (subprocess.TimeoutExpired('probe', 1), 'timeout'),
                                (vault.CredentialError('fixture'), 'unavailable')]:
            with self.subTest(status=expected):
                self.encrypt.side_effect = error
                result = self.report()
                self.assertTrue(result['can_resolve'])
                self.assertNotIn('resolve_target', ' '.join(result['hints']))
                self.assertEqual(result['systemd_creds'], expected)
                self.assertEqual(result['credential_files'], {'not_found': 1})

    def test_file_status_distinguishes_unsafe_and_denied_without_decryption(self):
        self.store.mkdir(mode=0o700)
        ref = next(iter(profiles.references(profiles.current())))
        path = self.store / vault.credential_name(ref)
        path.touch(mode=0o600)
        path.chmod(0o644)
        self.assertEqual(self.report()['credential_files'], {'unsafe': 1})
        path.chmod(0o600)
        with patch('vault.os.access', return_value=False):
            self.assertEqual(self.report()['credential_files'], {'permission_denied': 1})
        self.assertEqual(self.report(0)['credential_files'], {'ok': 1})
        self.assertEqual(self.encrypt.call_args.args[0], 'probe')
        self.assertEqual(len(self.encrypt.call_args.args[1]), 32)


if __name__ == '__main__':
    unittest.main()
