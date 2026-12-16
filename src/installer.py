"""Install a trusted local zipapp without executing the previously installed file."""
from contextlib import ExitStack
import io
from pathlib import Path
import re
import sys
from zipfile import BadZipFile, ZipFile
import zlib

import files
import profiles
import vault
from runtime import ConfigError, VERSION


def archive_version(data, *, verify=False):
    # This identifies our package format. Trust in the new build comes from its source.
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            required = {'__main__.py', 'providers.py', 'profiles.py', 'vault.py', 'runtime.py'}
            if required.issubset(archive.namelist()) and data.startswith(b'#!/usr/bin/python3 -I\n'):
                match = re.fullmatch(rb'CredPort ([0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}(?:-dev)?)', archive.comment)
                if match:
                    if verify and archive.testzip() is not None:
                        raise ConfigError('新程序包校验失败，未覆盖文件。')
                    return match[1].decode('ascii')
    except ConfigError:
        raise
    except (BadZipFile, EOFError, RuntimeError, ValueError, zlib.error):
        if verify:
            raise ConfigError('新程序包校验失败，未覆盖文件。') from None
    raise ConfigError('无法识别 CredPort 程序包，未覆盖文件。')


def program():
    directory = Path.home() / '.local/bin'
    files.check_directory(directory.parent)
    files.check_directory(directory)
    return directory / 'credport'


def newer(version):
    def order(value):
        return (*map(int, value.removesuffix('-dev').split('.')), not value.endswith('-dev'))
    return order(version) > order(VERSION)


def install(source, *, upgrade=False, dry_run=False):
    target = program()
    directory = target.parent
    data = source.read_bytes()
    if archive_version(data, verify=True) != VERSION:
        raise ConfigError('程序包版本与运行版本不符，请重新构建。')
    if upgrade and not directory.is_dir():
        raise ConfigError('尚未安装 CredPort，请先运行 install。')
    if not upgrade:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with files.locked(directory):
        previous = files.existing(target)
        if upgrade and previous is None:
            raise ConfigError('尚未安装 CredPort，请先运行 install。')
        if previous is not None and previous != data:
            old = archive_version(previous)
            if not upgrade:
                raise ConfigError(f'已安装 CredPort {old}，未覆盖。请用新程序运行 upgrade。')
            if newer(old):
                raise ConfigError(f'已安装版本 {old} 高于 {VERSION}，已停止降级。')
            print(f'{target}  {old} → {VERSION}')
        elif previous == data:
            print(f'{target} 已是当前构建 {VERSION}。')

        if dry_run:
            print('预览完成，未写入文件。')
        elif previous != data:
            files.publish(target, data, previous, mode=0o755)
            print(f'已安装 CredPort {VERSION} 到 {target}。')


def removal(target, purge):
    changes = []
    if purge:
        files.check_directory(profiles.BASE.parent)
        files.check_directory(profiles.BASE)
        files.check_directory(vault.STORE)
        paths = [profiles.CONFIG]
        if vault.STORE.is_dir():
            paths.extend(path for path in sorted(vault.STORE.iterdir())
                         if re.fullmatch(r'[0-9a-f]{64}\.cred', path.name))
        for path in paths:
            before = files.existing(path)
            if before is not None:
                vault.private_path(path)
                changes.append(files.Change(path, before, None))
    data = files.existing(target)
    if data is not None:
        if newer(archive_version(data, verify=True)):
            raise ConfigError('已安装的版本更高，请使用新版程序卸载。')
        changes.append(files.Change(target, data, None))
    return changes


def uninstall(*, purge=False, dry_run=False):
    target = program()
    changes = removal(target, purge)
    if not changes:
        print('没有需要卸载的文件。')
        return
    if any(item.path == target for item in changes):
        print(f'将移除 {target}')
    if purge:
        count = sum(item.path.parent == vault.STORE for item in changes)
        print(f'将清除本机映射和 {count} 份密文。')
    else:
        print('保留本机映射和加密凭据。')
    if dry_run:
        return
    if purge:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ConfigError('清除数据需要在交互终端确认。')
        try:
            if input('删除后无法恢复，输入 PURGE 确认卸载并清除数据：') != 'PURGE':
                raise ConfigError('已取消卸载。')
        except EOFError:
            raise ConfigError('已取消卸载。') from None
    with ExitStack() as locks:
        if target.parent.is_dir():
            locks.enter_context(files.locked(target.parent))
        if purge and profiles.BASE.is_dir():
            locks.enter_context(profiles.locked())
        if removal(program(), purge) != changes:
            raise ConfigError('卸载范围已变更，请重新核对。')
        files.apply(changes)
    print('卸载完成。')
