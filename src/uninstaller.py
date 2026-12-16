"""Remove this user's managed installation. Never execute a file being removed."""
from contextlib import ExitStack
from dataclasses import dataclass, field
import errno
import os
from pathlib import Path
import re
import sys

import agent_rules
import agent_setup
import installer
import mcp_access
import mcp_client
import profiles
from providers import ALIASES
from runtime import ConfigError, VERSION
import vault


@dataclass
class Plan:
    changes: list[agent_setup.Change] = field(default_factory=list)
    links: list[Path] = field(default_factory=list)
    data_dirs: list[Path] = field(default_factory=list)

    def remove_file(self, path, *, program=False):
        before = installer.existing(path)
        if before is None:
            return
        if program:
            try:
                version = installer.archive_version(before, verify=True)
            except ConfigError:
                raise ConfigError(f'{path} 无法确认为完整的 CredPort 程序，已保留。') from None
            if tuple(map(int, version.split('.'))) > tuple(map(int, VERSION.split('.'))):
                raise ConfigError(f'{path} 版本更高，请使用新版 CredPort 卸载。')
        self.changes.append(agent_setup.file_change(path, before, None))

    def remove_data(self):
        for directory in (profiles.BASE.parent, profiles.BASE, vault.STORE):
            agent_setup.check_directory(directory)
        self.remove_file(profiles.CONFIG)
        self.remove_file(mcp_access.POLICY)
        # Include orphaned ciphertext after a mapping change. Never recurse into
        # user files, backups, or symlinks, and never ask systemd to decrypt.
        if vault.STORE.is_dir():
            for path in sorted(vault.STORE.iterdir()):
                if re.fullmatch(r'[0-9a-f]{64}\.cred', path.name):
                    self.remove_file(path)
        removed = {item.path for item in self.changes if item.after is None}
        for directory in (vault.STORE, profiles.BASE):
            if directory.is_dir() and all(path in removed for path in directory.iterdir()):
                self.data_dirs.append(directory)
                removed.add(directory)

    def describe(self):
        credentials = 0
        for item in self.changes:
            if item.path.parent == vault.STORE:
                credentials += 1
                continue
            action = '将删除' if item.after is None else '将移除 CredPort 配置'
            print(f'{action}  {item.path}')
        for path in self.links:
            print(f'将移除命令链接  {path}')
        if credentials:
            print(f'将删除 {credentials} 份加密凭据  {vault.STORE}')
        for directory in self.data_dirs:
            print(f'将移除清空后的目录  {directory}')


def managed_link(path):
    return path.is_symlink() and path.lstat().st_uid == os.geteuid() and os.readlink(path) == 'credport'


def plan(purge):
    result = Plan()
    program = Path.home() / '.local/bin/credport'
    codex = agent_rules.rule_directory('codex')
    rules = agent_rules.rule_directory('antigravity')
    hub = rules.parent
    archive = hub / 'credport-mcp.pyz'
    for directory in (program.parent.parent, program.parent, codex, hub.parent, hub, rules):
        agent_setup.check_directory(directory)

    for path, is_codex in ((codex / 'config.toml', True), (hub / 'mcp_config.json', False)):
        before = agent_rules.read(path)
        after = mcp_client.remove(path, before, codex=is_codex, archive=archive)
        if before != after:
            result.changes.append(agent_setup.file_change(path, before, after))
    path, before, block = agent_rules.codex_file(codex, 'uninstall')
    if block:
        after = agent_rules.removed_rules(before, block)
        result.changes.append(agent_setup.file_change(path, before, after))
    path, before, block = agent_rules.hub_file(rules)
    if block:
        result.changes.append(agent_setup.file_change(path, before, None))
    result.remove_file(archive, program=True)
    if purge:
        result.remove_data()
    result.links = [program.parent / name for name in ALIASES if managed_link(program.parent / name)]
    # Remove the installed command last so a failed uninstall can be retried.
    result.remove_file(program, program=True)
    return result


def apply(planned):
    with ExitStack() as undo:
        written = []
        undo.callback(agent_setup.rollback, written)
        for path in planned.links:
            if not managed_link(path):
                raise ConfigError(f'{path} 已变更，请重新检查。')
            path.unlink()
            undo.callback(path.symlink_to, 'credport')
        for item in planned.changes:
            if item.after is None:
                if installer.existing(item.path) != item.before:
                    raise ConfigError(f'{item.path} 已变更，请重新检查。')
                item.path.unlink()
            else:
                installer.publish(item.path, item.after, item.before, mode=item.mode)
            written.append(item)
        undo.pop_all()
    for directory in planned.data_dirs:
        try:
            directory.rmdir()
        except OSError as error:
            if error.errno == errno.ENOTEMPTY:
                print(f'目录中还有其他文件，已保留  {directory}')
            else:
                print(f'未能移除目录，请核对  {directory}', file=sys.stderr)


def confirm_purge():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ConfigError('清除数据需要在交互终端确认，未做更改。')
    try:
        answer = input('映射、MCP 授权和加密凭据删除后无法恢复。输入 PURGE 确认卸载并清除数据，其他输入取消：')
    except EOFError:
        answer = ''
    if answer != 'PURGE':
        raise ConfigError('已取消卸载，未做更改。')


def run(*, purge, dry_run):
    planned = plan(purge)
    planned.describe()
    if not purge:
        print(f'保留映射、MCP 授权和加密凭据  {profiles.BASE}')
    elif profiles.BASE.is_dir() and profiles.BASE not in planned.data_dirs:
        print(f'目录中还有其他文件，将保留  {profiles.BASE}')
    if not (planned.changes or planned.links or planned.data_dirs):
        print('当前用户没有需要卸载的内容。')
        return
    if dry_run:
        print('仅预览，未写入文件。')
        return
    if purge:
        confirm_purge()

    directories = {item.path.parent for item in planned.changes}
    directories.update(path.parent for path in planned.links)
    directories.update(planned.data_dirs)
    if purge and profiles.BASE.is_dir():
        directories.add(profiles.BASE)
    with agent_setup.locked_directories(directories):
        if plan(purge) != planned:
            raise ConfigError('卸载范围或文件已变更，请重新检查。')
        apply(planned)
    print('卸载完成。请重启已接入的客户端，并核对客户端内的工具审批。')
