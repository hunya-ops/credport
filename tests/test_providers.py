"""Offline discovery and registry contracts, using only synthetic data."""
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build
import commands
import profiles
import providers
from runtime import ConfigError


class Providers(unittest.TestCase):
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

    def cli(self, *args, status=0):
        result = subprocess.run([self.app, *args], cwd=self.home, capture_output=True, text=True,
                                env={'PATH': '', 'HOME': str(self.home), 'LANG': 'C.UTF-8'}, timeout=10)
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertFalse(result.stdout)
            return result.stderr
        self.assertFalse(result.stderr)
        return result.stdout

    def test_discovery_does_not_need_a_home_profile_or_tools(self):
        listing = json.loads(self.cli('providers', 'list', '--json'))
        self.assertEqual(listing['schema'], 1)
        self.assertEqual(listing['providers'], [
            dict(id='github', capabilities=['resolve', 'check', 'api', 'git', 'run']),
            dict(id='cloudflare', capabilities=['resolve', 'check', 'api', 'run']),
            dict(id='gitlab', capabilities=['resolve', 'check', 'call']),
        ])
        self.assertIn('github', self.cli('providers', 'list'))
        for service, provider in providers.REGISTRY.items():
            detail = json.loads(self.cli('providers', 'describe', service, '--json'))
            self.assertEqual(detail, json.loads(json.dumps(commands.describe(provider))))
            self.assertEqual(detail['schema'], 1)
            self.assertEqual(detail['id'], service)
            self.assertEqual(list(detail['operations']), list(provider.operations))
            self.assertIn(provider.title, self.cli('providers', 'describe', service))
            self.assertTrue(detail['target'][0]['required'])
            for key in ('network', 'may_write', 'subprocess'):
                self.assertIs(detail['operations']['resolve'][key], False)
                if 'run' in provider.operations:
                    self.assertIs(detail['operations']['run'][key], True)
        self.assertFalse(list(self.home.iterdir()))

    def test_discovery_is_independent_of_local_files(self):
        baseline = self.cli('providers', 'describe', 'github', '--json')
        directory = self.home / '.config/credport'
        directory.mkdir(parents=True)
        (directory / 'profiles.json').write_text('invalid-private-content')
        (self.home / 'providers.py').write_text('raise AssertionError')
        self.assertEqual(self.cli('providers', 'describe', 'github', '--json'), baseline)
        self.assertNotIn('invalid-private-content', self.cli('providers', 'list', '--json'))
        self.assertIn('providers list', self.cli('providers', 'describe', 'missing', '--json', status=1))
        self.assertIn('providers describe github', self.cli('github', 'resolve', status=2))

    def test_json_errors_and_no_argument_echo(self):
        for service, target in [('github', ['--repo', 'https://github.com/alice/site']),
                                ('cloudflare', ['--domain', 'example.com']), ('gitlab', ['--profile', 'docs'])]:
            result = self.cli(service, 'resolve', *target, '--json', status=1)
            self.assertEqual(json.loads(result)['status'], 'not_found')
        for args in [('put', 'reference'), ('backup', 'example.cpbak'), ('github', 'resolve')]:
            error = self.cli(*args, '--password', 'sensitive-argument', '--json', status=2)
            self.assertNotIn('sensitive-argument', error)
            self.assertEqual(json.loads(error)['status'], 'invalid_arguments')

    def test_examples_are_accepted_by_service_parsers(self):
        for service, provider in providers.REGISTRY.items():
            parser = commands.service_parser(provider, service)
            for action, spec in commands.describe(provider)['operations'].items():
                with self.subTest(service=service, action=action):
                    args = shlex.split(spec['example'])
                    self.assertEqual(args[:3], ['credport', service, action])
                    parsed = parser.parse_args(args[2:])
                    self.assertEqual(parsed.action, action)
                    if action in ('run', 'git'):
                        self.assertEqual(parsed.command, args[args.index('--'):])
                    if action == 'api':
                        self.assertEqual(parsed.method, 'GET')

    def test_text_help_includes_every_operation_argument(self):
        for service, provider in providers.REGISTRY.items():
            text = self.cli('providers', 'describe', service)
            for op in provider.operations.values():
                for argument in op['arguments']:
                    self.assertIn(argument['name'], text)
                    if 'help' in argument:
                        self.assertIn(argument['help'], text)
                    for choice in argument.get('choices', []):
                        self.assertIn(choice, text)

    def test_rejected_edit_does_not_change_input_or_mapping(self):
        values = {'profile': 'docs', 'user_id': '42', 'project_id': '88'}
        for field, bad in [('profile', 'bad/name'), ('profile', 'x' * 65), ('project_id', str(2**63)),
                           ('user_id', '0'), ('user_id', '01'), ('user_id', 'bad')]:
            with self.subTest(field=field, value=bad):
                doc = {'version': 1}
                data = {**values, field: bad}
                with self.assertRaises(ConfigError):
                    providers.change(doc, 'save', dict(service='gitlab', values=data))
                self.assertEqual(doc, {'version': 1})
                self.assertEqual(data, {**values, field: bad})
        doc = {'version': 1}
        providers.change(doc, 'save', dict(service='gitlab', values=dict(values, project_id=str(2**63 - 1))))
        self.assertEqual(doc['gitlab']['docs']['project_id'], 2**63 - 1)
        self.assertEqual(profiles.validate(doc), doc)

    def test_duplicate_reserved_and_invalid_services(self):
        for attr, value in [('id', 'providers'), ('id', 'upgrade'), ('id', 'github'),
                            ('id', 'doctor'), ('id', '../unknown'), ('credentials', {'bad': 'bad'})]:
            invalid = type('Invalid', (providers.Cloudflare,), {attr: value})
            with self.subTest(attr=attr, value=value), self.assertRaises(ValueError):
                providers.registry((providers.GitHub, invalid))
        with self.assertRaises(ConfigError):
            profiles.validate({'version': 1, 'unregistered': {}})

    def test_one_mapping_uses_registered_validation_and_reference_types(self):
        doc = {'version': 1, **{key: p.example for key, p in providers.REGISTRY.items()}}
        with patch.object(providers.GitHub, 'validate', wraps=providers.GitHub.validate) as check:
            profiles.validate(doc)
            check.assert_called_once_with(doc['github'])
        refs = profiles.references(doc)
        self.assertEqual(len(refs), 4)
        self.assertEqual(list(refs.values()).count('token'), 3)
        self.assertEqual(list(refs.values()).count('ssh_private_key'), 1)
        self.assertIn('凭据引用 4', profiles.summary(doc))
        with self.assertRaises(ConfigError):
            profiles.credential_kind(doc, 'unknown')
        with patch.object(providers, 'records', return_value=[{'refs': {'token': 'ssh/example'}}]):
            self.assertEqual(profiles.credential_kind(doc, 'ssh/example'), 'token')


if __name__ == '__main__':
    unittest.main()
