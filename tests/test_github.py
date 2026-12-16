import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import github
import store


class GitHubTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.home_patch = mock.patch('pathlib.Path.home', return_value=self.home)
        self.home_patch.start()
        store.save_config({
            'github': {
                'alice': {'host': 'github.com', 'name': 'Alice Example', 'email': 'alice@example.com'},
                'corp.example.com/bob': {'host': 'corp.example.com', 'name': 'Bob', 'email': 'bob@corp.example.com'},
            }
        })

    def tearDown(self):
        self.home_patch.stop()
        self.tmp.cleanup()

    def test_parse_repo_url(self):
        self.assertEqual(
            github.parse_repo_url('https://github.com/alice/site.git'),
            {'host': 'github.com', 'owner': 'alice', 'repo': 'site', 'full_name': 'alice/site'},
        )
        self.assertEqual(
            github.parse_repo_url('git@github.com:alice/site.git'),
            {'host': 'github.com', 'owner': 'alice', 'repo': 'site', 'full_name': 'alice/site'},
        )
        self.assertEqual(
            github.parse_repo_url('ssh://git@corp.example.com/team/app'),
            {'host': 'corp.example.com', 'owner': 'team', 'repo': 'app', 'full_name': 'team/app'},
        )
        self.assertEqual(
            github.parse_repo_url('alice/site'),
            {'host': 'github.com', 'owner': 'alice', 'repo': 'site', 'full_name': 'alice/site'},
        )
        for bad in ('https://tok@github.com/alice/site', 'https://github.com:443/alice/site',
                    'https://github.com/alice/site?x=1', 'git@github.com:alice', 'alice/..'):
            with self.assertRaises(store.CredPortError):
                github.parse_repo_url(bad)

    def test_resolve_and_org_refusal(self):
        prof = github.resolve('https://github.com/alice/site')
        self.assertEqual(prof['user'], 'alice')
        self.assertEqual(prof['ssh_url'], 'git@github.com:alice/site.git')
        self.assertEqual(prof['token_secret'], 'gh-alice.token')
        self.assertEqual(prof['ssh_secret'], 'gh-alice.ssh')

        with self.assertRaises(store.CredPortError):
            github.resolve('git@github.com:my-org/project.git')

        org_prof = github.resolve('git@github.com:my-org/project.git', user='alice')
        self.assertEqual(org_prof['user'], 'alice')
        self.assertEqual(org_prof['full_name'], 'my-org/project')

        corp = github.resolve('git@corp.example.com:team/app.git', user='bob')
        self.assertEqual(corp['token_secret'], 'gh-corp.example.com-bob.token')

    def test_git_local_commit_and_origin_detection(self):
        repo = self.home / 'work'
        repo.mkdir()
        subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(repo), 'remote', 'add', 'origin', 'git@github.com:alice/site.git'],
                       check=True, capture_output=True)
        (repo / 'README.md').write_text('hi\n', encoding='utf-8')
        old_cwd = os.getcwd()
        try:
            os.chdir(repo)
            self.assertEqual(github.cli_git(['add', 'README.md']), 0)
            self.assertEqual(github.cli_git(['commit', '-m', 'init']), 0)
        finally:
            os.chdir(old_cwd)
        show = subprocess.run(['git', '-C', str(repo), 'show', '-s', '--format=%an <%ae>'],
                              check=True, capture_output=True, text=True)
        self.assertEqual(show.stdout.strip(), 'Alice Example <alice@example.com>')

    def test_git_clone_url_handling_and_mismatch_refusal(self):
        store.write_secret('gh-alice.ssh', b'fake-key')
        calls = []

        class FakeSSH:
            def __enter__(self):
                return ['/usr/bin/ssh', '-F', '/dev/null']

            def __exit__(self, *args):
                return False

        def fake_run(cmd, env, redact=()):
            calls.append(cmd)
            return 0

        with mock.patch('ssh.mapped_ssh', return_value=FakeSSH()), mock.patch('store.run_child', side_effect=fake_run):
            self.assertEqual(github.cli_git(['clone', 'https://github.com/alice/site.git', 'dest']), 0)
            self.assertEqual(github.cli_git(['-r', 'git@github.com:alice/site.git', 'clone', '.']), 0)
            with self.assertRaises(store.CredPortError):
                github.cli_git(['-r', 'git@github.com:alice/site.git', 'clone', 'https://github.com/alice/other.git'])

        self.assertIn('git@github.com:alice/site.git', calls[0])
        self.assertEqual(calls[1][-2:], ['git@github.com:alice/site.git', '.'])

    def test_gh_passthrough_and_guardrails(self):
        store.write_secret('gh-alice.token', b'ghp_secret_xyz')
        with self.assertRaises(store.CredPortError):
            github.cli_gh(['-r', 'alice/site', 'pr', 'list', '-R', 'other/repo'])

        captured = {}

        def fake_run(cmd, env, redact=()):
            captured['cmd'] = cmd
            captured['env'] = env
            captured['redact'] = redact
            return 0

        with mock.patch('store.run_child', side_effect=fake_run):
            code = github.cli_gh(['-r', 'https://github.com/alice/site', 'api', 'repos/{owner}/{repo}/issues'])
        self.assertEqual(code, 0)
        self.assertEqual(captured['cmd'], ['gh', 'api', 'repos/alice/site/issues'])
        self.assertEqual(captured['env']['GH_TOKEN'], 'ghp_secret_xyz')
        self.assertEqual(captured['env']['GH_REPO'], 'github.com/alice/site')
        self.assertEqual(captured['redact'], ('ghp_secret_xyz',))

    def test_gh_add_set_token_and_rm(self):
        with mock.patch('sys.stdin', io.TextIOWrapper(io.BytesIO(b'ghp_carol_123\n'))):
            self.assertEqual(github.cli_gh(['add', 'carol', '--name', 'Carol', '--email', 'carol@example.com']), 0)
            self.assertEqual(github.cli_gh(['set-token', 'carol']), 0)
        self.assertEqual(store.read_token('gh-carol.token'), 'ghp_carol_123')
        self.assertEqual(github.cli_gh(['rm', 'carol']), 0)
        self.assertEqual(store.secret_status('gh-carol.token'), 'missing')

    def test_gh_resolve_json(self):
        buf = io.StringIO()
        with mock.patch('sys.stdout', buf):
            self.assertEqual(github.cli_gh(['resolve', '-r', 'alice/site']), 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data['user'], 'alice')
        self.assertEqual(data['ssh_url'], 'git@github.com:alice/site.git')


if __name__ == '__main__':
    unittest.main()
