"""Host console actions. Only the local administrator can change the shared offline policy."""
import os
from pathlib import Path
import pwd
import shutil
import sys

import agent_setup
import diagnostics
import github
import installer
import mcp_access as access
import profiles
from runtime import ConfigError, VERSION


CLIENTS = {'antigravity': 'Antigravity Hub', 'codex': 'Codex'}


def package():
    if not hasattr(__loader__, 'archive'):
        return None
    data = Path(__loader__.archive).read_bytes()
    if installer.archive_version(data, verify=True) != VERSION:
        raise ConfigError('程序已更新，请重新启动管理页。')
    return data


def client_info(client, data):
    info = dict(id=client, title=CLIENTS[client])
    try:
        if data is None:
            raise ConfigError('请通过构建后的 credport start 启动接入向导。')
        changes, _ = agent_setup.plan(client, data)
        paths = [str(item.path) for item in changes if item.needed]
        root = changes[-1].path.parent
        detected = root.is_dir() or (bool(shutil.which('codex')) if client == 'codex' else
                                     (Path.home() / '.antigravity-hub-server').is_dir())
        repair = any(item.before is not None and item.needed for item in changes[1:])
        info.update(preview=agent_setup.revision(changes), changes=paths, detected=detected, repair=repair)
    except ConfigError as exc:
        info.update(error=str(exc))
    except OSError:
        info.update(error='无法读取客户端目录，请核对当前用户和文件权限。')
    return info


def policy_revision(doc, policy):
    return access.fingerprint([doc, list(policy.grants.values()), sorted(policy.scopes.items()),
                               sorted(policy.excluded)])


def permissions(doc):
    policy = access.read_policy()
    choices = {}
    if 'github' in doc:
        hosts, _ = profiles.parse_accounts(doc['github'])
        for name, account in hosts.get('github.com', {}).items():
            binding = dict(host='github.com', **account)
            choices['github', name] = (access.scope_fingerprint('github', binding),
                                       f"{account['name']} · {account['email']} · {account['ssh_host']}")
    if 'cloudflare' in doc:
        for name, zone in profiles.parse_domains(doc['cloudflare']).items():
            binding = dict(root_domain=name, **zone)
            choices['cloudflare', name] = (access.scope_fingerprint('cloudflare', binding),
                                           f"{zone['token_ref']} · {zone['zone_id']}")
    items = []
    for service, name in sorted(choices.keys() | policy.scopes.keys()):
        current, detail = choices.get((service, name), (None, '当前映射中没有此范围'))
        old = policy.scopes.get((service, name))
        items.append(dict(service=service, name=name, kind='scope', active=old is not None,
                          changed=bool(old and old != current), available=current is not None, detail=detail))
    targets = policy.grants.keys() | {('gitlab', name) for name in doc.get('gitlab', {})}
    for service, name in sorted(targets):
        grant = policy.grants.get((service, name))
        user = grant and grant['user']
        try:
            binding = access.lookup(service, name, user)
        except ConfigError:
            binding = None
        detail = user or ''
        if binding and service == 'gitlab':
            detail = f"用户 {binding['user_id']} · 项目 {binding['project_id']}"
        items.append(dict(service=service, name=name, kind='target', active=bool(grant),
                          changed=bool(grant and access.fingerprint(binding) != grant['binding']),
                          available=bool(binding), detail=detail, verify=bool(grant and grant['verify'])))
    return dict(revision=policy_revision(doc, policy), items=items,
                excluded=[dict(service=s, name=t) for s, t in sorted(policy.excluded)])


def change_permissions(request):
    changes = request.get('changes')
    if not isinstance(changes, list) or not changes:
        raise ConfigError('请选择要变更的查询权限。')
    with profiles.locked():
        doc = profiles.current() if os.path.lexists(profiles.CONFIG) else {'version': 1}
        policy = access.read_policy()
        if request.get('revision') != policy_revision(doc, policy):
            raise ConfigError('映射或授权已变更，请刷新并重新确认。')
        seen = set()
        for change in changes:
            if not isinstance(change, dict) or change.keys() - {'kind', 'name', 'service', 'action', 'user'}:
                raise ConfigError('只可管理本地查询权限。')
            service, kind, action = change['service'], change['kind'], change['action']
            if service not in access.SERVICES or kind not in ('scope', 'target') or action not in (
                    'grant', 'replace', 'revoke'):
                raise ConfigError('授权操作无效。')
            normalize = access.normalize_scope if kind == 'scope' else access.normalize
            name = normalize(service, change['name'])
            key = service, name
            if (kind, key) in seen:
                raise ConfigError('请勿重复变更同一个目标。')
            seen.add((kind, key))
            user = change.get('user')
            if user is not None and (not isinstance(user, str) or not user or kind != 'target' or service != 'github'):
                raise ConfigError('请核对仓库账号。')
            adding = action != 'revoke'
            if kind == 'scope':
                access.change_scope(policy, *key, adding=adding, replace=action == 'replace')
            else:
                if action == 'replace':
                    raise ConfigError('请先撤销旧目标，再按新身份授权。')
                access.change_target(policy, *key, adding=adding, user=user)
        access.save(policy)


def environment():
    result, _, _ = diagnostics.inspect_environment()
    return dict(python=sys.version.split()[0], mapping=diagnostics.LABELS[result['mapping']],
                crypto=diagnostics.LABELS[result['systemd_creds']], missing=result['missing_tools'] or [],
                ssh=[*diagnostics.ssh_report_lines(result)], sshHint=diagnostics.SSH_HINT in result['hints'])


def overview(doc, data):
    info = dict(version=VERSION, user=pwd.getpwuid(os.geteuid()).pw_name,
                clients=[client_info(client, data) for client in CLIENTS])
    try:
        info['policy'] = permissions(doc)
    except (ConfigError, OSError):
        info['policyError'] = '无法核对授权，请在同一用户的可信终端运行 credport mcp list 检查文件和权限。'
    return info


def verify(request, tested):
    """An explicit, one-off console action. Never enables remote MCP tools."""
    mode = request.get('mode')
    if request.get('confirm') is not True or not tested or mode not in ('api', 'ssh'):
        raise ConfigError('请先实测本地查询并确认本次联网核验。')
    service, target = request['service'], request['target']
    if service not in access.SERVICES or (mode == 'ssh' and service != 'github'):
        raise ConfigError('此服务不支持该核验方式。')
    with profiles.locked():
        result = access.query(service, target, remote=False)
        revision = policy_revision(profiles.current(), access.read_policy())
        if (request['client'], result, revision) != tested or result['target'] != target:
            raise ConfigError('目标已变化，请重新实测本地查询。')
        binding = access.lookup(service, target, result.get('user'))
        if mode == 'ssh':
            if diagnostics.ssh_host_status('github.com') != 'present':
                raise ConfigError(diagnostics.SSH_HINT)
            with github.mapped_ssh(binding) as ssh:
                github.verify_ssh(binding, ssh)
        else:
            access.verify(service, binding)
    return dict(verified=True)


def dispatch(server, action, request):
    if action == 'observe':
        return dict(status=server.observation.poll())
    if action == 'environment':
        return environment()
    if action == 'permissions':
        change_permissions(request)
        server.observation.close()
        server.tested = None
        return {}
    client = request.get('client')
    if client not in CLIENTS or server.package is None:
        raise ConfigError('请选择受支持的客户端。')
    changes, transport = agent_setup.plan(client, server.package)
    if request.get('preview') != agent_setup.revision(changes):
        raise ConfigError('客户端配置已变更，请刷新后重新核对。')
    if action == 'connect':
        reload = agent_setup.connect(client, server.package, preview=request['preview'])
        server.observation.close()
        server.tested = None
        return dict(reload=reload)
    if any(item.needed for item in changes):
        raise ConfigError('请先完成客户端配置。')
    if action == 'verify':
        return verify(request, server.tested)
    if action == 'test':
        server.observation.close()
        server.tested = None
        with profiles.locked():
            result = agent_setup.check(transport, request['service'], request['target'])
            revision = policy_revision(profiles.current(), access.read_policy())
            server.tested = (client, result, revision)
        try:
            server.observation.start(client, result)
        except OSError:
            return dict(result=result, watching=False)
        return dict(result=result, watching=True)
    raise ConfigError('不支持的操作。')
