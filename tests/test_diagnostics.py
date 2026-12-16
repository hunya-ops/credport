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
        self.config.touch(mode=0o600)
        self.store = self.root / 'credentials'
        self.config.write_text(json.dumps({'version': 1, 'gitlab': {'private_name': {
            'user_id': 22, 'project_id': 73}}}))
        self.enter = contextlib.ExitStack()
        self.addCleanup(self.enter.close)
        self.enter.enter_context(patch.object(profiles, 'CONFIG', self.config))
        self.enter.enter_context(patch.object(vault, 'STORE', self.store))
        self.enter.enter_context(patch.object(vault, 'read_secret', side_effect=AssertionError))
        self.encrypt = self.enter.enter_context(patch.object(vault, 'encrypt', return_value=b'fixture'))
        self.hosts = self.root / 'known_hosts'
        self.system_hosts = self.root / 'ssh_known_hosts'
        self.enter.enter_context(patch.object(diagnostics, 'known_hosts_paths',
                                             return_value=(self.hosts, self.system_hosts)))

    def report(self, status=1):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(diagnostics.doctor(as_json=True), status)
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
                self.assertIn('沙箱', ' '.join(result['hints']))
                self.assertFalse(result['can_resolve'])
                self.assertIsNone(result['credential_files'])
                self.assertIsNone(result['missing_tools'])
                self.assertIsNone(result['github_ssh_hosts'])
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(diagnostics.doctor(), 1)
                for text in ('尚未导入', 'credport import', 'credport put'):
                    self.assertNotIn(text, output.getvalue())

    def test_github_reports_missing_or_wrong_host_without_blocking_resolution(self):
        doc = {'version': 1, 'github': {'github.com': {
            'alice': dict(ssh_host='alias', name='Alice', email='a@example.com'),
            'bob': dict(ssh_host='other', name='Bob', email='b@example.com')}}}
        self.config.write_text(json.dumps(doc))
        with patch.object(diagnostics, 'credential_status', return_value='ok'), \
                patch.object(diagnostics.shutil, 'which', return_value='available'):
            report = self.report()
            self.assertTrue(report['can_resolve'])
            self.assertFalse(report['ready'])
            self.assertEqual(report['github_ssh_hosts'], {'not_found': 1})
            self.assertIn('known_hosts', ' '.join(report['hints']))
            self.assertFalse(self.hosts.exists())
            key = self.host_key()
            self.hosts.write_text('alias ' + key)
            self.assertEqual(self.report()['github_ssh_hosts'], {'not_found': 1})
            self.system_hosts.write_text('github.com ' + key)
            self.assertEqual(self.report(0)['github_ssh_hosts'], {'present': 1})

    def host_key(self):
        path = self.root / 'test-key'
        subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'fixture',
                        '-f', path], check=True)
        return path.with_suffix('.pub').read_text()

    def test_hashed_revoked_and_invalid_host_records(self):
        key = self.host_key()
        self.hosts.write_text('github.com ' + key)
        subprocess.run(['/usr/bin/ssh-keygen', '-H', '-f', self.hosts], capture_output=True, check=True)
        before = self.hosts.read_bytes()
        self.assertNotIn(b'github.com', before)
        self.assertEqual(diagnostics.ssh_host_status('github.com'), 'present')
        self.assertEqual(self.hosts.read_bytes(), before)
        self.hosts.write_text('@revoked github.com ' + key)
        self.assertEqual(diagnostics.ssh_host_status('github.com'), 'revoked')
        self.hosts.write_text('github.com ssh-ed25519 invalid\n')
        self.assertNotEqual(diagnostics.ssh_host_status('github.com'), 'present')
        with patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('probe', 1)):
            self.assertEqual(diagnostics.ssh_host_status('github.com'), 'timeout')

    def test_unsafe_mapping_is_not_used(self):
        self.config.chmod(0o666)
        self.assertFalse(self.report()['can_resolve'])
        self.config.chmod(0o600)
        other = self.config.rename(self.root / 'source')
        self.config.symlink_to(other)
        self.assertFalse(self.report()['can_resolve'])

    def test_no_github_does_not_check_ssh(self):
        with patch.object(diagnostics, 'ssh_host_status', side_effect=AssertionError):
            self.assertIsNone(self.report()['github_ssh_hosts'])

    def test_crypto_failure_does_not_block_local_lookup(self):
        for error, expected in [(FileNotFoundError(), 'not_found'), (PermissionError(), 'permission_denied'),
                                (subprocess.TimeoutExpired('probe', 1), 'timeout'),
                                (vault.CredentialError('fixture'), 'unavailable')]:
            with self.subTest(status=expected):
                self.encrypt.side_effect = error
                result = self.report()
                self.assertTrue(result['can_resolve'])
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
