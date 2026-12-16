"""Strict client configuration and a local discovery probe. Never execute a command from a config file."""
import json
from pathlib import Path
import subprocess

try:
    import tomllib
except ImportError:  # Python 3.10
    tomllib = None

from runtime import ConfigError, VERSION, unique_object


def local_server(verify=False):
    args = ['mcp', 'serve']
    if verify:
        args.append('--enable-verify')
    return dict(command=str(Path.home() / '.local/bin/credport'), args=args)


def hub_server(archive):
    # Hub can write ~/.local/bin in its terminal sandbox. Keep the host copy with the protected config.
    return dict(command='/usr/bin/python3', args=['-I', str(archive), 'mcp', 'serve'])


def codex_block(server):
    command = json.dumps(server['command'], ensure_ascii=False)
    args = json.dumps(server['args'], ensure_ascii=False)
    return f'[mcp_servers.credport]\ncommand = {command}\nargs = {args}\n'


def merge(path, before, server, *, codex):
    # Do not include parser diagnostics: they can contain unrelated client secrets.
    key = 'mcp_servers' if codex else 'mcpServers'
    try:
        text = (before or b'').decode('utf-8')
        if codex:
            block = codex_block(server)
            if tomllib is None:
                if text.lstrip() == block:
                    return before
                if text.strip():
                    raise ConfigError('合并现有 config.toml 需要 Python 3.11+。可用 mcp config codex 手动合并。')
                return block.encode()
            config = tomllib.loads(text)
        else:
            config = json.loads(text, object_pairs_hook=unique_object) if before is not None else {}
        if not isinstance(config, dict) or not isinstance(config.setdefault(key, {}), dict):
            raise ValueError
        servers = config[key]
        if 'credport' in servers:
            if servers['credport'] == server:
                return before
            raise ConfigError(f'{path} 的 {key}.credport 与预期配置不同。请核对同名服务，已保留原配置。')
        servers['credport'] = server
        if codex:
            result = (text + '\n\n' if text else '') + block
            # Inline TOML tables may be sealed. Never replace the user's table or drop comments.
            if tomllib.loads(result)[key]['credport'] != server:
                raise ValueError
            return result.encode()
        return (json.dumps(config, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode()
    except ConfigError:
        raise
    except (ValueError, RecursionError, KeyError, TypeError):
        raise ConfigError(f'{path} 无法安全解析或合并 {key}，保留原文件。') from None


def _remove_codex_block(text, server, config):
    # TOML has no stdlib writer. Undo the exact append and reparse to exclude
    # matches in comments or multiline strings, preserving all other text.
    block = codex_block(server)
    if text.count(block) != 1:
        raise ValueError
    prefix, _, suffix = text.partition(block)
    if prefix and not prefix.endswith('\n'):
        raise ValueError
    if not suffix:
        prefix = prefix.removesuffix('\n\n')
    result = prefix + suffix
    restored = tomllib.loads(result)
    if not config['mcp_servers'] and 'mcp_servers' not in restored:
        del config['mcp_servers']
    if restored != config:
        raise ValueError
    return result.encode()


def remove(path, before, *, codex, archive, extra=()):
    """Remove only a generated service. Validate the remainder without exposing config values."""
    if not before:
        return before
    key = 'mcp_servers' if codex else 'mcpServers'
    templates = [local_server(), local_server(verify=True), *extra]
    if not codex:
        templates.append(hub_server(archive))
    try:
        text = before.decode('utf-8')
        if codex and tomllib is None:
            if 'credport' not in text:
                return before
            for server in templates:
                block = codex_block(server)
                if text.lstrip() == block:
                    return text.removesuffix(block).encode()
            raise ConfigError('移除已有 config.toml 中的 CredPort 服务需要 Python 3.11+。')
        config = tomllib.loads(text) if codex else json.loads(text, object_pairs_hook=unique_object)
        if not isinstance(config, dict) or not isinstance(config.get(key, {}), dict):
            raise ValueError
        servers = config.get(key, {})
        # Keep shared executables intact if another registered server uses them.
        for name, entry in servers.items():
            if name != 'credport' and isinstance(entry, dict):
                args = entry.get('args', [])
                if not isinstance(args, list):
                    raise ValueError
                for value in [entry.get('command'), *args]:
                    if isinstance(value, str) and (value in ('credport', templates[0]['command'])
                                                   or archive.name in value):
                        raise ConfigError(f'{path} 中另有服务引用 CredPort，请先核对。')
        if 'credport' not in servers:
            return before
        server = servers.pop('credport')
        if server not in templates:
            raise ConfigError(f'{path} 的 {key}.credport 与标准配置不同，请先手动核对。')
        if codex:
            return _remove_codex_block(text, server, config)
        return (json.dumps(config, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode()
    except ConfigError:
        raise
    except (ValueError, RecursionError, TypeError):
        raise ConfigError(f'{path} 无法安全移除 {key}.credport，请先核对配置。') from None


def probe(server, *, expected=None, verify=False):
    """Probe the managed program. Optionally compare an actual tool result to a local binding."""
    messages = [
        dict(id=1, method='initialize', params=dict(protocolVersion='2025-06-18', capabilities={},
                                                   clientInfo=dict(name='credport-setup', version=VERSION))),
        dict(method='notifications/initialized'),
        dict(id=2, method='tools/list', params={}),
    ]
    if expected is not None:
        args = {key: expected[key] for key in ('service', 'target')}
        messages.append(dict(id=3, method='tools/call', params=dict(name='resolve_target', arguments=args)))
    data = ''.join(json.dumps(dict(jsonrpc='2.0', **msg)) + '\n' for msg in messages)
    env = {'HOME': str(Path.home()), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'CREDPORT_PROBE': '1'}
    try:
        proc = subprocess.run([server['command'], *server['args']], input=data.encode(), capture_output=True,
                              timeout=10, env=env, cwd='/', check=True)
        init, listing, *rest = map(json.loads, proc.stdout.splitlines())
        if (init['id'] == 1 and init['result']['serverInfo'] == dict(name='credport', version=VERSION)
                and listing['id'] == 2 and [t['name'] for t in listing['result']['tools']]
                == (['resolve_target', 'verify_target'] if verify else ['resolve_target'])):
            if expected is None and not rest:
                return
            if (expected is not None and len(rest) == 1 and rest[0]['id'] == 3
                    and rest[0]['result']['isError'] is False
                    and json.loads(rest[0]['result']['content'][0]['text']) == expected):
                return
            raise ConfigError('本机 MCP 未返回预期身份，请刷新授权并检查服务版本。')
    except ConfigError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError):
        pass
    raise ConfigError('本机 MCP 握手或工具发现失败，请核对程序版本与执行权限。')
