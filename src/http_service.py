"""Validate packaged service definitions and make bounded, read-only HTTPS requests."""
import http.client
import json
import re

from runtime import ConfigError, unique_object


MAX_BYTES = 1024 * 1024
MAX_FIELD = 512
MAX_ID = 2**63 - 1


def require(condition, message):
    if not condition:
        raise ConfigError(message)


def keys(obj, *names):
    require(isinstance(obj, dict) and obj.keys() == set(names), '服务定义包含未知字段或缺少必填字段。')


def identifier(value):
    return isinstance(value, str) and bool(re.fullmatch('[a-z][a-z0-9_]{0,62}', value))


def positive_id(value):
    return type(value) is int and 0 < value <= MAX_ID


def label(value):
    return isinstance(value, str) and value.isprintable() and 0 < len(value.strip()) <= 80


def validate_request(request, fields, *, identity=False):
    if identity:
        keys(request, 'method', 'path', 'match_id')
    else:
        keys(request, 'method', 'path', 'match_id', 'output')
        output = request['output']
        require(isinstance(output, list) and 'id' in output and all(map(identifier, output))
                and len(set(output)) == len(output), '输出字段无效。')
    match = request['match_id']
    require(request['method'] == 'GET' and identifier(match) and match in fields, '请求方法或目标字段无效。')
    path = request['path']
    require(isinstance(path, str) and path.startswith('/') and len(path) <= 1024, '请求路径无效。')
    parts = path[1:].split('/')
    for part in parts:
        if not identity and part in {'{' + field + '}' for field in fields}:
            continue
        require(re.fullmatch('[A-Za-z0-9_-]+', part), '只允许固定路径段或已登记的数字参数。')
    if not identity:
        require('{' + match + '}' in parts, '请求路径缺少目标 ID。')


def parse_definition(data, service, host):
    spec = json.loads(data.decode('utf-8'), object_pairs_hook=unique_object)
    keys(spec, 'schema', 'id', 'title', 'selector', 'fields', 'credentials', 'origin',
         'auth', 'identity', 'operations')
    require(type(spec['schema']) is int and spec['schema'] == 1 and spec['selector'] == 'profile'
            and identifier(service) and spec['id'] == service and label(spec['title']), '服务标识或版本无效。')
    require(re.fullmatch(r'(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,}', host)
            and spec['origin'] == 'https://' + host, '服务主机与内置清单不符。')
    require(isinstance(spec['fields'], list) and spec['fields'], '缺少服务字段。')
    fields = set()
    for field in spec['fields']:
        keys(field, 'id', 'type', 'title', 'example')
        name = field['id']
        require(identifier(name) and name not in fields and name not in ('profile', 'host', 'token', 'token_ref')
                and field['type'] == 'positive_integer' and label(field['title'])
                and positive_id(field['example']), '服务字段无效或重复。')
        fields.add(name)
    slots = spec['credentials']
    require(isinstance(slots, list) and len(slots) == 1, '只支持单个 Token。')
    keys(slots[0], 'id', 'kind', 'title')
    require(slots[0]['id'] == slots[0]['kind'] == 'token' and label(slots[0]['title']), '凭据定义无效。')
    auth = spec['auth']
    keys(auth, 'type', 'name', 'slot')
    require(auth['slot'] == 'token' and (auth['type'], auth['name']) in (
        ('header', 'PRIVATE-TOKEN'), ('header', 'X-API-Key'), ('bearer', 'Authorization')
    ), '认证头不受支持。')
    validate_request(spec['identity'], fields, identity=True)
    operations = spec['operations']
    require(isinstance(operations, dict) and operations, '缺少命名操作。')
    for name, request in operations.items():
        require(identifier(name), '操作名称无效。')
        validate_request(request, fields)
    return spec


def request_json(host, path, headers):
    # HTTPSConnection never follows redirects or forwards credentials to proxy URLs.
    connection = http.client.HTTPSConnection(host, timeout=15)
    try:
        connection.request('GET', path, headers=headers)
        response = connection.getresponse()
        require(response.status == 200, f'服务返回 HTTP {response.status}，操作已停止。')
        data = response.read(MAX_BYTES + 1)
        require(len(data) <= MAX_BYTES, '服务响应过大。')
        result = json.loads(data.decode('utf-8'), object_pairs_hook=unique_object)
    except ConfigError:
        raise
    except (OSError, http.client.HTTPException):
        raise ConfigError('无法完成 HTTPS 请求，请检查网络和证书。') from None
    except (ValueError, RecursionError):
        raise ConfigError('服务返回的 JSON 无效。') from None
    finally:
        connection.close()
    require(isinstance(result, dict), '服务返回的对象无效。')
    return result


def call(spec, name, values, token):
    request = spec['operations'][name]
    auth = spec['auth']
    headers = {'Accept': 'application/json', auth['name']: ('Bearer ' if auth['type'] == 'bearer' else '') + token}
    host = spec['origin'].removeprefix('https://')
    identity = spec['identity']
    user = request_json(host, identity['path'], headers)
    require(type(user.get('id')) is int and user['id'] == values[identity['match_id']],
            '实际用户与登记的用户 ID 不符，已停止。')
    result = request_json(host, request['path'].format_map(values), headers)
    require(type(result.get('id')) is int and result['id'] == values[request['match_id']],
            '实际资源与登记的目标 ID 不符，已停止。')
    output = {'id': result['id']}
    for key in request['output']:
        if key == 'id':
            continue
        value = result.get(key)
        require(isinstance(value, str), '服务响应缺少字段或字段类型无效。')
        clean = ''.join(c for c in value if c.isprintable())
        output[key] = clean.replace(token, '[REDACTED]')[:MAX_FIELD]
    return output
