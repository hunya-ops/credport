"""Host-managed MCP policy. Scopes apply only to offline identity resolution."""
from dataclasses import dataclass, field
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
        ssh = re.match(r'(?:ssh://)?git@([a-zA-Z0-9.-]+)[:/]', value)
        if ssh and ssh[1].lower() != 'github.com':
            # Accept a registered personal SSH alias only for its own GitHub.com owner.
            hosts, aliases = profiles.parse_accounts(profiles.current().get('github'))
            repo = github.repository(value, {'github.com'}, aliases)
            owner = hosts.get('github.com', {}).get(repo['owner'].lower())
            if not owner or owner['ssh_host'].lower() != ssh[1].lower():
                raise ConfigError('SSH 别名与仓库 owner 不匹配。')
        else:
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


def normalize_scope(service, value):
    if service == 'github' and isinstance(value, str) and re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9-]*', value):
        return value.lower()
    if service == 'cloudflare':
        return profiles.hostname(value)
    raise ConfigError('范围须为 GitHub.com 个人账号或 Cloudflare Zone。')


def scope_fingerprint(service, binding):
    # Only the repository or requested subdomain may vary within this binding.
    keys = (('host', 'user', 'ssh_host', 'name', 'email') if service == 'github'
            else ('root_domain', 'account_id', 'zone_id', 'token_ref'))
    return fingerprint({key: binding[key] for key in keys})


def registered_scope(service, name):
    if service == 'github':
        hosts, _ = profiles.parse_accounts(profiles.current().get('github'))
        account = hosts.get('github.com', {}).get(name)
        if account is None:
            raise ConfigError('请选择已登记的 GitHub.com 个人账号。')
        return dict(host='github.com', **account)
    zone = cloudflare.resolve(name)
    if zone['root_domain'] != name:
        raise ConfigError('请指定已登记的 Zone 根域。单个子域请用 mcp grant。')
    return zone


@dataclass
class Policy:
    grants: dict = field(default_factory=dict)
    scopes: dict = field(default_factory=dict)
    excluded: set = field(default_factory=set)

    def covering_scope(self, service, target):
        if service == 'github':
            owner = target.removeprefix('https://github.com/').partition('/')[0]
            if (service, owner) in self.scopes:
                return owner
        if service == 'cloudflare':
            return max((zone for kind, zone in self.scopes if kind == service
                        and (target == zone or target.endswith('.' + zone))), key=len, default=None)
        return None


def read_policy():
    # A missing policy grants nothing. Never fall back to a workspace configuration.
    try:
        POLICY.lstat()
    except FileNotFoundError:
        return Policy()
    vault.private_path(profiles.BASE, directory=True)
    vault.private_path(POLICY)
    data = profiles.read_json(POLICY)
    formats = {1: {'version', 'grants'}, 2: {'version', 'grants', 'scopes', 'excluded'}}
    if (not isinstance(data, dict) or type(data.get('version')) is not int
            or data.keys() != formats.get(data['version'])
            or any(not isinstance(data[k], list) for k in data if k != 'version')):
        raise ConfigError('MCP 授权文件格式错误。')
    policy = Policy()
    entries = policy.grants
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
    for item in data.get('scopes', []):
        if not isinstance(item, dict) or item.keys() != {'service', 'name', 'binding'}:
            raise ConfigError('MCP 范围字段错误。')
        service, name = item['service'], item['name']
        if (normalize_scope(service, name) != name or (service, name) in policy.scopes
                or not isinstance(item['binding'], str) or not re.fullmatch('[a-f0-9]{64}', item['binding'])):
            raise ConfigError('MCP 范围无效或重复。')
        policy.scopes[service, name] = item['binding']
    for item in data.get('excluded', []):
        if not isinstance(item, dict) or item.keys() != {'service', 'target'}:
            raise ConfigError('MCP 排除项字段错误。')
        service, target = item['service'], item['target']
        if (service not in ('github', 'cloudflare') or normalize(service, target) != target
                or (service, target) in entries or (service, target) in policy.excluded):
            raise ConfigError('MCP 排除项无效或重复。')
        policy.excluded.add((service, target))
    return policy


def save(policy):
    data = dict(version=1, grants=list(policy.grants.values()))
    if policy.scopes or policy.excluded:
        data.update(version=2,
                    scopes=[dict(service=s, name=n, binding=b) for (s, n), b in policy.scopes.items()],
                    excluded=[dict(service=s, target=t) for s, t in sorted(policy.excluded)])
    with tempfile.NamedTemporaryFile(dir=profiles.BASE, delete=False) as out:
        path = Path(out.name)
        try:
            out.write(json.dumps(data, indent=2).encode())
            out.flush()
            os.fsync(out.fileno())
            path.replace(POLICY)
        finally:
            path.unlink(missing_ok=True)


def change_scope(policy, service, name, *, adding, replace=False):
    key = service, name
    if adding:
        digest = scope_fingerprint(service, registered_scope(service, name))
        if key in policy.scopes and policy.scopes[key] != digest and not replace:
            raise ConfigError('范围绑定已改变。核对后用 --replace 更新。')
        policy.scopes[key] = digest
    elif policy.scopes.pop(key, None) is None:
        raise ConfigError('该范围没有授权。')


def change_target(policy, service, target, *, adding, user=None, verify=False, replace=False):
    key = service, target
    if not adding:
        removed = policy.grants.pop(key, None)
        if policy.covering_scope(service, target) and key not in policy.excluded:
            # Revoking an exact grant must not silently reopen it via a broader scope.
            policy.excluded.add(key)
        elif removed is None:
            raise ConfigError('该目标没有 MCP 授权。')
        return
    binding = lookup(service, target, user)
    entry = dict(service=service, target=target, user=binding.get('user'),
                 binding=fingerprint(binding), verify=verify)
    if key in policy.grants and policy.grants[key] != entry and not replace:
        raise ConfigError('已有授权与本次身份或权限不同，请核对后用 --replace 更新。')
    policy.grants[key] = entry
    policy.excluded.discard(key)
    return entry


def manage_scopes(args):
    keys = [(service, normalize_scope(service, value)) for service in ('github', 'cloudflare')
            for value in (getattr(args, service) or [])]
    if not keys or len(keys) != len(set(keys)):
        raise ConfigError('请指定不重复的 --github 账号或 --cloudflare Zone。')
    adding = args.mode == 'grant-scope'
    with profiles.locked():
        policy = read_policy()
        for service, name in keys:
            change_scope(policy, service, name, adding=adding, replace=adding and args.replace)
        if not args.dry_run:
            save(policy)
    for service, name in keys:
        print('预览' if args.dry_run else '已保存', '允许本地匹配' if adding else '撤销范围', service, name)


def manage(args):
    if args.mode in ('grant-scope', 'revoke-scope'):
        return manage_scopes(args)
    if args.mode == 'list':
        policy = read_policy()
        if not policy.grants and not policy.scopes:
            print('未授权任何 MCP 目标。')
        for service, name in policy.scopes:
            print(service, name, '账号下的仓库' if service == 'github' else 'Zone 及匹配的子域', '仅本地匹配')
        for (service, target), grant in policy.grants.items():
            print(service, target, grant['user'] or '', '本地匹配及远端只读核验' if grant['verify'] else '本地匹配')
        for service, target in sorted(policy.excluded):
            print('排除', service, target)
        return
    service = args.service
    target = normalize(service, args.target)
    with profiles.locked():
        policy = read_policy()
        if args.mode == 'revoke':
            change_target(policy, service, target, adding=False)
            save(policy)
            print('已撤销', service, target)
            return
        entry = change_target(policy, service, target, adding=True, user=args.user,
                              verify=args.verify, replace=args.replace)
        save(policy)
        print('已授权', service, target, entry['user'] or '', '本地匹配及远端只读核验' if args.verify else '本地匹配')


def verified_headers(service, binding):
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
        headers = {'Authorization': 'Bearer ' + token}
        result = http_service.request_json('api.cloudflare.com', '/client/v4/zones/' + binding['zone_id'], headers)
        zone = result.get('result')
        if (result.get('success') is not True or not isinstance(zone, dict)
                or zone.get('id') != binding['zone_id'] or zone.get('name') != binding['root_domain']
                or not isinstance(zone.get('account'), dict) or zone['account'].get('id') != binding['account_id']):
            raise ConfigError('Cloudflare Zone 或账户不符。')
    else:
        raise ConfigError('未知服务。')
    return token, headers


def verify(service, binding):
    if service == 'gitlab':
        http_service.call(REGISTRY['gitlab'].spec, 'project', binding, vault.read_token(binding['token_ref']))
    else:
        verified_headers(service, binding)


def query(service, value, *, remote):
    try:
        target = normalize(service, value)
    except ConfigError:
        raise Denied('无效目标。') from None
    policy = read_policy()
    key = service, target
    grant = policy.grants.get(key)
    if remote and (grant is None or not grant['verify']):
        raise Denied('该目标或操作未获授权。')
    if grant is not None:
        binding = lookup(service, target, grant['user'])
        if fingerprint(binding) != grant['binding']:
            raise Denied('目标绑定已经改变，请在可信终端复核。')
    else:
        scope = policy.covering_scope(service, target)
        if scope is None or key in policy.excluded:
            raise Denied('该目标或操作未获授权。')
        binding = lookup(service, target, None)
        if service == 'cloudflare' and binding['root_domain'] != scope:
            raise Denied('该目标不匹配已授权的 Zone。')
        if scope_fingerprint(service, binding) != policy.scopes[service, scope]:
            raise Denied('范围绑定已经改变，请在可信终端复核。')
    if remote:
        verify(service, binding)
    return public_result(service, target, binding, remote)


def public_result(service, target, binding, remote):
    fields = {'github': ('user', 'name', 'email'),
              'cloudflare': ('root_domain', 'zone_id'),
              'gitlab': ('profile', 'user_id', 'project_id')}
    return dict(service=service, target=target, verified=remote,
                **{field: binding[field] for field in fields[service]})
