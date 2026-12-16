import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
spec = importlib.util.spec_from_file_location('credport_cli', SRC / '__main__.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
import store


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.home_patch = mock.patch('pathlib.Path.home', return_value=self.home)
        self.home_patch.start()

    def tearDown(self):
        self.home_patch.stop()
        self.tmp.cleanup()

    def _run(self, argv):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['credport', *argv]), mock.patch('sys.stdout', out):
            code = cli.main()
        return code, out.getvalue()

    def test_version_and_help(self):
        code, out = self._run(['--version'])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), f'credport {store.VERSION}')

        code, out = self._run(['--help'])
        self.assertEqual(code, 0)
        self.assertIn('credport git', out)

    def test_ls_and_doctor_json(self):
        store.save_config({
            'github': {'alice': {'host': 'github.com', 'name': 'Alice', 'email': 'alice@example.com'}},
            'cloudflare': {'dev': {'account_id': 'a' * 32, 'zones': {'example.com': 'b' * 32}}},
        })
        store.write_secret('gh-alice.token', b'tok')
        store.write_secret('gh-alice.ssh', b'ssh-key')
        store.write_secret('cf-dev.token', b'cf-tok')

        code, out = self._run(['ls', '--json'])
        self.assertEqual(code, 0)
        ls_data = json.loads(out)
        self.assertEqual(ls_data['github'][0]['token'], 'ok')
        self.assertEqual(ls_data['cloudflare'][0]['token'], 'ok')

        with mock.patch.object(cli, '_ssh_known_hosts_ok', return_value=True):
            code, out = self._run(['doctor', '--json'])
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertTrue(doc['ready'])
        self.assertEqual(doc['config'], 'ok')
        self.assertEqual(doc['secrets']['gh-alice.token'], 'ok')


if __name__ == '__main__':
    unittest.main()
