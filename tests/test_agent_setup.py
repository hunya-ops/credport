"""Integration tests for the packaged setup command, using synthetic client homes only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build
import agent_rules
import agent_setup
import mcp_client
from runtime import ConfigError


class AgentSetup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.app = Path(tmp.name) / 'credport'
        build.build(cls.app)

    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory(prefix='test setup 中文 ')
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(HOME=tmp.name, PATH='/usr/bin:/bin', LANG='C.UTF-8')
        self.tool = self.home / '.local/bin/credport'
        self.codex = self.home / '.codex'
        self.hub = self.home / '.gemini/config'
        self.archive = self.hub / 'credport-mcp.pyz'
        self.json = self.hub / 'mcp_config.json'
        self.toml = self.codex / 'config.toml'

    def setup(self, client, *flags, status=0):
        p = subprocess.run([self.app, 'agent', 'setup', client, *flags], capture_output=True,
                           text=True, env=self.env, cwd=self.home, timeout=35)
        self.assertEqual(p.returncode, status, p.stderr)
        output = p.stdout + p.stderr
        self.assertNotIn('private-marker', output)
        self.assertNotIn('Traceback', output)
        return output

    def test_fresh_preview_check_and_repeat(self):
        for client in ('codex', 'antigravity-hub'):
            self.assertIn('仅预览', self.setup(client, '--dry-run'))
            self.setup(client, '--check', status=1)
        self.assertEqual(list(self.home.iterdir()), [])
        for client in ('antigravity', 'codex'):
            self.assertIn('握手通过', self.setup(client))
            self.assertIn('resolve_target', self.setup(client, '--check'))
        self.assertEqual(self.tool.read_bytes(), self.app.read_bytes())
        self.assertFalse((self.home / '.config').exists())
        self.assertFalse((self.hub / 'config.json').exists())
        self.assertEqual((self.hub / 'rules/credport.md').read_bytes(), agent_rules.HUB_RULES)
        self.assertEqual((self.codex / 'AGENTS.md').read_bytes(), agent_rules.RULES)

        def snapshot():
            return {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in self.home.rglob('*') if p.is_file()}

        original = snapshot()
        for client in ('codex', 'antigravity-hub'):
            self.setup(client)
        self.assertEqual(snapshot(), original)
        for path in original:
            self.assertEqual(path.stat().st_mode & 0o777, 0o755 if path == self.tool else 0o600)

    def test_hub_merges_only_service_and_preserves_permissions(self):
        self.hub.mkdir(parents=True)
        other = {'command': 'other', 'env': {'KEY': 'private-marker'}}
        existing = {'mcpServers': {'other': other}, 'unrelated': [1, True]}
        self.json.write_text(json.dumps(existing))
        self.json.chmod(0o640)
        permissions = self.hub / 'config.json'
        permissions.write_text('private-marker')
        self.setup('antigravity')
        self.assertEqual(permissions.read_text(), 'private-marker')
        self.assertEqual(self.json.stat().st_mode & 0o777, 0o640)
        configured = json.loads(self.json.read_text())
        entry = configured['mcpServers'].pop('credport')
        self.assertEqual(configured, existing)
        self.assertEqual(entry, {'command': '/usr/bin/python3', 'args': ['-I', str(self.archive), 'mcp', 'serve']})
        self.assertEqual(self.archive.read_bytes(), self.app.read_bytes())
        self.tool.write_bytes(b'changed')
        self.assertEqual(self.archive.read_bytes(), self.app.read_bytes())
        self.setup('antigravity', '--check', status=1)

    def test_hub_v3_upgrade_is_scoped_to_managed_file(self):
        rules = self.hub / 'rules/credport.md'
        rules.parent.mkdir(parents=True)
        original = agent_rules.HUB_HEADER + agent_rules.RULES
        rules.write_bytes(original)
        custom = rules.with_name('credport-hub.md')
        custom.write_text('Keep my own guidance.')
        self.assertIn('call_mcp_tool', self.setup('antigravity-hub', '--dry-run'))
        self.setup('antigravity', '--check', status=1)
        self.assertEqual(rules.read_bytes(), original)
        self.setup('antigravity')
        text = rules.read_text()
        for marker in ('trigger: always_on', 'credport:begin v4', 'call_mcp_tool', 'resolve_target',
                       'service', 'target', '按需加载', '审批', '禁止用 CLI', 'agent doctor --json'):
            self.assertIn(marker, text)
        self.assertNotIn('providers list --json', text)
        self.assertNotIn('call_mcp_tool', agent_rules.RULES.decode())
        self.assertEqual(custom.read_text(), 'Keep my own guidance.')
        self.assertFalse((self.home / '.config/credport/mcp.json').exists())
        self.assertIn('v4', self.setup('antigravity', '--check'))
        rules.write_bytes(original + b'custom')
        self.setup('antigravity', status=1)
        self.assertEqual(rules.read_bytes(), original + b'custom')

    def test_rules_only_then_hub_setup_and_refresh(self):
        subprocess.run([self.app, 'install'], env=self.env, capture_output=True, check=True)

        def agent(mode):
            result = subprocess.run([self.tool, 'agent', mode, 'antigravity'], env=self.env,
                                    capture_output=True, text=True, check=True)
            return result.stdout

        rules = self.hub / 'rules/credport.md'
        agent('install')
        self.assertIn('call_mcp_tool', rules.read_text())
        self.assertIn('仅在确认未接入 MCP', rules.read_text())
        self.assertIn('providers list --json', rules.read_text())
        self.assertFalse(self.json.exists())
        self.assertFalse(self.archive.exists())
        self.setup('antigravity')
        before = rules.read_bytes()
        self.assertEqual(before, agent_rules.HUB_RULES)
        self.assertIn('无需修改', agent('install'))
        self.assertEqual(rules.read_bytes(), before)
        self.assertIn('v4', agent('status'))
        agent('uninstall')
        self.assertFalse(rules.exists())
        self.assertTrue(self.json.exists())

    def test_hub_rejects_conflicts_malformed_config_and_nonstandard_values(self):
        self.hub.mkdir(parents=True)
        for text in ('', '[1]', '{"mcpServers":[]}', '{"mcpServers":{},"mcpServers":{}}',
                     '{"mcpServers":{"credport":{"env":{"HOME":"private-marker"}}}}',
                     '{"mcpServers":{"credport":null}}', '{"unknown":NaN}', '{"private-marker":'):
            with self.subTest(case=text):
                self.json.write_text(text)
                self.setup('antigravity', status=1)
                self.assertEqual(self.json.read_text(), text)
                self.assertFalse(self.tool.exists())
                self.assertFalse(self.archive.exists())
                self.assertFalse((self.hub / 'rules').exists())

    def test_existing_program_and_edited_rules_block_setup(self):
        self.tool.parent.mkdir(parents=True)
        self.tool.write_text('private-marker')
        self.setup('antigravity', status=1)
        self.assertFalse(self.hub.exists())
        self.assertEqual(self.tool.read_text(), 'private-marker')
        self.tool.unlink()
        rules = self.hub / 'rules/credport.md'
        rules.parent.mkdir(parents=True)
        rules.write_text('private-marker')
        self.setup('antigravity', status=1)
        self.assertFalse(self.json.exists())
        self.assertFalse(self.tool.exists())
        self.assertEqual(rules.read_text(), 'private-marker')

    def test_changed_host_copy_not_executed_or_silently_replaced(self):
        self.setup('antigravity')
        self.archive.write_bytes(b'private-marker')
        for flags in [('--check',), ()]:
            self.setup('antigravity', *flags, status=1)
        self.assertEqual(self.archive.read_bytes(), b'private-marker')

    def test_codex_merges_comments_keeps_override_and_other_servers(self):
        root = self.home / 'custom'
        self.env['CODEX_HOME'] = str(root)
        root.mkdir()
        override = root / 'AGENTS.override.md'
        override.write_bytes(b'Original\r\n\n\n' + agent_rules.RULES_V1)
        path = root / 'config.toml'
        original = b'# custom\r\n[mcp_servers.other]\r\ncommand = "private-marker"'
        path.write_bytes(original)
        self.setup('codex')
        self.assertTrue(path.read_bytes().startswith(original))
        servers = mcp_client.tomllib.loads(path.read_text())['mcp_servers']
        self.assertEqual(servers['credport'], {'command': str(self.tool), 'args': ['mcp', 'serve']})
        self.assertEqual(servers['other']['command'], 'private-marker')
        self.assertEqual(override.read_bytes(), b'Original\r\n\n\n' + agent_rules.RULES)
        self.assertFalse(self.codex.exists())

    def test_codex_never_overwrites_conflicting_or_invalid_toml(self):
        self.codex.mkdir()
        for text in ('[mcp_servers."credport"]\ncommand="private-marker"',
                     'mcp_servers.credport.url = "private-marker"', 'mcp_servers = {}',
                     'mcp_servers = 4', 'broken = "private-marker', '[[mcp_servers]]'):
            with self.subTest(case=text):
                self.toml.write_text(text)
                self.setup('codex', status=1)
                self.assertEqual(self.toml.read_text(), text)
                self.assertFalse(self.tool.exists())
                self.assertFalse((self.codex / 'AGENTS.md').exists())

    def test_python_310_does_not_guess_existing_toml(self):
        server = mcp_client.local_server()
        with patch.object(mcp_client, 'tomllib', None):
            new = mcp_client.merge(self.toml, None, server, codex=True)
            self.assertEqual(new, mcp_client.merge(self.toml, new, server, codex=True))
            with self.assertRaisesRegex(ConfigError, '3.11'):
                mcp_client.merge(self.toml, b'[user]', server, codex=True)

    def test_reject_unsafe_paths_before_creating_files(self):
        self.codex.mkdir()
        self.codex.chmod(0o770)
        self.assertIn('不可写', self.setup('codex', status=1))
        self.codex.chmod(0o700)
        other = self.home / 'other'
        other.write_text('private-marker')
        self.toml.symlink_to(other)
        self.setup('codex', status=1)
        self.toml.unlink()
        os.link(other, self.toml)
        self.setup('codex', status=1)
        self.assertEqual(other.read_text(), 'private-marker')
        self.assertFalse(self.tool.exists())
        (self.home / '.gemini').symlink_to(self.codex)
        self.setup('antigravity', status=1)
        self.assertFalse((self.codex / 'config').exists())
        self.env['CODEX_HOME'] = 'relative'
        self.setup('codex', status=1)
        self.assertFalse((self.home / 'relative').exists())

    def test_probe_failure_rolls_back_rule_update_and_fresh_program(self):
        self.hub.mkdir(parents=True)
        rule = self.hub / 'rules/credport.md'
        rule.parent.mkdir()
        original = agent_rules.HUB_HEADER + agent_rules.RULES_V2
        rule.write_bytes(original)
        rule.chmod(0o640)
        with patch.dict(os.environ, self.env, clear=True):
            changes, server = agent_setup.plan('antigravity', self.app.read_bytes())
            self.tool.parent.mkdir(parents=True)
            with patch.object(mcp_client, 'probe', side_effect=ConfigError('offline')):
                with self.assertRaisesRegex(ConfigError, 'offline'):
                    agent_setup.apply(changes, server)
        self.assertFalse(self.json.exists())
        self.assertFalse(self.archive.exists())
        self.assertFalse(self.tool.exists())
        self.assertEqual(rule.read_bytes(), original)
        self.assertEqual(rule.stat().st_mode & 0o777, 0o640)

    def test_config_changed_during_probe_is_preserved(self):
        self.codex.mkdir()
        self.toml.write_text('# initial')
        self.tool.parent.mkdir(parents=True)
        with patch.dict(os.environ, self.env, clear=True):
            changes, server = agent_setup.plan('codex', self.app.read_bytes())
            with patch.object(mcp_client, 'probe', side_effect=lambda _: self.toml.write_text('# concurrent')):
                with self.assertRaises(ConfigError):
                    agent_setup.apply(changes, server)
        self.assertEqual(self.toml.read_text(), '# concurrent')
        self.assertFalse(self.tool.exists())
        self.assertFalse((self.codex / 'AGENTS.md').exists())


if __name__ == '__main__':
    unittest.main()
