"""Short-lived loopback console. A portable backup also requires terminal confirmation."""
import errno
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from zipfile import ZipFile

import backup
import backup_crypto
import files
import profiles
import providers
import vault
from runtime import ConfigError


IDLE = 15 * 60
TYPES = {'index.html': 'text/html', 'app.js': 'text/javascript', 'style.css': 'text/css'}


def assets():
    if hasattr(__loader__, 'archive'):
        with ZipFile(__loader__.archive) as app:
            return {name: app.read(name) for name in TYPES}
    root = Path(__file__).resolve().parents[1] / 'web'
    return {name: (root / name).read_bytes() for name in TYPES}


def load():
    try:
        return profiles.current()
    except profiles.MappingAccessError as error:
        if error.status != 'not_found':
            raise
        return {'version': 1}


def status(ref):
    path = vault.STORE / vault.credential_name(ref)
    try:
        vault.private_path(vault.STORE, directory=True)
        vault.private_path(path)
    except vault.StorageError as error:
        return ('missing' if error.status == 'not_found' else 'unsafe'), None
    return 'saved', path.stat().st_mtime_ns


def snapshot(doc):
    rows = []
    for row in providers.records(doc):
        refs = row.pop('refs')
        row['credentials'] = []
        for kind, ref in refs.items():
            name = providers.REGISTRY[row['service']].credentials[kind]
            state, stamp = status(ref)
            row['credentials'].append(dict(name=name, kind=kind, ref=ref, state=state, updated=stamp))
        rows.append(row)
    version = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    services = {key: dict(title=provider.title, badge=provider.badge, fields=provider.fields)
                for key, provider in providers.REGISTRY.items()}
    return dict(revision=version, rows=rows, services=services)


def selected(state, request):
    for row in state['rows']:
        if row['service'] == request.get('service') and row['key'] == request.get('key'):
            return row
    raise ConfigError('请选择已登记的配置。')


def verify(row, request):
    kind, target = request.get('kind'), request.get('target', '')
    if request.get('confirm') is not True or not isinstance(target, str):
        raise ConfigError('请确认本次联网核验。')
    if not any(item['kind'] == kind and item['state'] == 'saved' for item in row['credentials']):
        raise ConfigError('无法使用所选凭据。')
    providers.REGISTRY[row['service']].verify(row, kind, target)
    return dict(verified=True)


def remove(doc, row, request):
    changes = []
    for item in row['credentials']:
        if item['state'] == 'unsafe':
            raise ConfigError('凭据权限异常，取消删除。')
        if item['state'] == 'saved':
            if request.get('delete_credentials') is not True:
                raise ConfigError('请确认同时删除所选配置的本机密文。')
            path = vault.STORE / vault.credential_name(item['ref'])
            changes.append(files.Change(path, files.existing(path), None))
    providers.change(doc, 'remove', request)
    changes.append(files.Change(profiles.CONFIG, files.existing(profiles.CONFIG), profiles.serialize(doc)))
    files.apply(changes)


def update(action, request):
    if action == 'restore':
        incoming, credentials = read_backup(request)
    with profiles.locked():
        doc = load()
        state = snapshot(doc)
        if request.get('revision') != state['revision']:
            raise ConfigError('配置已发生变化，请刷新列表后重试。')
        if action == 'verify':
            return verify(selected(state, request), request)
        if action == 'backup':
            archive, counts = backup.create(doc, request.get('services', []), request.get('password'))
            return dict(archive=archive.decode('ascii'), counts=counts)
        if action == 'restore':
            merged = backup.restore(incoming, credentials)
            return dict(state=snapshot(merged), counts=backup.summary(incoming, credentials))
        if action == 'put':
            ref, value = request.get('ref'), request.get('value')
            if ref not in profiles.references(doc) or not isinstance(value, str):
                raise ConfigError('凭据引用或输入无效。')
            saved, _ = status(ref)
            if saved == 'unsafe' or (saved == 'saved') != (request.get('replace') is True):
                raise ConfigError('凭据状态异常，请检查权限或刷新列表。')
            vault.put(ref, value.encode(), replace=saved == 'saved')
        elif action == 'remove':
            remove(doc, selected(state, request), request)
        elif action == 'save':
            providers.change(doc, action, request)
            profiles.write(doc, profiles.CONFIG, replace=True)
        else:
            raise ConfigError('不支持的操作。')
        return snapshot(doc)


def read_backup(request):
    archive = request.get('archive')
    if not isinstance(archive, str) or not archive.isascii():
        raise ConfigError(backup_crypto.INVALID)
    return backup.unpack(archive.encode('ascii'), request.get('password'), request.get('services'))


class Server(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, port):
        super().__init__(('127.0.0.1', port), Handler)
        self.address = f'127.0.0.1:{self.server_port}'
        self.files = assets()
        self.code = secrets.token_urlsafe(18)
        self.backup_code = None
        self.backup_deadline = 0
        self.session = None
        self.deadline = time.monotonic() + IDLE
        self.timeout = 1
        self.closed = False
        self.guard = threading.Lock()

    def issue_backup_code(self):
        if not sys.stdout.isatty():
            raise ConfigError('请在交互终端重新启动管理页。')
        self.backup_code = secrets.token_urlsafe(12)
        self.backup_deadline = time.monotonic() + 180
        print('导出加密凭据备份的一次性确认码（3 分钟内有效） ', self.backup_code, flush=True)

    def confirm_backup(self, code):
        if (not self.backup_code or time.monotonic() >= self.backup_deadline
                or not isinstance(code, str) or not code.isascii()
                or not secrets.compare_digest(code, self.backup_code)):
            raise ConfigError('备份确认码无效或已过期，请重新获取。')
        self.backup_code = None

    def handle_error(self, request, client_address):
        # Never persist HTTP bodies, authentication headers or exception context.
        pass


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def respond(self, status, body, kind='application/json'):
        if kind == 'application/json':
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def deny(self):
        self.respond(403, {'error': '访问码无效或会话已结束。'})

    def authenticated(self):
        session = self.server.session
        return session and secrets.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + session)

    def do_GET(self):
        if self.headers.get_all('Host') != [self.server.address]:
            return self.deny()
        name = 'index.html' if self.path == '/' else self.path[1:]
        if name not in TYPES:
            return self.respond(404, {})
        self.respond(200, self.server.files[name], TYPES[name])

    def do_POST(self):
        server = self.server
        if (self.headers.get_all('Host') != [server.address]
                or self.headers.get_all('Origin') != ['http://' + server.address]
                or self.headers.get('Content-Type') != 'application/json'
                or self.headers.get('Transfer-Encoding') or time.monotonic() >= server.deadline):
            return self.deny()
        try:
            if len(self.headers.get_all('Content-Length', [])) != 1:
                return self.deny()
            length = int(self.headers['Content-Length'])
            limit = 262144
            if self.path in ('/api/backup-preview', '/api/restore'):
                if not self.authenticated():
                    return self.deny()
                limit += backup_crypto.LIMIT
            if not 0 < length <= limit:
                return self.respond(413, {'error': '请求大小超限。'})
            data = json.loads(self.rfile.read(length), object_pairs_hook=profiles.unique_object)
            if not isinstance(data, dict):
                return self.deny()
            with server.guard:
                if server.closed or time.monotonic() >= server.deadline:
                    return self.deny()
                self.dispatch(server, data)
        except ConfigError as error:
            self.respond(400, {'error': str(error)})
        except (ValueError, KeyError, TypeError, RecursionError):
            self.respond(400, {'error': '请核对输入格式。'})
        except (OSError, subprocess.TimeoutExpired):
            self.respond(500, {'error': '请检查本机凭据服务、工具及文件权限。'})

    def dispatch(self, server, data):
        if self.path == '/api/login':
            if not server.code or not secrets.compare_digest(server.code, str(data.get('code', ''))):
                return self.deny()
            server.code = None
            server.session = secrets.token_urlsafe(32)
            server.deadline = time.monotonic() + IDLE
            return self.respond(200, {'session': server.session})
        if not self.authenticated():
            return self.deny()
        server.deadline = time.monotonic() + IDLE
        if self.path == '/api/exit':
            server.closed = True
            server.session = None
            return self.respond(200, {})
        if self.path == '/api/list':
            return self.respond(200, snapshot(load()))
        if self.path == '/api/backup-code':
            server.issue_backup_code()
            return self.respond(200, {})
        if self.path == '/api/backup':
            server.confirm_backup(data.get('code'))
            return self.respond(200, update('backup', data))
        if self.path == '/api/backup-preview':
            return self.respond(200, backup.summary(*read_backup(data)))
        if self.path in ('/api/save', '/api/remove', '/api/put', '/api/verify', '/api/restore'):
            return self.respond(200, update(self.path[5:], data))
        self.respond(404, {})


def serve(port):
    if not sys.stdout.isatty():
        raise ConfigError('请在交互终端启动管理页，避免将访问码写进日志。')
    if not 1 <= port <= 65535:
        raise ConfigError('端口范围为 1 至 65535。')
    try:
        server = Server(port)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise ConfigError(f'端口 {port} 已占用，请加 --port 指定空闲端口并同步调整 SSH 隧道。') from None
        raise
    with server:
        print(f'http://{server.address}   一次性访问码  {server.code}')
        print('空闲 15 分钟自动退出，按 Ctrl+C 停止。')
        while not server.closed and time.monotonic() < server.deadline:
            server.handle_request()
    return 0
