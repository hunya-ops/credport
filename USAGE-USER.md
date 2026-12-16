# CredPort 使用指南

## 在新主机上恢复

1. 在可信终端以日常开发用户登录。准备 Python 3.13、OpenSSL 3、支持 `systemd-creds --user` 的 systemd 256+。使用 GitHub 时安装 Git、gh、OpenSSH 客户端。检查系统有主机密钥且用户凭据接口可用。若新系统尚未初始化，由管理员按发行版说明执行 `sudo systemd-creds setup` 并启用发行版提供的 `systemd-creds.socket`。已有主机密钥不要替换。
2. 把可信的单文件构建和校验文件放在同一目录。把旧版加密备份另存到私有目录。以下示例使用 `~/backup.cpbak`，请换成实际路径。以普通用户运行。

```sh
sha256sum --check SHA256SUMS
chmod +x ./credport
./credport install
export PATH="$HOME/.local/bin:$PATH"
credport doctor --json
credport restore "$HOME/backup.cpbak" --check
```

3. 初次安装还没有映射，诊断可能返回 1。确认 `systemd_creds` 为 `ok`。在隐藏提示中输入旧密码，核对各服务的配置数、已含凭据数和空缺数。`--check` 校验备份内容，不写入凭据库，也不测试目标主机的实际写入。包含 SSH 私钥时需要能启动临时 ssh-agent。
4. 确认统计符合预期后执行恢复。无需预先导入映射。恢复会保留相同配置、合并新配置，把凭据重新加密到当前用户的库中。配置冲突、已存在对应密文或身份引用不符都会停止。可以重复使用 `--service github` 等参数选择服务。

```sh
credport restore "$HOME/backup.cpbak"
credport doctor
credport providers list --json
```

5. GitHub SSH 还需要真实主机在 `~/.ssh/known_hosts` 或系统文件中的可信记录。请对照服务方公布的指纹独立确认，保留严格校验。用下文的 `resolve` 检查目标，再按需联网核验。确认所有需要的凭据都恢复可用后再处理旧备份。

兼容 0.8.0 的 `CredPort-Backup-1` 加密封装和 `version: 1` 映射。备份只包含所选服务的映射和映射引用的凭据。空缺的凭据会保留为空，未引用的密文、主机密钥和 SSH 主机信任记录不随备份迁移。

## 日常管理

```sh
credport ui
```

在本机打开 `http://127.0.0.1:8743`，输入启动终端显示的一次性访问码。在远程服务器上使用时，可从自己的电脑运行 `ssh -L 127.0.0.1:8743:127.0.0.1:8743 forge`，在这个 SSH 会话内运行 `~/.local/bin/credport ui`。端口冲突时用 `--port` 并同步调整隧道两端和浏览器地址。不要公开转发管理页。

- 在主页面添加配置，按凭据类型录入 Token 或选择无口令 SSH 私钥。凭据只写入，不提供明文查看。固定的身份字段需要新建配置才能变更。
- 点击“核验”并确认后才会联网。GitHub 可单独验证 Token 或 SSH，Token 还可指定仓库。Cloudflare 可选分组中的域名。GitLab 核对用户与项目。
- 轮换前妥善保留回退方式。替换只验证输入和本机加解密，新凭据通过远端核验后再去服务商处撤销旧凭据。确认删除配置会同时删除该条配置的本机密文，远端凭据仍需单独撤销。
- 加密备份使用独立密码，下载还需启动终端显示的三分钟一次性确认码。恢复时先检查统计再确认。点击“退出”或在终端按 Ctrl+C 关闭，空闲 15 分钟自动停止。

## 命令行

`providers describe` 展示每个操作的参数、示例、联网及写入风险。以下命令使用虚构目标。

```sh
credport providers describe github --json
credport github resolve --repo https://github.com/alice/site --json
credport github resolve --repo https://github.com/team/site --user alice --json
credport cloudflare resolve --domain app.example.com --json
credport gitlab resolve --profile docs --json
```

本地匹配不解密、不联网。GitHub 按主机和 owner 全名匹配账号，组织仓库每次显式指定用户。Cloudflare 按完整标签选最具体的 Zone。GitLab 以配置名查找固定的数字 ID。只有明确需要联网时才执行以下操作。

```sh
credport github check --repo https://github.com/alice/site
credport github check --repo https://github.com/alice/site --only api
credport github check --repo https://github.com/alice/site --only ssh
credport github git --repo https://github.com/alice/site -- git status
credport github run --repo https://github.com/alice/site -- gh pr list
credport github api --repo https://github.com/alice/site GET 'repos/{owner}/{repo}'
credport cloudflare check --domain app.example.com
credport cloudflare api --domain app.example.com GET '/zones/{zone_id}'
credport cloudflare run --domain app.example.com -- ./node_modules/.bin/wrangler whoami
credport gitlab check --profile docs
credport gitlab call project --profile docs
```

- GitHub 默认核对 Git 提交身份、API 用户和仓库、SSH 登录用户。`--account-only` 跳过仓库核验。SSH 使用一次性单密钥 ssh-agent，忽略用户 SSH 配置。远程 Git 命令明确给出 remote，例如 `git fetch origin`。clone 只接受可选目标目录，URL 取自 `--repo`。提交使用本次命令的映射姓名和邮箱。
- API 请求限于对应仓库、账户或 Zone 及帮助中列出的只读身份接口。写入前核对目标和授权。仅把凭据交给可信程序，子进程能读取注入的 Token，输出脱敏不能防止恶意程序泄露数据。
- `resolve`、`check`、`call` 成功时输出 JSON，加 `--json` 后错误也以 JSON 写入标准错误。参数错误返回 2，配置或核验失败返回 1。工具转发操作保留子进程退出码。
- `doctor --json` 只汇总当前进程的本地能力。缺少任一凭据、工具或 SSH 主机记录时可能返回 1。只用部分凭据时按需判断各项。`can_resolve` 表示可以读取非空映射。构建后可在各运行环境执行 `python3 -I tests/system_smoke.py --probe`，在临时 HOME 内测试三个服务的离线匹配和随机数据加解密，不读取实际用户库。结果不证明真实 HOME 可见或网络可用。

## 备份、导入与维护

```sh
credport backup "$HOME/backup.cpbak"
credport export --check
credport export "$HOME/mappings.json"
credport import "$HOME/mappings.json"
credport put github/github.com/alice --replace
```

这些命令按需单独使用。备份和导出都要求新路径。备份密码为 12 到 1024 个字符，使用 scrypt 和 AES-256-GCM，密码丢失无法恢复。最大备份 8 MiB，可用 `--service` 分开备份。密码与文件分开保管。

`export` 只导出含隐私信息的映射。`import --replace` 替换全部映射，保留已有密文。凭据引用见 `doctor`，Token 使用隐藏提示，SSH 私钥通过可信标准输入管道传入。不要把秘密写进参数、日志或项目。

升级时在新程序所在目录校验后运行 `./credport upgrade --dry-run` 和 `./credport upgrade`。程序只维护 `~/.local/bin/credport`，旧版命令链接或外部集成由其所有者另行清理。卸载用 `credport uninstall --dry-run` 预览，再执行 `credport uninstall`，默认保留数据。仅在确认不再需要本机数据时使用 `--purge`，需在交互终端输入 `PURGE`，会删除映射及凭据目录中的全部受管密文，包括失去映射的密文。
