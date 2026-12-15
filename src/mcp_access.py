"""Host-managed, exact target grants for CredPort MCP. No commands from clients."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

import cloudflare
import github
import http_service
import profiles
from providers import REGISTRY
from runtime import ConfigError
import vault


SERVICES = ('github', 'cloudflare', 'gitlab')
POLICY = profiles.BASE / 'mcp.json'


class Denied(ConfigError):
    pass


def normalize(service, value):
    if not isinstance(value, str) or not 0 < len(value) <= 512 or not value.isprintable():
        raise ConfigError('目标无效。')
    if service == 'github':
        repo = github.repository(value, {'github.com'}, {})
        if repo['repo'].lower().endswith('.git'):
            raise ConfigError('仓库名称请使用规范 URL，最多保留一个 .git 后缀。')
        return 'https://github.com/' + repo['full_name'].lower()
    if service == 'cloudflare':
        return profiles.hostname(value)
    if service == 'gitlab' and re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value):
        return value
    raise ConfigError('服务或目标无效。')


def lookup(service, target, user):
    if service == 'github':
        binding = github.resolve(target, user)
        if binding['host'] != 'github.com':
            raise ConfigError('MCP 仅支持 GitHub.com。')
        return binding
    if user is not None:
        raise ConfigError('仅 GitHub 支持 --user。')
    if service == 'cloudflare':
        return cloudflare.resolve(target)
    if service != 'gitlab':
        raise ConfigError('未知服务。')
    provider = REGISTRY['gitlab']
    values = profiles.current().get('gitlab', {}).get(target)
    if values is None:
        raise ConfigError('未登记该配置。')
    return dict(profile=target, token_ref=provider.reference(target, values), **values)


def fingerprint(binding):
    data = json.dumps(binding, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(data).hexdigest()


def grants():
    # A missing policy grants nothing. Never fall back to a workspace configuration.
    try:
        POLICY.lstat()
    except FileNotFoundError:
        return {}
    vault.private_path(profiles.BASE, directory=True)
    vault.private_path(POLICY)
    data = profiles.read_json(POLICY)
    if (not isinstance(data, dict) or data.keys() != {'version', 'grants'}
            or type(data['version']) is not int or data['version'] != 1
            or not isinstance(data['grants'], list)):
        raise ConfigError('MCP 授权文件格式错误。')
    entries = {}
    for entry in data['grants']:
        if not isinstance(entry, dict) or entry.keys() != {'service', 'target', 'user', 'binding', 'verify'}:
            raise ConfigError('MCP 授权字段错误。')
        service, target, user = entry['service'], entry['target'], entry['user']
        if (service not in SERVICES or normalize(service, target) != target
                or (user is not None and (service != 'github' or not isinstance(user, str) or not user))
                or not isinstance(entry['binding'], str) or not re.fullmatch('[a-f0-9]{64}', entry['binding'])
                or type(entry['verify']) is not bool or (service, target) in entries):
            raise ConfigError('MCP 授权目标无效或重复。')
        entries[service, target] = entry
    return entries


def save(entries):
    with tempfile.NamedTemporaryFile(dir=profiles.BASE, delete=False) as out:
        path = Path(out.name)
        try:
            out.write(json.dumps(dict(version=1, grants=list(entries.values())), indent=2).encode())
            out.flush()
            os.fsync(out.fileno())
            path.replace(POLICY)
        finally:
            path.unlink(missing_ok=True)


def manage(args):
    if args.mode == 'list':
        entries = grants()
        if not entries:
            print('未授权任何 MCP 目标。')
        for (service, target), grant in entries.items():
            print(service, target, grant['user'] or '', '本地匹配及远端只读核验' if grant['verify'] else '本地匹配')
        return
    service = args.service
    target = normalize(service, args.target)
    key = service, target
    with profiles.locked():
        entries = grants()
        if args.mode == 'revoke':
            if entries.pop(key, None) is None:
                raise ConfigError('该目标没有 MCP 授权。')
            save(entries)
            print('已撤销', service, target)
            return
        binding = lookup(service, target, args.user)
        entry = dict(service=service, target=target, user=binding.get('user'),
                     binding=fingerprint(binding), verify=args.verify)
        if key in entries and entries[key] != entry and not args.replace:
            raise ConfigError('已有授权与本次身份或权限不同，请核对后用 --replace 更新。')
        entries[key] = entry
        save(entries)
        print('已授权', service, target, entry['user'] or '', '本地匹配及远端只读核验' if args.verify else '本地匹配')


def verify(service, binding):
    # Only fixed, non-redirecting HTTPS GETs. Never return the upstream response.
    if service == 'github':
        token = vault.read_token('github/github.com/' + binding['user'])
        headers = {'Authorization': 'Bearer ' + token, 'User-Agent': 'CredPort'}
        identity = http_service.request_json('api.github.com', '/user', headers)
        if not isinstance(identity.get('login'), str) or identity['login'].lower() != binding['user'].lower():
            raise ConfigError('GitHub 身份不符。')
        result = http_service.request_json('api.github.com', '/repos/' + binding['full_name'], headers)
        if not isinstance(result.get('full_name'), str) or result['full_name'].lower() != binding['full_name'].lower():
            raise ConfigError('GitHub 仓库不符。')
    elif service == 'cloudflare':
        token = vault.read_token(binding['token_ref'])
        result = http_service.request_json('api.cloudflare.com', '/client/v4/zones/' + binding['zone_id'],
                                           {'Authorization': 'Bearer ' + token})
        zone = result.get('result')
        if (result.get('success') is not True or not isinstance(zone, dict)
                or zone.get('id') != binding['zone_id'] or zone.get('name') != binding['root_domain']
                or not isinstance(zone.get('account'), dict) or zone['account'].get('id') != binding['account_id']):
            raise ConfigError('Cloudflare Zone 或账户不符。')
    elif service == 'gitlab':
        http_service.call(REGISTRY['gitlab'].spec, 'project', binding, vault.read_token(binding['token_ref']))
    else:
        raise ConfigError('未知服务。')


def query(service, value, *, remote):
    try:
        target = normalize(service, value)
    except ConfigError:
        raise Denied('无效目标。') from None
    grant = grants().get((service, target))
    if grant is None or (remote and not grant['verify']):
        raise Denied('该目标或操作未获授权。')
    binding = lookup(service, target, grant['user'])
    if fingerprint(binding) != grant['binding']:
        raise Denied('目标绑定已经改变，请在可信终端复核。')
    fields = {'github': ('user', 'name', 'email'),
              'cloudflare': ('root_domain', 'zone_id'),
              'gitlab': ('profile', 'user_id', 'project_id')}
    if remote:
        verify(service, binding)
    return dict(service=service, target=target, verified=remote,
                **{field: binding[field] for field in fields[service]})
