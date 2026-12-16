"""Exercise uninstall from the installed zipapp and a separate build, in synthetic homes."""
import os
from pathlib import Path
import pty
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build
import files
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
        self.env = dict(HOME=tmp.name, PATH='/usr/bin:/bin', LANG='C.UTF-8')
        self.bin = self.home / '.local/bin'
        self.tool = self.bin / 'credport'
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
        (self.store / vault.credential_name('orphan')).write_bytes(b'private-marker')

    def snapshot(self):
        return {p: (p.lstat().st_ino, p.lstat().st_mtime_ns, p.lstat().st_mode)
                for p in self.home.rglob('*')}

    def test_preview_and_uninstall_from_installed_command(self):
        self.make_data()
        self.cli('install')
        before = self.snapshot()
        preview = self.cli('uninstall', '--dry-run', installed=True)
        self.assertIn(str(self.tool), preview)
        self.assertEqual(before, self.snapshot())
        self.cli('uninstall', installed=True)
        self.assertFalse(self.tool.exists())
        after = self.snapshot()
        for path in self.data.rglob('*'):
            self.assertEqual(before[path], after[path])
        self.assertIn('没有需要卸载', self.cli('uninstall'))
        self.assertEqual(self.snapshot(), after)

    def test_purge_requires_explicit_terminal_confirmation_before_any_change(self):
        self.cli('install')
        self.make_data()
        original = self.snapshot()
        preview = self.cli('uninstall', '--purge', '--dry-run')
        self.assertIn('1 份密文', preview)
        self.assertNotIn(vault.credential_name('orphan'), preview)
        self.assertIn('交互终端', self.cli('uninstall', '--purge', stdin=b'PURGE\n', status=1))
        self.assertIn('已取消', self.cli('uninstall', '--purge', answer='yes', status=1))
        self.cli('uninstall', '--pur', status=2)
        self.assertEqual(original, self.snapshot())
        self.cli('uninstall', '--purge', installed=True, answer='PURGE')
        self.assertFalse((self.data / 'profiles.json').exists())
        self.assertFalse(list(self.store.iterdir()))
        self.assertFalse(self.tool.exists())

    def test_purge_after_uninstall_keeps_unmanaged_files_and_commands(self):
        self.cli('install')
        self.make_data()
        backup = self.store / 'other.cred'
        backup.write_text('private-marker')
        (self.bin / 'another-tool').write_text('other tool')
        (self.bin / 'another-link').symlink_to('other')
        self.cli('uninstall')
        self.cli('uninstall', '--purge', answer='PURGE')
        self.assertEqual((self.bin / 'another-tool').read_text(), 'other tool')
        self.assertEqual(os.readlink(self.bin / 'another-link'), 'other')
        self.assertEqual(list(self.data.rglob('*')), [self.store, backup])
        self.assertEqual(backup.read_text(), 'private-marker')

    def test_no_install_does_not_create_directories(self):
        for flags in ((), ('--dry-run',), ('--purge', '--dry-run')):
            self.cli('uninstall', *flags)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_conflicts_block_all_writes(self):
        self.cli('install')
        self.make_data()
        self.tool.write_bytes(b'private-marker')
        before = self.snapshot()
        self.cli('uninstall', '--purge', answer='PURGE', status=1)
        self.assertEqual(before, self.snapshot())

    def test_unsafe_paths_are_never_followed(self):
        self.cli('install')
        self.make_data()
        victim = self.home / 'notes'
        victim.write_text('private-marker')
        link = self.store / vault.credential_name('unsafe')
        link.symlink_to(victim)
        self.cli('uninstall', '--purge', '--dry-run', status=1)
        link.unlink()
        os.link(victim, link)
        self.cli('uninstall', '--purge', '--dry-run', status=1)
        self.assertEqual(victim.read_text(), 'private-marker')
        self.assertTrue(self.tool.exists())

    def test_failure_rolls_back_deletion(self):
        self.make_data()
        path = self.store / vault.credential_name('orphan')
        mapping = self.data / 'profiles.json'
        changes = [files.Change(item, item.read_bytes(), None) for item in (path, mapping)]
        mapping.write_bytes(b'concurrent edit')
        with self.assertRaises(ConfigError):
            files.apply(changes)
        self.assertEqual(path.read_bytes(), b'private-marker')
        self.assertEqual(mapping.read_bytes(), b'concurrent edit')


if __name__ == '__main__':
    unittest.main()
