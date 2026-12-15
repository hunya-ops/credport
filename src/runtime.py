"""Shared child process environment and text output handling."""
import os
import signal
import subprocess
import sys
import threading

VERSION = '0.5.3'


class ConfigError(ValueError):
    pass


def access_status(error):
    # A sandbox can hide a real path with ENOENT. Only report what this process saw.
    if isinstance(error, FileNotFoundError):
        return 'not_found'
    if isinstance(error, PermissionError):
        return 'permission_denied'
    return 'unreadable'


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError('JSON 包含重复字段。')
        result[key] = value
    return result


def clean_environment():
    env = os.environ.copy()
    for key in ('GH_TOKEN', 'GITHUB_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITHUB_ENTERPRISE_TOKEN',
                'GH_DEBUG', 'DEBUG', 'GH_HOST', 'GH_REPO', 'WRANGLER_LOG', 'WRANGLER_LOG_SANITIZE'):
        env.pop(key, None)
    for prefix in ('CLOUDFLARE_', 'CF_'):
        for field in ('API_TOKEN', 'API_TOKEN_FILE', 'API_KEY', 'EMAIL', 'ACCOUNT_ID', 'ZONE_ID',
                      'API_BASE_URL', 'API_URL', 'AUTH_TOKEN', 'GLOBAL_API_KEY'):
            env.pop(prefix + field, None)
    return env


def forward(command, env, token=None):
    try:
        process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, errors='replace', bufsize=1, start_new_session=True)
    except OSError:
        raise ConfigError('无法启动指定命令，请检查工具是否已安装。') from None

    def relay(source, target):
        with source:
            for line in source:
                target.write(line.replace(token, '[REDACTED]') if token else line)
                target.flush()

    threads = [threading.Thread(target=relay, args=(process.stdout, sys.stdout)),
               threading.Thread(target=relay, args=(process.stderr, sys.stderr))]
    for thread in threads:
        thread.start()
    try:
        code = process.wait()
    except KeyboardInterrupt:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        code = 130
    for thread in threads:
        thread.join()
    return code if code >= 0 else 128 - code
