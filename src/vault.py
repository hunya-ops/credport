"""User-scoped, host-encrypted credentials; plaintext stays in child-process memory."""

import hashlib
import os
from pathlib import Path
import stat
import subprocess
import tempfile

from profiles import BASE
from runtime import ConfigError, access_status


STORE = BASE / 'credentials'


class CredentialError(ConfigError):
    pass


class StorageError(CredentialError):
    def __init__(self, status):
        self.status = status
        message = {
            'not_found': '当前进程未找到凭据目录或文件，沙箱可能隐藏了路径。',
            'permission_denied': '当前进程没有读取凭据的权限，请核对目录权限和沙箱限制。',
            'unreadable': '当前进程无法检查凭据存储。',
            'unsafe': '凭据存储的类型、所有者或权限不符合要求。',
        }[status]
        super().__init__(message + '请在可信终端复查 credport doctor，勿直接重录。')


def credential_name(reference):
    if not isinstance(reference, str) or not reference or any(c.isspace() for c in reference):
        raise CredentialError('凭据引用无效。')
    return hashlib.sha256(reference.encode()).hexdigest() + '.cred'


def private_path(path, directory=False):
    try:
        metadata = path.lstat()
    except OSError as error:
        raise StorageError(access_status(error)) from None
    valid_type = stat.S_ISDIR(metadata.st_mode) if directory else stat.S_ISREG(metadata.st_mode)
    if not valid_type or metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
        raise StorageError('unsafe')
    if not os.access(path, os.R_OK | (os.X_OK if directory else 0)):
        raise StorageError('permission_denied')


def read_secret(reference):
    name = credential_name(reference)
    private_path(STORE, directory=True)
    path = STORE / name
    private_path(path)
    try:
        result = subprocess.run(
            ['/usr/bin/systemd-creds', '--user', '--name=' + name, '--newline=no', 'decrypt', str(path), '-'],
            capture_output=True, check=False, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise CredentialError('无法调用 systemd 凭据解密。') from None
    if result.returncode or not result.stdout:
        raise CredentialError('无法解密指定凭据；请核对主机密钥和凭据文件。')
    return result.stdout


def read_token(reference):
    return validate_token(read_secret(reference))


def validate_token(secret):
    try:
        token = secret.decode("ascii").rstrip('\r\n')
    except UnicodeError:
        raise CredentialError('Token 编码无效。') from None
    if not token or not token.isprintable() or any(c.isspace() for c in token):
        raise CredentialError('Token 为空或含空白字符。')
    return token


def encrypt(reference, secret):
    if not isinstance(secret, bytes) or not secret:
        raise CredentialError('导入凭据不能为空。')
    name = credential_name(reference)
    encrypted = subprocess.run(
        ['/usr/bin/systemd-creds', '--user', '--with-key=host', '--name=' + name, 'encrypt', '-', '-'],
        input=secret, capture_output=True, check=False, timeout=20,
    )
    if encrypted.returncode or not encrypted.stdout:
        raise CredentialError('systemd 凭据加密失败。')
    checked = subprocess.run(
        ['/usr/bin/systemd-creds', '--user', '--name=' + name, '--newline=no', 'decrypt', '-', '-'],
        input=encrypted.stdout, capture_output=True, check=False, timeout=15,
    )
    if checked.returncode or checked.stdout != secret:
        raise CredentialError('凭据加密后核验失败。')
    return encrypted.stdout


def store_secret(reference, secret, replace=False):
    """Verify in memory, then atomically write ciphertext only."""
    STORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_path(STORE, directory=True)
    name = credential_name(reference)
    ciphertext = encrypt(reference, secret)
    fd, temporary = tempfile.mkstemp(prefix='.import-', dir=STORE)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(ciphertext)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, STORE / name)
        else:
            try:
                os.link(temporary, STORE / name)
            except FileExistsError:
                raise CredentialError('凭据已存在，轮换时请显式指定 --replace。') from None
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_secret(kind, raw):
    from agent import identity

    if not 0 < len(raw) <= 65536:
        raise ConfigError('凭据必须为 1 到 65536 字节。')
    if kind == 'ssh_private_key':
        if not raw.endswith(b'\n'):
            raw += b'\n'
        with identity(raw):
            pass
    elif kind == 'token':
        raw = validate_token(raw).encode()
    else:
        raise CredentialError('不支持的凭据类型。')
    return raw


def put(ref, raw, replace=False):
    from profiles import credential_kind, current

    private_path(BASE, directory=True)
    kind = credential_kind(current(), ref)
    store_secret(ref, validate_secret(kind, raw), replace)
