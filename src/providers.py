"""Built-in services. Only this program defines commands, fields and credential types."""
import argparse
from copy import deepcopy
from pathlib import Path
import re

import http_service
from runtime import ConfigError


def field(label, hint, *, fixed=False, default='', multiline=False):
    return dict(label=label, hint=hint, fixed=fixed, default=default, multiline=multiline)


def operation(help, example, *, network, may_write, subprocess, arguments=()):
    if not may_write:
        arguments = (*arguments, dict(name='--json', action='store_true', help='失败时也以 JSON 输出错误'))
    return dict(help=help, example=example, network=network, may_write=may_write,
                subprocess=subprocess, arguments=arguments)


def api_arguments(path_hint):
    return (
        dict(name='method', choices=['GET', 'POST', 'PUT', 'PATCH', 'DELETE']),
        dict(name='path', help=path_hint),
        dict(name='--data-file', help='JSON 请求体文件'),
    )


COMMAND = (dict(name='command', nargs=argparse.REMAINDER, help='在 -- 后提供命令和参数'),)


class GitHub:
    id = 'github'
    title = 'GitHub'
    badge = 'GH'
    dependencies = ('git', 'gh', '/usr/bin/ssh', '/usr/bin/ssh-agent', '/usr/bin/ssh-add', '/usr/bin/ssh-keygen')
    example = {'github.com': {'alice': dict(ssh_host='github-alice', name='Alice Example',
                                             email='alice@example.com')}}
    fields = {
        'host': field('主机', 'github.com', fixed=True, default='github.com'),
        'user': field('账号', 'alice', fixed=True),
        'ssh_host': field('SSH 别名', 'github-alice'),
        'name': field('提交姓名', 'Alice'),
        'email': field('提交邮箱', 'alice@example.com'),
    }
    credentials = {'token': 'API Token', 'ssh_private_key': 'SSH 私钥'}
    target = (
        dict(name='--repo', required=True, help='目标仓库完整 HTTPS 或 SSH URL'),
        dict(name='--user', help='组织仓库或指定账号时显式传入已登记账号'),
    )
    operations = {
        'resolve': operation('只查本地仓库映射', '--repo https://github.com/alice/site',
                             network=False, may_write=False, subprocess=False),
        'check': operation('核验 Git、API 和 SSH 身份', '--repo https://github.com/alice/site',
                           network=True, may_write=False, subprocess=True,
                           arguments=(dict(name='--account-only', action='store_true', help='跳过目标仓库核验'),
                                      dict(name='--only', choices=['api', 'ssh'], help='仅核验 API 或 SSH 身份，SSH 不检查仓库'))),
        'api': operation('访问目标仓库 API 或 GET /user',
                         "--repo https://github.com/alice/site GET 'repos/{owner}/{repo}'",
                         network=True, may_write=True, subprocess=True,
                         arguments=api_arguments('支持 {owner}、{repo} 占位符')),
        'git': operation('按映射运行 Git，远程操作须紧跟远端名',
                         '--repo https://github.com/alice/site -- git status',
                         network=True, may_write=True, subprocess=True, arguments=COMMAND),
        'run': operation('在固定仓库中运行受支持的 gh 子命令',
                         '--repo https://github.com/alice/site -- gh pr list',
                         network=True, may_write=True, subprocess=True, arguments=COMMAND),
    }
    limits = ('组织仓库须在每条命令上指定 --user，身份不明确时停止。',
              'Git 远程操作使用 SSH。API、gh 和 SSH 的身份分别核验。')

    @staticmethod
    def execute(args):
        import github
        return github.execute(args)

    @staticmethod
    def verify(row, kind, target):
        import github
        profile = dict(row['values'], host=row['values']['host'].lower())
        if target:
            if kind != 'token':
                raise ConfigError('SSH 只核验账号。')
            matched = github.resolve(target, profile['user'])
            if matched['host'] != profile['host']:
                raise ConfigError('仓库主机与账号不符。')
            profile = matched
        github.check(profile, 'api' if kind == 'token' else 'ssh', account_only=not target)

    @staticmethod
    def validate(groups):
        from profiles import parse_accounts
        parse_accounts(groups)

    @staticmethod
    def summary(groups):
        return f'GitHub 账号 {sum(map(len, groups.values()))}'

    @staticmethod
    def entries(groups):
        for host, users in groups.items():
            for user, entry in users.items():
                key = f'{host.lower()}/{user}'
                yield dict(key=key, title=user, detail=entry['email'],
                           values=dict(host=host, user=user, **entry),
                           refs={'token': 'github/' + key, 'ssh_private_key': 'ssh/' + key})

    @staticmethod
    def save(groups, values, current):
        host, user = values['host'], values['user']
        if not current and user in groups.get(host, {}):
            raise ConfigError('该账号已存在。')
        groups.setdefault(host, {})[user] = {k: values[k] for k in ('ssh_host', 'name', 'email')}

    @staticmethod
    def remove(groups, values):
        host = values['host']
        del groups[host][values['user']]
        if not groups[host]:
            del groups[host]


class Cloudflare:
    id = 'cloudflare'
    title = 'Cloudflare'
    badge = 'CF'
    dependencies = ()
    example = {'cloudflare/account/' + 'a' * 32 + '/dev': {
        'account_id': 'a' * 32, 'zones': {'example.com': 'b' * 32},
    }}
    fields = {
        'account': field('Account ID', '32 位十六进制 ID', fixed=True),
        'purpose': field('用途', 'dev', fixed=True, default='dev'),
        'zones': field('域名和 Zone ID（每行一组，用空格分隔）',
                       'example.com 0123456789abcdef0123456789abcdef', multiline=True),
    }
    credentials = {'token': 'API Token'}
    target = (dict(name='--domain', required=True, help='项目的完整自有域名'),)
    operations = {
        'resolve': operation('只查本地域名映射', '--domain app.example.com',
                             network=False, may_write=False, subprocess=False),
        'check': operation('核验域名、Zone 和账户', '--domain app.example.com',
                           network=True, may_write=False, subprocess=True),
        'api': operation('访问匹配的账户、Zone 或 GET /user/tokens/verify',
                         "--domain app.example.com GET '/zones/{zone_id}'",
                         network=True, may_write=True, subprocess=True,
                         arguments=api_arguments('支持 {account_id}、{zone_id} 占位符')),
        'run': operation('向可信子进程注入所选凭据',
                         '--domain app.example.com -- ./node_modules/.bin/wrangler whoami',
                         network=True, may_write=True, subprocess=True, arguments=COMMAND),
    }
    limits = ('按域名标签匹配最具体的 Zone，未登记时停止。',
              'run 的子进程可读取 Token，只能使用可信程序。')

    @staticmethod
    def execute(args):
        import cloudflare
        return cloudflare.execute(args)

    @staticmethod
    def verify(row, kind, target):
        import cloudflare
        profile = cloudflare.resolve(target)
        if profile['token_ref'] != row['key']:
            raise ConfigError('域名与所选凭据不符。')
        cloudflare.check(profile)

    @staticmethod
    def validate(groups):
        from profiles import parse_domains
        parse_domains(groups)

    @staticmethod
    def summary(groups):
        zones = sum(len(group['zones']) for group in groups.values())
        return f'Cloudflare 凭据分组 {len(groups)}，域名 {zones}'

    @staticmethod
    def entries(groups):
        for ref, group in groups.items():
            purpose = ref.split('/')[-1]
            zones = group['zones']
            yield dict(key=ref, title=next(iter(zones)), detail=f'{purpose} · {len(zones)} 个域名',
                       values=dict(account=group['account_id'], purpose=purpose,
                                   zones='\n'.join(f'{k} {v}' for k, v in zones.items())),
                       refs={'token': ref})

    @staticmethod
    def save(groups, values, current):
        key = f"cloudflare/account/{values['account']}/{values['purpose']}"
        if not current and key in groups:
            raise ConfigError('该账户下已有同名用途。')
        zones = {}
        for line in values['zones'].splitlines():
            parts = line.split()
            if not parts:
                continue
            if len(parts) != 2 or parts[0] in zones:
                raise ConfigError('每行填写一个域名和 Zone ID，域名不能重复。')
            zones[parts[0]] = parts[1]
        groups[key] = {'account_id': values['account'], 'zones': zones}

    @staticmethod
    def remove(groups, values):
        del groups[f"cloudflare/account/{values['account']}/{values['purpose']}"]


class HttpProvider:
    """One profile binds one token to an identity and fixed numeric resource IDs."""
    dependencies = ()
    target = (dict(name='--profile', required=True, help='已登记的配置名'),)

    def __init__(self, service, host, data):
        spec = self.spec = http_service.parse_definition(data, service, host)
        self.id, self.title, self.host = service, spec['title'], host
        self.badge = service[:2].upper()
        self.credentials = {'token': spec['credentials'][0]['title']}
        self.fields = {'profile': field('配置名', 'docs', fixed=True)}
        for entry in spec['fields']:
            self.fields[entry['id']] = field(entry['title'], '正整数', fixed=True)
        identity = spec['identity']['match_id']
        self.ids = [identity, *sorted(self.fields.keys() - {'profile', identity})]
        self.example = {'docs': {entry['id']: entry['example'] for entry in spec['fields']}}
        choices = list(spec['operations'])
        self.operations = {
            'resolve': operation('只查本地配置', '--profile docs',
                                 network=False, may_write=False, subprocess=False),
            'check': operation('核验用户和资源 ID', '--profile docs',
                               network=True, may_write=False, subprocess=True),
            'call': operation('核验用户后读取资源', choices[0] + ' --profile docs',
                              network=True, may_write=False, subprocess=True,
                              arguments=(dict(name='operation', choices=choices),)),
        }
        self.limits = (f'仅向 {host} 发送已声明的 GET 请求。', '用户或资源 ID 不符时停止。')

    def validate(self, groups):
        if not isinstance(groups, dict) or not groups:
            raise ConfigError('服务配置列表不能为空。')
        for profile, values in groups.items():
            if not isinstance(profile, str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', profile):
                raise ConfigError('配置名须以字母或数字开头，仅限字母、数字、下划线、连字符，最多 64 位。')
            if not isinstance(values, dict) or values.keys() != set(self.ids):
                raise ConfigError('配置字段与服务定义不符。')
            if not all(map(http_service.positive_id, values.values())):
                raise ConfigError('ID 必须是有效的正整数。')

    def reference(self, profile, values):
        return '/'.join([self.id, self.host, profile, *(str(values[key]) for key in self.ids), 'token'])

    def entries(self, groups):
        for profile, values in groups.items():
            detail = ' · '.join(f"{self.fields[key]['label']} {values[key]}" for key in self.ids)
            yield dict(key=profile, title=profile, detail=detail,
                       values=dict(profile=profile, **{key: str(value) for key, value in values.items()}),
                       refs={'token': self.reference(profile, values)})

    def summary(self, groups):
        return f'{self.title} 配置 {len(groups)}'

    def save(self, groups, values, current):
        profile = values['profile']
        if not current and profile in groups:
            raise ConfigError('该配置名已存在。')
        # Accept only canonical decimal input here. The service validator checks the range.
        if any(len(values[key]) > len(str(http_service.MAX_ID)) or not re.fullmatch('[1-9][0-9]*', values[key])
               for key in self.ids):
            raise ConfigError('ID 须为不带前导零的正整数。')
        groups[profile] = {key: int(values[key]) for key in self.ids}

    def remove(self, groups, values):
        del groups[values['profile']]

    def check(self, profile, values):
        import vault
        token = vault.read_token(self.reference(profile, values))
        for name in self.spec['operations']:
            http_service.call(self.spec, name, values, token)

    def verify(self, row, kind, target):
        if target:
            raise ConfigError('目标由所选配置指定。')
        self.check(row['key'], {key: int(row['values'][key]) for key in self.ids})

    def execute(self, args):
        import profiles
        import vault
        values = profiles.current().get(self.id, {}).get(args.profile)
        if values is None:
            raise ConfigError('未登记该配置，请检查 --profile。')
        ref = self.reference(args.profile, values)
        if args.action == 'resolve':
            result = dict(profile=args.profile, host=self.host, token_ref=ref, **values)
        elif args.action == 'check':
            self.check(args.profile, values)
            result = dict(verified=True, profile=args.profile, host=self.host, **values)
        elif args.action == 'call' and args.operation in self.spec['operations']:
            result = http_service.call(self.spec, args.operation, values, vault.read_token(ref))
        else:
            raise ConfigError('该服务不支持此操作。')
        return result


def registry(services):
    reserved = {'credport', 'version', 'providers', 'ui', 'install', 'upgrade', 'example', 'export',
                'import', 'put', 'doctor', 'backup', 'restore', 'uninstall'}
    result = {}
    for provider in services:
        if not re.fullmatch('[a-z][a-z0-9_-]*', provider.id) or provider.id in reserved:
            raise ValueError(f'服务名无效或重复：{provider.id}')
        reserved.add(provider.id)
        if not provider.operations or not provider.credentials or set(provider.credentials) - {'token', 'ssh_private_key'}:
            raise ValueError(f'服务操作或凭据类型无效：{provider.id}')
        result[provider.id] = provider
    return result


NATIVE = (GitHub, Cloudflare)
HTTP_HOSTS = {'gitlab': 'gitlab.com'}


def load_services():
    definitions = {}
    adapters = list(NATIVE)
    for name, host in HTTP_HOSTS.items():
        filename = f'services/{name}.json'
        if hasattr(__loader__, 'archive'):
            data = __loader__.get_data(filename)
        else:
            data = (Path(__file__).parent / filename).read_bytes()
        adapters.append(HttpProvider(name, host, data))
        definitions[filename] = data
    return registry(adapters), definitions


REGISTRY, DEFINITIONS = load_services()


def records(doc):
    for service, provider in REGISTRY.items():
        for item in provider.entries(doc.get(service, {})):
            yield dict(service=service, **item)


def change(doc, action, request):
    service = request.get('service')
    provider = REGISTRY.get(service)
    if not provider:
        raise ConfigError('未知服务。')
    key = request.get('key')
    groups = deepcopy(doc.get(service, {}))
    current = next((item for item in provider.entries(groups) if item['key'] == key), None)
    if key is not None and not current:
        raise ConfigError('未找到该配置。')
    if action == 'remove':
        if not current:
            raise ConfigError('请选择要移除的配置。')
        provider.remove(groups, current['values'])
        if groups:
            doc[service] = groups
        else:
            del doc[service]
        return
    values = request.get('values')
    if not isinstance(values, dict) or values.keys() != provider.fields.keys():
        raise ConfigError('请核对配置字段。')
    values = values.copy()
    for name, spec in provider.fields.items():
        if not isinstance(values[name], str) or not values[name].strip():
            raise ConfigError(f'请填写{spec["label"]}。')
        values[name] = values[name].strip()
        if current and spec['fixed'] and current['values'][name] != values[name]:
            raise ConfigError('不可修改凭据归属，请新建配置。')
    provider.save(groups, values, current)
    provider.validate(groups)
    doc[service] = groups
