"""Single-file entry point for CredPort."""
import getpass
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import warnings

import agent_rules
import commands
import profiles
from providers import ALIASES, REGISTRY
from runtime import ConfigError, VERSION
import vault


def doctor():
    doc = profiles.current() if profiles.CONFIG.exists() else None
    ready = doc is not None
    if doc is None:
        print('尚未导入映射，请执行 credport import <文件>。')
    else:
        print(profiles.summary(doc))
    dependencies = {tool for key, provider in REGISTRY.items() if doc is None or key in doc
                    for tool in provider.dependencies}
    for name in sorted(dependencies):
        if not shutil.which(name):
            print('缺少工具', name)
            ready = False
    try:
        vault.encrypt('probe', os.urandom(32))
    except (OSError, subprocess.TimeoutExpired, ConfigError):
        print('systemd-creds 自检失败，请检查 systemd 256+、主机密钥和用户凭据服务。')
        ready = False
    else:
        print('systemd-creds 随机数据加解密通过。')
    for ref in profiles.references(doc or {}):
        try:
            vault.private_path(vault.STORE, directory=True)
            vault.private_path(vault.STORE / vault.credential_name(ref))
        except ConfigError:
            ready = False
            print(f'缺失或权限异常    credport put {ref}')
        else:
            print('文件已就绪       ', ref)
    print('仅检查本机环境与凭据文件，远端身份和权限需另行核验。')
    return 0 if ready else 1


def put(ref, replace):
    kind = profiles.credential_kind(profiles.current(), ref)
    vault.private_path(profiles.BASE, directory=True)
    if not replace and os.path.lexists(vault.STORE / vault.credential_name(ref)):
        raise ConfigError('凭据已存在，轮换时请显式指定 --replace。')
    if sys.stdin.isatty():
        if kind == 'ssh_private_key':
            raise ConfigError('请从可信来源经标准输入管道传入 SSH 私钥。')
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            try:
                raw = getpass.getpass('Token（输入隐藏） ').encode()
            except (EOFError, getpass.GetPassWarning):
                raise ConfigError('无法安全隐藏输入，已停止。') from None
    else:
        raw = sys.stdin.buffer.read(65537)
    with profiles.locked():
        vault.put(ref, raw, replace)
    print('已加密并核验。')


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    argv = sys.argv[1:]
    name = Path(sys.argv[0]).name
    if name in ALIASES:
        return commands.execute(ALIASES[name], argv, name)
    if argv and argv[0] in REGISTRY:
        return commands.execute(REGISTRY[argv[0]], argv[1:], 'credport ' + argv[0])

    os.umask(0o077)
    parser = commands.Parser(prog='credport', description='按目标选择身份。映射可迁移，凭据在本机加密。')
    parser.add_argument('--version', action='version', version=f'credport {VERSION}')
    actions = parser.add_subparsers(dest='action', required=True, metavar='命令')
    for key, provider in REGISTRY.items():
        alias = f'，等同 {provider.alias}' if provider.alias else ''
        actions.add_parser(key, help=f'{provider.title} 操作{alias}')
    commands.add_discovery(actions)
    agent = actions.add_parser('agent', help='管理 Agent 用户级使用规则')
    modes = agent.add_subparsers(dest='mode', required=True)
    for mode, label in [('install', '安装规则'), ('status', '检查规则'), ('uninstall', '移除规则')]:
        rule = modes.add_parser(mode, help=label)
        rule.add_argument('client', choices=agent_rules.CLIENTS)
        if mode != 'status':
            rule.add_argument('--dry-run', action='store_true', help='预览变更，不写入文件')
        else:
            rule.set_defaults(dry_run=False)
    ui = actions.add_parser('ui', help='在本机启动凭据管理页面')
    ui.add_argument('--port', type=int, default=8743, help='本地端口，默认 8743')
    for action, label in [('install', '安装到 ~/.local/bin，不覆盖已有命令'),
                          ('upgrade', '用当前程序包更新 ~/.local/bin/credport')]:
        setup = actions.add_parser(action, help=label, description=label)
        setup.add_argument('--aliases', action='store_true', help='补齐命令链接 ' + '、'.join(ALIASES))
        if action == 'upgrade':
            setup.add_argument('--dry-run', action='store_true', help='只检查版本和目标，不写入文件')
    actions.add_parser('example', help='输出虚构的映射样例')
    export = actions.add_parser('export', help='仅导出映射，绝不导出凭据')
    export.add_argument('--legacy', action='store_true', help='从旧版 accounts.json 和 domains.json 读取')
    export.add_argument('--check', action='store_true', help='仅校验并显示统计，不写入文件')
    export.add_argument('path', nargs='?', type=Path, help='新文件路径')
    restore = actions.add_parser('import', help='校验并导入映射')
    restore.add_argument('path', type=Path)
    restore.add_argument('--replace', action='store_true', help='替换现有映射，保留凭据')
    secret = actions.add_parser('put', help='从隐藏提示或标准输入导入一条凭据')
    secret.add_argument('reference', help='doctor 列出的凭据引用')
    secret.add_argument('--replace', action='store_true', help='替换已存在的凭据')
    actions.add_parser('doctor', help='检查依赖、加密能力和凭据文件，列出缺项')
    args = parser.parse_args(argv)
    if args.action == 'providers':
        return commands.discover(args)
    if args.action == 'agent':
        return agent_rules.run(args)
    if args.action == 'ui':
        import console
        return console.serve(args.port)
    if args.action in ('install', 'upgrade'):
        import installer
        installer.install(Path(sys.argv[0]).resolve(), upgrade=args.action == 'upgrade',
                          aliases=args.aliases, dry_run=getattr(args, 'dry_run', False))
    elif args.action == 'example':
        print(json.dumps({'version': 1, **{key: p.example for key, p in REGISTRY.items()}}, indent=2))
    elif args.action == 'export':
        if args.check == bool(args.path):
            parser.error('请选择输出路径或 --check 其中一项。')
        doc = profiles.legacy() if args.legacy else profiles.current()
        if not args.check:
            profiles.write(doc, args.path)
            print(f'仅映射已导出至 {args.path}。含账号和域名信息，请私下保存。')
        print(profiles.summary(doc))
    elif args.action == 'import':
        doc = profiles.validate(profiles.read_json(args.path))
        with profiles.locked():
            profiles.write(doc, profiles.CONFIG, args.replace)
        print(profiles.summary(doc))
        print('已导入映射。运行 credport doctor 检查本机凭据。')
    elif args.action == 'doctor':
        return doctor()
    elif args.action == 'put':
        put(args.reference, args.replace)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except ConfigError as exc:
        sys.exit(f'错误：{exc}')
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(f'操作失败（{type(exc).__name__}），请检查输入、文件权限和依赖。')
