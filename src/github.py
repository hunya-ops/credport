"""GitHub multi-account routing for git and gh."""
import argparse
import json
import re
import shlex
import subprocess
import urllib.parse

import ssh
import store

CLONE_VAL_FLAGS = {
    '-b', '--branch', '-o', '--origin', '--depth', '-j', '--jobs', '-c', '--config',
    '--reference', '--reference-if-able', '--filter', '--separate-git-dir',
    '--template', '-u', '--upload-pack', '--server-option', '--recurse-submodules',
    '--shallow-since', '--shallow-exclude', '--bundle-uri',
}
REMOTE_VAL_FLAGS = {
    '-o', '--push-option', '--upload-pack', '--receive-pack', '--exec', '--depth',
    '--shallow-since', '--shallow-exclude', '--negotiation-tip', '--server-option',
    '-j', '--jobs', '--filter', '--refmap', '--repo',
}
GH_API_VAL_FLAGS = {
    '-X', '--method', '-H', '--header', '-f', '-F', '--field', '--raw-field',
    '--input', '-q', '--jq', '-t', '--template', '--cache', '--hostname',
}
GH_BUILTINS = {'add', 'rm', 'set-token', 'set-ssh', 'resolve', 'check'}


def account_key(host, user):
    return user if host == 'github.com' else f'{host}/{user}'


def secret_name(host, user, kind):
    return f'gh-{user}.{kind}' if host == 'github.com' else f'gh-{host}-{user}.{kind}'


def _validate_account(host, user, name, email):
    if not isinstance(host, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]*', host):
        raise store.CredPortError('GitHub 主机名无效。')
    if not isinstance(user, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9-]*', user):
        raise store.CredPortError('GitHub 账号名无效。')
    if not isinstance(name, str) or not name.strip() or not name.isprintable() or any(c in name for c in '<>\r\n\0'):
        raise store.CredPortError('提交姓名无效。')
    if not isinstance(email, str) or not email.isprintable() or not re.fullmatch(r'[^\s<>@]+@[^\s<>@]+', email):
        raise store.CredPortError('提交邮箱无效。')


def parse_accounts(raw):
    accounts = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict) or not {'name', 'email'}.issubset(entry) or (set(entry) - {'host', 'name', 'email'}):
            raise store.CredPortError(f'GitHub 账号 {key} 字段无效。')
        if '/' in key:
            host_part, user = key.split('/', 1)
            host = entry.get('host', host_part)
            if host.lower() != host_part.lower():
                raise store.CredPortError(f'GitHub 账号 {key} 的 host 不一致。')
        else:
            user = key
            host = entry.get('host', 'github.com')
        _validate_account(host, user, entry['name'], entry['email'])
        idx = (host.lower(), user.lower())
        if idx in accounts:
            raise store.CredPortError(f'GitHub 账号 {host}/{user} 重复。')
        accounts[idx] = {
            'key': key,
            'host': host.lower(),
            'user': user,
            'name': entry['name'].strip(),
            'email': entry['email'],
            'token_secret': secret_name(host.lower(), user, 'token'),
            'ssh_secret': secret_name(host.lower(), user, 'ssh'),
        }
    return accounts


def parse_repo_url(value, *, allow_shorthand=True):
    if not isinstance(value, str) or not value.isprintable() or any(c.isspace() for c in value):
        raise store.CredPortError('请提供有效的仓库 URL 或 owner/repo。')
    if '://' in value:
        try:
            url = urllib.parse.urlsplit(value)
            if url.scheme not in ('https', 'ssh') or url.query or url.fragment or url.port is not None:
                raise ValueError
            if url.scheme == 'https' and url.username is not None:
                raise ValueError
            if url.scheme == 'ssh' and (url.username != 'git' or url.password is not None):
                raise ValueError
            host, path = url.hostname, url.path.strip('/')
        except ValueError:
            raise store.CredPortError('只支持不含凭据、端口或查询参数的 HTTPS/SSH 仓库 URL。') from None
    elif value.startswith('git@'):
        match = re.fullmatch(r'git@([a-zA-Z0-9.-]+):([^\s]+)', value)
        if not match:
            raise store.CredPortError('SSH 仓库格式应为 git@host:owner/repo。')
        host, path = match.group(1), match.group(2).rstrip('/')
    elif allow_shorthand:
        host, path = 'github.com', value.strip('/')
    else:
        raise store.CredPortError('请提供完整的仓库 URL。')
    host = (host or '').lower()
    if path.endswith('.git'):
        path = path[:-4]
    parts = path.split('/')
    if (not host or len(parts) != 2 or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9-]*', parts[0])
            or not re.fullmatch(r'[a-zA-Z0-9_.-]+', parts[1]) or parts[1] in ('.', '..')):
        raise store.CredPortError('仓库标识必须包含唯一的 owner/repo。')
    return {'host': host, 'owner': parts[0], 'repo': parts[1], 'full_name': f'{parts[0]}/{parts[1]}'}


def _capture(cmd, env=None, timeout=25):
    try:
        return subprocess.run(cmd, env=env if env is not None else store.clean_env(),
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise store.CredPortError('命令执行超时，请检查网络。') from None
    except OSError:
        raise store.CredPortError(f'无法启动 {cmd[0]}，请检查是否已安装。') from None


def detect_repo_url(remote='origin'):
    res = _capture(['git', 'remote', 'get-url', remote])
    urls = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    if res.returncode or not urls:
        raise store.CredPortError(f'无法从当前目录读取 remote {remote}；请进入仓库目录或显式传入 -r <repo>。')
    return urls[0]


def resolve(repo_url=None, user=None, remote='origin'):
    cfg = store.load_config(required=True)
    accounts = parse_accounts(cfg['github'])
    if not accounts:
        raise store.CredPortError('尚未登记 GitHub 账号，请先运行 credport gh add。')
    target = parse_repo_url(repo_url if repo_url is not None else detect_repo_url(remote))
    selected = user if user is not None else target['owner']
    entry = accounts.get((target['host'], selected.lower()))
    if not entry:
        raise store.CredPortError(
            f"未找到 {target['host']} 账号 {selected}；组织仓库请显式指定 -u <user>，不会回退到默认账号。"
        )
    return {
        **target,
        'user': entry['user'],
        'name': entry['name'],
        'email': entry['email'],
        'token_secret': entry['token_secret'],
        'ssh_secret': entry['ssh_secret'],
        'ssh_url': f"git@{target['host']}:{target['full_name']}.git",
    }


def _target_id(info):
    return info['host'], info['full_name'].lower()


def _split_prefix_flags(argv):
    repo_url, user, help_requested = None, None, False
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == '--':
            i += 1
            break
        if arg in ('-h', '--help'):
            help_requested = True
            i += 1
        elif arg in ('-r', '--repo'):
            if i + 1 >= len(argv):
                raise store.CredPortError(f'{arg} 缺少仓库参数。')
            repo_url = argv[i + 1]
            i += 2
        elif arg.startswith(('--repo=', '-r=')):
            repo_url = arg.split('=', 1)[1]
            i += 1
        elif arg in ('-u', '--user'):
            if i + 1 >= len(argv):
                raise store.CredPortError(f'{arg} 缺少账号参数。')
            user = argv[i + 1]
            i += 2
        elif arg.startswith(('--user=', '-u=')):
            user = arg.split('=', 1)[1]
            i += 1
        elif arg.startswith('-'):
            break
        else:
            break
    return repo_url, user, help_requested, argv[i:]


def _git_base(profile):
    return ['git', '-c', f"user.name={profile['name']}", '-c', f"user.email={profile['email']}",
            '-c', 'user.useConfigOnly=true']


def _clone_arg_index(args):
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == '--':
            return i + 1 if i + 1 < len(args) else None
        if arg in CLONE_VAL_FLAGS:
            i += 2
        elif arg.startswith('-'):
            i += 1
        else:
            return i
    return None


def _run_git_clone(cmd, repo_url, user):
    idx = _clone_arg_index(cmd[1:])
    pos_idx = (idx + 1) if idx is not None else None
    if repo_url is None:
        if pos_idx is None:
            raise store.CredPortError('git clone 需要提供仓库 URL 或 -r <repo>。')
        profile = resolve(cmd[pos_idx], user)
        clone_args = [*cmd[1:pos_idx], profile['ssh_url'], *cmd[pos_idx + 1:]]
    else:
        profile = resolve(repo_url, user)
        if pos_idx is not None and ('://' in cmd[pos_idx] or cmd[pos_idx].startswith('git@')):
            parsed = parse_repo_url(cmd[pos_idx], allow_shorthand=False)
            if _target_id(parsed) != _target_id(profile):
                raise store.CredPortError('clone 的目标 URL 与 -r 不一致，已停止。')
            clone_args = [*cmd[1:pos_idx], profile['ssh_url'], *cmd[pos_idx + 1:]]
        elif pos_idx is not None:
            clone_args = [*cmd[1:pos_idx], profile['ssh_url'], *cmd[pos_idx:]]
        else:
            clone_args = [*cmd[1:], profile['ssh_url']]
    key = store.read_secret(profile['ssh_secret'])
    with ssh.mapped_ssh(profile['host'], key) as ssh_cmd:
        full_cmd = [*_git_base(profile), '-c', f'core.sshCommand={shlex.join(ssh_cmd)}',
                    '-c', 'submodule.recurse=false', 'clone', *clone_args]
        return store.run_child(full_cmd, store.clean_env())


def _find_remote_name(args):
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == '--':
            return args[i + 1] if i + 1 < len(args) else 'origin'
        if arg in REMOTE_VAL_FLAGS:
            i += 2
        elif arg.startswith('-'):
            i += 1
        else:
            return arg
    return 'origin'


def _run_git_remote(cmd, repo_url, user):
    action = cmd[0]
    if any(arg.split('=', 1)[0] in ('--all', '--mirror', '--multiple', '--repo') for arg in cmd[1:]):
        raise store.CredPortError('远程操作不能使用 --all / --mirror / --multiple / --repo。')
    remote = _find_remote_name(cmd[1:])
    get_url = ['git', 'remote', 'get-url', '--all'] + (['--push'] if action == 'push' else []) + [remote]
    res = _capture(get_url)
    urls = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    if res.returncode or not urls:
        raise store.CredPortError(f'remote {remote} 不存在或缺少 URL。')
    profile = resolve(repo_url if repo_url is not None else urls[0], user)
    base = _git_base(profile)
    for url in urls:
        parsed = parse_repo_url(url)
        if _target_id(parsed) != _target_id(profile):
            raise store.CredPortError(f'remote {remote} 的仓库地址与目标不一致，已停止。')
        base.extend(['-c', f"url.{profile['ssh_url']}.insteadOf={url}"])
    key = store.read_secret(profile['ssh_secret'])
    with ssh.mapped_ssh(profile['host'], key) as ssh_cmd:
        full_cmd = [*base, '-c', f'core.sshCommand={shlex.join(ssh_cmd)}',
                    '-c', 'submodule.recurse=false', *cmd]
        return store.run_child(full_cmd, store.clean_env())


def cli_git(argv):
    repo_url, user, help_requested, cmd = _split_prefix_flags(argv)
    if help_requested or not cmd:
        print('用法: credport git [-r <repo>] [-u <user>] [--] <git子命令...>\n'
              '示例:\n'
              '  credport git clone git@github.com:alice/site.git\n'
              '  credport git status\n'
              '  credport git -u alice push origin main')
        return 0
    if cmd[0] == 'git':
        cmd = cmd[1:]
    if not cmd:
        raise store.CredPortError('缺少 git 子命令。')
    action = cmd[0]
    if action == 'clone':
        return _run_git_clone(cmd, repo_url, user)
    if action in {'fetch', 'pull', 'push', 'ls-remote'}:
        return _run_git_remote(cmd, repo_url, user)
    profile = resolve(repo_url, user)
    if repo_url is not None:
        remotes = _capture(['git', 'remote'])
        if remotes.returncode == 0 and remotes.stdout.strip():
            matched = False
            for r in remotes.stdout.splitlines():
                r_urls = _capture(['git', 'remote', 'get-url', '--all', r.strip()])
                for u in r_urls.stdout.splitlines():
                    try:
                        matched |= _target_id(parse_repo_url(u.strip())) == _target_id(profile)
                    except store.CredPortError:
                        continue
            if not matched:
                raise store.CredPortError('当前仓库的 remote 与 -r 不一致，已停止。')
    return store.run_child([*_git_base(profile), *cmd], store.clean_env())


def _gh_env(profile):
    token = store.read_token(profile['token_secret'])
    env = store.clean_env()
    field = 'GH_TOKEN' if profile['host'] == 'github.com' or profile['host'].endswith('.ghe.com') else 'GH_ENTERPRISE_TOKEN'
    env.update({
        field: token,
        'GH_HOST': profile['host'],
        'GH_REPO': f"{profile['host']}/{profile['full_name']}",
        'GH_PROMPT_DISABLED': '1',
        'GH_NO_UPDATE_NOTIFIER': '1',
    })
    return token, env


def _api_json(host, env, path):
    res = _capture(['gh', 'api', '--hostname', host, '--method', 'GET', path], env=env)
    if res.returncode:
        raise store.CredPortError(f'GitHub API 核验失败（GET {path}），请检查网络或 Token 权限。')
    try:
        return json.loads(res.stdout, object_pairs_hook=store.unique_object)
    except ValueError:
        raise store.CredPortError('GitHub API 未返回有效 JSON。') from None


def verify(profile, only=None, account_only=False):
    result = {'verified': True, 'host': profile['host'], 'user': profile['user'], 'repository_checked': False}
    if only != 'ssh':
        _, env = _gh_env(profile)
        user_obj = _api_json(profile['host'], env, 'user')
        if not isinstance(user_obj, dict) or str(user_obj.get('login', '')).lower() != profile['user'].lower():
            raise store.CredPortError('API Token 对应的实际 GitHub 账号与配置不符。')
        result['api_user'] = profile['user']
        if not account_only:
            repo_obj = _api_json(profile['host'], env, f"repos/{profile['full_name']}")
            if not isinstance(repo_obj, dict) or str(repo_obj.get('full_name', '')).lower() != profile['full_name'].lower():
                raise store.CredPortError('实际仓库与目标不一致。')
            result.update(repository_checked=True, full_name=profile['full_name'])
    if only != 'api':
        key = store.read_secret(profile['ssh_secret'])
        with ssh.mapped_ssh(profile['host'], key) as ssh_cmd:
            res = _capture([*ssh_cmd, '-T', f"git@{profile['host']}"])
            if 'Host key verification failed' in res.stderr:
                raise store.CredPortError('SSH 主机密钥核验失败，请检查 ~/.ssh/known_hosts。')
            greeting = re.search(r"Hi ([^!\s]+)! You've successfully authenticated", res.stdout + res.stderr)
            if not greeting or greeting.group(1).lower() != profile['user'].lower():
                raise store.CredPortError('SSH 实际登录账号与配置不符或认证失败。')
            result['ssh_user'] = profile['user']
    return result


def _expand_api_path(cmd, profile):
    args = list(cmd)
    i = 1
    while i < len(args):
        arg = args[i]
        if arg == '--':
            if i + 1 < len(args):
                args[i + 1] = args[i + 1].replace('{owner}', profile['owner']).replace('{repo}', profile['repo'])
            break
        if arg in GH_API_VAL_FLAGS:
            i += 2
        elif arg.startswith('-'):
            i += 1
        else:
            args[i] = arg.replace('{owner}', profile['owner']).replace('{repo}', profile['repo'])
            break
    return args


def _cli_gh_builtin(sub, rest, repo_url=None, user=None):
    parser = argparse.ArgumentParser(prog=f'credport gh {sub}')
    if sub == 'add':
        parser.add_argument('user')
        parser.add_argument('--name', required=True)
        parser.add_argument('--email', required=True)
        parser.add_argument('--host', default='github.com')
        args = parser.parse_args(rest)
        host = args.host.lower()
        _validate_account(host, args.user, args.name, args.email)
        cfg = store.load_config(required=False)
        accounts = parse_accounts(cfg['github'])
        if (host, args.user.lower()) in accounts:
            raise store.CredPortError(f'GitHub 账号 {host}/{args.user} 已存在。')
        key = account_key(host, args.user)
        entry = {'host': host, 'name': args.name.strip(), 'email': args.email}
        cfg['github'][key] = entry
        store.save_config(cfg)
        print(f'已添加 GitHub 账号 {key}。请继续录入凭据：\n'
              f'  credport gh set-token {args.user}' + (f' --host {host}' if host != 'github.com' else '') + '\n'
              f'  credport gh set-ssh {args.user}' + (f' --host {host}' if host != 'github.com' else '') + ' < ~/.ssh/id_ed25519')
        return 0

    if sub in ('rm', 'set-token', 'set-ssh'):
        parser.add_argument('user')
        parser.add_argument('--host', default='github.com')
        if sub == 'rm':
            parser.add_argument('--keep-secrets', action='store_true')
        args = parser.parse_args(rest)
        host = args.host.lower()
        cfg = store.load_config(required=True)
        accounts = parse_accounts(cfg['github'])
        entry = accounts.get((host, args.user.lower()))
        if not entry:
            raise store.CredPortError(f'未找到 GitHub 账号 {host}/{args.user}。')
        if sub == 'rm':
            del cfg['github'][entry['key']]
            store.save_config(cfg)
            if not args.keep_secrets:
                store.delete_secret(entry['token_secret'])
                store.delete_secret(entry['ssh_secret'])
            print(f"已移除 GitHub 账号 {entry['key']}。")
        elif sub == 'set-token':
            raw = store.read_secret_input(f"GitHub Token ({entry['user']}，输入隐藏): ", allow_tty=True)
            token = store.validate_token(raw)
            path = store.write_secret(entry['token_secret'], token.encode('utf-8'))
            print(f'已保存 Token 至 {path}。')
        else:
            raw = store.read_secret_input('', allow_tty=False)
            normalized = ssh.validate_ssh_key(raw)
            path = store.write_secret(entry['ssh_secret'], normalized)
            print(f'已保存 SSH 私钥至 {path}。')
        return 0

    parser.add_argument('-r', '--repo', default=repo_url)
    parser.add_argument('-u', '--user', default=user)
    parser.add_argument('--json', action='store_true')
    if sub == 'check':
        parser.add_argument('--only', choices=['api', 'ssh'])
        parser.add_argument('--account-only', action='store_true')
    args = parser.parse_args(rest)
    profile = resolve(args.repo, args.user)
    out = profile if sub == 'resolve' else verify(profile, args.only, args.account_only)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cli_gh(argv):
    if argv and argv[0] in GH_BUILTINS:
        return _cli_gh_builtin(argv[0], argv[1:])
    repo_url, user, help_requested, cmd = _split_prefix_flags(argv)
    if help_requested or not cmd:
        print('用法: credport gh [-r <repo>] [-u <user>] <gh子命令...>\n'
              '      credport gh <add|rm|set-token|set-ssh|resolve|check> ...\n'
              '示例:\n'
              '  credport gh add alice --name "Alice" --email alice@example.com\n'
              '  credport gh set-token alice\n'
              '  credport gh set-ssh alice < ~/.ssh/id_ed25519\n'
              '  credport gh pr list\n'
              '  credport gh api repos/{owner}/{repo}')
        return 0
    if cmd[0] in ('resolve', 'check'):
        return _cli_gh_builtin(cmd[0], cmd[1:], repo_url=repo_url, user=user)
    if cmd[0] == 'gh':
        cmd = cmd[1:]
    if not cmd:
        raise store.CredPortError('缺少 gh 子命令。')
    if any(arg in ('-R', '--repo', '--hostname') or arg.startswith(('-R', '--repo=', '--hostname=')) for arg in cmd):
        raise store.CredPortError('仓库与主机由 CredPort 固定，不能在 gh 参数中覆盖 -R / --repo / --hostname。')
    profile = resolve(repo_url, user)
    if cmd[0] == 'api':
        cmd = _expand_api_path(cmd, profile)
    token, env = _gh_env(profile)
    return store.run_child(['gh', *cmd], env, redact=(token,))
