"""Only fake HTTPS connections and synthetic records. No remote API access."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import commands
import http_service
import profiles
import providers
import vault
from runtime import ConfigError


GITLAB = providers.REGISTRY['gitlab']
TOKEN = 'test-fixture-value'


def response(body, status=200):
    result = Mock(status=status)
    result.read.return_value = body if isinstance(body, bytes) else json.dumps(body).encode()
    return result


class DeclaredHTTP(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(self.output))
        stack.enter_context(contextlib.redirect_stderr(self.output))
        self.https = stack.enter_context(patch.object(http_service.http.client, 'HTTPSConnection'))
        self.conn = self.https.return_value
        self.token = stack.enter_context(patch.object(vault, 'read_token', return_value=TOKEN))
        stack.enter_context(patch.object(profiles, 'current', return_value={'gitlab': GITLAB.example}))

    def run_project(self):
        return commands.execute(GITLAB, ['call', 'project', '--profile', 'docs'], 'credport gitlab')

    def test_identity_then_target_one_credential_and_limited_output(self):
        self.conn.getresponse.side_effect = [
            response({'id': 42, 'private_email': 'alice@example.com'}),
            response({'id': 88, 'path_with_namespace': 'team/\x1b\nproj' + TOKEN, 'extra': 'private'}),
        ]
        self.assertEqual(self.run_project(), 0)
        self.token.assert_called_once_with('gitlab/gitlab.com/docs/42/88/token')
        calls = self.conn.request.call_args_list
        self.assertEqual([item.args for item in calls], [('GET', '/api/v4/user'), ('GET', '/api/v4/projects/88')])
        for item in calls:
            self.assertEqual(item.kwargs['headers']['PRIVATE-TOKEN'], TOKEN)
        self.assertEqual(self.https.call_count, 2)
        for item in self.https.call_args_list:
            self.assertEqual(item.args, ('gitlab.com',))
            self.assertGreater(item.kwargs['timeout'], 0)
        self.assertEqual(json.loads(self.output.getvalue()), {'id': 88, 'path_with_namespace': 'team/proj[REDACTED]'})

    def test_missing_profile_and_resolve_never_read_token(self):
        with self.assertRaises(ConfigError):
            commands.execute(GITLAB, ['call', 'project', '--profile', 'missing'], 'credport gitlab')
        commands.execute(GITLAB, ['resolve', '--profile', 'docs'], 'credport gitlab')
        self.token.assert_not_called()
        self.https.assert_not_called()

    def test_identity_failure_never_contacts_project(self):
        failures = [
            response({'id': 43}), response({'id': '42'}), response({'id': True}),
            response(b'{"id":42,"id":42}'), response(b'not json'), response(b'{}' * (http_service.MAX_BYTES // 2 + 1)),
            response(TOKEN, 302), response(TOKEN, 403), response(TOKEN, 500), TimeoutError(TOKEN),
        ]
        for index, item in enumerate(failures):
            with self.subTest(index=index):
                self.conn.reset_mock()
                self.conn.getresponse.side_effect = [item]
                with self.assertRaises(ConfigError) as error:
                    self.run_project()
                self.assertNotIn(TOKEN, str(error.exception))
                self.assertEqual(self.conn.request.call_count, 1)
                self.conn.close.assert_called_once()
                if index in (6, 7, 8):
                    item.read.assert_not_called()
        self.assertFalse(self.output.getvalue())

    def test_reject_wrong_project_or_invalid_output(self):
        for data in ({'id': 89, 'path_with_namespace': TOKEN}, {'id': 88}, {'id': 88, 'path_with_namespace': {}}):
            self.conn.getresponse.side_effect = [response({'id': 42}), response(data)]
            with self.assertRaises(ConfigError):
                self.run_project()
        self.assertFalse(self.output.getvalue())

    def test_definition_boundary(self):
        def change(path, value):
            spec = json.loads(providers.DEFINITIONS['services/gitlab.json'])
            node = spec
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
            return json.dumps(spec).encode()

        for key, value in [
            (['schema'], True), (['schema'], 2), (['origin'], 'https://other.test'),
            (['script'], 'ignored'), (['auth', 'name'], 'Host'), (['fields', 0, 'type'], 'text'),
            (['identity', 'path'], '//other.test'), (['operations', 'project', 'method'], 'POST'),
            (['operations', 'project', 'path'], '/projects/../{project_id}'),
            (['operations', 'project', 'path'], '/projects/%2f/{project_id}'),
            (['operations', 'project', 'path'], '/projects/{project_id}?q=x'),
            (['operations', 'project', 'path'], '/projects/{user_id}'),
            (['operations', 'project', 'path'], '/projects/{project_id.__class__}'),
        ]:
            with self.subTest(key=key, value=value), self.assertRaises(ConfigError):
                providers.HttpProvider('gitlab', 'gitlab.com', change(key, value))

    def test_another_service_uses_same_engine(self):
        spec = json.loads(providers.DEFINITIONS['services/gitlab.json'])
        spec.update(id='demo', title='Demo', origin='https://api.example.com',
                    auth=dict(type='bearer', name='Authorization', slot='token'))
        spec['operations'] = {'item': {'method': 'GET', 'path': '/items/{project_id}',
                                       'match_id': 'project_id', 'output': ['id', 'name']}}
        demo = providers.HttpProvider('demo', 'api.example.com', json.dumps(spec).encode())
        doc = {'version': 1, 'demo': demo.example, 'gitlab': GITLAB.example}
        with patch.dict(providers.REGISTRY, demo=demo), patch.object(profiles, 'current', return_value=doc):
            self.assertEqual(len(profiles.references(profiles.validate(doc))), 2)
            self.conn.getresponse.side_effect = [response({'id': 42}), response({'id': 88, 'name': 'a' * 600})]
            commands.execute(demo, ['call', 'item', '--profile', 'docs'], 'credport demo')
            self.token.assert_called_once_with('demo/api.example.com/docs/42/88/token')
            self.assertEqual(self.conn.request.call_args.args, ('GET', '/items/88'))
            self.assertEqual(self.conn.request.call_args.kwargs['headers']['Authorization'], 'Bearer ' + TOKEN)
            self.assertEqual(len(json.loads(self.output.getvalue())['name']), http_service.MAX_FIELD)


if __name__ == '__main__':
    unittest.main()
