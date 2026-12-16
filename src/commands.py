"""Use the same trusted definitions for argparse and offline service discovery."""
import argparse
import json
import sys

from providers import REGISTRY
from runtime import ConfigError


SCHEMA = 1


def error_text(message, status):
    # Only inspect options belonging to CredPort, never forwarded child arguments.
    argv = sys.argv[1:]
    if '--' in argv:
        argv = argv[:argv.index('--')]
    if '--json' in argv:
        return json.dumps(dict(error=message, status=status), ensure_ascii=False)
    return '错误：' + message


class Parser(argparse.ArgumentParser):
    hint = 'credport providers list'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        # argparse diagnostics can echo an accidentally pasted secret.
        hint = f'参数无效，请运行 {self.prog} --help 或 {self.hint}。'
        self.exit(2, error_text(hint, 'invalid_arguments') + '\n')


def service_parser(provider, prog):
    parser = Parser(prog=prog, description=provider.title, epilog=' '.join(provider.limits))
    parser.hint = 'credport providers describe ' + provider.id
    actions = parser.add_subparsers(dest='action', required=True)
    for name, operation in provider.operations.items():
        sub = actions.add_parser(name, help=operation['help'], description=operation['help'],
                                 epilog=f"{prog} {name} {operation['example']}")
        sub.hint = parser.hint
        for spec in provider.target + operation['arguments']:
            options = spec.copy()
            argument = options.pop('name')
            sub.add_argument(argument, **options)
    return parser


def execute(provider, argv, prog):
    args = service_parser(provider, prog).parse_args(argv)
    result = provider.execute(args)
    if isinstance(result, dict):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    return result


def add_discovery(actions):
    parser = actions.add_parser('providers', help='离线查询服务、参数和操作限制')
    commands = parser.add_subparsers(dest='query', required=True)
    listing = commands.add_parser('list', help='列出内置服务和可用操作')
    detail = commands.add_parser('describe', help='查看服务的参数、操作和示例')
    detail.add_argument('service', help='服务标识')
    for command in (listing, detail):
        command.add_argument('--json', action='store_true', help='输出机器可读的 JSON')


def describe(provider):
    operations = {}
    for name, spec in provider.operations.items():
        example = f"credport {provider.id} {name} {spec['example']}"
        operations[name] = dict(spec, example=example)
    return dict(schema=SCHEMA, id=provider.id, title=provider.title,
                target=provider.target, credential_types=list(provider.credentials),
                dependencies=provider.dependencies, operations=operations, limits=provider.limits)


def format_argument(spec):
    name = spec['name']
    optional = name.startswith('-') and not spec.get('required')
    if name.startswith('-') and spec.get('action') != 'store_true':
        name += ' ' + name.lstrip('-').replace('-', '_').upper()
    if spec.get('choices'):
        name += ' {' + ', '.join(spec['choices']) + '}'
    if optional:
        name = '[' + name + ']'
    return '  '.join(filter(None, (name, spec.get('help'))))


def discover(args):
    if args.query == 'list':
        entries = [dict(id=key, capabilities=list(p.operations)) for key, p in REGISTRY.items()]
        if args.json:
            print(json.dumps(dict(schema=SCHEMA, providers=entries), ensure_ascii=False))
        else:
            for item in entries:
                print(f"{item['id']:<14} {'  '.join(item['capabilities'])}")
        return

    provider = REGISTRY.get(args.service)
    if not provider:
        raise ConfigError('未知服务。请运行 credport providers list。')
    info = describe(provider)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return
    print(info['title'])
    for parameter in info['target']:
        print(format_argument(parameter))
    for text in info['limits']:
        print(text)
    for name, op in info['operations'].items():
        effects = [label for key, label in (('network', '可能联网'), ('may_write', '可能写入'),
                                             ('subprocess', '启动子进程')) if op[key]]
        print(f"\n{name}  {op['help']}  [{'、'.join(effects) or '本地只读'}]")
        for argument in op['arguments']:
            print('  ' + format_argument(argument))
        print('  ' + op['example'])
