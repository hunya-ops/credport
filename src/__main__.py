"""Single-file entry point for CredPort."""
import getpass
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import warnings

import agent_rules
import mcp_access
import commands
from diagnostics import doctor
import mcp_server
import profiles
from providers import ALIASES, REGISTRY
from runtime import ConfigError, VERSION
import vault


def hidden(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except (EOFError, getpass.GetPassWarning):
            raise ConfigError('无法安全隐藏输入，已停止。') from None


def put(ref, replace):
    kind = profiles.credential_kind(profiles.current(), ref)
    vault.private_path(profiles.BASE, directory=True)
    if not replace and os.path.lexists(vault.STORE / vault.credential_name(ref)):
        raise ConfigError('凭据已存在，轮换时请显式指定 --replace。')
    if sys.stdin.isatty():
        if kind == 'ssh_private_key':
            raise ConfigError('请从可信来源经标准输入管道传入 SSH 私钥。')
        raw = hidden('Token（输入隐藏） ').encode()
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
    if argv[:1] == ['shared']:
        import shared
        return shared.main(argv[1:])
    parser = commands.Parser(prog='credport', description='按目标选择身份。映射可迁移，凭据在本机加密。')
    parser.add_argument('--version', action='version', version=f'credport {VERSION}')
    actions = parser.add_subparsers(dest='action', required=True, metavar='命令')
    actions.add_parser('shared', help='跨 Linux 用户共用同一份程序、映射和凭据，按目标授权')
    for key, provider in REGISTRY.items():
        alias = f'，等同 {provider.alias}' if provider.alias else ''
        actions.add_parser(key, help=f'{provider.title} 操作{alias}')
    commands.add_discovery(actions)
    mcp_server.add_cli(actions)
    agent = actions.add_parser('agent', help='接入 Agent、管理用户级规则和检查当前运行环境')
    modes = agent.add_subparsers(dest='mode', required=True)
    connect = modes.add_parser('setup', help='安装程序、用户规则与本地 MCP，验证工具发现',
                               description='请在可信终端运行。保留其他服务，不增加目标授权或客户端权限。')
    connect.add_argument('client', choices=agent_rules.CLIENTS)
    options = connect.add_mutually_exclusive_group()
    options.add_argument('--dry-run', action='store_true', help='预览将变更的文件，不写入')
    options.add_argument('--check', action='store_true', help='只检查已安装的文件和 MCP 握手，不写入')
    connect.add_argument('--service', choices=mcp_access.SERVICES, help='配合 --check 和 --target 实测本地查询')
    connect.add_argument('--target', help='要通过客户端对应 MCP 程序查询的目标')
    check = modes.add_parser('doctor', help='检查映射读取、密文权限、加解密能力和 GitHub SSH 主机记录')
    check.add_argument('--json', action='store_true', help='只输出汇总状态，不列出账号和凭据引用')
    for mode, label in [('install', '安装规则'), ('status', '检查规则'), ('uninstall', '移除规则')]:
        rule = modes.add_parser(mode, help=label)
        rule.add_argument('client', choices=agent_rules.CLIENTS)
        if mode != 'status':
            rule.add_argument('--dry-run', action='store_true', help='预览变更，不写入文件')
        else:
            rule.set_defaults(dry_run=False)
    for action, label in [('start', '安装并打开本机接入向导'), ('ui', '启动本机管理页面')]:
        ui = actions.add_parser(action, help=label)
        ui.add_argument('--port', type=int, default=8743, help='本地端口，默认 8743')
        if action == 'start':
            ui.add_argument('--upgrade', action='store_true', help='用当前程序包升级已安装的版本')
    for action, label in [('install', '安装到 ~/.local/bin，不覆盖已有命令'),
                          ('upgrade', '用当前程序包更新 ~/.local/bin/credport')]:
        setup = actions.add_parser(action, help=label, description=label)
        setup.add_argument('--aliases', action='store_true', help='补齐命令链接 ' + '、'.join(ALIASES))
        if action == 'upgrade':
            setup.add_argument('--dry-run', action='store_true', help='只检查版本和目标，不写入文件')
    remove = actions.add_parser('uninstall', allow_abbrev=False, help='卸载程序和客户端接入，默认保留数据',
                                description='移除当前用户的 CredPort、命令链接、受管规则和 MCP 服务。')
    remove.add_argument('--dry-run', action='store_true', help='预览卸载范围，不写入文件')
    remove.add_argument('--purge', action='store_true', help='同时删除本机映射、MCP 授权和加密凭据，需在终端确认')
    actions.add_parser('example', help='输出虚构的映射样例')
    export = actions.add_parser('export', help='仅导出映射，绝不导出凭据')
    export.add_argument('--legacy', action='store_true', help='从旧版 accounts.json 和 domains.json 读取')
    export.add_argument('--check', action='store_true', help='仅校验并显示统计，不写入文件')
    export.add_argument('path', nargs='?', type=Path, help='新文件路径')
    restore = actions.add_parser('import', help='校验并导入映射')
    restore.add_argument('path', type=Path)
    restore.add_argument('--replace', action='store_true', help='替换现有映射，保留凭据')
    for action, label in [('backup', '用密码加密备份映射和已保存的凭据'),
                          ('restore', '恢复加密备份，不覆盖已有凭据')]:
        transfer = actions.add_parser(action, help=label, description=label + '。不含 MCP 授权。', allow_abbrev=False)
        transfer.add_argument('path', type=Path, help='加密备份文件（.cpbak）')
        transfer.add_argument('--service', action='append', choices=REGISTRY, help='可重复指定，默认全部服务')
        if action == 'restore':
            transfer.add_argument('--check', action='store_true', help='只校验备份并显示统计，不写入本机')
    secret = actions.add_parser('put', help='从隐藏提示或标准输入导入一条凭据')
    secret.add_argument('reference', help='doctor 列出的凭据引用')
    secret.add_argument('--replace', action='store_true', help='替换已存在的凭据')
    actions.add_parser('doctor', help='检查依赖、加密能力、凭据文件和 GitHub SSH 主机记录')
    args = parser.parse_args(argv)
    if args.action == 'providers':
        return commands.discover(args)
    if args.action == 'mcp':
        return mcp_server.run(args)
    if args.action == 'agent':
        if args.mode == 'doctor':
            return doctor(agent=True, as_json=args.json)
        if args.mode == 'setup' and (args.service is not None or args.target is not None):
            if not (args.check and args.service and args.target):
                parser.error('实测目标需要同时指定 --check、--service 和 --target。')
        return agent_rules.run(args)
    if args.action in ('start', 'ui'):
        import console
        return console.serve(args.port, start=args.action == 'start', upgrade=getattr(args, 'upgrade', False))
    if args.action in ('install', 'upgrade'):
        import installer
        installer.install(Path(sys.argv[0]).resolve(), upgrade=args.action == 'upgrade',
                          aliases=args.aliases, dry_run=getattr(args, 'dry_run', False))
    elif args.action == 'uninstall':
        import uninstaller
        uninstaller.run(purge=args.purge, dry_run=args.dry_run)
    elif args.action == 'example':
        print(json.dumps({'version': 1, **{key: p.example for key, p in REGISTRY.items()}}, indent=2))
    elif args.action in ('backup', 'restore'):
        import backup
        if not sys.stdin.isatty():
            raise ConfigError('请在可信交互终端输入备份密码。')
        password = hidden('备份密码（至少 12 个字符，输入隐藏） ')
        if args.action == 'backup' and password != hidden('再次输入备份密码 '):
            raise ConfigError('两次输入的备份密码不一致。')
        backup.run(args, password)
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
