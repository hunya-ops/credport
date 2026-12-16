"""Config, 0600 secret storage, and child process execution."""
import getpass
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import warnings

VERSION = '1.0.0'


class CredPortError(ValueError):
    pass


def config_dir():
    return Path.home() / '.config/credport'


def config_path():
    return config_dir() / 'config.json'


def secrets_dir():
    return config_dir() / 'secrets'


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CredPortError('JSON 包含重复字段。')
        result[key] = value
    return result


def _check_private(path, *, is_dir=False, mask=0o077):
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise CredPortError(f'未找到 {path}。') from None
    except PermissionError:
        raise CredPortError(f'没有权限访问 {path}。') from None
    except OSError as exc:
        raise CredPortError(f'无法访问 {path}：{exc.strerror or exc}') from None
    valid = stat.S_ISDIR(info.st_mode) if is_dir else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    if not valid or info.st_uid != os.geteuid() or (info.st_mode & mask):
        raise CredPortError(f'{path} 类型、所有者或权限不安全（要求当前用户私有）。')


def _atomic_write(target, data, mode):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)


def load_config(required=True):
    path = config_path()
    if not os.path.lexists(path):
        if required:
            raise CredPortError(f'未找到配置 {path}，请先运行 credport gh add 或 credport cf add。')
        return {'github': {}, 'cloudflare': {}}
    _check_private(config_dir(), is_dir=True, mask=0o022)
    _check_private(path, is_dir=False, mask=0o022)
    try:
        doc = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise CredPortError(f'{path} 不是有效的 UTF-8 JSON。') from None
    if not isinstance(doc, dict) or (set(doc) - {'github', 'cloudflare'}):
        raise CredPortError('config.json 顶层仅允许包含 github 和 cloudflare。')
    for key in ('github', 'cloudflare'):
        if key in doc and not isinstance(doc[key], dict):
            raise CredPortError(f'config.json 中的 {key} 必须是对象。')
    return {'github': dict(doc.get('github', {})), 'cloudflare': dict(doc.get('cloudflare', {}))}


def save_config(cfg):
    cdir = config_dir()
    cdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_private(cdir, is_dir=True, mask=0o022)
    if os.path.lexists(config_path()):
        _check_private(config_path(), is_dir=False, mask=0o022)
    clean = {k: cfg[k] for k in ('github', 'cloudflare') if cfg.get(k)}
    payload = (json.dumps(clean, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    _atomic_write(config_path(), payload, 0o600)


def secret_path(name):
    if not isinstance(name, str) or '..' in name or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}', name):
        raise CredPortError('凭据文件名无效。')
    return secrets_dir() / name


def write_secret(name, data):
    if not isinstance(data, bytes) or not 0 < len(data) <= 65536:
        raise CredPortError('凭据内容必须为 1 到 65536 字节。')
    cdir = config_dir()
    sdir = secrets_dir()
    cdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_private(cdir, is_dir=True, mask=0o022)
    sdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_private(sdir, is_dir=True, mask=0o077)
    target = secret_path(name)
    if os.path.lexists(target):
        _check_private(target, is_dir=False, mask=0o077)
    _atomic_write(target, data, 0o600)
    return target


def read_secret(name):
    _check_private(secrets_dir(), is_dir=True, mask=0o077)
    target = secret_path(name)
    _check_private(target, is_dir=False, mask=0o077)
    return target.read_bytes()


def validate_token(raw):
    try:
        token = raw.decode('utf-8').rstrip('\r\n')
    except UnicodeError:
        raise CredPortError('Token 编码无效。') from None
    if not token or not token.isprintable() or any(c.isspace() for c in token):
        raise CredPortError('Token 为空或包含空白/不可打印字符。')
    return token


def read_token(name):
    return validate_token(read_secret(name))


def delete_secret(name):
    target = secret_path(name)
    if not os.path.lexists(target):
        return False
    _check_private(secrets_dir(), is_dir=True, mask=0o077)
    _check_private(target, is_dir=False, mask=0o077)
    target.unlink()
    return True


def secret_status(name):
    target = secret_path(name)
    if not os.path.lexists(secrets_dir()) or not os.path.lexists(target):
        return 'missing'
    try:
        _check_private(secrets_dir(), is_dir=True, mask=0o077)
        _check_private(target, is_dir=False, mask=0o077)
    except CredPortError:
        return 'unsafe'
    return 'ok'


def read_secret_input(prompt, *, allow_tty=True):
    if sys.stdin.isatty():
        if not allow_tty:
            raise CredPortError('请通过标准输入管道传入内容（例如 < key_file）。')
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            try:
                return getpass.getpass(prompt).encode('utf-8')
            except (EOFError, getpass.GetPassWarning):
                raise CredPortError('无法隐藏输入，已停止。') from None
    return sys.stdin.buffer.read(65537)


def clean_env():
    env = os.environ.copy()
    for key in ('GH_TOKEN', 'GITHUB_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITHUB_ENTERPRISE_TOKEN',
                'GH_HOST', 'GH_REPO', 'GH_DEBUG', 'DEBUG', 'WRANGLER_LOG', 'WRANGLER_LOG_SANITIZE',
                'GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL',
                'GIT_SSH', 'GIT_SSH_COMMAND', 'GIT_SSH_VARIANT', 'SSH_AUTH_SOCK', 'SSH_AGENT_PID'):
        env.pop(key, None)
    for prefix in ('CLOUDFLARE_', 'CF_'):
        for field in ('API_TOKEN', 'API_TOKEN_FILE', 'API_KEY', 'EMAIL', 'ACCOUNT_ID', 'ZONE_ID',
                      'API_BASE_URL', 'API_URL', 'AUTH_TOKEN', 'GLOBAL_API_KEY'):
            env.pop(prefix + field, None)
    return env


def run_child(cmd, env, redact=()):
    tokens = [t for t in redact if t]
    if not tokens:
        try:
            return subprocess.run(cmd, env=env).returncode
        except KeyboardInterrupt:
            return 130
        except OSError:
            raise CredPortError(f'无法启动 {cmd[0]}，请检查是否已安装。') from None

    try:
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, errors='replace', bufsize=1, start_new_session=True)
    except OSError:
        raise CredPortError(f'无法启动 {cmd[0]}，请检查是否已安装。') from None

    def relay(src, dst):
        with src:
            for line in src:
                for token in tokens:
                    line = line.replace(token, '[REDACTED]')
                dst.write(line)
                dst.flush()

    threads = [threading.Thread(target=relay, args=(proc.stdout, sys.stdout)),
               threading.Thread(target=relay, args=(proc.stderr, sys.stderr))]
    for t in threads:
        t.start()
    try:
        code = proc.wait()
    except KeyboardInterrupt:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        code = 130
    for t in threads:
        t.join()
    return code if code >= 0 else 128 - code
