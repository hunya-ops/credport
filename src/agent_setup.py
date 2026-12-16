"""Plan all changes before publishing a client configuration. No target or client permissions are granted."""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import sys

import agent_rules
import diagnostics
import installer
import mcp_access
import mcp_client
from runtime import ConfigError, VERSION


@dataclass(frozen=True)
class Change:
    path: Path
    before: bytes | None
    after: bytes | None
    mode: int = 0o600

    @property
    def needed(self):
        return self.before != self.after


def check_directory(path):
    if not path.is_absolute() or '..' in path.parts:
        raise ConfigError('请使用绝对目录路径，不要包含 ..。')
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise ConfigError(f'{parent} 是符号链接，请核对实际目录。')
    if path.exists():
        info = path.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ConfigError(f'请核对 {path}，需要当前用户拥有且其他用户不可写的目录。')


def file_change(path, before, after, default=0o600):
    mode = default
    if before is not None:
        mode = path.lstat().st_mode & 0o777
        if mode & 0o022:
            raise ConfigError(f'{path} 可由其他用户写入，请先核对权限。')
    return Change(path, before, after, mode)


def plan(client, data):
    codex = client == 'codex'
    rules = agent_rules.rule_directory(client)
    root = rules if codex else rules.parent
    program = Path.home() / '.local/bin/credport'
    directories = {program.parent, program.parent.parent, rules, root}
    if not codex:
        directories.add(root.parent)
    for directory in sorted(directories):
        check_directory(directory)
    previous = installer.existing(program)
    if previous is not None and (previous != data or not os.access(program, os.X_OK)):
        raise ConfigError(f'{program} 与当前程序不一致或无法执行。请先核对权限或用新版程序运行 upgrade。')
    changes = [file_change(program, previous, data, 0o755)]

    if codex:
        path, before, found = agent_rules.codex_file(rules, 'install')
        content = agent_rules.RULES
        config = root / 'config.toml'
        server = mcp_client.local_server()
    else:
        path, before, found = agent_rules.hub_file(rules)
        content = agent_rules.HUB_RULES
        config = root / 'mcp_config.json'
        archive = root / 'credport-mcp.pyz'
        server = mcp_client.hub_server(archive)

    after = agent_rules.installed_rules(before, found, content)
    changes.append(file_change(path, before, after))
    current = agent_rules.read(config)
    merged = mcp_client.merge(config, current, server, codex=codex)
    if not codex:
        old = installer.existing(archive)
        if old is not None and old != data:
            # Only advance an already registered, recognizable older CredPort copy.
            old_version = tuple(map(int, installer.archive_version(old).split('.')))
            if current != merged or old_version >= tuple(map(int, VERSION.split('.'))):
                raise ConfigError(f'{archive} 与本次构建不符，保留原文件。')
        changes.append(file_change(archive, old, data))
    # Hub watches this file. The program, rules and local handshake must be ready before it changes.
    changes.append(file_change(config, current, merged))
    return changes, server


def rollback(written):
    conflicts = []
    for change in reversed(written):
        try:
            if installer.existing(change.path) != change.after:
                conflicts.append(str(change.path))
            elif change.before is None:
                change.path.unlink()
            else:
                installer.publish(change.path, change.before, change.after, mode=change.mode)
        except (OSError, ConfigError):
            conflicts.append(str(change.path))
    if conflicts:
        raise ConfigError('操作中断，以下文件未能自动恢复，请核对：' + '、'.join(conflicts)) from None


def apply(changes, server, *, verify=False):
    written = []
    try:
        def publish(item):
            if item.needed:
                installer.publish(item.path, item.after, item.before, mode=item.mode)
                written.append(item)
            if installer.existing(item.path) != item.after:
                raise ConfigError(f'{item.path} 在接入过程中发生变化，请重新检查。')
        for item in changes[:-1]:
            publish(item)
        if verify:
            mcp_client.probe(server, verify=True)
        else:
            mcp_client.probe(server)
        publish(changes[-1])
    except (Exception, KeyboardInterrupt):
        rollback(written)
        raise


def revision(changes):
    digest = hashlib.sha256()
    for item in changes:
        for value in (os.fsencode(item.path), item.before, item.after, str(item.mode).encode()):
            digest.update(b'-' if value is None else hashlib.sha256(value).digest())
    return digest.hexdigest()


@contextmanager
def locked_directories(directories, *, create=False):
    with ExitStack() as locks:
        for directory in sorted(set(directories)):
            if create:
                directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
            locks.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield


def connect(client, data, *, preview=None):
    changes, _ = plan(client, data)
    with locked_directories((c.path.parent for c in changes), create=True):
        # Re-evaluate under the same directory locks used by install and agent install.
        changes, server = plan(client, data)
        if preview is not None and revision(changes) != preview:
            raise ConfigError('客户端配置已变更，请刷新后重新核对。')
        apply(changes, server)
    return client != 'codex' and changes[-2].needed and not changes[-1].needed


def check(server, service, target):
    if service not in mcp_access.SERVICES:
        raise ConfigError('请选择要查询的服务。')
    result = mcp_access.query(service, target, remote=False)
    mcp_client.probe(server, expected=result)
    return result


def report(client, tested=False):
    print('本机 MCP 握手通过，已发现 resolve_target。尚未检查客户端加载和审批状态。')
    print('目标查询  ' + ('本机实测通过' if tested else '尚未实测。运行 credport ui 选择授权并验证新会话。'))
    result, _, _ = diagnostics.inspect_environment()
    print('本地映射  ' + diagnostics.LABELS[result['mapping']])
    print('systemd 用户凭据服务  ' + diagnostics.LABELS[result['systemd_creds']])
    for line in diagnostics.ssh_report_lines(result):
        print(line)
    if diagnostics.SSH_HINT in result['hints']:
        print(diagnostics.SSH_HINT)
    try:
        policy = mcp_access.read_policy()
    except (ConfigError, OSError):
        print('当前进程无法检查目标授权，请在可信终端核对 credport mcp list。')
    else:
        print(f'当前进程可见的 MCP 目标授权数  {len(policy.grants)}，本地查询范围数  {len(policy.scopes)}')
        if not policy.grants and not policy.scopes:
            print('尚无可查询目标。请在管理页「客户端接入」选择查询范围，或用 mcp grant 或 grant-scope 授权。')
    if client != 'codex':
        print('Hub v4 常驻规则适用于所有项目。新建交互会话，首次查询仅审批 credport/resolve_target。')
    else:
        print('在 Codex 新建会话，查询已授权的目标并核对工具调用记录。')


def run(args):
    data = Path(sys.argv[0]).read_bytes()
    if installer.archive_version(data, verify=True) != VERSION:
        raise ConfigError('请用经过校验的 CredPort 单文件程序运行 setup。')
    changes, server = plan(args.client, data)
    for item in changes:
        action = '无需修改' if not item.needed else '将创建' if item.before is None else '将更新'
        print(f'{action}  {item.path}')
    if args.dry_run:
        rules = 'Codex v3 规则' if args.client == 'codex' else 'Hub v4 常驻规则（call_mcp_tool）'
        print(f'仅预览，未写入文件。接入会启用 {rules}和本地查询，不增加授权。')
        return 0
    if args.check:
        if any(item.needed for item in changes):
            raise ConfigError('接入尚未完成，本次检查未写入文件。请在可信终端运行 setup。')
        if args.target:
            check(server, args.service, args.target)
        else:
            mcp_client.probe(server)
    else:
        if connect(args.client, data):
            print('已更新 Hub 的 MCP 程序副本，请重新加载正在运行的服务。')
    report(args.client, bool(args.target))
    return 0
