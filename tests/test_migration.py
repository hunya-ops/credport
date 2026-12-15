"""Exercise the distributable in clean homes. No accounts or network required."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build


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
            self.assertEqual(archive.namelist(), [module + '.py' for module in build.MODULES] + list(build.ASSETS))
            for filename in archive.namelist():
                self.assertNotIn(b'/home/', archive.read(filename))
                self.assertNotIn(b'/srv/', archive.read(filename))

    def test_legacy_export_and_restore(self):
        for service, name in [('github', 'accounts'), ('cloudflare', 'domains')]:
            path = self.home / '.config' / service / (name + '.json')
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(self.example[service]))
        self.cli('export', '--legacy', '--check')
        target = self.home / 'transfer.json'
        self.cli('export', '--legacy', target)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(target.read_text()), self.example)
        self.cli('export', '--legacy', target, status=1)
        self.env['HOME'] = str(self.home / 'another-user')
        self.cli('install', '--aliases')
        self.bin = Path(self.env['HOME']) / '.local/bin'
        self.cli('import', target, name='credport')
        self.cli('import', target, status=1)
        self.cli('import', target, '--replace')
        profile = json.loads(self.cli('resolve', '--repo', 'git@github-alice:ALICE/site.git', name='gh-repo'))
        self.assertEqual(profile['user'], 'alice')
        domain = json.loads(self.cli('resolve', '--domain', 'www.Example.com.', name='cf-domain'))
        self.assertEqual(domain['root_domain'], 'example.com')
        self.cli('export', self.home / 'copy.json')
        self.assertEqual(target.read_bytes(), (self.home / 'copy.json').read_bytes())

    def test_existing_tools_preserved(self):
        self.bin.mkdir(parents=True)
        (self.bin / 'cf-domain').symlink_to('original')
        self.cli('install', '--aliases', status=1)
        self.assertFalse((self.bin / 'credport').exists())
        self.cli('install')
        self.assertEqual(os.readlink(self.bin / 'cf-domain'), 'original')
        self.cli('install')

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
