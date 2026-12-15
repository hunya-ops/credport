"""Single-file entry point for GitHub and Cloudflare operations."""
import argparse
import getpass
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import tempfile
import warnings

import console
import cloudflare
import github
import profiles
from runtime import ConfigError
import vault


EXAMPLE = {
    'version': 1,
    'github': {'github.com': {'alice': {
        'ssh_host': 'github-alice', 'name': 'Alice Example', 'email': 'alice@example.com',
    }}},
    'cloudflare': {'cloudflare/account/' + 'a' * 32 + '/dev': {
        'account_id': 'a' * 32, 'zones': {'example.com': 'b' * 32},
    }},
}
ALIASES = {'gh-repo': github, 'cf-domain': cloudflare}


def install(aliases):
    source = Path(sys.argv[0]).resolve()
    directory = Path.home() / '.local/bin'
    target = directory / 'credport'
    links = [directory / name for name in ALIASES] if aliases else []
    for path in links:
        if os.path.lexists(path) and not (path.is_symlink() and os.readlink(path) == 'credport'):
            raise ConfigError(f'{path} 已存在，未安装。去掉 --aliases 可保留原命令。')
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.path.lexists(target):
        if target.is_symlink() or not target.is_file() or target.read_bytes() != source.read_bytes():
            raise ConfigError(f'{target} 已存在且内容不同，未覆盖。')
    else:
        with tempfile.NamedTemporaryFile(dir=directory) as output, source.open('rb') as data:
            shutil.copyfileobj(data, output)
            output.flush()
            os.fchmod(output.fileno(), 0o755)
            os.link(output.name, target)
    for path in links:
        if not path.is_symlink():
            path.symlink_to('credport')
    print(f'已安装 {target}。请确保 {directory} 在 PATH 中。')


def doctor():
    doc = profiles.current() if profiles.CONFIG.exists() else None
    ready = doc is not None
    if doc is None:
        print('尚未导入映射，请执行 credport import <文件>。')
    else:
        print(profiles.summary(doc))
    if doc is None or 'github' in doc:
        for name in ('git', 'gh', '/usr/bin/ssh', '/usr/bin/ssh-agent', '/usr/bin/ssh-add'):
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
    if ref not in profiles.references(profiles.current()):
        raise ConfigError('该引用未登记，请先检查映射。')
    vault.private_path(profiles.BASE, directory=True)
    if not replace and os.path.lexists(vault.STORE / vault.credential_name(ref)):
        raise ConfigError('凭据已存在，轮换时请显式指定 --replace。')
    if sys.stdin.isatty():
        if ref.startswith('ssh/'):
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
        return ALIASES[name].main(argv, name)
    if argv and argv[0] in ('github', 'cloudflare'):
        module = github if argv[0] == 'github' else cloudflare
        return module.main(argv[1:], 'credport ' + argv[0])

    os.umask(0o077)
    parser = argparse.ArgumentParser(prog='credport', description='按仓库和域名选择身份。映射可迁移，凭据在本机加密。')
    parser.add_argument('--version', action='version', version='credport 0.1.0')
    actions = parser.add_subparsers(dest='action', required=True, metavar='命令')
    actions.add_parser('github', help='仓库、Git、gh 和 API 操作，等同 gh-repo')
    actions.add_parser('cloudflare', help='域名、Wrangler 和 API 操作，等同 cf-domain')
    ui = actions.add_parser('ui', help='在本机启动凭据管理页面')
    ui.add_argument('--port', type=int, default=8743, help='本地端口，默认 8743')
    setup = actions.add_parser('install', help='安装到 ~/.local/bin，不覆盖已有命令')
    setup.add_argument('--aliases', action='store_true', help='同时创建 gh-repo 和 cf-domain 链接')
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
    if args.action == 'ui':
        return console.serve(args.port)
    if args.action == 'install':
        install(args.aliases)
    elif args.action == 'example':
        print(json.dumps(EXAMPLE, indent=2))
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
