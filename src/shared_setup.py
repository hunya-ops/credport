"""One root-owned executable. Per-agent setup writes only MCP configuration and guidance."""
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys

import agent_rules
import agent_setup
import installer
import mcp_client
from runtime import ConfigError, VERSION


PROGRAM = Path('/usr/local/bin/credport')
HOME = Path('/var/lib/credport')
UNITS = Path('/etc/systemd/system')
SOCKET = b"""[Unit]
Description=CredPort local agent requests

[Socket]
ListenStream=/run/credport.sock
Accept=yes
SocketMode=0666
MaxConnections=32
MaxConnectionsPerSource=8
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
"""
SERVICE = b"""[Unit]
Description=CredPort single agent request

[Service]
User=credport
Environment=HOME=/var/lib/credport
ExecStart=/usr/local/bin/credport shared handle
StandardInput=socket
StandardOutput=null
StandardError=null
UMask=0077
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
CapabilityBoundingSet=
RuntimeMaxSec=32min
LimitCORE=0
"""


def service_account():
    try:
        user = pwd.getpwnam('credport')
    except KeyError:
        return None
    if not user.pw_uid or user.pw_dir != str(HOME) or user.pw_shell not in ('/usr/sbin/nologin','/sbin/nologin'):
        raise ConfigError('已有同名用户与专用服务账号不符。')
    return user


def require_service_user():
    user = service_account()
    if user is None or os.geteuid() != user.pw_uid or Path.home() != HOME:
        raise ConfigError('此操作仅限 credport 专用服务账号，请在管理员终端使用 sudo -Hu credport。')


def system(*command):
    result = subprocess.run(command, env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin', 'LANG':'C.UTF-8'},
                            cwd='/', timeout=60, check=False)
    if result.returncode:
        raise ConfigError(f'{command[0]} 执行失败，请检查系统服务状态。')


def install(args):
    upgrade = args.mode == 'upgrade'
    package = Path(sys.argv[0]).read_bytes()
    if installer.archive_version(package, verify=True) != VERSION:
        raise ConfigError('请使用已校验的程序包。')
    print(f'系统程序 {PROGRAM}  {VERSION}\n服务账号 credport  数据目录 {HOME}\n套接字 /run/credport.sock')
    if args.dry_run:
        print('仅预览，未安装、启动服务或迁移用户数据。')
        return
    if os.geteuid() != 0:
        raise ConfigError('安装或升级系统服务需要管理员权限。')
    for path in (PROGRAM.parent, UNITS, HOME.parent):
        agent_setup.check_directory(path)
    previous = installer.existing(PROGRAM)
    if previous is None and upgrade:
        raise ConfigError('尚未安装共享程序。')
    if previous is not None:
        old = installer.archive_version(previous, verify=True)
        if previous != package and (not upgrade or tuple(map(int, old.split('.'))) > tuple(map(int, VERSION.split('.')))):
            raise ConfigError('已有不同版本，请用 shared upgrade 升级，禁止降级。')
    units = {UNITS / 'credport.socket': SOCKET, UNITS / 'credport@.service': SERVICE}
    for path, content in units.items():
        if installer.existing(path) not in (None, content):
            raise ConfigError(f'{path} 与预期不同，未覆盖。')
    account = service_account()
    if account is None:
        if os.path.lexists(HOME):
            raise ConfigError('服务目录已存在，请核对归属。')
        system('/usr/bin/systemd-sysusers', '--inline', 'u credport - "CredPort" /var/lib/credport /usr/sbin/nologin')
        account = service_account()
    if not account:
        raise ConfigError('未能创建专用服务账号。')
    if not os.path.lexists(HOME):
        HOME.mkdir(mode=0o700)
        os.chown(HOME, account.pw_uid, account.pw_gid)
    info = HOME.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != account.pw_uid or info.st_mode & 0o077:
        raise ConfigError('服务目录权限或归属异常。')
    if not PROGRAM.parent.exists():
        PROGRAM.parent.mkdir()
        PROGRAM.parent.chmod(0o755)
    for target, data, mode in [(PROGRAM, package, 0o755), *((p, v, 0o644) for p, v in units.items())]:
        before = installer.existing(target)
        if before != data or target.stat().st_mode & 0o777 != mode:
            installer.publish(target, data, before, mode=mode)
    system('/usr/bin/systemctl', 'daemon-reload')
    system('/usr/bin/systemctl', 'enable', '--now', 'credport.socket')
    import shared
    if shared.request({'op':'ping'}) != {'version': VERSION}:
        raise ConfigError('共享服务版本核验失败。')
    print('共享服务就绪。未修改用户配置、凭据或授权。')


def client_plan(args):
    codex = args.client == 'codex'
    rules = agent_rules.rule_directory(args.client)
    root = rules if codex else rules.parent
    for directory in ((root,) if codex else (root.parent, root, rules)):
        agent_setup.check_directory(directory)
    path, before, found = (agent_rules.codex_file(root, 'install') if codex else agent_rules.hub_file(rules))
    content = agent_rules.SHARED_RULES if codex else agent_rules.SHARED_HUB_RULES
    if found not in (None, content) and not args.switch:
        raise ConfigError('已有用户级接入，请先用 --switch --dry-run 核对切换。')
    changes = [agent_setup.file_change(path, before, agent_rules.installed_rules(before, found, content))]
    config = root / ('config.toml' if codex else 'mcp_config.json')
    before = agent_rules.read(config)
    server = dict(command=str(PROGRAM), args=['shared', 'mcp'] + (['--enable-verify'] if args.enable_verify else []))
    try:
        after = mcp_client.merge(config, before, server, codex=codex)
    except ConfigError:
        if not args.switch:
            raise ConfigError('已有同名 MCP 配置。仅可用 --switch 切换标准接入。') from None
        cleared = mcp_client.remove(config, before, codex=codex, archive=root / 'credport-mcp.pyz',
                                    extra=[dict(command=str(PROGRAM), args=['shared', 'mcp'] + flags)
                                           for flags in ([], ['--enable-verify'])])
        after = mcp_client.merge(config, cleared, server, codex=codex)
    changes.append(agent_setup.file_change(config, before, after))
    return changes, server


def connect(args):
    import shared
    changes, server = client_plan(args)
    for item in changes:
        print('将更新' if item.needed else '已就绪', item.path)
    if args.dry_run:
        print('仅预览。共享程序', PROGRAM)
        return
    if shared.request({'op':'ping'}) != {'version': VERSION}:
        raise ConfigError('共享服务版本不一致。')
    if args.check:
        if any(item.needed for item in changes):
            raise ConfigError('共享接入尚未完成。')
        mcp_client.probe(server, verify=args.enable_verify)
    else:
        with agent_setup.locked_directories((item.path.parent for item in changes), create=True):
            if client_plan(args) != (changes, server):
                raise ConfigError('客户端配置已变化，请重新核对。')
            agent_setup.apply(changes, server, verify=args.enable_verify)
    print('共享服务和 MCP 握手通过。请重载客户端，授权由服务管理员单独管理。')
