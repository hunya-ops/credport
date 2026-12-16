"""Select a registered GitHub identity for one explicit repository."""
import json
from pathlib import Path
import re
import shlex
import subprocess
import urllib.parse

from ssh_identity import mapped_ssh
from profiles import current, parse_accounts
from runtime import ConfigError, clean_environment, forward, unique_object
from vault import read_token


CONTEXT_COMMANDS = {'pr', 'issue', 'release', 'run', 'workflow', 'variable', 'secret', 'cache'}
LOCAL_GIT_COMMANDS = {'status', 'diff', 'add', 'commit', 'log', 'show', 'var', 'ls-files'}


def repository(value, hosts, aliases):
    if not isinstance(value, str) or not value.isprintable() or any(c.isspace() for c in value):
        raise ConfigError('请提供完整仓库 URL。')
    if '://' in value:
        try:
            url = urllib.parse.urlsplit(value)
            if url.scheme not in ('https', 'ssh') or url.query or url.fragment or url.port is not None:
                raise ValueError()
            if url.scheme == 'https' and url.username is not None:
                raise ValueError()
            if url.scheme == 'ssh' and (url.username != 'git' or url.password is not None):
                raise ValueError()
            hostname, path = url.hostname, url.path.strip('/')
        except ValueError:
            raise ConfigError('只支持不含凭据、端口、查询或片段的 HTTPS/SSH 仓库 URL。') from None
    else:
        match = re.fullmatch(r'git@([a-zA-Z0-9.-]+):([^\s]+)', value)
        if not match:
            raise ConfigError('仓库 URL 必须为 https://host/owner/repo 或 git@host:owner/repo。')
        hostname, path = match.groups()
        path = path.rstrip('/')
    hostname = (hostname or '').lower()
    host = aliases.get(hostname, hostname)
    if host not in hosts:
        raise ConfigError('仓库主机或 SSH Host 未登记；不会选择默认账号。')
    if path.endswith('.git'):
        path = path[:-4]
    parts = path.split('/')
    if (len(parts) != 2 or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9-]*', parts[0])
            or not re.fullmatch(r'[a-zA-Z0-9_.-]+', parts[1]) or parts[1] in ('.', '..')):
        raise ConfigError('仓库 URL 必须包含唯一的 owner/repo。')
    if hostname != host and value.lower().startswith('https://'):
        raise ConfigError('HTTPS 仓库请使用真实主机名。')
    return hostname, {'host': host, 'owner': parts[0], 'repo': parts[1], 'full_name': '/'.join(parts)}


def resolve(value, user=None):
    doc = current()
    if 'github' not in doc:
        raise ConfigError('没有导入 GitHub 账号。')
    hosts, aliases = parse_accounts(doc['github'])
    hostname, target = repository(value, hosts, aliases)
    selected = user if user is not None else target['owner']
    entry = hosts[target['host']].get(selected.lower())
    if not entry:
        raise ConfigError('仓库 owner 没有对应的已登记账号；请明确 --user，不会猜测或回退。')
    if hostname not in (target['host'], entry['ssh_host'].lower()):
        raise ConfigError('SSH 别名与所选账号不符。')
    return {**target, **entry,
            'token_ref': f"github/{target['host']}/{entry['user']}",
            'ssh_ref': f"ssh/{target['host']}/{entry['user']}",
            'ssh_url': f"git@{entry['ssh_host']}:{target['full_name']}.git"}


def gh_environment():
    env = clean_environment()
    env.update(GH_PROMPT_DISABLED='1', GH_NO_UPDATE_NOTIFIER='1')
    return env


def capture(command, env=None, timeout=25):
    try:
        return subprocess.run(command, env=env if env is not None else clean_environment(),
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ConfigError('只读核验超时，请检查网络。') from None
    except OSError:
        raise ConfigError('无法启动 gh、git 或 ssh，请检查工具安装。') from None


def credentials(profile):
    env = gh_environment()
    token = read_token(f"github/{profile['host']}/{profile['user']}")
    field = 'GH_TOKEN' if profile['host'] == 'github.com' or profile['host'].endswith('.ghe.com') else 'GH_ENTERPRISE_TOKEN'
    operation = env.copy()
    operation.update({field: token, 'GH_HOST': profile['host']})
    if 'full_name' in profile:
        operation['GH_REPO'] = f"{profile['host']}/{profile['full_name']}"
    return token, operation


def api_json(profile, env, path):
    response = capture(['gh', 'api', '--hostname', profile['host'], '--method', 'GET', path], env)
    if response.returncode:
        raise ConfigError('GitHub API 只读核验失败，请检查网络、凭据或目标仓库权限。')
    try:
        return json.loads(response.stdout, object_pairs_hook=unique_object)
    except ValueError:
        raise ConfigError('GitHub API 核验未返回有效 JSON。') from None


def verify_api(profile, env, verify_repository=True):
    user = api_json(profile, env, 'user')
    if not isinstance(user, dict) or str(user.get('login', '')).lower() != profile['user'].lower():
        raise ConfigError('固定凭据的实际 GitHub 账号与映射不一致，操作停止。')
    if verify_repository:
        target = api_json(profile, env, f"repos/{profile['full_name']}")
        if not isinstance(target, dict) or str(target.get('full_name', '')).lower() != profile['full_name'].lower():
            raise ConfigError('实际仓库与目标 URL 不一致，操作停止。')
    return profile['user']


def verify_ssh(profile, ssh):
    config = capture([*ssh, '-G', f"git@{profile['ssh_host']}"])
    actual = {}
    for line in config.stdout.splitlines():
        key, _, value = line.partition(' ')
        actual.setdefault(key, []).append(value)
    if (config.returncode or actual.get('hostname') != [profile['host']]
            or actual.get('user') != ['git'] or actual.get('identitiesonly') != ['yes']):
        raise ConfigError('SSH Host 的实际主机、用户或 IdentitiesOnly 与映射不符。')
    response = capture([*ssh, '-T', f"git@{profile['ssh_host']}"])
    if 'Host key verification failed' in response.stderr:
        raise ConfigError('SSH 主机密钥未通过核验。CredPort 忽略自定义 SSH 配置，请在可信终端运行 '
                          'credport doctor，对照官方指纹核查真实主机在 ~/.ssh/known_hosts 或系统文件中的记录。'
                          '不要关闭严格校验或直接覆盖旧密钥。')
    greeting = re.search(r"Hi ([^!\s]+)! You've successfully authenticated", response.stdout + response.stderr)
    if not greeting or greeting.group(1).lower() != profile['user'].lower():
        raise ConfigError('SSH 实际登录账号与映射不符或认证失败，操作停止。')
    return profile['user']


def trim_command(command, executable):
    if command[:1] == ['--']:
        command = command[1:]
    if command[:1] == [executable]:
        command = command[1:]
    if not command:
        raise ConfigError('缺少要执行的工具命令。')
    return command


def run_gh(profile, command):
    command = trim_command(command, 'gh')
    if command[0] not in CONTEXT_COMMANDS:
        raise ConfigError('run 仅支持 pr、issue、release、run、workflow、variable、secret、cache；API 使用 api 子命令。')
    if any(arg in ('--repo', '-R', '--hostname') or arg.startswith(('--repo=', '-R', '--hostname=')) for arg in command):
        raise ConfigError('仓库和主机已由映射固定，命令中不能再次覆盖。')
    if command[:2] == ['pr', 'checkout']:
        raise ConfigError('pr checkout 会另行调用 Git，请使用 git 子命令按映射执行 fetch 后检出。')
    for argument in command[2:3]:
        if argument.startswith(('https://', 'http://')):
            link = urllib.parse.urlsplit(argument)
            parts = link.path.strip('/').split('/')
            if link.hostname != profile['host'] or '/'.join(parts[:2]).lower() != profile['full_name'].lower():
                raise ConfigError('命令中的目标链接与 --repo 不一致。')
    token, env = credentials(profile)
    verify_api(profile, env)
    return forward(['gh', *command], env, token)


def run_api(profile, method, path, data_file=None):
    path = path.replace('{owner}', profile['owner']).replace('{repo}', profile['repo'])
    if path.startswith('//'):
        raise ConfigError('不允许将主机名作为 API 路径。')
    path = path.removeprefix('/')
    parsed = urllib.parse.urlsplit(path)
    prefix = f"repos/{profile['full_name']}"
    if (parsed.scheme or parsed.netloc or parsed.fragment or '\\' in path
            or any(part in ('.', '..') for part in urllib.parse.unquote(parsed.path).split('/'))
            or not (parsed.path == prefix or parsed.path.startswith(prefix + '/')
                    or (method == 'GET' and path == 'user'))):
        raise ConfigError('API 仅支持当前 /repos/{owner}/{repo} 路径或 GET /user。')
    if data_file and not Path(data_file).is_file():
        raise ConfigError('API 请求体文件不存在。')
    token, env = credentials(profile)
    verify_api(profile, env, verify_repository=path != 'user')
    command = ['gh', 'api', '--hostname', profile['host'], '--method', method, path]
    if data_file:
        command.extend(['--input', data_file])
    return forward(command, env, token)


def git_environment():
    env = clean_environment()
    for key in ('GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL',
                'GIT_SSH', 'GIT_SSH_COMMAND', 'GIT_SSH_VARIANT'):
        env.pop(key, None)
    return env


def git_base(profile):
    return ['git', '-c', f"user.name={profile['name']}", '-c', f"user.email={profile['email']}",
            '-c', 'user.useConfigOnly=true']


def target_key(profile):
    return profile['host'], profile['full_name'].lower()


def verify_ident(profile, base, env):
    for variable in ('GIT_AUTHOR_IDENT', 'GIT_COMMITTER_IDENT'):
        response = capture([*base, 'var', variable], env)
        match = re.fullmatch(r'(.+) <([^<>]+)> \d+ [+-]\d{4}\s*', response.stdout)
        if response.returncode or not match or match.groups() != (profile['name'], profile['email']):
            raise ConfigError('实际 Git author/committer 与映射不一致。')


def remote_git(profile, base, command, env):
    with mapped_ssh(profile) as ssh:
        verify_ssh(profile, ssh)
        return forward([*base, '-c', f'core.sshCommand={shlex.join(ssh)}',
                        '-c', 'submodule.recurse=false', *command], env)


def run_git(profile, command):
    command = trim_command(command, 'git')
    action = command[0]
    if action not in LOCAL_GIT_COMMANDS | {'fetch', 'pull', 'push', 'clone'}:
        raise ConfigError('git 支持 clone、fetch、pull、push 和常用本地命令；历史修改按 GitHub 规范单独处理。')
    if any(arg in ('--author', '--amend', '--reset-author') or arg.startswith('--author=') for arg in command):
        raise ConfigError('指定原作者或修改历史的提交需按 GitHub 规范单独处理。')
    if action == 'commit' and any(arg in ('-c', '-C', '--reuse-message', '--reedit-message')
                                  or arg.startswith(('--reuse-message=', '--reedit-message=')) for arg in command):
        raise ConfigError('复用原提交作者的操作需按 GitHub 规范单独处理。')
    env = git_environment()
    base = git_base(profile)
    verify_ident(profile, base, env)
    if action == 'clone':
        if len(command) > 2 or (len(command) == 2 and command[1].startswith('-')):
            raise ConfigError('clone 只接受可选目标目录；仓库 URL 使用外层 --repo。')
        return remote_git(profile, base, ['clone', profile['ssh_url'], *command[1:]], env)

    if action in {'fetch', 'pull', 'push'}:
        if len(command) < 2 or command[1].startswith('-'):
            raise ConfigError('远程命令须明确 remote，例如 push origin main。')
        if any(arg.split('=', 1)[0] in ('--all', '--mirror', '--repo', '--multiple', '--recurse-submodules')
               for arg in command):
            raise ConfigError('远程命令不能覆盖目标或操作多个仓库。')
        remote = command[1]
        arguments = ['remote', 'get-url', '--all']
        if action == 'push':
            arguments.append('--push')
        response = capture([*base, *arguments, remote], env)
        urls = response.stdout.splitlines()
        if response.returncode or not urls:
            raise ConfigError('remote 不存在或缺少 URL。')
        for url in urls:
            actual = resolve(url, profile['user'])
            if target_key(actual) != target_key(profile):
                raise ConfigError('remote 的实际仓库与 --repo 不一致，操作停止。')
            base.extend(['-c', f"url.{profile['ssh_url']}.insteadOf={url}"])
        routed = capture([*base, *arguments, remote], env)
        if routed.returncode or not routed.stdout.strip() or any(url != profile['ssh_url'] for url in routed.stdout.splitlines()):
            raise ConfigError('本次 Git URL 路由与映射不一致。')
        return remote_git(profile, base, command, env)

    remotes = capture([*base, 'remote'], env)
    if remotes.returncode:
        raise ConfigError('请在目标 Git 仓库内执行本地命令。')
    if remotes.stdout.strip():
        matched = False
        for remote in remotes.stdout.splitlines():
            response = capture([*base, 'remote', 'get-url', '--all', remote], env)
            for url in response.stdout.splitlines():
                try:
                    matched |= target_key(resolve(url, profile['user'])) == target_key(profile)
                except ConfigError:
                    continue
        if not matched:
            raise ConfigError('当前仓库的 remote 与 --repo 不一致，操作停止。')
    code = forward([*base, *command], env)
    if not code and action == 'commit':
        actual = capture([*base, 'show', '-s', '--format=%an%n%ae%n%cn%n%ce', 'HEAD'], env)
        if actual.returncode or actual.stdout.splitlines() != [profile['name'], profile['email']] * 2:
            raise ConfigError('提交后的实际 author/committer 与映射不一致，请检查本次提交。')
    return code


def check(profile, only=None, account_only=False):
    result = dict(verified=True, host=profile['host'], user=profile['user'], repository_checked=False)
    if only != 'ssh':
        _, env = credentials(profile)
        result['api_user'] = verify_api(profile, env, not account_only)
        if not account_only:
            result.update(repository_checked=True, full_name=profile['full_name'])
    if only != 'api':
        with mapped_ssh(profile) as ssh:
            result['ssh_user'] = verify_ssh(profile, ssh)
    if only is None:
        verify_ident(profile, git_base(profile), git_environment())
        result.update(git_identity_verified=True, name=profile['name'], email=profile['email'])
    return result


def execute(args):
    profile = resolve(args.repo, args.user)
    if args.action == 'resolve':
        return profile
    elif args.action == 'check':
        return check(profile, args.only, args.account_only)
    elif args.action == 'run':
        return run_gh(profile, args.command)
    elif args.action == 'api':
        return run_api(profile, args.method, args.path, args.data_file)
    elif args.action == 'git':
        return run_git(profile, args.command)
    else:
        raise ConfigError('未知操作。请运行 credport providers describe github。')
