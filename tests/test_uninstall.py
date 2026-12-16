"""Exercise uninstall from the installed zipapp and a separate build, in synthetic homes."""
import json
import os
from pathlib import Path
import pty
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build
import agent_setup
import mcp_client
import uninstaller
import vault
from runtime import ConfigError


class Uninstall(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.app = Path(tmp.name) / 'credport'
        build.build(cls.app)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='卸载 test ')
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.umask, os.umask(0o077))
        self.home = Path(tmp.name)
        self.codex = self.home / 'custom codex'
        self.env = dict(HOME=tmp.name, CODEX_HOME=str(self.codex), PATH='/usr/bin:/bin', LANG='C.UTF-8')
        self.bin = self.home / '.local/bin'
        self.tool = self.bin / 'credport'
        self.hub = self.home / '.gemini/config'
        self.archive = self.hub / 'credport-mcp.pyz'
        self.data = self.home / '.config/credport'
        self.store = self.data / 'credentials'

    def cli(self, *args, status=0, installed=False, answer=None, stdin=b''):
        cmd = [self.tool if installed else self.app, *args]
        options = dict(cwd=self.home, env=self.env, timeout=25, stderr=subprocess.PIPE)
        if answer is None:
            result = subprocess.run(cmd, input=stdin, stdout=subprocess.PIPE, **options)
            output = result.stdout
        else:
            master, terminal = pty.openpty()
            try:
                os.write(master, answer.encode() + b'\n')
                result = subprocess.run(cmd, stdin=terminal, stdout=terminal, **options)
                output = os.read(master, 16384)
            finally:
                os.close(master)
                os.close(terminal)
        output = (output + result.stderr).decode()
        self.assertNotIn('private-marker', output)
        self.assertNotIn('Traceback', output)
        self.assertEqual(result.returncode, status, output)
        return output

    def make_data(self):
        self.store.mkdir(parents=True)
        (self.data / 'profiles.json').write_text('{"version":1}')
        (self.data / 'mcp.json').write_text('{"grants":[]}')
        (self.store / vault.credential_name('orphan')).write_bytes(b'private-marker')

    def snapshot(self):
        return {p: (p.lstat().st_ino, p.lstat().st_mtime_ns, p.lstat().st_mode)
                for p in self.home.rglob('*')}

    def test_preview_and_uninstall_both_clients_from_installed_command(self):
        self.make_data()
        self.cli('install', '--aliases')
        self.codex.mkdir()
        rules = self.codex / 'AGENTS.override.md'
        rules.write_bytes(b'personal rules\r\n')
        toml = self.codex / 'config.toml'
        original = b'# original\r\n[mcp_servers.other]\r\ncommand = "private-marker"'
        toml.write_bytes(original)
        toml.chmod(0o640)
        self.hub.mkdir(parents=True)
        config = self.hub / 'mcp_config.json'
        other = {'mcpServers': {'other': {'command': 'private-marker'}}, 'keep': True}
        config.write_text(json.dumps(other))
        for client in ('codex', 'antigravity'):
            self.cli('agent', 'setup', client)
        before = self.snapshot()
        preview = self.cli('uninstall', '--dry-run', installed=True)
        for path in (self.tool, rules, toml, config, self.archive, self.bin / 'gh-repo', self.bin / 'cf-domain'):
            self.assertIn(str(path), preview)
        self.assertIn('保留映射', preview)
        self.assertEqual(before, self.snapshot())
        self.cli('uninstall', installed=True)
        for path in (self.tool, self.archive, self.hub / 'rules/credport.md',
                     self.bin / 'gh-repo', self.bin / 'cf-domain'):
            self.assertFalse(os.path.lexists(path))
        self.assertEqual(rules.read_bytes(), b'personal rules\r\n')
        self.assertEqual(toml.read_bytes(), original)
        self.assertEqual(toml.stat().st_mode & 0o777, 0o640)
        self.assertEqual(json.loads(config.read_text()), other)
        after = self.snapshot()
        for path in self.data.rglob('*'):
            self.assertEqual(before[path], after[path])
        self.assertIn('没有需要卸载', self.cli('uninstall'))
        self.assertEqual(self.snapshot(), after)

    def test_purge_requires_explicit_terminal_confirmation_before_any_change(self):
        self.cli('install', '--aliases')
        self.make_data()
        original = self.snapshot()
        preview = self.cli('uninstall', '--purge', '--dry-run')
        self.assertIn('1 份加密凭据', preview)
        self.assertNotIn(vault.credential_name('orphan'), preview)
        self.assertIn('交互终端', self.cli('uninstall', '--purge', stdin=b'PURGE\n', status=1))
        self.assertIn('已取消', self.cli('uninstall', '--purge', answer='yes', status=1))
        self.cli('uninstall', '--pur', status=2)
        self.assertEqual(original, self.snapshot())
        self.cli('uninstall', '--purge', installed=True, answer='PURGE')
        self.assertFalse(self.data.exists())
        self.assertFalse(os.path.lexists(self.bin / 'gh-repo'))
        self.assertFalse(self.tool.exists())

    def test_purge_after_uninstall_keeps_unmanaged_files_and_commands(self):
        self.cli('install')
        self.make_data()
        backup = self.store / 'other.cred'
        backup.write_text('private-marker')
        (self.bin / 'gh-repo').write_text('other tool')
        (self.bin / 'cf-domain').symlink_to('other')
        self.cli('uninstall')
        self.cli('uninstall', '--purge', answer='PURGE')
        self.assertEqual((self.bin / 'gh-repo').read_text(), 'other tool')
        self.assertEqual(os.readlink(self.bin / 'cf-domain'), 'other')
        self.assertEqual(list(self.data.rglob('*')), [self.store, backup])
        self.assertEqual(backup.read_text(), 'private-marker')

    def test_no_install_does_not_create_directories(self):
        for flags in ((), ('--dry-run',), ('--purge', '--dry-run')):
            self.cli('uninstall', *flags)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_conflicts_block_all_writes(self):
        self.cli('agent', 'setup', 'codex')
        self.cli('agent', 'setup', 'antigravity')
        config = self.hub / 'mcp_config.json'
        shared = json.loads(config.read_text())
        shared['mcpServers']['another'] = shared['mcpServers']['credport']
        for path, conflict in [
            (self.tool, b'private-marker'), (self.archive, b'private-marker'),
            (self.hub / 'rules/credport.md', b'my own guidance'),
            (self.codex / 'AGENTS.md', b'<!-- credport:begin v3 -->\nedited'),
            (self.codex / 'config.toml', b'[mcp_servers.credport]\ncommand="private-marker"'),
            (config, b'{"mcpServers":{"credport": {"other":"private-marker"}}}'),
            (config, b'{"private-marker":'), (config, json.dumps(shared).encode()),
        ]:
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(conflict)
                before = self.snapshot()
                self.cli('uninstall', status=1)
                self.assertEqual(before, self.snapshot())
                path.write_bytes(original)

    def test_unsafe_paths_are_never_followed(self):
        self.cli('install', '--aliases')
        self.make_data()
        victim = self.home / 'notes'
        victim.write_text('private-marker')
        link = self.store / vault.credential_name('unsafe')
        link.symlink_to(victim)
        self.cli('uninstall', '--purge', '--dry-run', status=1)
        link.unlink()
        os.link(victim, link)
        self.cli('uninstall', '--purge', '--dry-run', status=1)
        self.codex.symlink_to(self.data)
        self.cli('uninstall', status=1)
        self.assertEqual(victim.read_text(), 'private-marker')
        self.assertTrue(self.tool.exists())
        self.assertTrue((self.bin / 'gh-repo').is_symlink())

    def test_failure_rolls_back_removed_files_links_and_edits(self):
        self.cli('install', '--aliases')
        self.cli('agent', 'setup', 'antigravity')
        with patch.dict(os.environ, self.env, clear=True):
            planned = uninstaller.plan(False)
            unlink = Path.unlink

            def fail_last(path, **kwargs):
                if path == self.tool:
                    raise OSError('simulated failure')
                unlink(path, **kwargs)

            with patch.object(Path, 'unlink', fail_last), self.assertRaises(OSError):
                uninstaller.apply(planned)
            self.assertEqual(uninstaller.plan(False), planned)

    def test_recheck_before_writes_and_preserve_concurrent_edit(self):
        self.cli('agent', 'setup', 'codex')
        toml = self.codex / 'config.toml'
        after = toml.read_bytes() + b'\n# concurrent change\n'
        lock = agent_setup.locked_directories

        def update(directories):
            toml.write_bytes(after)
            return lock(directories)

        with patch.dict(os.environ, self.env, clear=True), patch('builtins.print'), \
                patch.object(agent_setup, 'locked_directories', side_effect=update):
            with self.assertRaisesRegex(ConfigError, '已变更'):
                uninstaller.run(purge=False, dry_run=False)
        self.assertEqual(toml.read_bytes(), after)
        self.assertTrue(self.tool.exists())

    def test_remove_generated_codex_service_without_tomllib(self):
        path = self.codex / 'config.toml'
        block = self.cli('mcp', 'config', 'codex', '--enable-verify').encode()
        with patch.dict(os.environ, self.env, clear=True), patch.object(mcp_client, 'tomllib', None):
            self.assertEqual(mcp_client.remove(path, block, codex=True, archive=self.archive), b'')
            with self.assertRaisesRegex(ConfigError, '3.11'):
                mcp_client.remove(path, b'[other]\n' + block, codex=True, archive=self.archive)


if __name__ == '__main__':
    unittest.main()
