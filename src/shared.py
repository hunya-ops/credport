"""Local broker. One bounded request per systemd-accepted connection, with kernel peer identity."""
import argparse
import json
from pathlib import Path
import socket
import struct
import sys

import mcp_access
import mcp_server
from runtime import ConfigError, VERSION, unique_object
import shared_access
import shared_ops


SOCKET = '/run/credport.sock'
LIMIT = 256 * 1024
RESPONSE = 8 * 1024 * 1024
FIELDS = {'resolve': (), 'verify': (), 'project': (), 'api': ('method', 'path', 'data'),
          'deploy': ('workflow', 'ref'), 'git-read': ('binding',), 'git-push': ('binding',)}


def peer(sock):
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('iII'))
    return struct.unpack('iII', raw)[1]


def send(sock, value, limit):
    data = json.dumps(value, allow_nan=False, separators=(',', ':')).encode()
    if len(data) > limit:
        raise ConfigError('共享请求或结果过大。')
    sock.sendall(struct.pack('!I', len(data)) + data)


def receive(sock, limit):
    def take(n):
        data = bytearray()
        while len(data) < n:
            chunk = sock.recv(n - len(data))
            if not chunk:
                raise ConfigError('共享服务连接中断。')
            data.extend(chunk)
        return data

    size, = struct.unpack('!I', take(4))
    if not 0 < size <= limit:
        raise ConfigError('共享请求或结果长度无效。')
    return json.loads(take(size).decode('utf-8'), object_pairs_hook=unique_object,
                      parse_constant=mcp_server.reject_constant)


def serve_one(sock):
    streaming = False

    def ready():
        nonlocal streaming
        streaming = True
        send(sock, {'ok': True}, RESPONSE)

    try:
        sock.settimeout(10)
        uid = peer(sock)
        request = receive(sock, LIMIT)
        if request == {'op': 'ping'}:
            return send(sock, {'ok': {'version': VERSION}}, RESPONSE)
        op = request['op']
        if request.keys() != {'op', 'service', 'target', *FIELDS[op]}:
            raise ConfigError('请求字段无效。')
        target, binding = shared_access.authorize(uid, request)
        if op in ('git-read', 'git-push'):
            return shared_ops.serve_git(sock, binding, op, ready)
        result = shared_ops.execute(request['service'], target, binding, request)
        send(sock, {'ok': result}, RESPONSE)
    except Exception:
        # No exceptions, request data, provider errors or tokens go into journald.
        if not streaming:
            try:
                send(sock, {'error': '共享操作未获授权或执行失败，请核对目标、授权、主机信任和凭据。'}, RESPONSE)
            except OSError:
                pass


def request(payload):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(100)
            sock.connect(SOCKET)
            if peer(sock) != 0:
                raise ConfigError('共享套接字未由系统服务管理。')
            send(sock, payload, LIMIT)
            response = receive(sock, RESPONSE)
            if 'error' in response:
                raise mcp_access.Denied(response['error'])
            if payload['op'] in ('git-read', 'git-push'):
                if response != {'ok': True}:
                    raise ConfigError('Git 连接被拒绝。')
                return shared_ops.relay(sock)
            return response['ok']
    except OSError:
        raise ConfigError('无法连接本机共享服务，请检查 credport.socket 和当前沙箱权限。') from None


def query(service, target, *, remote):
    result = request(dict(op='verify' if remote else 'resolve', service=service, target=target))
    result.pop('ssh_host', None)
    result.pop('binding', None)
    return result


def parser():
    root = argparse.ArgumentParser(prog='credport shared', description='一台 Linux 主机共用一个凭据库。')
    actions = root.add_subparsers(dest='mode', required=True, metavar='操作')
    def action(name, help_text):
        return actions.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)

    for op in ('install', 'upgrade'):
        sub = action(op, '系统管理员安装共享服务' if op == 'install' else '原位升级共享程序，保留配置和授权')
        sub.add_argument('--dry-run', action='store_true')
    setup = action('setup', '为当前用户接入系统程序，保留已有凭据')
    setup.add_argument('client', choices=('codex', 'antigravity'))
    setup.add_argument('--enable-verify', action='store_true')
    setup.add_argument('--switch', action='store_true', help='切换未编辑的旧版用户级接入')
    flags = setup.add_mutually_exclusive_group()
    flags.add_argument('--dry-run', action='store_true')
    flags.add_argument('--check', action='store_true')
    action('status', '检查共享服务连接与版本')
    action('ui', '以专用服务账号管理共享凭据和授权').add_argument('--port', type=int, default=8743)
    action('list', '在服务账号下列出授权')
    action('mcp', '启动共享 MCP 客户端').add_argument('--enable-verify', action='store_true')
    action('handle', '由 systemd 在已接收的 Unix 套接字上运行')
    for op, label in [('grant','按 Linux 用户和目标授权'), ('revoke','撤销整项目标授权'),
                      ('resolve','查询共享身份'), ('verify','只读核验已授权目标'), ('api','访问已授权的精确 API')]:
        sub = action(op, label)
        sub.add_argument('service', choices=mcp_access.SERVICES)
        sub.add_argument('target')
        if op in ('grant', 'revoke'):
            sub.add_argument('--agent', action='append', required=True, help='Linux 用户名，可重复')
        if op == 'grant':
            sub.add_argument('--user', help='组织仓库的 GitHub 账号')
            sub.add_argument('--allow', choices=('verify','git-read','git-push','project'), action='append', default=[])
            sub.add_argument('--api', metavar=('METHOD','PATH'), action='append', nargs=2, default=[])
            sub.add_argument('--deploy', metavar=('WORKFLOW','REF'), action='append', nargs=2, default=[])
            sub.add_argument('--replace', action='store_true', help='完整替换旧授权')
        if op == 'api':
            sub.add_argument('method', choices=('GET','POST','PUT','PATCH','DELETE'))
            sub.add_argument('path')
            sub.add_argument('--data-file', type=Path)
    sub = action('deploy', '触发指定仓库和分支的 GitHub Actions 工作流')
    sub.add_argument('target')
    sub.add_argument('workflow')
    sub.add_argument('ref')
    action('project', '读取已授权的 GitLab 项目信息').add_argument('target')
    sub = action('git', '在调用者工作区执行 Git，共享服务负责远端 SSH 连接')
    sub.add_argument('--repo', required=True)
    sub.add_argument('command', nargs=argparse.REMAINDER)
    sub = action('transport', '由 Git 调用的共享 SSH 传输入口')
    sub.add_argument('action', choices=('git-read','git-push'))
    for name in ('target','binding','alias','host','remote'):
        sub.add_argument(name)
    return root


def main(argv):
    import shared_setup
    args = parser().parse_args(argv)
    op = args.mode
    if op in ('install', 'upgrade'):
        return shared_setup.install(args)
    if op == 'setup':
        return shared_setup.connect(args)
    if op in ('list', 'grant', 'revoke', 'handle', 'ui'):
        shared_setup.require_service_user()
        if op == 'ui':
            import console
            return console.serve(args.port, shared=True)
        if op == 'handle':
            with socket.socket(fileno=0) as sock:
                if sock.family != socket.AF_UNIX:
                    raise ConfigError('只支持 Unix 套接字。')
                return serve_one(sock)
        return shared_access.manage(args)
    if op == 'mcp':
        return mcp_server.serve(sys.stdin.buffer, sys.stdout, args.enable_verify, query=query)
    if op == 'transport':
        return request(shared_ops.git_request(args))
    if op == 'git':
        info = request(dict(op='resolve', service='github', target=args.repo))
        return shared_ops.run_git(info, args.command)
    if op == 'status':
        result = request({'op':'ping'})
    elif op == 'api':
        data = None
        if args.data_file:
            with args.data_file.open('rb') as file:
                raw = file.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ConfigError('请求体过大。')
            data = json.loads(raw, object_pairs_hook=unique_object, parse_constant=mcp_server.reject_constant)
        result = request(dict(op=op, service=args.service, target=args.target, method=args.method,
                              path=args.path, data=data))
    elif op == 'deploy':
        result = request(dict(op=op, service='github', target=args.target, workflow=args.workflow, ref=args.ref))
    elif op == 'project':
        result = request(dict(op=op, service='gitlab', target=args.target))
    else:
        result = query(args.service, args.target, remote=op == 'verify')
    print(json.dumps(result, ensure_ascii=False, indent=2))
