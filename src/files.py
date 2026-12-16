"""Atomic publication of user-owned files. Never follow links at the destination."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import stat
import tempfile

from runtime import ConfigError


@contextmanager
def locked(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def check_directory(path):
    if not path.is_absolute() or '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ConfigError(f'请核对实际目录 {path}，不能使用符号链接。')
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ConfigError(f'{path} 须由当前用户拥有且其他用户不可写。')


def check_file(target):
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
        raise ConfigError(f'{target} 必须是当前用户拥有的独立普通文件。')
    if info.st_mode & 0o022:
        raise ConfigError(f'{target} 可由其他用户写入，请核对权限。')


def existing(target):
    try:
        check_file(target)
    except FileNotFoundError:
        return None
    return target.read_bytes()


def publish(target, data, previous=None, *, mode=0o600):
    if data is None:
        if previous is None or existing(target) != previous:
            raise ConfigError('文件已变更，取消删除。')
        target.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
            if previous is None:
                try:
                    os.link(temporary, target)
                except FileExistsError:
                    raise ConfigError(f'{target} 已存在，未覆盖。') from None
            else:
                if existing(target) != previous:
                    raise ConfigError('文件已变更，取消覆盖。')
                temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class Change:
    path: Path
    before: bytes | None
    after: bytes | None


def apply(changes):
    """Caller holds the directory lock. Never undo another writer's edits."""
    written = []
    try:
        for change in changes:
            if change.before != change.after:
                publish(change.path, change.after, change.before)
                written.append(change)
            if existing(change.path) != change.after:
                raise ConfigError('操作期间文件已变化。')
    except (Exception, KeyboardInterrupt):
        conflicts = []
        for change in reversed(written):
            try:
                publish(change.path, change.before, change.after)
            except (OSError, ConfigError):
                conflicts.append(str(change.path))
        if conflicts:
            raise ConfigError('无法自动恢复以下文件，请核对：' + '、'.join(conflicts)) from None
        raise
