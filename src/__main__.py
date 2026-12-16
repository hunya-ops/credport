"""Single-file entry point for CredPort."""
import getpass
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import warnings

import commands
from diagnostics import doctor
import profiles
from providers import REGISTRY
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
    if argv and argv[0] in REGISTRY:
        return commands.execute(REGISTRY[argv[0]], argv[1:], 'credport ' + argv[0])

    os.umask(0o077)
    parser = commands.Parser(prog='credport', description='按目标选择身份。映射可迁移，凭据在本机加密。')
    parser.add_argument('--version', action='version', version=f'credport {VERSION}')
    actions = parser.add_subparsers(dest='action', required=True, metavar='命令')
    for key, provider in REGISTRY.items():
        actions.add_parser(key, help=f"{provider.title}  ·  {' / '.join(provider.operations)}")
    commands.add_discovery(actions)
    check = actions.add_parser('doctor', help='检查当前进程的映射、依赖、密文权限和加解密能力')
    check.add_argument('--json', action='store_true', help='输出汇总状态，隐藏账号和凭据引用')
    ui = actions.add_parser('ui', help='在前台启动本机管理页')
    ui.add_argument('--port', type=int, default=8743, help='本地端口，默认 8743')
    actions.add_parser('install', help='安装到 ~/.local/bin，不覆盖已有命令')
    upgrade = actions.add_parser('upgrade', help='用当前程序包更新 ~/.local/bin/credport')
    remove = actions.add_parser('uninstall', help='卸载程序，默认保留数据')
    for action in (upgrade, remove):
        action.add_argument('--dry-run', action='store_true', help='仅预览，不写入文件')
    remove.add_argument('--purge', action='store_true', help='同时清除映射和密文，需在终端确认')
    actions.add_parser('example', help='输出虚构的映射样例')
    export = actions.add_parser('export', help='仅导出映射，绝不导出凭据')
    export.add_argument('--check', action='store_true', help='仅校验并显示统计，不写入文件')
    export.add_argument('path', nargs='?', type=Path, help='新文件路径')
    restore = actions.add_parser('import', help='校验并导入映射')
    restore.add_argument('path', type=Path)
    restore.add_argument('--replace', action='store_true', help='替换现有映射，保留凭据')
    for action, label in [('backup', '用密码加密备份映射和已保存的凭据'),
                          ('restore', '恢复加密备份，不覆盖已有凭据')]:
        transfer = actions.add_parser(action, help=label, description=label)
        transfer.add_argument('path', type=Path, help='加密备份文件（.cpbak）')
        transfer.add_argument('--service', action='append', choices=REGISTRY, help='可重复指定，默认全部服务')
        if action == 'restore':
            transfer.add_argument('--check', action='store_true', help='只校验备份并显示统计，不写入本机')
    secret = actions.add_parser('put', help='从隐藏提示或标准输入导入一条凭据')
    secret.add_argument('reference', help='doctor 列出的凭据引用')
    secret.add_argument('--replace', action='store_true', help='替换已存在的凭据')
    args = parser.parse_args(argv)
    if args.action == 'providers':
        return commands.discover(args)
    if args.action == 'ui':
        import console
        return console.serve(args.port)
    if args.action in ('install', 'upgrade', 'uninstall'):
        import installer
        if args.action == 'uninstall':
            installer.uninstall(purge=args.purge, dry_run=args.dry_run)
        else:
            installer.install(Path(sys.argv[0]).resolve(), upgrade=args.action == 'upgrade',
                              dry_run=getattr(args, 'dry_run', False))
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
        doc = profiles.current()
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
        return doctor(as_json=args.json)
    elif args.action == 'put':
        put(args.reference, args.replace)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except ConfigError as exc:
        sys.exit(commands.error_text(str(exc), getattr(exc, 'status', 'operation_failed')))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(commands.error_text(f'操作失败（{type(exc).__name__}），请检查输入、文件权限和依赖。',
                                     'operation_failed'))
