"""No user configuration, real credentials, or external services."""
import argparse
import base64
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build
import backup
import backup_crypto as crypto
import files
import profiles
import providers
from runtime import ConfigError
import vault


class Envelope(unittest.TestCase):
    def test_nist_aes_256_gcm(self):
        expected = bytes.fromhex('cea7403d4d606b6e074ec5d3baf39d18 d0d1c8a799996bf0265b98b5d48ab919')
        key, iv = bytes(32), bytes(12)
        self.assertEqual(crypto.aes_gcm(key, iv, b'', bytes(16)), expected)
        self.assertEqual(crypto.aes_gcm(key, iv, b'', expected[:16], expected[16:]), bytes(16))
        with self.assertRaises(ConfigError):
            crypto.aes_gcm(key, iv, b'changed', expected[:16], expected[16:])

    def test_randomized_and_authenticated(self):
        password, message = '虚构测试口令 ' + secrets.token_hex(12), secrets.token_bytes(128)
        archive = crypto.seal(message, password)
        self.assertNotEqual(crypto.seal(message, password), archive)
        self.assertEqual(crypto.unseal(archive, password), message)
        with self.assertRaisesRegex(ConfigError, crypto.AUTH_ERROR):
            crypto.unseal(archive, password + '!')
        raw = bytearray(base64.b64decode(archive[len(crypto.MAGIC):]))
        for index in (0, 16, 28, -1):
            raw[index] ^= 1
            with self.assertRaisesRegex(ConfigError, crypto.AUTH_ERROR):
                crypto.unseal(crypto.MAGIC + base64.b64encode(raw), password)
            raw[index] ^= 1

    def test_format_size_and_password_limits(self):
        with patch.object(crypto, 'derive') as kdf:
            for data in (b'', b'{}', b'CredPort-Backup-2:', crypto.MAGIC + b'broken',
                         crypto.MAGIC + b'a' * crypto.LIMIT):
                with self.assertRaises(ConfigError):
                    crypto.unseal(data, 'ignored')
            with self.assertRaises(ConfigError):
                crypto.seal(bytes(crypto.LIMIT), 'ignored')
            kdf.assert_not_called()
        for weak in (None, '', 'short', 'x' * 1025, ' ' * 12, 'a' * 12 + '\n'):
            with self.assertRaises(ConfigError):
                crypto.password_bytes(weak)


class Transfer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.base = self.home / '.config/credport'
        self.addCleanup(os.umask, os.umask(0o077))
        for mod, key, value in ((profiles, 'BASE', self.base), (profiles, 'CONFIG', self.base / 'profiles.json'),
                                (vault, 'BASE', self.base), (vault, 'STORE', self.base / 'credentials')):
            swap = patch.object(mod, key, value)
            swap.start()
            self.addCleanup(swap.stop)
        self.doc = {'version': 1, **{k: p.example for k, p in providers.REGISTRY.items()}}
        self.doc = json.loads(json.dumps(self.doc))
        self.password = secrets.token_hex(20)
        self.values = {ref: secrets.token_hex(20).encode() for ref in profiles.references(self.doc)}
        self.cf = next(iter(self.doc['cloudflare']))
        self.archive = self.home / 'test.cpbak'

    def test_v080_backup_contract(self):
        # SHA-256 from 7ed2ef1 with synthetic tokens and a test-only zero salt and nonce.
        def read(ref):
            if ref.startswith('ssh/'):
                raise vault.StorageError('not_found')
            return b'fixture'

        with patch.object(vault, 'read_secret', side_effect=read), patch.object(
                crypto.secrets, 'token_bytes', side_effect=bytes):
            original = backup.select(self.doc, ['github', 'cloudflare', 'gitlab'])
            data, counts = backup.create(original, None, 'test password 123')
        self.assertEqual(hashlib.sha256(data).hexdigest(),
                         '0d3a90f7d7250fbcddc90eb93315229f37304856c1e7cf4a4177b666e52348be')
        doc, values = backup.unpack(data, 'test password 123')
        self.assertEqual(doc, original)
        self.assertEqual(backup.summary(doc, values), counts)
        self.assertIsNone(values['ssh/github.com/alice'])
        self.assertEqual(values[self.cf], b'fixture')

    def test_filtered_backup_missing_slots_and_only_registered_credentials(self):
        def read(ref):
            if ref.startswith('ssh/'):
                raise vault.StorageError('not_found')
            return self.values[ref]

        with patch.object(vault, 'read_secret', side_effect=read) as reader:
            data, counts = backup.create(self.doc, ['github', 'gitlab'], self.password)
        self.assertNotIn(self.cf, [c.args[0] for c in reader.call_args_list])
        self.assertEqual(counts['github'], dict(entries=1, saved=1, missing=1))
        doc, values = backup.unpack(data, self.password, ['github'])
        self.assertEqual(doc, {'version': 1, 'github': self.doc['github']})
        self.assertIsNone(values['ssh/github.com/alice'])
        with self.assertRaises(ConfigError):
            backup.unpack(data, self.password, ['cloudflare'])

    def test_no_output_on_unsafe_inaccessible_or_empty_store(self):
        args = argparse.Namespace(action='backup', path=self.archive, service=['cloudflare'])
        with profiles.locked():
            profiles.write(self.doc, profiles.CONFIG)
        for status in ('permission_denied', 'not_found', 'unsafe', 'unreadable'):
            with patch.object(vault, 'read_secret', side_effect=vault.StorageError(status)):
                with self.assertRaises(ConfigError):
                    backup.run(args, self.password)
            self.assertFalse(self.archive.exists())
        for bad in ([], ['other'], ['gitlab', 'gitlab'], 'github', ['version']):
            with self.assertRaises(ConfigError):
                backup.create(self.doc, bad, self.password)

    def test_cli_file_mode_summary_and_no_overwrite(self):
        with profiles.locked():
            profiles.write(self.doc, profiles.CONFIG)
        args = argparse.Namespace(action='backup', path=self.archive, service=['cloudflare'])
        output = io.StringIO()
        with redirect_stdout(output), patch.object(vault, 'read_secret', side_effect=self.values.get):
            backup.run(args, self.password)
            data = self.archive.read_bytes()
            self.assertEqual(self.archive.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(ConfigError):
                backup.run(args, self.password)
            self.assertEqual(self.archive.read_bytes(), data)
            args.action, args.check = 'restore', True
            backup.run(args, self.password)
        self.assertFalse(vault.STORE.exists())
        for marker in (self.cf.encode(), self.password.encode(), self.values[self.cf], b'example.com'):
            self.assertNotIn(marker, output.getvalue().encode() + data)

    def test_cli_refuses_plain_stdin_and_password_options(self):
        app = self.home / 'credport'
        build.build(app)
        for action in ('backup', 'restore'):
            for extra, status in (([], 1), (['--password'], 2)):
                result = subprocess.run([app, action, self.archive, *extra], env={'HOME': str(self.home)},
                                        input=self.password.encode(), capture_output=True, timeout=5)
                self.assertEqual(result.returncode, status)
                self.assertNotIn(self.password.encode(), result.stderr + result.stdout)
        self.assertFalse(self.base.exists())

    def test_strict_decrypted_format_and_type_validation(self):
        doc = backup.select(self.doc, ['cloudflare'])
        value = base64.b64encode(self.values[self.cf]).decode()
        valid = dict(profiles=doc, credentials={self.cf:value})
        malformed = [b'{"profiles":{},"profiles":{}}', b'[]', b'not-json']
        for payload in (dict(valid, grants=[]), dict(valid, profiles=dict(doc, extra={})),
                        dict(valid, credentials={}), dict(valid, credentials={'unknown':value}),
                        dict(valid, credentials={self.cf:None}), dict(valid, credentials={self.cf:'!?'}),
                        dict(valid, credentials={self.cf:'YSAK'})):
            malformed.append(json.dumps(payload).encode())
        for raw in malformed:
            with patch.object(crypto, 'unseal', return_value=raw), self.assertRaises(ConfigError):
                backup.unpack(b'', self.password)
        self.assertFalse(self.base.exists())

    def incoming(self):
        doc = backup.select(self.doc, ['cloudflare', 'gitlab'])
        return doc, {ref: self.values[ref] for ref in profiles.references(doc)}

    def test_merge_into_another_host_and_protect_local_state(self):
        doc, credentials = self.incoming()
        previous = {'version':1, 'gitlab':{'original':dict(user_id=9, project_id=8)}}
        with profiles.locked():
            profiles.write(previous, profiles.CONFIG)
            note = self.base / 'private-note'
            note.write_bytes(b'local-only')
            with patch.object(vault, 'encrypt', return_value=b'new-host-ciphertext') as encrypt:
                result = backup.restore(doc, credentials)
            self.assertEqual(encrypt.call_count, 2)
            self.assertEqual(result['gitlab']['original'], previous['gitlab']['original'])
            self.assertEqual(result['gitlab']['docs'], doc['gitlab']['docs'])
            self.assertEqual(result, profiles.current())
            for ref in credentials:
                path = vault.STORE / vault.credential_name(ref)
                self.assertEqual(path.read_bytes(), b'new-host-ciphertext')
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            before = profiles.CONFIG.read_bytes()
            with self.assertRaisesRegex(ConfigError, '已有对应凭据'):
                backup.restore(doc, credentials)
            self.assertEqual(profiles.CONFIG.read_bytes(), before)
            self.assertEqual(note.read_bytes(), b'local-only')

    def test_preflight_conflict_or_symlink(self):
        doc, credentials = self.incoming()
        previous = {'version':1, 'gitlab':{'docs':dict(user_id=9, project_id=8)}}
        with profiles.locked(), patch.object(vault, 'encrypt') as encrypt:
            profiles.write(previous, profiles.CONFIG)
            with self.assertRaisesRegex(ConfigError, '同名配置'):
                backup.restore(doc, credentials)
            self.assertEqual(profiles.current(), previous)
            profiles.write(doc, profiles.CONFIG, replace=True)
            vault.STORE.mkdir()
            (vault.STORE / vault.credential_name(self.cf)).symlink_to(self.home / 'missing')
            with self.assertRaises(ConfigError):
                backup.restore(doc, credentials)
            encrypt.assert_not_called()

    def test_pre_encryption_failure_and_publication_rollback(self):
        doc, credentials = self.incoming()
        with profiles.locked():
            with patch.object(vault, 'encrypt', side_effect=[b'cipher', ConfigError('unavailable')]):
                with self.assertRaises(ConfigError):
                    backup.restore(doc, credentials)
            self.assertFalse(vault.STORE.exists())
            previous = {'version':1, 'github':self.doc['github']}
            profiles.write(previous, profiles.CONFIG)
            original = files.publish

            def fail_mapping(path, *args, **kwargs):
                if path == profiles.CONFIG:
                    raise OSError('full')
                return original(path, *args, **kwargs)

            with (patch.object(vault, 'encrypt', return_value=b'cipher'),
                  patch.object(files, 'publish', side_effect=fail_mapping), self.assertRaises(OSError)):
                backup.restore(doc, credentials)
            self.assertEqual(profiles.current(), previous)
            self.assertFalse(list(vault.STORE.iterdir()))


if __name__ == '__main__':
    unittest.main()
