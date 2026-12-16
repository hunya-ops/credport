"""Cloudflare multi-profile routing by longest DNS domain label."""
import argparse
import http.client
import json
from pathlib import Path
import re
import ssl
import sys
import urllib.parse

import store

MAX_BYTES = 2 * 1024 * 1024


def normalize_domain(value):
    if not isinstance(value, str):
        raise store.CredPortError('域名必须是字符串。')
    domain = value.strip().rstrip('.').lower()
    try:
        domain = domain.encode('idna').decode('ascii')
    except UnicodeError:
        raise store.CredPortError('域名格式无效。') from None
    labels = domain.split('.')
    if (len(domain) > 253 or len(labels) < 2
            or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', lbl) for lbl in labels)):
        raise store.CredPortError('请提供完整域名（如 app.example.com），不要含协议或路径。')
    if domain == 'workers.dev' or domain.endswith('.workers.dev'):
        raise store.CredPortError('请使用项目自有域名，不支持 workers.dev。')
    return domain


def validate_hex32(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-fA-F]{32}', value):
        raise store.CredPortError(f'{label} 必须是 32 位十六进制字符串。')
    return value.lower()


def secret_name(profile):
    return f'cf-{profile}.token'


def parse_profiles(raw):
    domains, profiles, seen_profiles = {}, {}, set()
    for name, entry in raw.items():
        if not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}', name):
            raise store.CredPortError(f'Cloudflare 配置名无效：{name}')
        key_lower = name.lower()
        if key_lower in seen_profiles:
            raise store.CredPortError(f'Cloudflare 配置 {name} 重复（忽略大小写）。')
        seen_profiles.add(key_lower)
        if not isinstance(entry, dict) or set(entry) != {'account_id', 'zones'} or not isinstance(entry['zones'], dict) or not entry['zones']:
            raise store.CredPortError(f'Cloudflare 配置 {name} 须包含 account_id 和非空 zones。')
        account_id = validate_hex32(entry['account_id'], 'account_id')
        norm_zones = {}
        for dom, zid in entry['zones'].items():
            root = normalize_domain(dom)
            zone_id = validate_hex32(zid, 'zone_id')
            if root in domains:
                raise store.CredPortError(f'域名 {root} 在多个 Cloudflare 配置中重复。')
            norm_zones[root] = zone_id
            domains[root] = {'profile': name, 'account_id': account_id, 'zone_id': zone_id,
                             'token_secret': secret_name(name)}
        profiles[name] = {'account_id': account_id, 'zones': norm_zones, 'token_secret': secret_name(name)}
    return domains, profiles


def resolve(domain):
    target = normalize_domain(domain)
    cfg = store.load_config(required=True)
    domains, _ = parse_profiles(cfg['cloudflare'])
    if not domains:
        raise store.CredPortError('尚未登记 Cloudflare 配置，请先运行 credport cf add。')
    matches = [root for root in domains if target == root or target.endswith('.' + root)]
    if not matches:
        raise store.CredPortError(f'未找到匹配 {target} 的 Cloudflare 配置；不会回退到其他凭据。')
    root = max(matches, key=len)
    return {'domain': target, 'root_domain': root, **domains[root]}


def https_json(method, path, token, body=None):
    headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
    if body is not None:
        headers['Content-Type'] = 'application/json'
    conn = http.client.HTTPSConnection('api.cloudflare.com', timeout=30)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise store.CredPortError('Cloudflare API 响应过大。')
        text = raw.decode('utf-8', errors='replace').replace(token, '[REDACTED]')
    except store.CredPortError:
        raise
    except ssl.SSLCertVerificationError:
        raise store.CredPortError('Cloudflare API TLS 证书校验失败，请检查系统或 Python 的 CA 证书配置。') from None
    except (OSError, http.client.HTTPException):
        raise store.CredPortError('无法连接 Cloudflare API，请检查网络。') from None
    finally:
        conn.close()
    try:
        data = json.loads(text, object_pairs_hook=store.unique_object)
    except ValueError:
        data = None
    return resp.status, text, data


def _check(profile):
    token = store.read_token(profile['token_secret'])
    status, _, data = https_json('GET', f"/client/v4/zones/{profile['zone_id']}", token)
    zone = data.get('result') if isinstance(data, dict) else None
    if (status != 200 or not isinstance(data, dict) or data.get('success') is not True
            or not isinstance(zone, dict) or zone.get('id') != profile['zone_id']
            or zone.get('name') != profile['root_domain']
            or not isinstance(zone.get('account'), dict)
            or zone['account'].get('id') != profile['account_id']):
        raise store.CredPortError('Cloudflare 域名、Zone 或账户核验失败。')
    return {'verified': True, **profile}


def _api(profile, method, path, data_file=None):
    expanded = path.replace('{account_id}', profile['account_id']).replace('{zone_id}', profile['zone_id'])
    parsed = urllib.parse.urlsplit(expanded)
    if not expanded.startswith('/') or parsed.scheme or parsed.netloc or parsed.fragment:
        raise store.CredPortError('API 路径必须是以 / 开头的相对路径。')
    if '\\' in expanded or any(seg in ('.', '..') for seg in urllib.parse.unquote(parsed.path).split('/')):
        raise store.CredPortError('API 路径不能包含目录跳转。')
    allowed = (f"/accounts/{profile['account_id']}", f"/zones/{profile['zone_id']}")
    verify_tok = method == 'GET' and parsed.path == '/user/tokens/verify' and not parsed.query
    if not verify_tok and not any(parsed.path == p or parsed.path.startswith(p + '/') for p in allowed):
        raise store.CredPortError('API 路径须限定在当前 account_id / zone_id 下，或 GET /user/tokens/verify。')
    body = None
    if data_file:
        try:
            body = Path(data_file).read_bytes()
            json.loads(body)
        except (OSError, ValueError):
            raise store.CredPortError('请求数据文件必须是可读的 JSON 文件。') from None
    token = store.read_token(profile['token_secret'])
    full_path = '/client/v4' + expanded
    status, text, data = https_json(method, full_path, token, body=body)
    if status >= 400:
        print(f'Cloudflare API 返回 HTTP {status}。', file=sys.stderr)
        print(text, file=sys.stderr)
        return 1
    print(text)
    if isinstance(data, dict) and data.get('success') is False:
        return 1
    return 0


def _run(profile, cmd):
    if cmd[:1] == ['--']:
        cmd = cmd[1:]
    if not cmd:
        raise store.CredPortError('run 后请提供要执行的命令。')
    token = store.read_token(profile['token_secret'])
    env = store.clean_env()
    env.update(CLOUDFLARE_API_TOKEN=token, CLOUDFLARE_ACCOUNT_ID=profile['account_id'],
               CLOUDFLARE_ZONE_ID=profile['zone_id'])
    return store.run_child(cmd, env, redact=(token,))


def cli_cf(argv):
    if not argv or argv[0] in ('-h', '--help'):
        print('用法: credport cf <子命令> ...\n'
              '子命令:\n'
              '  resolve <domain> [--json]\n'
              '  check <domain> [--json]\n'
              '  api <domain> <METHOD> <path> [--data-file FILE]\n'
              '  run <domain> -- <cmd...>\n'
              '  add <profile> --account <id> --zone <domain=zone_id> [--zone ...]\n'
              '  rm <profile> [--keep-secrets]\n'
              '  set-token <profile>')
        return 0
    sub, rest = argv[0], argv[1:]
    if sub in ('resolve', 'check'):
        p = argparse.ArgumentParser(prog=f'credport cf {sub}')
        p.add_argument('domain')
        p.add_argument('--json', action='store_true')
        args = p.parse_args(rest)
        prof = resolve(args.domain)
        out = prof if sub == 'resolve' else _check(prof)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if sub == 'api':
        p = argparse.ArgumentParser(prog='credport cf api')
        p.add_argument('domain')
        p.add_argument('method', choices=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
        p.add_argument('path')
        p.add_argument('--data-file')
        args = p.parse_args(rest)
        return _api(resolve(args.domain), args.method, args.path, args.data_file)
    if sub == 'run':
        if not rest or rest[0].startswith('-'):
            raise store.CredPortError('用法: credport cf run <domain> -- <cmd...>')
        return _run(resolve(rest[0]), rest[1:])
    if sub == 'add':
        p = argparse.ArgumentParser(prog='credport cf add')
        p.add_argument('profile')
        p.add_argument('--account', required=True)
        p.add_argument('--zone', action='append', required=True, help='格式: domain=zone_id')
        args = p.parse_args(rest)
        zones = {}
        for item in args.zone:
            if '=' not in item:
                raise store.CredPortError('--zone 格式须为 domain=zone_id。')
            dom, zid = item.split('=', 1)
            zones[normalize_domain(dom)] = validate_hex32(zid, 'zone_id')
        cfg = store.load_config(required=False)
        parse_profiles(cfg['cloudflare'])
        if any(k.lower() == args.profile.lower() for k in cfg['cloudflare']):
            raise store.CredPortError(f'Cloudflare 配置 {args.profile} 已存在。')
        cfg['cloudflare'][args.profile] = {'account_id': validate_hex32(args.account, 'account_id'), 'zones': zones}
        parse_profiles(cfg['cloudflare'])
        store.save_config(cfg)
        print(f'已添加 Cloudflare 配置 {args.profile}。请继续录入 Token：\n'
              f'  credport cf set-token {args.profile}')
        return 0
    if sub in ('rm', 'set-token'):
        p = argparse.ArgumentParser(prog=f'credport cf {sub}')
        p.add_argument('profile')
        if sub == 'rm':
            p.add_argument('--keep-secrets', action='store_true')
        args = p.parse_args(rest)
        cfg = store.load_config(required=True)
        parse_profiles(cfg['cloudflare'])
        profile_key = next((k for k in cfg['cloudflare'] if k.lower() == args.profile.lower()), None)
        if profile_key is None:
            raise store.CredPortError(f'未找到 Cloudflare 配置 {args.profile}。')
        if sub == 'rm':
            del cfg['cloudflare'][profile_key]
            store.save_config(cfg)
            if not args.keep_secrets:
                store.delete_secret(secret_name(profile_key))
            print(f'已移除 Cloudflare 配置 {profile_key}。')
        else:
            raw = store.read_secret_input(f'Cloudflare Token ({profile_key}，输入隐藏): ', allow_tty=True)
            token = store.validate_token(raw)
            path = store.write_secret(secret_name(profile_key), token.encode('utf-8'))
            print(f'已保存 Token 至 {path}。')
        return 0
    raise store.CredPortError(f'未知 cf 子命令：{sub}')
