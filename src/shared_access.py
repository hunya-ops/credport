"""Exact per-Linux-account permissions, stored only in the service account."""
import json
import os
import pwd
import re
from types import SimpleNamespace

import installer
import mcp_access
import profiles
import vault
from runtime import ConfigError


DENIED = '共享目标或操作未获授权，或身份绑定已改变。'
ACTIONS = {'github': {'verify', 'git-read', 'git-push'},
           'cloudflare': {'verify'}, 'gitlab': {'verify', 'project'}}


def valid_pairs(value):
    return isinstance(value, list) and all(isinstance(pair, list) and len(pair) == 2
                                           and all(isinstance(s, str) and s for s in pair) for pair in value)


def valid_workflow(workflow, ref):
    return (re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*\.ya?ml', workflow)
            and re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_./-]{0,199}', ref) and '..' not in ref)


def endpoint(service, binding, method, path):
    """Expand fixed, explicitly approved API paths. No redirects, queries or arbitrary hosts."""
    if (not isinstance(path, str) or len(path) > 1024 or not path.startswith('/')
            or method not in ('GET', 'POST', 'PATCH', 'PUT', 'DELETE')):
        raise ConfigError('API 方法或路径无效。')
    if service == 'github':
        prefix = '/repos/' + binding['full_name']
        path = path.replace('{owner}', binding['owner']).replace('{repo}', binding['repo'])
        # Workflow execution has a separate grant with a pinned ref.
        allowed = r'/(?:issues|pulls|releases|commits|branches)(?:/[A-Za-z0-9_.-]+)*'
    elif service == 'cloudflare':
        prefix = '/zones/' + binding['zone_id']
        path = path.replace('{zone_id}', binding['zone_id'])
        allowed = r'/dns_records(?:/[0-9a-fA-F]{32})?'
    else:
        raise ConfigError('该服务仅支持命名操作。')
    if (not path.startswith(prefix) or any(part in ('', '.', '..') for part in path[1:].split('/'))
            or not ((path == prefix and method == 'GET') or re.fullmatch(allowed, path[len(prefix):]))):
        raise ConfigError('仅支持已绑定仓库或 Zone 的受限 API 路径。')
    return path


def read():
    path = profiles.BASE / 'shared.json'
    if not os.path.lexists(path):
        return []
    vault.private_path(profiles.BASE, directory=True)
    vault.private_path(path)
    data = profiles.read_json(path)
    if (not isinstance(data, dict) or data.keys() != {'version', 'grants'}
            or type(data['version']) is not int or data['version'] != 1 or not isinstance(data['grants'], list)):
        raise ConfigError('共享授权文件格式无效。')
    seen = set()
    for row in data['grants']:
        if (not isinstance(row, dict)
                or row.keys() != {'uid','agent','service','target','user','binding','allow','api','deploy'}
                or type(row['uid']) is not int or row['uid'] <= 0 or row['service'] not in mcp_access.SERVICES
                or not all(isinstance(row[k], str) for k in ('agent','target','binding'))
                or (row['user'] is not None and (row['service'] != 'github' or not isinstance(row['user'], str)))
                or not re.fullmatch('[0-9a-f]{64}', row['binding'])
                or not isinstance(row['allow'], list) or not all(isinstance(op, str) for op in row['allow'])
                or not set(row['allow']) <= ACTIONS[row['service']]
                or not valid_pairs(row['api']) or not valid_pairs(row['deploy'])
                or any(row['service'] != 'github' or not valid_workflow(*pair) for pair in row['deploy'])):
            raise ConfigError('共享授权内容无效。')
        key = row['uid'], row['service'], row['target']
        if key in seen:
            raise ConfigError('共享授权重复。')
        seen.add(key)
    return data['grants']


def grant(args, agent, target):
    try:
        uid = pwd.getpwnam(agent).pw_uid
    except KeyError:
        raise ConfigError('请指定现有 Linux 用户。') from None
    if uid in (0, os.geteuid()) or pwd.getpwuid(uid).pw_name != agent:
        raise ConfigError('请选择独立的 Agent 用户。')
    service = args.service
    if not set(args.allow) <= ACTIONS[service]:
        raise ConfigError('该服务不支持指定操作。')
    binding = mcp_access.lookup(service, target, args.user)
    if service == 'cloudflare' and args.api and target != binding['root_domain']:
        raise ConfigError('DNS API 须明确授权已登记的 Zone 根域。')
    api = [[method, endpoint(service, binding, method, path)] for method, path in args.api]
    for workflow, ref in args.deploy:
        if service != 'github' or not valid_workflow(workflow, ref):
            raise ConfigError('部署须固定 GitHub Actions 工作流文件名和分支或标签。')
    return dict(uid=uid, agent=agent, service=service, target=target, user=binding.get('user'),
                binding=mcp_access.fingerprint(binding), allow=sorted(set(args.allow)), api=api, deploy=args.deploy)


def manage(args):
    if args.mode == 'list':
        print(json.dumps(read(), ensure_ascii=False, indent=2))
        return
    change(args)
    print('共享授权已更新。下次请求生效。')


def snapshot():
    rows = read()
    doc = profiles.current() if os.path.lexists(profiles.CONFIG) else {'version': 1}
    return dict(grants=rows, revision=mcp_access.fingerprint([doc, rows]))


def update(request):
    mode = request.get('mode')
    agents = request.get('agents')
    if (mode not in ('grant', 'revoke') or request.get('service') not in mcp_access.SERVICES
            or not isinstance(agents, list) or not agents or len(agents) > 32
            or not all(isinstance(name, str) and name.isprintable() for name in agents)
            or not isinstance(request.get('revision'), str)):
        raise ConfigError('请核对服务和 Linux 用户名。')
    for key in ('api', 'deploy'):
        if not valid_pairs(request.get(key, [])):
            raise ConfigError('请逐行填写，每行两项。')
    args = SimpleNamespace(mode=mode, agent=agents, service=request['service'], target=request.get('target'),
                           allow=request.get('allow', []), user=request.get('user'), api=request.get('api', []),
                           deploy=request.get('deploy', []), replace=False)
    if not isinstance(args.allow, list) or (args.user is not None and not isinstance(args.user, str)):
        raise ConfigError('请检查权限和账号。')
    change(args, request['revision'])
    return snapshot()


def change(args, revision=None):
    with profiles.locked():
        if revision is not None and snapshot()['revision'] != revision:
            raise ConfigError('映射或共享授权已改变，请刷新重试。')
        rows = read()
        target = mcp_access.normalize(args.service, args.target)
        for agent in args.agent:
            matches = [row for row in rows if (row['agent'], row['service'], row['target'])
                       == (agent, args.service, target)]
            if args.mode == 'revoke':
                if not matches:
                    raise ConfigError('未找到对应共享授权。')
                for row in matches:
                    rows.remove(row)
            else:
                record = grant(args, agent, target)
                if matches and matches != [record] and not args.replace:
                    raise ConfigError('已有授权不同，请核对后用 --replace 完整替换该用户的目标授权。')
                for row in matches:
                    rows.remove(row)
                if any(row['uid'] == record['uid'] and row['service'] == args.service and row['target'] == target
                       for row in rows):
                    raise ConfigError('UID 已有其他用户名的授权，请先核对并撤销。')
                rows.append(record)
        path = profiles.BASE / 'shared.json'
        data = json.dumps(dict(version=1, grants=rows), indent=2).encode()
        installer.publish(path, data, installer.existing(path), mode=0o600)


def authorize(uid, request):
    service, op = request['service'], request['op']
    if service not in ACTIONS:
        raise ConfigError(DENIED)
    agent = pwd.getpwuid(uid).pw_name
    candidates = [row for row in read() if row['uid'] == uid and row['agent'] == agent and row['service'] == service]
    if not candidates:
        raise ConfigError(DENIED)
    target = mcp_access.normalize(service, request['target'])
    row = next((row for row in candidates if row['target'] == target), None)
    if not row:
        raise ConfigError(DENIED)
    binding = mcp_access.lookup(service, target, row['user'])
    if mcp_access.fingerprint(binding) != row['binding']:
        raise ConfigError(DENIED)
    if op == 'api':
        method = request['method']
        path = endpoint(service, binding, method, request['path'])
        if [method, path] not in row['api']:
            raise ConfigError(DENIED)
    elif op == 'deploy':
        if service != 'github' or [request['workflow'], request['ref']] not in row['deploy']:
            raise ConfigError(DENIED)
    elif op in ('git-read', 'git-push'):
        if op not in row['allow'] or request['binding'] != row['binding']:
            raise ConfigError(DENIED)
    elif op != 'resolve' and op not in row['allow']:
        raise ConfigError(DENIED)
    return target, binding
