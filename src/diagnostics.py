"""Process-local checks. Never read a stored secret or contact a provider."""
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

import profiles
from providers import REGISTRY
from runtime import ConfigError, access_status
import vault


LABELS = {
    'ok': '通过',
    'not_found': '当前进程未找到',
    'permission_denied': '当前进程权限不足',
    'unreadable': '当前进程无法读取',
    'invalid': '映射格式或内容无效',
    'empty': '映射中没有登记目标',
    'unsafe': '文件类型、所有者或权限不符合要求',
    'unavailable': '当前进程无法使用',
    'timeout': '自检超时',
    'present': '已找到本地记录，未核验远端指纹',
    'revoked': '存在已撤销的主机密钥，请核对',
}

SSH_HINT = ('GitHub SSH 使用真实主机名和标准 known_hosts，忽略自定义 SSH 配置。'
            '请用同一用户在可信终端对照官方指纹核查 ~/.ssh/known_hosts 或系统记录。'
            '不要关闭严格校验或盲目覆盖已有记录。本地匹配与 API 不依赖 SSH 主机记录。')


def known_hosts_paths():
    # mapped_ssh uses -F /dev/null, the real HostName and port 22.
    user = Path.home() / '.ssh'
    return (user / 'known_hosts', user / 'known_hosts2',
            Path('/etc/ssh/ssh_known_hosts'), Path('/etc/ssh/ssh_known_hosts2'))


def ssh_host_status(host):
    """Check local OpenSSH records, including hashed names. Never learn keys or connect."""
    state = 'not_found'
    present = False
    for path in known_hosts_paths():
        try:
            if not stat.S_ISREG(path.stat().st_mode):
                state = 'unreadable'
                continue
            with path.open('rb') as stream:
                # OpenSSH parses host patterns, key material and revocation markers.
                result = subprocess.run(
                    ['/usr/bin/ssh-keygen', '-F', host, '-l', '-f', '/dev/stdin'],
                    stdin=stream, capture_output=True, timeout=5, env={'LC_ALL': 'C'})
        except FileNotFoundError:
            continue
        except OSError as error:
            state = access_status(error)
            continue
        except subprocess.TimeoutExpired:
            state = 'timeout'
            continue
        if result.returncode == 1 and not result.stderr:
            continue
        if result.returncode:
            state = 'unavailable'
            continue
        for line in result.stdout.splitlines():
            if line.startswith(b'# Host ') and line.rstrip().endswith(b' REVOKED'):
                return 'revoked'
            if line and not line.startswith(b'#'):
                present = True
    return 'present' if present else state


def ssh_report_lines(report):
    hosts = report['github_ssh_hosts'] or {}
    for status, count in hosts.items():
        yield f'GitHub SSH 主机  {LABELS[status]}  {count} 项'


def encryption_status():
    try:
        vault.encrypt('probe', os.urandom(32))
    except FileNotFoundError:
        return 'not_found'
    except PermissionError:
        return 'permission_denied'
    except subprocess.TimeoutExpired:
        return 'timeout'
    except (ConfigError, OSError):
        return 'unavailable'
    return 'ok'


def credential_status(ref):
    try:
        vault.private_path(vault.STORE, directory=True)
        vault.private_path(vault.STORE / vault.credential_name(ref))
    except vault.StorageError as error:
        return error.status
    return 'ok'


def inspect_environment():
    doc = None
    try:
        doc = profiles.current()
    except profiles.MappingAccessError as error:
        mapping = error.status
    except ConfigError:
        mapping = 'invalid'
    else:
        mapping = 'ok' if len(doc) > 1 else 'empty'

    files = {ref: credential_status(ref) for ref in profiles.references(doc or {})}
    dependencies = {tool for key, provider in REGISTRY.items() if doc and key in doc
                    for tool in provider.dependencies}
    missing = sorted(tool for tool in dependencies if not shutil.which(tool))
    hosts = None
    if doc and 'github' in doc:
        hosts = dict(Counter(ssh_host_status(host.lower()) for host in doc['github']))
    crypto = encryption_status()
    ready = mapping == 'ok' and crypto == 'ok' and not missing and all(s == 'ok' for s in files.values())
    hints = []
    if mapping == 'invalid':
        hints.append('请核对本机映射格式和服务字段。')
    elif mapping == 'empty':
        hints.append('已读取映射，尚无可匹配的目标。')
    elif mapping != 'ok':
        hints.append('resolve 需要读取 profiles.json。映射不可见，无法判断目标是否登记。')
        hints.append('若已接入可信的 CredPort MCP，请优先用 resolve_target 查询本地映射。'
                     '等待审批或遭到拒绝时停止，勿改用其他命令绕过。')
    if any(s != 'ok' for s in files.values()):
        hints.append('使用凭据需要读取对应密文，请核对目录和文件权限。')
    if crypto != 'ok':
        hints.append('凭据加解密需要 systemd 256+、主机密钥和用户凭据服务。本地 resolve 不依赖加解密。')
    if missing:
        hints.append('请检查已配置服务的工具安装和 PATH。')
    if hosts and hosts.keys() - {'present'}:
        ready = False
        hints.append(SSH_HINT)
    if not ready:
        hints.append('请用同一用户在可信终端复查 credport agent doctor。若仅 Agent 失败，'
                     '请核对沙箱和运行环境，勿据此重新导入或录入凭据。')
    report = dict(schema=1, scope='current_process', ready=ready, mapping=mapping,
                  can_resolve=mapping == 'ok', systemd_creds=crypto,
                  credential_files=dict(Counter(files.values())) if mapping == 'ok' else None,
                  github_ssh_hosts=hosts, missing_tools=missing if doc is not None else None, hints=hints)
    return report, doc, files


def doctor(*, agent=False, as_json=False):
    report, doc, files = inspect_environment()
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print('当前进程的映射检查  ' + LABELS[report['mapping']])
        if not agent and doc is not None:
            print(profiles.summary(doc))
        for name in report['missing_tools'] or ():
            print('当前进程找不到工具', name)
        print('systemd-creds 随机数据加解密  ' + LABELS[report['systemd_creds']])
        for line in ssh_report_lines(report):
            print(line)
        if agent:
            for state, count in (report['credential_files'] or {}).items():
                print(f'凭据文件  {LABELS[state]}  {count} 项')
        else:
            for ref, state in files.items():
                print(f'凭据文件  {LABELS[state]}  {ref}')
        for hint in report['hints']:
            print(hint)
        print('仅检查当前进程的本地环境，未核验远端身份或权限。')
    return 0 if report['ready'] else 1
