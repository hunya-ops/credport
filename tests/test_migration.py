"""Exercise the distributable in clean homes. No accounts or network required."""
import argparse
import errno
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
import agent_rules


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

    def test_legacy_export_and_restore(self):
        for service, name in [('github', 'accounts'), ('cloudflare', 'domains')]:
            path = self.home / '.config' / service / (name + '.json')
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(self.example[service]))
        self.cli('export', '--legacy', '--check')
        target = self.home / 'transfer.json'
        self.cli('export', '--legacy', target)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(target.read_text()), {k: self.example[k] for k in ('version', 'github', 'cloudflare')})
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

    def install_old(self):
        self.bin.mkdir(parents=True)
        old = self.bin / 'credport'
        old.write_bytes(b'#!/usr/bin/python3 -I\n')
        with ZipFile(old, 'a') as app:
            app.writestr('__main__.py', "version='credport 0.1.0'\nraise AssertionError('old program ran')\n")
            for name in ('providers.py', 'profiles.py', 'vault.py', 'runtime.py'):
                app.writestr(name, '')
        old.chmod(0o755)
        return old

    def test_upgrade_preview_preserves_data_aliases_and_is_idempotent(self):
        self.cli('upgrade', '--dry-run', status=1)
        self.assertFalse(self.bin.exists())
        old = self.install_old()
        original = old.read_bytes()
        (self.bin / 'gh-repo').symlink_to('credport')
        self.cli('import', self.file)
        config = self.home / '.config/credport/profiles.json'
        mapping = config.read_bytes()
        self.cli('install', status=1)
        preview = self.cli('upgrade', '--dry-run', '--aliases')
        self.assertIn('0.1.0 → ' + build.VERSION, preview)
        self.assertEqual(old.read_bytes(), original)
        self.assertFalse((self.bin / 'cf-domain').exists())
        self.cli('upgrade', '--aliases')
        self.assertEqual(old.read_bytes(), self.app.read_bytes())
        self.assertEqual(self.cli('--version', name='credport').strip(), 'credport ' + build.VERSION)
        self.assertEqual(config.read_bytes(), mapping)
        for alias in ('gh-repo', 'cf-domain'):
            self.assertEqual(os.readlink(self.bin / alias), 'credport')
        stamp = old.stat().st_ino
        self.cli('upgrade')
        self.assertEqual(old.stat().st_ino, stamp)

    def test_upgrade_rejects_conflicts_and_downgrade(self):
        old = self.install_old()
        content = old.read_bytes()
        (self.bin / 'cf-domain').write_bytes(b'other tool')
        self.cli('upgrade', '--aliases', status=1)
        self.assertEqual(old.read_bytes(), content)
        self.assertFalse((self.bin / 'gh-repo').exists())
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
            result = subprocess.run([damaged, 'upgrade', '--aliases', *flags], env=self.env, cwd=self.home,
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

    def test_agent_rules_name_the_blocking_file(self):
        self.cli('install')
        for client, path in [('codex', self.home / '.codex'), ('antigravity', self.home / '.gemini')]:
            path.write_text('unrelated')
            for action in ('install', 'status', 'uninstall'):
                result = subprocess.run([self.app, 'agent', action, client], env=self.env, cwd=self.home,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertIn(str(path), result.stderr)
                self.assertIn('不是目录', result.stderr)
            self.assertEqual(path.read_text(), 'unrelated')

    def test_agent_rules_explain_inaccessible_parent(self):
        parent = self.home / 'private'
        parent.mkdir()
        self.env['CODEX_HOME'] = str(parent / 'codex')
        parent.chmod(0)
        try:
            if os.access(parent, os.X_OK):
                self.skipTest('The current user can bypass directory permissions')
            result = subprocess.run([self.app, 'agent', 'status', 'codex'], env=self.env, cwd=self.home,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 1)
            self.assertIn(str(parent), result.stderr)
            self.assertIn('权限', result.stderr)
        finally:
            parent.chmod(0o700)

    def test_agent_rules_read_only_mounts_have_actionable_errors(self):
        args = argparse.Namespace(mode='install', client='antigravity', dry_run=False)
        with patch.object(agent_rules, 'run_in_directory', side_effect=OSError(errno.EROFS, 'read-only')):
            with self.assertRaisesRegex(agent_rules.ConfigError, '只读.*可信终端.*agent install antigravity'):
                agent_rules.run(args)
        with patch.object(agent_rules, 'run_in_directory', side_effect=OSError(errno.ENOSPC, 'disk full')):
            with self.assertRaises(OSError):
                agent_rules.run(args)

    def test_agent_rules_preserve_user_content(self):
        root = self.home / '.codex'
        self.assertIn('providers list', self.cli('agent', 'install', 'codex', '--dry-run'))
        self.assertFalse(root.exists())
        self.cli('agent', 'status', 'codex', status=1)
        self.cli('install')
        root.mkdir()
        rules = root / 'AGENTS.md'
        original = b'Keep this line\r\nNo final newline'
        rules.write_bytes(original)
        self.cli('agent', 'install', 'codex', name='credport')
        self.cli('agent', 'install', 'codex')
        self.assertEqual(rules.read_bytes().count(b'<!-- credport:begin'), 1)
        self.assertTrue(rules.read_bytes().startswith(original))
        self.cli('agent', 'status', 'codex')
        rules.write_bytes(rules.read_bytes() + b'\nOther rules')
        self.cli('agent', 'uninstall', 'codex', '--dry-run')
        self.cli('agent', 'status', 'codex')
        self.cli('agent', 'uninstall', 'codex')
        self.assertEqual(rules.read_bytes(), original + b'\nOther rules')
        self.cli('agent', 'status', 'codex', status=1)

    def test_v1_rule_upgrade_is_explicit_and_preserves_user_text(self):
        self.cli('install')
        for client, path, prefix in (
                ('codex', self.home / '.codex/AGENTS.md', b'Existing rules\r\n\n\n'),
                ('antigravity', self.home / '.gemini/config/rules/credport.md', agent_rules.HUB_HEADER)):
            with self.subTest(client=client):
                path.parent.mkdir(parents=True)
                initial = prefix + agent_rules.RULES_V1
                path.write_bytes(initial)
                self.assertIn('v1', self.cli('agent', 'status', client, status=1))
                preview = self.cli('agent', 'install', client, '--dry-run')
                self.assertIn('agent doctor --json', preview)
                self.assertEqual(path.read_bytes(), initial)
                self.cli('agent', 'install', client)
                expected = (prefix + agent_rules.RULES if client == 'codex'
                            else agent_rules.HUB_STANDALONE_RULES)
                self.assertEqual(path.read_bytes(), expected)
                self.assertIn('v3' if client == 'codex' else 'v4', self.cli('agent', 'status', client))
                path.write_bytes(prefix + agent_rules.RULES_V2)
                self.assertIn('v2', self.cli('agent', 'status', client, status=1))
                self.assertIn('resolve_target', self.cli('agent', 'install', client, '--dry-run'))
                self.cli('agent', 'install', client)
                self.assertEqual(path.read_bytes(), expected)
                changed = initial.replace(b'providers list', b'edited')
                path.write_bytes(changed)
                for action in ('install', 'uninstall', 'status'):
                    self.cli('agent', action, client, status=1)
                    self.assertEqual(path.read_bytes(), changed)
                path.write_bytes(initial)
                self.cli('agent', 'uninstall', client)
                if client == 'codex':
                    self.assertEqual(path.read_bytes(), b'Existing rules\r\n')
                else:
                    self.assertFalse(path.exists())

    def test_agent_diagnostics_work_in_clean_and_invalid_homes(self):
        def report():
            return json.loads(self.cli('agent', 'doctor', '--json', status=1))

        self.assertEqual(report()['mapping'], 'not_found')
        config = self.home / '.config/credport/profiles.json'
        self.assertFalse(config.parent.exists())
        self.assertFalse((self.home / '.codex').exists())
        self.assertFalse((self.home / '.gemini').exists())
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

    def test_agent_rules_detect_overrides_conflicts_and_edits(self):
        root = self.home / 'codex-custom'
        self.env['CODEX_HOME'] = str(root)
        self.cli('install')
        self.cli('agent', 'install', 'codex')
        override = root / 'AGENTS.override.md'
        override.write_text('Custom override')
        self.cli('agent', 'status', 'codex', status=1)
        self.cli('agent', 'install', 'codex', status=1)
        self.cli('agent', 'uninstall', 'codex')
        self.cli('agent', 'install', 'codex')
        self.assertIn('providers list', override.read_text())
        changed = override.read_text().replace('providers list', 'edited')
        override.write_text(changed)
        for action in ('install', 'uninstall', 'status'):
            self.cli('agent', action, 'codex', status=1)
            self.assertEqual(override.read_text(), changed)
        self.assertFalse((self.home / '.codex').exists())

    def test_agent_rules_reject_symlinks_and_missing_program(self):
        self.cli('agent', 'install', 'codex', status=1)
        self.cli('install')
        rules = self.home / '.codex/AGENTS.md'
        rules.parent.mkdir(exist_ok=True)
        rules.symlink_to(self.file)
        original = self.file.read_bytes()
        self.cli('agent', 'install', 'codex', status=1)
        self.assertEqual(self.file.read_bytes(), original)

    def test_hub_rule_independent_of_codex_and_existing_instructions(self):
        root = self.home / '.gemini/config'
        rule = root / 'rules/credport.md'
        preview = self.cli('agent', 'install', 'antigravity', '--dry-run')
        self.assertIn('trigger: always_on', preview)
        self.assertFalse(root.exists())
        self.cli('agent', 'status', 'antigravity', status=1)
        self.assertFalse(root.exists())
        self.cli('install')
        self.cli('agent', 'install', 'codex')
        codex = self.home / '.codex/AGENTS.md'
        original = codex.read_bytes()
        root.mkdir(parents=True)
        (root / 'AGENTS.md').write_text('Existing guidance')
        self.cli('agent', 'install', 'antigravity', name='credport')
        self.assertEqual(rule.stat().st_mode & 0o777, 0o600)
        content = rule.read_text()
        self.assertTrue(content.startswith('---\ntrigger: always_on\n'))
        self.assertIn('providers list --json', content)
        self.assertIn('providers describe', content)
        self.cli('agent', 'install', 'antigravity-hub')
        self.assertEqual(rule.read_text(), content)
        self.cli('agent', 'uninstall', 'antigravity', '--dry-run')
        self.assertIn('尚未检查客户端是否加载', self.cli('agent', 'status', 'antigravity'))
        self.cli('agent', 'uninstall', 'antigravity')
        self.assertFalse(rule.exists())
        self.cli('agent', 'uninstall', 'antigravity')
        self.assertEqual((root / 'AGENTS.md').read_text(), 'Existing guidance')
        self.assertEqual(codex.read_bytes(), original)

    def test_hub_conflicts_and_symlinks_are_preserved(self):
        self.cli('install')
        rules = self.home / '.gemini/config/rules'
        rules.parent.mkdir(parents=True)
        rules.symlink_to(self.home, target_is_directory=True)
        self.cli('agent', 'install', 'antigravity', status=1)
        self.assertFalse((self.home / 'credport.md').exists())
        rules.unlink()
        self.cli('agent', 'install', 'antigravity')
        file = rules / 'credport.md'
        modified = file.read_text() + '\nCustom guidance'
        file.write_text(modified)
        for action in ('install', 'status', 'uninstall'):
            self.cli('agent', action, 'antigravity', status=1)
            self.assertEqual(file.read_text(), modified)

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
