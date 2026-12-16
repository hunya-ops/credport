"""Strict routing tables and the portable, non-secret format."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from runtime import ConfigError, access_status, unique_object
import providers


BASE = Path.home() / '.config/credport'
CONFIG = BASE / 'profiles.json'


class MappingAccessError(ConfigError):
    def __init__(self, error):
        self.status = access_status(error)
        reason = {'not_found': '当前进程未找到', 'permission_denied': '当前进程没有权限读取',
                  'unreadable': '当前进程无法读取'}[self.status]
        super().__init__(f'{reason}映射文件 {CONFIG}。沙箱可能限制访问，无法判断目标是否登记。'
                         '请用同一用户在可信终端复查 credport agent doctor，勿据此重新导入或录入凭据。')


def parse_accounts(data):
    if not isinstance(data, dict) or not data:
        raise ConfigError('账号映射必须是非空的“主机 → 账号 → 配置”对象。')
    hosts, aliases = {}, {}
    for host, users in data.items():
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]*', host):
            raise ConfigError('GitHub 主机名称无效。')
        host = host.lower()
        if host in hosts or not isinstance(users, dict) or not users:
            raise ConfigError('GitHub 主机重复或账号列表为空。')
        hosts[host] = {}
        for user, entry in users.items():
            if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9-]*', user):
                raise ConfigError('GitHub 账号名称无效。')
            if user.lower() in hosts[host]:
                raise ConfigError('同一主机的账号重复。')
            if not isinstance(entry, dict) or set(entry) != {'ssh_host', 'name', 'email'}:
                raise ConfigError('账号配置只能包含 ssh_host、name、email。')
            alias, name, email = (entry[field] for field in ('ssh_host', 'name', 'email'))
            if not isinstance(alias, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]*', alias):
                raise ConfigError('ssh_host 必须是有效的 SSH Host 名称。')
            if not isinstance(name, str) or not name.strip() or not name.isprintable() or any(c in name for c in '<>\r\n\0'):
                raise ConfigError('提交姓名为空或含不允许的字符。')
            if not isinstance(email, str) or not email.isprintable() or not re.fullmatch(r'[^\s<>@]+@[^\s<>@]+', email):
                raise ConfigError('提交邮箱无效。')
            alias = alias.lower()
            if alias in aliases:
                raise ConfigError('同一 SSH Host 只能分配给一个账号。')
            aliases[alias] = host
            hosts[host][user.lower()] = {'user': user, **entry}
    for alias, host in aliases.items():
        if alias in hosts and alias != host:
            raise ConfigError('SSH Host 与 GitHub 主机配置冲突。')
    return hosts, aliases


def hostname(value):
    if not isinstance(value, str):
        raise ConfigError("域名必须是字符串。")
    value = value.strip().rstrip(".").lower()
    try:
        value = value.encode("idna").decode("ascii")
    except UnicodeError:
        raise ConfigError("域名格式无效。") from None
    labels = value.split(".")
    if (
        len(value) > 253
        or len(labels) < 2
        or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
    ):
        raise ConfigError("请提供完整域名，例如 app.example.com，不要包含协议、端口或路径。")
    if value == "workers.dev" or value.endswith(".workers.dev"):
        raise ConfigError("请使用项目自有域名。")
    return value


def parse_domains(data):
    if not isinstance(data, dict) or not data:
        raise ConfigError("全局配置必须是以 token_ref 为 key 的非空凭据分组对象。")
    entries = {}
    for ref, group in data.items():
        if not isinstance(group, dict) or set(group) != {"account_id", "zones"}:
            raise ConfigError("每个凭据分组只能包含 account_id 和 zones。")
        account_id = group["account_id"]
        if not isinstance(account_id, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", account_id):
            raise ConfigError("account_id 必须是 32 位十六进制字符串。")
        if not re.fullmatch(r"cloudflare/account/" + account_id + r"/[a-zA-Z0-9_-][a-zA-Z0-9._-]*", ref):
            raise ConfigError("凭据引用须为 cloudflare/account/<对应 account_id>/<用途>。")
        zones = group["zones"]
        if not isinstance(zones, dict) or not zones:
            raise ConfigError("zones 必须是以域名为 key、zone_id 为值的非空对象。")
        for value, zone_id in zones.items():
            root = hostname(value)
            if not isinstance(zone_id, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", zone_id):
                raise ConfigError("zone_id 必须是 32 位十六进制字符串。")
            if root in entries:
                raise ConfigError("全局配置存在重复的规范化域名，请明确其唯一凭据和 Zone。")
            entries[root] = {"account_id": account_id, "zone_id": zone_id, "token_ref": ref}
    return entries


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_object)
    except OSError as error:
        if path == CONFIG:
            raise MappingAccessError(error) from None
        raise ConfigError(f'无法读取 {path}，请核对文件路径和读取权限。') from None
    except ConfigError:
        raise
    except (ValueError, RecursionError):
        raise ConfigError(f'{path} 不是有效的 UTF-8 JSON。') from None


def validate(doc):
    if (not isinstance(doc, dict) or type(doc.get('version')) is not int or doc['version'] != 1
            or set(doc) - {'version'} - providers.REGISTRY.keys()):
        raise ConfigError('映射须包含 version 1，且只能使用已注册服务。请运行 credport providers list。')
    for service, provider in providers.REGISTRY.items():
        if service in doc:
            provider.validate(doc[service])
    references(doc)
    return doc


def legacy():
    root = Path.home() / '.config'
    doc = {'version': 1}
    for key, provider in providers.REGISTRY.items():
        if not provider.legacy:
            continue
        path = root / provider.legacy
        if path.exists() or path.is_symlink():
            doc[key] = read_json(path)
    if len(doc) == 1:
        raise ConfigError('没有找到可导入的旧版映射。')
    return validate(doc)


def current():
    return validate(read_json(CONFIG))


def references(doc):
    refs = {}
    for item in providers.records(doc):
        for kind, ref in item['refs'].items():
            if ref in refs:
                raise ConfigError('凭据引用重复，请核对服务配置。')
            refs[ref] = kind
    return refs


def credential_kind(doc, ref):
    kind = references(doc).get(ref)
    if not kind:
        raise ConfigError('该引用未登记，请先检查映射。')
    return kind


@contextmanager
def locked():
    from vault import private_path
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_path(BASE, directory=True)
    descriptor = os.open(BASE, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def summary(doc):
    counts = [provider.summary(doc.get(key, {})) for key, provider in providers.REGISTRY.items()]
    counts.append(f'凭据引用 {len(references(doc))}')
    return '，'.join(counts) + '。'


def serialize(doc):
    return (json.dumps(validate(doc), ensure_ascii=False, indent=2) + '\n').encode()


def write(doc, path, replace=False):
    data = serialize(doc)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            if replace:
                temporary.replace(path)
            else:
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    raise ConfigError(f'{path} 已存在，未覆盖。') from None
        finally:
            temporary.unlink(missing_ok=True)
