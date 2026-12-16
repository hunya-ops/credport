"""Exercise the distributable in clean homes. No accounts or network required."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build
import installer


class Migration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.app = Path(temp.name) / 'credport'
        build.build(cls.app)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = {'PATH': '/usr/bin:/bin', 'HOME': str(self.home), 'LANG': 'C.UTF-8'}
        self.example = json.loads(self.cli('example'))
        self.file = self.home / 'input.json'
        self.file.write_text(json.dumps(self.example))
        self.bin = self.home / '.local/bin'

    def cli(self, *args, status=0, name=None, input_data=b''):
        tool = self.bin / name if name else self.app
        proc = subprocess.run([tool, *args], env=self.env, cwd=self.home, capture_output=True,
                              timeout=25, input=input_data)
        self.assertEqual(proc.returncode, status, proc.stderr.decode())
        return proc.stdout.decode()

    def test_build_is_deterministic_and_code_only(self):
        target = self.home / 'new'
        build.build(target)
        self.assertEqual(self.app.read_bytes(), target.read_bytes())
        with ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), [module + '.py' for module in build.MODULES]
                             + list(build.ASSETS) + list(build.DEFINITIONS))
            for filename in archive.namelist():
                self.assertNotIn(b'/home/', archive.read(filename))
                self.assertNotIn(b'/srv/', archive.read(filename))

    def test_mapping_roundtrip_in_another_home(self):
        self.cli('import', self.file)
        self.cli('export', '--check')
        target = self.home / 'transfer.json'
        self.cli('export', target)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(target.read_text()), self.example)
        self.cli('export', target, status=1)
        self.env['HOME'] = str(self.home / 'new-home')
        self.cli('install')
        self.bin = Path(self.env['HOME']) / '.local/bin'
        self.cli('import', target, name='credport')
        self.cli('import', target, status=1)
        self.cli('import', target, '--replace')
        profile = json.loads(self.cli('github', 'resolve', '--repo', 'git@github-alice:ALICE/site.git'))
        self.assertEqual(profile['user'], 'alice')
        self.assertEqual(profile['token_ref'], 'github/github.com/alice')
        self.assertEqual(profile['ssh_ref'], 'ssh/github.com/alice')
        domain = json.loads(self.cli('cloudflare', 'resolve', '--domain', 'www.Example.com.'))
        self.assertEqual(domain['root_domain'], 'example.com')
        self.cli('export', self.home / 'copy.json')
        self.assertEqual(target.read_bytes(), (self.home / 'copy.json').read_bytes())

    def install_old(self):
        self.bin.parent.mkdir(mode=0o700)
        self.bin.mkdir(mode=0o700)
        old = self.bin / 'credport'
        old.write_bytes(b'#!/usr/bin/python3 -I\n')
        with ZipFile(old, 'a') as app:
            app.comment = b'CredPort 0.7.0'
            app.writestr('__main__.py', "raise AssertionError('old program ran')\n")
            for name in ('providers.py', 'profiles.py', 'vault.py', 'runtime.py'):
                app.writestr(name, '')
        old.chmod(0o755)
        return old

    def test_upgrade_preview_preserves_data_and_is_idempotent(self):
        self.cli('upgrade', '--dry-run', status=1)
        self.assertFalse(self.bin.exists())
        old = self.install_old()
        original = old.read_bytes()
        self.cli('import', self.file)
        config = self.home / '.config/credport/profiles.json'
        mapping = config.read_bytes()
        self.cli('install', status=1)
        preview = self.cli('upgrade', '--dry-run')
        self.assertIn('0.7.0 → ' + build.VERSION, preview)
        self.assertEqual(old.read_bytes(), original)
        self.cli('upgrade')
        self.assertEqual(old.read_bytes(), self.app.read_bytes())
        self.assertEqual(self.cli('--version', name='credport').strip(), 'credport ' + build.VERSION)
        self.assertEqual(config.read_bytes(), mapping)
        stamp = old.stat().st_ino
        self.cli('upgrade')
        self.assertEqual(old.stat().st_ino, stamp)

    def test_upgrade_rejects_conflicts_and_downgrade(self):
        old = self.install_old()
        content = old.read_bytes()
        other = self.home / 'other'
        other.hardlink_to(old)
        self.cli('upgrade', status=1)
        self.assertTrue(old.samefile(other))
        other.unlink()
        with ZipFile(old, 'a') as app:
            app.comment = b'CredPort 99.0.0'
        future = old.read_bytes()
        self.cli('upgrade', status=1)
        self.assertEqual(old.read_bytes(), future)
        old.write_bytes(b'other tool')
        self.cli('upgrade', status=1)
        self.assertEqual(old.read_bytes(), b'other tool')
        old.unlink()
        old.symlink_to(self.app)
        self.cli('upgrade', status=1)
        self.assertTrue(old.is_symlink())

    def test_upgrade_rejects_corrupt_new_package(self):
        old = self.install_old()
        content = old.read_bytes()
        damaged = self.home / 'credport'
        data = bytearray(self.app.read_bytes())
        # Damage a compressed asset that the command line does not load at startup.
        with ZipFile(self.app) as archive, archive.open('app.js'):
            data[archive.fp.tell()] = 0xff  # Invalid DEFLATE block type.
        damaged.write_bytes(data)
        damaged.chmod(0o755)
        for flags in [('--dry-run',), ()]:
            result = subprocess.run([damaged, 'upgrade', *flags], env=self.env, cwd=self.home,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 1)
            self.assertIn('校验失败', result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            self.assertEqual(old.read_bytes(), content)
            self.assertEqual(list(self.bin.iterdir()), [old])

    def test_failed_upgrade_keeps_previous_executable(self):
        old = self.install_old()
        content = old.read_bytes()
        with patch('builtins.print'), patch.object(Path, 'home', return_value=self.home), \
                patch.object(Path, 'replace', side_effect=OSError('simulated write failure')):
            with self.assertRaises(OSError):
                installer.install(self.app, upgrade=True)
        self.assertEqual(old.read_bytes(), content)
        self.assertEqual(list(self.bin.iterdir()), [old])

    def test_diagnostics_work_in_clean_and_invalid_homes(self):
        def report():
            return json.loads(self.cli('doctor', '--json', status=1))

        self.assertEqual(report()['mapping'], 'not_found')
        config = self.home / '.config/credport/profiles.json'
        self.assertFalse(config.parent.exists())
        self.cli('import', self.file)
        result = report()
        self.assertEqual(result['credential_files'], {'not_found': 4})
        self.assertTrue(result['can_resolve'])
        for private in ('alice', 'example.com', 'docs', str(self.home)):
            self.assertNotIn(private, json.dumps(result))
        config.write_text('{"version": 1}')
        self.assertEqual(report()['mapping'], 'empty')
        config.write_text('{"version": 1, "unregistered": true}')
        self.assertEqual(report()['mapping'], 'invalid')
        config.write_text('bad-json')
        self.assertEqual(report()['mapping'], 'invalid')

    def test_gitlab_mapping_roundtrip_and_target_binding(self):
        self.cli('import', self.file)
        target = self.home / 'transfer.json'
        self.cli('export', target)
        self.assertEqual(json.loads(target.read_text()), self.example)
        self.cli('import', target, '--replace')
        def resolve():
            return json.loads(self.cli('gitlab', 'resolve', '--profile', 'docs'))['token_ref']
        initial = resolve()
        self.assertEqual(initial, 'gitlab/gitlab.com/docs/42/88/token')
        for field, value in (('user_id', 0), ('project_id', True), ('project_id', '../other'),
                             ('project_id', 2**63), ('token', 'invalid'), ('origin', 'https://other.test')):
            self.example['gitlab']['docs'] = {**dict(user_id=42, project_id=88), field: value}
            self.file.write_text(json.dumps(self.example))
            self.cli('import', self.file, '--replace', status=1)
            self.assertEqual(resolve(), initial)
        for user, project in [(43, 88), (42, 89)]:
            self.example['gitlab']['docs'] = dict(user_id=user, project_id=project)
            self.file.write_text(json.dumps(self.example))
            self.cli('import', self.file, '--replace')
            self.assertNotEqual(resolve(), initial)
            self.cli('put', initial, input_data=b'fixture', status=1)
        self.cli('gitlab', 'resolve', '--profile', 'missing', status=1)
        self.cli('gitlab', 'call', 'unknown', '--profile', 'docs', status=2)
        self.cli('gitlab', 'run', '--profile', 'docs', status=2)

    def test_org_requires_explicit_user(self):
        self.cli('import', self.file)
        for repo in ['https://github.com/org/project', 'https://other.example/alice/project',
                     'https://alice@github.com/alice/project', 'git@github.com:al/site']:
            self.cli('github', 'resolve', '--repo', repo, status=1)
        org = json.loads(self.cli('github', 'resolve', '--repo', 'https://github.com/org/site', '--user', 'Alice'))
        self.assertEqual(org['ssh_url'], 'git@github-alice:org/site.git')

    def test_longest_zone_match_and_label_boundaries(self):
        groups = self.example['cloudflare']
        nested = 'cloudflare/account/' + 'c' * 32 + '/dev'
        groups[nested] = {'account_id': 'c' * 32, 'zones': {'shop.example.com': 'd' * 32}}
        self.file.write_text(json.dumps(self.example))
        self.cli('import', self.file)
        for name in ['fakeexample.com', 'example.com.evil.test', 'test.workers.dev', 'https://example.com']:
            self.cli('cloudflare', 'resolve', '--domain', name, status=1)
        value = json.loads(self.cli('cloudflare', 'resolve', '--domain', 'a.SHOP.example.com.'))
        self.assertEqual(value['token_ref'], nested)

    def test_reject_unknown_fields_and_duplicate_keys_before_replacement(self):
        self.cli('import', self.file)
        config = self.home / '.config/credport/profiles.json'
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        initial = config.read_bytes()
        self.example['github']['github.com']['alice']['token'] = 'not-allowed'
        for data in ['{"version":1,"version":1}', json.dumps(self.example), '[]', 'broken']:
            self.file.write_text(data)
            self.cli('import', self.file, '--replace', status=1)
            self.assertEqual(initial, config.read_bytes())

    def test_secret_inputs_rejected_before_encryption(self):
        self.cli('import', self.file)
        for ref, data in [('github/github.com/other', b'example'), ('github/github.com/alice', b'a b'),
                          ('github/github.com/alice', b''), ('github/github.com/alice', b'example\x00')]:
            self.cli('put', ref, input_data=data, status=1)
        self.assertFalse((self.home / '.config/credport/credentials').exists())


if __name__ == '__main__':
    unittest.main()
