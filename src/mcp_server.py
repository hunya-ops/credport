"""Line-delimited MCP stdio endpoint. stdout belongs exclusively to JSON-RPC."""
import json
import subprocess
import sys

import mcp_access
import mcp_client
import session_check
from profiles import MappingAccessError
from runtime import ConfigError, VERSION, unique_object


VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
LIMIT = 64 * 1024
INSTRUCTIONS = ('用 resolve_target 查询已授权目标的本地映射。等待审批、被拒绝或绑定变化时停止，'
                '不要自行授权、绕过限制或索取密钥。')
HUB_HINT = ('在可信终端将 mcpServers.credport 合并到 ~/.gemini/config/mcp_config.json。'
            '新建 Hub 交互会话，首次查询时仅审批 credport/resolve_target。')


def add_cli(actions):
    parser = actions.add_parser('mcp', help='管理本机 MCP 查询范围、目标授权及 stdio 服务')
    modes = parser.add_subparsers(dest='mode', required=True)
    for name, help_text in [('grant', '授权一个确切的目标'), ('revoke', '撤销一个目标的授权')]:
        sub = modes.add_parser(name, help=help_text)
        sub.add_argument('service', choices=mcp_access.SERVICES)
        sub.add_argument('target', help='仓库 URL、完整域名或 GitLab 配置名')
        if name == 'grant':
            sub.add_argument('--user', help='固定 GitHub 账号，组织仓库需要明确指定')
            sub.add_argument('--verify', action='store_true', help='允许为该目标执行指定远端 GET 核验')
            sub.add_argument('--replace', action='store_true', help='替换该目标已有的身份或权限')
    for name, label in [('grant-scope', '允许本地查询'), ('revoke-scope', '撤销本地查询范围')]:
        sub = modes.add_parser(name, help=label + '（GitHub 账号或 Cloudflare Zone）',
                               description='范围仅用于本地匹配。精确目标授权独立管理，联网核验须单独授权。')
        sub.add_argument('--github', nargs='+', metavar='账号', help='GitHub.com 个人账号，覆盖该账号名下的仓库')
        sub.add_argument('--cloudflare', nargs='+', metavar='Zone', help='已登记的根域，覆盖匹配此 Zone 的子域')
        if name == 'grant-scope':
            sub.add_argument('--replace', action='store_true', help='确认更新已改变的范围绑定')
        sub.add_argument('--dry-run', action='store_true', help='预览范围，不保存')
    modes.add_parser('list', help='列出本用户的范围、精确授权和排除项')
    config = modes.add_parser('config', help='输出客户端配置片段，不写文件', epilog=HUB_HINT)
    config.add_argument('client', choices=('codex', 'antigravity', 'antigravity-hub'))
    serve = modes.add_parser('serve', help='在标准输入输出上启动 MCP，默认仅本地查询')
    for sub in (config, serve):
        sub.add_argument('--enable-verify', action='store_true', help='启用需另行授权的远端只读核验工具')


def run(args):
    if args.mode == 'serve':
        serve(sys.stdin.buffer, sys.stdout, args.enable_verify)
    elif args.mode == 'config':
        server = mcp_client.local_server(args.enable_verify)
        if args.client == 'codex':
            print(mcp_client.codex_block(server), end='')
        else:
            print(json.dumps({'mcpServers': {'credport': server}}, ensure_ascii=False, indent=2))
            if sys.stdout.isatty() and sys.stderr.isatty():
                print(HUB_HINT, file=sys.stderr)
    else:
        mcp_access.manage(args)


def tool(remote):
    description = ('使用主机凭据通过 HTTPS GET 核验指定目标可读性。需明确授权，不验证写权限。' if remote else
                   '仅查本机登记的 GitHub 提交身份、Cloudflare Zone 或 GitLab 项目 ID，不联网，不解密。')
    properties = {
        'service': dict(type='string', enum=list(mcp_access.SERVICES)),
        'target': dict(type='string', minLength=1, maxLength=512,
                       description='GitHub.com 完整仓库 URL、Cloudflare 完整域名或 GitLab 配置名'),
    }
    return dict(name='verify_target' if remote else 'resolve_target', description=description,
                inputSchema=dict(type='object', properties=properties, required=list(properties),
                                 additionalProperties=False),
                annotations=dict(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                                 openWorldHint=remote))


def failure(message):
    return dict(isError=True, content=[dict(type='text', text=message)])


def call(params, enable_verify, query=None):
    if params.keys() - {'name', 'arguments', '_meta'}:
        return failure('工具参数无效。')
    name = params.get('name')
    remote = name == 'verify_target'
    if name != 'resolve_target' and not (enable_verify and remote):
        return failure('未提供该工具。')
    args = params.get('arguments')
    if (not isinstance(args, dict) or args.keys() != {'service', 'target'}
            or args['service'] not in mcp_access.SERVICES):
        return failure('仅接受 service 和 target。')
    try:
        data = (query or mcp_access.query)(args['service'], args['target'], remote=remote)
    except mcp_access.Denied as error:
        return failure(str(error))
    except MappingAccessError:
        return failure('当前进程无法读取映射。请在可信终端核对权限，勿直接重新录入。')
    except (OSError, ConfigError, subprocess.TimeoutExpired):
        return failure('未能核验目标，请在可信终端检查授权、映射及依赖。')
    if not remote and query is None:
        session_check.notify(data)
    return dict(isError=False, content=[dict(type='text', text=json.dumps(data, ensure_ascii=False))])


def error(code, message, request_id=None):
    return dict(jsonrpc='2.0', id=request_id, error=dict(code=code, message=message))


class Session:
    def __init__(self, enable_verify, query=None):
        self.query = query
        self.enable_verify = enable_verify
        self.phase = 'new'

    def respond(self, req):
        if (not isinstance(req, dict) or req.get('jsonrpc') != '2.0'
                or not isinstance(req.get('method'), str)):
            return error(-32600, 'Invalid Request')
        method = req['method']
        params = req.get('params', {})
        if 'id' not in req:
            if method == 'notifications/initialized' and self.phase == 'starting' and isinstance(params, dict):
                self.phase = 'ready'
            return None
        rid = req['id']
        if type(rid) not in (int, str):
            return error(-32600, 'Invalid Request')
        if not isinstance(params, dict):
            return error(-32602, 'Invalid params', rid)
        if method == 'ping':
            result = {}
        elif method == 'initialize':
            version = params.get('protocolVersion')
            if self.phase != 'new' or not isinstance(version, str):
                return error(-32602, 'Invalid initialization', rid)
            self.phase = 'starting'
            instructions = INSTRUCTIONS
            if self.enable_verify:
                instructions += '仅经用户明确授权联网时使用 verify_target，只读核验不能证明写权限。'
            result = dict(protocolVersion=version if version in VERSIONS else VERSIONS[0], instructions=instructions,
                          capabilities={'tools': {}}, serverInfo=dict(name='credport', version=VERSION))
        elif self.phase != 'ready':
            return error(-32002, 'Server not initialized', rid)
        elif method == 'tools/list':
            result = dict(tools=[tool(False)] + ([tool(True)] if self.enable_verify else []))
        elif method == 'tools/call':
            result = call(params, self.enable_verify, self.query)
        else:
            return error(-32601, 'Method not found', rid)
        return dict(jsonrpc='2.0', id=rid, result=result)


def reject_constant(value):
    raise ValueError('Invalid JSON number')


def serve(source, output, enable_verify=False, *, query=None):
    session = Session(enable_verify, query)
    while line := source.readline(LIMIT + 1):
        if len(line) > LIMIT:
            while line and not line.endswith(b'\n'):
                line = source.readline(LIMIT + 1)
            response = error(-32600, 'Message too large')
        else:
            try:
                req = json.loads(line.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=reject_constant)
            except (ValueError, RecursionError):
                response = error(-32700, 'Parse error')
            else:
                try:
                    response = session.respond(req)
                except Exception:
                    # Never forward provider responses, local paths or tracebacks.
                    response = error(-32603, 'Internal error', req.get('id') if isinstance(req, dict) else None)
        if response is not None:
            print(json.dumps(response, separators=(',', ':')), file=output, flush=True)
