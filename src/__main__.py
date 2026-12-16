"""CredPort CLI entry point."""
import argparse
import json
import os
from pathlib import Path
import resource
import shutil
import stat
import subprocess
import sys

import cloudflare
import github
import store


def _want_json(argv):
    head = argv[:argv.index('--')] if '--' in argv else argv
    return '--json' in head


def _ls(argv):
    p = argparse.ArgumentParser(prog='credport ls')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    cfg = store.load_config(required=False)
    gh_accounts = github.parse_accounts(cfg['github'])
    _, cf_profiles = cloudflare.parse_profiles(cfg['cloudflare'])
    gh_rows = [{
        'key': a['key'], 'host': a['host'], 'user': a['user'],
        'name': a['name'], 'email': a['email'],
        'token': store.secret_status(a['token_secret']),
        'ssh': store.secret_status(a['ssh_secret']),
    } for a in gh_accounts.values()]
    cf_rows = [{
        'profile': name, 'account_id': c['account_id'], 'zones': c['zones'],
        'token': store.secret_status(c['token_secret']),
    } for name, c in cf_profiles.items()]
    if args.json:
        print(json.dumps({'github': gh_rows, 'cloudflare': cf_rows}, ensure_ascii=False, indent=2))
        return 0
    if not gh_rows and not cf_rows:
        print('尚未配置任何账号。运行 credport gh add 或 credport cf add 开始。')
        return 0
    if gh_rows:
        print('GitHub:')
        for r in gh_rows:
            print(f"  {r['key']}  ({r['name']} <{r['email']}>)  token={r['token']}  ssh={r['ssh']}")
    if cf_rows:
        print('Cloudflare:')
        for r in cf_rows:
            zones = ', '.join(r['zones'])
            print(f"  {r['profile']}  account={r['account_id']}  zones=[{zones}]  token={r['token']}")
    return 0


def _ssh_known_hosts_ok(host):
    ssh_dir = Path.home() / '.ssh'
    candidates = (ssh_dir / 'known_hosts', ssh_dir / 'known_hosts2',
                  Path('/etc/ssh/ssh_known_hosts'), Path('/etc/ssh/ssh_known_hosts2'))
    for path in candidates:
        try:
            if not stat.S_ISREG(path.stat().st_mode):
                continue
            with path.open('rb') as stream:
                res = subprocess.run(['/usr/bin/ssh-keygen', '-F', host, '-l', '-f', '/dev/stdin'],
                                     stdin=stream, capture_output=True, timeout=5, env={'LC_ALL': 'C'})
            if res.returncode == 0 and any(line and not line.startswith(b'#') for line in res.stdout.splitlines()):
                return True
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False


def _doctor(argv):
    p = argparse.ArgumentParser(prog='credport doctor')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    cfg_status, cfg = 'ok', {'github': {}, 'cloudflare': {}}
    if not os.path.lexists(store.config_path()):
        cfg_status = 'missing'
    else:
        try:
            cfg = store.load_config(required=True)
            github.parse_accounts(cfg['github'])
            cloudflare.parse_profiles(cfg['cloudflare'])
            if not cfg['github'] and not cfg['cloudflare']:
                cfg_status = 'empty'
        except store.CredPortError:
            cfg_status = 'invalid'

    gh_accounts = github.parse_accounts(cfg['github']) if cfg_status in ('ok', 'empty') else {}
    _, cf_profiles = cloudflare.parse_profiles(cfg['cloudflare']) if cfg_status in ('ok', 'empty') else ({}, {})
    secrets = {}
    for a in gh_accounts.values():
        secrets[a['token_secret']] = store.secret_status(a['token_secret'])
        secrets[a['ssh_secret']] = store.secret_status(a['ssh_secret'])
    for c in cf_profiles.values():
        secrets[c['token_secret']] = store.secret_status(c['token_secret'])

    tools = {t: bool(shutil.which(t)) for t in ('git', 'gh', '/usr/bin/ssh', '/usr/bin/ssh-agent', '/usr/bin/ssh-add', '/usr/bin/ssh-keygen')}
    known = {a['host']: _ssh_known_hosts_ok(a['host']) for a in gh_accounts.values()}
    ready = (cfg_status == 'ok' and all(tools.values())
             and all(v == 'ok' for v in secrets.values()) and all(known.values()))
    report = {'version': store.VERSION, 'config': cfg_status, 'config_path': str(store.config_path()),
              'secrets': secrets, 'tools': tools, 'known_hosts': known, 'ready': ready}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"配置 ({store.config_path()}): {cfg_status}")
        for k, v in secrets.items():
            print(f'  凭据 {k}: {v}')
        for t, ok in tools.items():
            if not ok:
                print(f'  缺少工具: {t}')
        for h, ok in known.items():
            if not ok:
                print(f'  缺少 SSH known_hosts 记录: {h}')
        print('状态: ' + ('就绪' if ready else '存在未就绪项'))
    return 0 if ready else 1


def _usage():
    print(f'credport {store.VERSION} — 多账号防串号凭据路由 CLI\n\n'
          '用法:\n'
          '  credport git [-r <repo>] [-u <user>] <git命令...>   按仓库路由 SSH 与提交身份\n'
          '  credport gh  [-r <repo>] [-u <user>] <gh命令...>    按仓库注入 Token 运行 gh\n'
          '  credport gh  <add|rm|set-token|set-ssh|resolve|check> ...\n'
          '  credport cf  <resolve|check|api|run|add|rm|set-token> ...\n'
          '  credport ls  [--json]                               列出已登记配置与凭据状态\n'
          '  credport doctor [--json]                            检查本机配置、工具与权限\n'
          '  credport --version')


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    argv = sys.argv[1:]
    if not argv or argv[0] in ('-h', '--help'):
        _usage()
        return 0
    if argv[0] in ('-V', '--version'):
        print(f'credport {store.VERSION}')
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == 'git':
        return github.cli_git(rest)
    if cmd == 'gh':
        return github.cli_gh(rest)
    if cmd == 'cf':
        return cloudflare.cli_cf(rest)
    if cmd == 'ls':
        return _ls(rest)
    if cmd == 'doctor':
        return _doctor(rest)
    raise store.CredPortError(f'未知命令：{cmd}。运行 credport --help 查看用法。')


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except SystemExit:
        raise
    except store.CredPortError as exc:
        if _want_json(sys.argv[1:]):
            print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        else:
            print(f'错误：{exc}', file=sys.stderr)
        sys.exit(1)
    except (OSError, subprocess.TimeoutExpired) as exc:
        msg = f'操作失败（{type(exc).__name__}），请检查权限与依赖。'
        if _want_json(sys.argv[1:]):
            print(json.dumps({'error': msg}, ensure_ascii=False), file=sys.stderr)
        else:
            print(f'错误：{msg}', file=sys.stderr)
        sys.exit(1)
