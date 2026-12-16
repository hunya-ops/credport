"""Install a trusted local zipapp without executing the previously installed file."""
import fcntl
import io
import os
from pathlib import Path
import re
import stat
import tempfile
from zipfile import BadZipFile, ZipFile
import zlib

from providers import ALIASES
from runtime import ConfigError, VERSION


def archive_version(data, *, verify=False):
    # This identifies our package format. Trust in the new build comes from its source.
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            required = {'__main__.py', 'providers.py', 'profiles.py', 'vault.py', 'runtime.py'}
            if required.issubset(archive.namelist()) and data.startswith(b'#!/usr/bin/python3 -I\n'):
                match = re.fullmatch(rb'CredPort ([0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9})', archive.comment)
                if match:
                    if verify and archive.testzip() is not None:
                        raise ConfigError('新程序包校验失败，未覆盖文件。')
                    return match[1].decode('ascii')
                # The first release predates the archive comment.
                if not archive.comment and archive.getinfo('__main__.py').file_size < 65536:
                    if b"version='credport 0.1.0'" in archive.read('__main__.py'):
                        return '0.1.0'
    except ConfigError:
        raise
    except (BadZipFile, EOFError, RuntimeError, ValueError, zlib.error):
        if verify:
            raise ConfigError('新程序包校验失败，未覆盖文件。') from None
    raise ConfigError('无法识别 CredPort 程序包，未覆盖文件。')


def existing(target):
    try:
        info = target.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
        raise ConfigError(f'{target} 必须是当前用户拥有的独立普通文件，未覆盖。')
    return target.read_bytes()


def publish(target, data, previous, *, mode=0o755):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
            if previous is None:
                os.link(temporary, target)
            else:
                if existing(target) != previous:
                    raise ConfigError('安装目标已变更，未覆盖。请重新检查。')
                temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def install(source, *, upgrade=False, aliases=False, dry_run=False):
    directory = Path.home() / '.local/bin'
    target = directory / 'credport'
    data = source.read_bytes()
    if archive_version(data, verify=True) != VERSION:
        raise ConfigError('程序包版本与运行版本不符，请重新构建。')
    if upgrade and not directory.is_dir():
        raise ConfigError('尚未安装 CredPort，请先运行 install。')
    if not upgrade:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        previous = existing(target)
        if upgrade and previous is None:
            raise ConfigError('尚未安装 CredPort，请先运行 install。')
        if previous is not None and previous != data:
            old = archive_version(previous)
            if not upgrade:
                raise ConfigError(f'已安装 CredPort {old}，未覆盖。请用新程序运行 start --upgrade 或 upgrade。')
            if tuple(map(int, old.split('.'))) > tuple(map(int, VERSION.split('.'))):
                raise ConfigError(f'已安装版本 {old} 高于 {VERSION}，已停止降级。')
            print(f'{target}  {old} → {VERSION}')
        elif previous == data:
            print(f'{target} 已是当前构建 {VERSION}。')

        links = []
        if aliases:
            for name in ALIASES:
                link = directory / name
                if not os.path.lexists(link):
                    links.append(link)
                elif not (link.is_symlink() and os.readlink(link) == 'credport'):
                    raise ConfigError(f'{link} 已存在。去掉 --aliases 可保留原命令。')
        if dry_run:
            for link in links:
                print(f'将创建 {link}')
            print('预览完成，未写入文件。')
            return
        if previous != data:
            publish(target, data, previous)
            print(f'已安装 CredPort {VERSION} 到 {target}。')
        for link in links:
            link.symlink_to('credport')
    finally:
        os.close(fd)
