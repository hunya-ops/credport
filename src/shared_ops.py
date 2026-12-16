"""Bound network operations. No client-supplied executable, filename or environment runs on the service."""
import http.client
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import threading

import agent
import github
import http_service
import mcp_access
from providers import REGISTRY
from runtime import ConfigError, forward, unique_object
import shared_access
import vault


def send_api(host, method, path, body, headers, token):
    conn = http.client.HTTPSConnection(host, timeout=30)
    try:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise ConfigError('服务未接受请求。')
        data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ConfigError('API 响应过大。')
        # Return JSON only. Neither upstream headers nor HTTP failures cross the socket.
        if not data:
            return {'status': response.status}
        result = json.loads(data.decode('utf-8'), object_pairs_hook=unique_object)
        if json.dumps(token, ensure_ascii=False)[1:-1] in json.dumps(result, ensure_ascii=False):
            raise ConfigError('响应包含敏感内容。')
        return result
    finally:
        conn.close()


def api(service, binding, request):
    if request['op'] == 'deploy':
        method = 'POST'
        path = f"/repos/{binding['full_name']}/actions/workflows/{request['workflow']}/dispatches"
        payload = {'ref': request['ref']}
    else:
        method = request['method']
        path = shared_access.endpoint(service, binding, method, request['path'])
        payload = request.get('data')
    body = None
    if payload is not None:
        if method == 'GET' or not isinstance(payload, dict):
            raise ConfigError('请求体须为 JSON 对象，GET 不接受请求体。')
        body = json.dumps(payload, allow_nan=False).encode()
    # Validate the actual identity and target using the exact token used for the request.
    token, headers = mcp_access.verified_headers(service, binding)
    host = {'github': 'api.github.com', 'cloudflare': 'api.cloudflare.com'}[service]
    if service == 'cloudflare':
        path = '/client/v4' + path
    headers.update({'Content-Type': 'application/json', 'Accept': 'application/json'})
    return send_api(host, method, path, body, headers, token)


def execute(service, target, binding, request):
    op = request['op']
    if op == 'verify':
        mcp_access.verify(service, binding)
    if op in ('verify', 'resolve'):
        result = mcp_access.public_result(service, target, binding, op == 'verify')
        if service == 'github' and op == 'resolve':
            result.update(ssh_host=binding['ssh_host'], binding=mcp_access.fingerprint(binding))
        return result
    if op in ('api', 'deploy'):
        return api(service, binding, request)
    if op == 'project' and service == 'gitlab':
        return http_service.call(REGISTRY['gitlab'].spec, 'project', binding, vault.read_token(binding['token_ref']))
    raise ConfigError('未知操作。')


def serve_git(sock, binding, op, ready):
    """The client speaks the native Git protocol. SSH's destination and command are server-owned."""
    program = {'git-read': 'git-upload-pack', 'git-push': 'git-receive-pack'}[op]
    with agent.mapped_ssh(binding) as ssh:
        github.verify_ssh(binding, ssh)
        command = [*ssh, '-T', '-o', 'ClearAllForwardings=yes', 'git@' + binding['ssh_host'],
                   f"{program} '{binding['full_name']}.git'"]
        sock.settimeout(None)
        ready()
        subprocess.run(command, stdin=sock, stdout=sock, stderr=subprocess.DEVNULL, timeout=1800, check=False)


def run_git(info, command):
    target = info['target']
    alias = info['ssh_host']
    def resolve(url, user):
        return github.repository(url, {'github.com'}, {alias.lower(): 'github.com'})

    profile = dict(resolve(target, info['user']), **info)
    profile['ssh_url'] = f"git@{alias}:{profile['full_name']}.git"

    def transport(profile, base, args, env):
        # Git, hooks and working tree access stay under the caller's UID.
        executable = str(Path(sys.argv[0]).resolve())
        action = 'git-push' if args[0] == 'push' else 'git-read'
        env['GIT_SSH_VARIANT'] = 'simple'
        env['GIT_SSH_COMMAND'] = shlex.join([executable, 'shared', 'transport', action, target,
                                             info['binding'], alias])
        env['GIT_ALLOW_PROTOCOL'] = 'ssh'
        return forward([*base, '-c', 'submodule.recurse=false', *args], env)

    return github.run_git(profile, command, resolver=resolve, transport=transport)


def git_request(args):
    command = {'git-read':'git-upload-pack', 'git-push':'git-receive-pack'}[args.action]
    repo = github.repository(args.target, {'github.com'}, {})
    if (args.host != 'git@' + args.alias or
            shlex.split(args.remote) != [command, repo['full_name'] + '.git']):
        raise ConfigError('Git 请求与授权仓库或操作不一致。')
    return dict(op=args.action, service='github', target=args.target, binding=args.binding)


def relay(sock):
    """Bidirectional, streaming Git pack transport. No credential material on this side."""
    def upload():
        try:
            while chunk := os.read(0, 65536):
                sock.sendall(chunk)
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    sock.settimeout(None)
    thread = threading.Thread(target=upload, daemon=True)
    thread.start()
    while chunk := sock.recv(65536):
        sys.stdout.buffer.write(chunk)
        sys.stdout.buffer.flush()
