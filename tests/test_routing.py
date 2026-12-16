"""Verify guards and process isolation without contacting either provider."""
import contextlib
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import ssh_identity
import cloudflare
import github
import profiles
import runtime
import vault

GH = {'host': 'github.com', 'ssh_host': 'github-alice', 'user': 'alice', 'owner': 'team',
      'repo': 'website', 'full_name': 'team/website', 'name': 'Alice Example', 'email': 'alice@example.com'}
CF = {'account_id': 'a' * 32, 'zone_id': 'b' * 32, 'token_ref': 'cloudflare/account/' + 'a' * 32 + '/dev'}


class Routing(unittest.TestCase):
    def test_block_unrelated_github_paths_before_auth(self):
        with patch.object(github, 'credentials', side_effect=AssertionError):
            for path in ('repos/other/website', 'user', 'repos/team/website/%2e%2e/other',
                         'https://other.example', '//other.example', 'repos/team/website-two'):
                with self.subTest(path=path), self.assertRaises(runtime.ConfigError):
                    github.run_api(GH, 'POST', path)
            for cmd in (['auth', 'status'], ['pr', 'list', '-Rother/site'], ['pr', 'checkout', '10']):
                with self.assertRaises(runtime.ConfigError):
                    github.run_gh(GH, cmd)

    def test_block_unrelated_cloudflare_paths_before_auth(self):
        with patch.object(cloudflare, 'read_token', side_effect=AssertionError):
            for path in ('/user/tokens/verify', '/zones/other', '/zones/{zone_id}/%2e%2e/other',
                         '/accounts/{account_id}extra', 'https://other.example', '//other.example'):
                with self.subTest(path=path), self.assertRaises(runtime.ConfigError):
                    cloudflare.api_request(CF, 'PUT', path)

    def test_duplicate_or_unrelated_cloudflare_registration(self):
        group = {'account_id': CF['account_id'], 'zones': {'example.com': 'b' * 32}}
        with self.assertRaises(runtime.ConfigError):
            profiles.parse_domains({'cloudflare/account/' + 'd' * 32 + '/dev': group})
        group['zones']['EXAMPLE.com.'] = 'c' * 32
        with self.assertRaises(runtime.ConfigError):
            profiles.parse_domains({CF['token_ref']: group})

    def test_alias_cannot_select_another_account(self):
        users = {user: dict(ssh_host='github-' + user, name=user, email=user + '@example.com')
                 for user in ('alice', 'bob')}
        with patch.object(github, 'current', return_value={'github': {'github.com': users}}):
            for url in ('git@github-bob:alice/site', 'ssh://git@github-bob/alice/site'):
                with self.assertRaises(runtime.ConfigError):
                    github.resolve(url)
            self.assertEqual(github.resolve('git@github-bob:team/site', 'bob')['user'], 'bob')

    def test_check_uses_only_selected_credential(self):
        with patch.object(github, 'credentials', return_value=('fake', {})) as credentials, \
                patch.object(github, 'verify_api', return_value='alice') as api, \
                patch.object(github, 'mapped_ssh') as ssh, patch.object(github, 'verify_ssh', return_value='alice'):
            self.assertFalse(github.check(GH, 'ssh')['repository_checked'])
            credentials.assert_not_called()
            api.assert_not_called()
            self.assertTrue(github.check(GH, 'api')['repository_checked'])
            ssh.assert_called_once()
            api.assert_called_once_with(GH, {}, True)
            self.assertFalse(github.check(GH, 'api', account_only=True)['repository_checked'])

    def test_cloudflare_verifies_account_zone_and_name(self):
        profile = dict(CF, root_domain='example.com')
        zone = dict(name='example.com', id=CF['zone_id'], account=dict(id=CF['account_id']))
        with patch.object(cloudflare, 'read_token', return_value='fixture'), \
                patch('http_service.request_json') as get:
            get.return_value = dict(success=True, result=dict(zone, extra='fixture'))
            self.assertEqual(cloudflare.check(profile), dict(verified=True, **profile))
            get.assert_called_once_with('api.cloudflare.com', '/client/v4/zones/' + CF['zone_id'],
                                        {'Authorization': 'Bearer fixture'})
            for invalid in [dict(name='other.test'), dict(id='wrong'), dict(account={'id': 'other'})]:
                get.return_value = dict(success=True, result=dict(zone, **invalid))
                with self.assertRaises(runtime.ConfigError):
                    cloudflare.check(profile)

    def test_mismatched_api_user_or_repo_stops_execution(self):
        with patch.object(github, 'credentials', return_value=('sample', {})), \
                patch.object(github, 'forward', side_effect=AssertionError):
            for results in ([{'login': 'other'}], [{'login': 'alice'}, {'full_name': 'team/moved'}]):
                with patch.object(github, 'api_json', side_effect=results), self.assertRaises(runtime.ConfigError):
                    github.run_api(GH, 'POST', '/repos/{owner}/{repo}/issues')

    def test_github_api_single_identity(self):
        with patch.object(github, 'read_token', return_value='fixture'), \
                patch.dict(os.environ, {'GITHUB_TOKEN': 'old', 'GH_ENTERPRISE_TOKEN': 'old', 'GH_DEBUG': 'api'}), \
                patch.object(github, 'api_json', side_effect=[{'login': 'alice'}, {'full_name': 'team/website'}]) as api, \
                patch.object(github, 'forward', return_value=0) as forward:
            github.run_api(GH, 'GET', '/repos/{owner}/{repo}/issues')
            command, env, token = forward.call_args.args
            self.assertIs(api.call_args.args[1], env)
            self.assertEqual(command[-1], 'repos/team/website/issues')
            self.assertEqual(env['GH_TOKEN'], token)
            self.assertFalse({'GITHUB_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GH_DEBUG'} & env.keys())

    def test_cloudflare_child_and_redaction(self):
        with patch.object(cloudflare, 'read_token', return_value='fixture'), \
                patch.dict(os.environ, {'CF_API_TOKEN': 'old', 'GH_TOKEN': 'old', 'CF_ACCOUNT_ID': 'old'}), \
                contextlib.redirect_stdout(StringIO()) as out, contextlib.redirect_stderr(StringIO()) as err:
            child = ("import os,sys; e = os.environ; "
                     "assert not {'GH_TOKEN','CF_API_TOKEN','CF_ACCOUNT_ID'} & e.keys(); "
                     "assert e['CLOUDFLARE_ACCOUNT_ID'] == 'a'*32; "
                     "print(e['CLOUDFLARE_API_TOKEN']); print(e['CLOUDFLARE_API_TOKEN'],file=sys.stderr)")
            status = cloudflare.run_command(CF, [sys.executable, '-I', '-c', child])
        self.assertEqual(status, 0)
        self.assertEqual(out.getvalue(), '[REDACTED]\n')
        self.assertEqual(err.getvalue(), out.getvalue())

    def test_git_user_and_override_cleanup(self):
        with patch.dict(os.environ, {'GIT_SSH_COMMAND': 'wrong', 'GIT_AUTHOR_EMAIL': 'wrong'}):
            env = github.git_environment()
            self.assertNotIn('GIT_SSH_COMMAND', env)
            self.assertNotIn('GIT_AUTHOR_EMAIL', env)
            github.verify_ident(GH, github.git_base(GH), env)

    def test_guard_multiple_remotes_and_authors(self):
        with patch.object(github, 'remote_git', side_effect=AssertionError):
            for cmd in (['fetch', 'origin', '--multiple', 'other'], ['push', 'origin', '--mirror'],
                        ['commit', '--amend'], ['commit', '--author=other']):
                with self.assertRaises(runtime.ConfigError):
                    github.run_git(GH, cmd)

    def test_ssh_verification_fails_closed(self):
        good = 'user git\nhostname github.com\nidentitiesonly yes\n'
        responses = [subprocess.CompletedProcess([], 0, good, ''),
                     subprocess.CompletedProcess([], 1, '', "Hi Other! You've successfully authenticated")]
        with patch.object(github, 'capture', side_effect=responses), self.assertRaises(runtime.ConfigError):
            github.verify_ssh(GH, ['ssh'])

    def test_agent_writes_only_public_key_and_cleans_up(self):
        testkey = subprocess.run(['openssl', 'genrsa', '2048'], capture_output=True, check=True).stdout
        with patch.object(ssh_identity, 'read_secret', return_value=testkey):
            with ssh_identity.mapped_ssh(GH) as ssh:
                public = Path(ssh[ssh.index('-i') + 1])
                self.assertTrue(public.read_text().startswith('ssh-rsa '))
                info = subprocess.run([*ssh, '-G', 'git@github-alice'], capture_output=True, text=True, check=True)
                self.assertIn('hostname github.com\n', info.stdout)
                self.assertIn('identitiesonly yes\n', info.stdout)
                self.assertIn('identityfile ' + str(public), info.stdout)
            self.assertFalse(public.parent.exists())

    def test_unsafe_vault_permissions(self):
        with tempfile.TemporaryDirectory() as root, patch.object(vault, 'STORE', Path(root)), \
                patch.object(vault.subprocess, 'run', side_effect=AssertionError):
            item = Path(root) / vault.credential_name('sample')
            item.touch(mode=0o644)
            item.chmod(0o644)
            with self.assertRaises(vault.CredentialError):
                vault.read_secret('sample')


if __name__ == '__main__':
    unittest.main()
