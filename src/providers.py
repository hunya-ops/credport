"""Provider adapters expose metadata and credential references, never secret values."""
from runtime import ConfigError


class GitHub:
    title = 'GitHub'
    fields = [
        ('host', '主机', 'github.com', True), ('user', '账号', 'alice', True),
        ('ssh_host', 'SSH 别名', 'github-alice', False), ('name', '提交姓名', 'Alice', False),
        ('email', '提交邮箱', 'alice@example.com', False),
    ]

    @staticmethod
    def entries(groups):
        for host, users in groups.items():
            for user, entry in users.items():
                key = f'{host.lower()}/{user}'
                yield dict(key=key, title=user, detail=entry['email'],
                           values=dict(host=host, user=user, **entry),
                           refs={'API Token': 'github/' + key, 'SSH 私钥': 'ssh/' + key})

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
    title = 'Cloudflare'
    fields = [
        ('account', 'Account ID', '32 位十六进制 ID', True), ('purpose', '用途', 'dev', True),
        ('zones', '域名和 Zone ID（每行一组，用空格分隔）', 'example.com 0123456789abcdef0123456789abcdef', False),
    ]

    @staticmethod
    def entries(groups):
        for ref, group in groups.items():
            purpose = ref.split('/')[-1]
            zones = group['zones']
            yield dict(key=ref, title=next(iter(zones)), detail=f'{purpose} · {len(zones)} 个域名',
                       values=dict(account=group['account_id'], purpose=purpose,
                                   zones='\n'.join(f'{k} {v}' for k, v in zones.items())),
                       refs={'API Token': ref})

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


REGISTRY = {'github': GitHub, 'cloudflare': Cloudflare}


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
    groups = doc.setdefault(service, {})
    current = next((item for item in provider.entries(groups) if item['key'] == key), None)
    if key is not None and not current:
        raise ConfigError('未找到该配置。')
    if action == 'remove':
        if not current:
            raise ConfigError('请选择要移除的配置。')
        provider.remove(groups, current['values'])
        if not groups:
            del doc[service]
        return
    values = request.get('values')
    if not isinstance(values, dict) or set(values) != {field[0] for field in provider.fields}:
        raise ConfigError('请核对配置字段。')
    for name, label, _, fixed in provider.fields:
        if not isinstance(values[name], str) or not values[name].strip():
            raise ConfigError(f'请填写{label}。')
        values[name] = values[name].strip()
        if current and fixed and current['values'][name] != values[name]:
            raise ConfigError('不可修改凭据归属，请新建配置。')
    provider.save(groups, values, current)
