"""Select Cloudflare credentials by exact DNS labels."""
import json
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

import http_service
from profiles import current, hostname, parse_domains
from runtime import ConfigError, clean_environment, forward
from vault import read_token


API_BASE = "https://api.cloudflare.com/client/v4"


def resolve(domain):
    domain = hostname(domain)
    doc = current()
    if 'cloudflare' not in doc:
        raise ConfigError('没有导入 Cloudflare 域名。')
    entries = parse_domains(doc['cloudflare'])
    matches = [root for root in entries if domain == root or domain.endswith("." + root)]
    if not matches:
        raise ConfigError(f"全局配置未包含 {domain} 对应的域名；不会使用其他凭据。")
    root = max(matches, key=len)
    return {"domain": domain, "root_domain": root, **entries[root]}


def redact(text, token):
    return text.replace(token, "[REDACTED]")


def run_command(profile, command):
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        raise ConfigError("run 后需要提供命令，例如 -- npx wrangler tail WORKER_NAME。")
    token = read_token(profile["token_ref"])
    env = clean_environment()
    env.update(CLOUDFLARE_API_TOKEN=token, CLOUDFLARE_ACCOUNT_ID=profile["account_id"],
               CLOUDFLARE_ZONE_ID=profile["zone_id"])
    return forward(command, env, token)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api_request(profile, method, path, data_file=None):
    path = path.replace("{account_id}", profile["account_id"]).replace("{zone_id}", profile["zone_id"])
    parsed = urllib.parse.urlsplit(path)
    if not path.startswith("/") or parsed.scheme or parsed.netloc or parsed.fragment:
        raise ConfigError("API 路径必须是相对 Cloudflare API 的绝对路径。")
    allowed = (f'/accounts/{profile["account_id"]}', f'/zones/{profile["zone_id"]}')
    user_token_verify = method == "GET" and parsed.path == "/user/tokens/verify" and not parsed.query
    if not user_token_verify and not any(parsed.path == prefix or parsed.path.startswith(prefix + "/") for prefix in allowed):
        raise ConfigError("API 路径必须使用当前域名配置的 account_id 或 zone_id，或 GET /user/tokens/verify。")
    if "\\" in path or any(segment in (".", "..") for segment in urllib.parse.unquote(parsed.path).split("/")):
        raise ConfigError("API 路径不能包含目录跳转。")
    body = None
    if data_file:
        try:
            body = Path(data_file).read_bytes()
            json.loads(body)
        except (OSError, ValueError):
            raise ConfigError("请求数据文件必须是可读取的 JSON 文件。") from None
    token = read_token(profile["token_ref"])
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(API_BASE + path, data=body, headers=headers, method=method)
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=30) as response:
            output = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        print(f"Cloudflare API 返回 HTTP {exc.code}。", file=sys.stderr)
        print(redact(exc.read().decode("utf-8", errors="replace"), token), file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError):
        raise ConfigError("无法连接 Cloudflare API，请检查网络或代理设置。") from None
    print(redact(output, token))
    try:
        return 1 if json.loads(output).get("success") is False else 0
    except (ValueError, AttributeError):
        return 0


def check(profile):
    token = read_token(profile['token_ref'])
    result = http_service.request_json('api.cloudflare.com', '/client/v4/zones/' + profile['zone_id'],
                                       {'Authorization': 'Bearer ' + token})
    zone = result.get('result')
    if (result.get('success') is not True or not isinstance(zone, dict)
            or zone.get('id') != profile['zone_id'] or zone.get('name') != profile['root_domain']
            or not isinstance(zone.get('account'), dict) or zone['account'].get('id') != profile['account_id']):
        raise ConfigError('Cloudflare 域名、Zone 或账户不符。')
    return dict(verified=True, **profile)


def execute(args):
    profile = resolve(args.domain)
    if args.action == 'resolve':
        return profile
    elif args.action == 'check':
        return check(profile)
    elif args.action == 'run':
        return run_command(profile, args.command)
    elif args.action == 'api':
        return api_request(profile, args.method, args.path, args.data_file)
    else:
        raise ConfigError('未知操作。请运行 credport providers describe cloudflare。')
