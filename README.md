# CredPort

一份命令行工具管理多个 GitHub 身份与 Cloudflare 账户。GitHub 按仓库 URL 选择账号、提交身份与 SSH 密钥。Cloudflare 按完整域名标签匹配最具体的 Zone 和凭据。两者都能单独使用。

## 从 Mac 管理 Linux 服务器

CredPort 将命令行和网页打包成一个文件。首次使用可直接从源码目录运行 `python3 build.py`，随后用 `./dist/credport install` 安装到当前用户的 `~/.local/bin`。保留已有的 gh-repo 和 cf-domain 命令不变。

在 Mac 终端执行下面这条命令，把 `my-server` 换成自己的 SSH 主机。保持终端连接。

```bash
ssh -t -o ExitOnForwardFailure=yes -L 127.0.0.1:8743:127.0.0.1:8743 my-server '~/.local/bin/credport ui'
```

1. 在 Mac 打开 [http://127.0.0.1:8743](http://127.0.0.1:8743)，粘贴该终端显示的一次性访问码。请使用这个 IP，主机和端口须与服务一致。
2. 空列表可选择「导入本机映射」从服务器当前用户的旧配置复制账号和域名，也可以逐个添加。已有 ghcf 的导出文件可通过 `credport import 文件路径` 导入。
3. 点击「录入」或「替换」保存 Token 或选择无口令 SSH 私钥文件。「已保存」仅表示存在合规的密文文件。远端身份与权限验证命令见下文。
4. 点击「退出」停止服务。空闲 15 分钟也会退出。会话只留在当前页面的内存里，刷新浏览器后请重新启动服务。页面内的「刷新」按钮可重新获取列表。

本机端口被占用时，可将命令中的两个 8743 同时换成其他端口，并给 `ui` 加上 `--port 新端口`。仅通过可信 SSH 隧道访问，请勿映射公网。

**数据边界**　新工具使用独立的 `~/.config/credport`。导入映射不会读取旧凭据。页面不能查看已保存的密钥。移除配置会保留对应密文。当前版本提供映射迁移，尚未实现跨主机加密凭据备份、自动发现 Zone 和跨用户同步。

## 从当前服务器迁移

**关停旧机前，请先确认每个 Token 和 SSH 私钥都能从可信来源恢复。** 映射里只有账号、提交姓名和邮箱、SSH 别名、域名、账户 ID、Zone ID 与凭据引用。主机密文依赖服务器和系统用户，复制到新机无法恢复。如果某项只有旧机密文，请在旧机仍可用时安排补发或轮换，并在新机核验通过后再停用旧凭据。

### 1. 在旧机准备映射

从工具目录执行。第一条只校验和统计，第二条创建权限为 0600 的私有文件，拒绝覆盖已有文件。

```bash
./dist/credport export --legacy --check
./dist/credport export --legacy "$HOME/credport-profiles.json"
```

`--legacy` 读取当前用户的 `~/.config/github/accounts.json` 和 `~/.config/cloudflare/domains.json`，支持指向共享目录的链接。以后从已安装的 credport 迁出时，改用 `credport export "$HOME/credport-profiles.json"`。

通过可信通道把 `dist/credport-0.1.0.tar.gz` 和 `~/credport-profiles.json` 分开传到新机的主目录。发行包含程序、源码、文档和测试。映射含个人及基础设施信息，请单独保管，不要放进公开仓库。只需程序时也可直接携带 `dist/credport`。

### 2. 在新机安装

推荐 Debian 13 或其他使用 systemd 256 及以上版本的 Linux 服务器。需要 `/usr/bin/python3`（3.10+，只用标准库）和可用的 `systemd-creds --user` 主机加密。GitHub 还需要 Git、GitHub CLI 与 OpenSSH 客户端。Cloudflare API 不依赖 Node.js，运行 Wrangler 时再按项目锁文件安装依赖。

以日常开发用户执行。每个系统用户的配置和凭据彼此独立。

```bash
cd "$HOME"
tar -xzf credport-0.1.0.tar.gz
cd credport-0.1.0/dist
sha256sum -c SHA256SUMS
./credport install --aliases
export PATH="$HOME/.local/bin:$PATH"
credport import "$HOME/credport-profiles.json"
credport doctor
```

已有同名命令时改用 `./credport install`，通过 `credport github` 和 `credport cloudflare` 操作。安装程序不会改动登录脚本、全局 Git 配置、SSH 配置或系统服务。没有旧映射时用 `credport example` 查看虚构样例，按格式准备 JSON，可省略不用的服务。

### 3. 恢复凭据

首次执行 `doctor` 会列出需要补齐的引用，有缺项时返回 1。每个 GitHub 账号分别使用一个 API Token 和一把 SSH 私钥。每个 Cloudflare 凭据分组使用一个 Token，组内多个 Zone 共用。请按输出的实际引用执行，下面仅用虚构账号示范。

```bash
credport put github/github.com/alice
credport put cloudflare/account/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/dev
```

在终端隐藏提示中输入 Token。也可以让可信的密码管理器把凭据通过管道直接传入标准输入。SSH 私钥在命令行只接受管道或重定向，需提供 OpenSSH 能直接载入的无口令密钥内容。例如已使用 1Password CLI 时，替换下方的保险库、条目和字段路径。

```bash
op read 'op://Personal/GitHub Alice/private key?ssh-format=openssh' | credport put ssh/github.com/alice
credport doctor
```

不要将凭据放在参数、映射、聊天、项目文件或日志中。工具会在内存中核验加密结果，凭据目录权限为 0700，密文权限为 0600。root 和已控制当前用户的程序仍可使用这些凭据。仅对可信程序、项目脚本和依赖使用 `run`，子进程能读取选中的 Token，输出脱敏只处理原样出现的 Token。

### 4. 核验身份与权限

新机先核对 SSH 主机指纹。GitHub.com 可查阅 [GitHub 官方公布的指纹](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints)。下面的命令禁用身份认证，只在指纹一致时确认写入当前用户的 known_hosts，随后出现认证失败属于预期。企业主机请向管理员核对指纹。已有可信记录时可跳过此步。

```bash
ssh -F /dev/null -o IdentityAgent=none -o IdentityFile=none -o PreferredAuthentications=none -o StrictHostKeyChecking=ask -T git@github.com
```

将下面的示例换成自己的仓库与域名。前两条只读本地映射，后两条会访问对应服务。每个账号至少选一个有权访问的仓库，每个 Cloudflare 分组选一个有读取权限的资源。Zone 查询需要该 Zone 的 Zone Read 权限。

```bash
credport github resolve --repo https://github.com/alice/site
credport cloudflare resolve --domain app.example.com
credport github check --repo https://github.com/alice/site
credport cloudflare api --domain app.example.com GET '/zones/{zone_id}'
```

`doctor` 用随机值检查本机加解密能力，核对凭据文件存在性和权限。它不会解密现有凭据或验证远端权限。`github check` 分别核验 Git 提交身份、API 用户、目标仓库和 SSH 实际登录用户。仅核验账号时加 `--account-only`。Cloudflare 返回权限错误时核对 Token 的资源范围和所需权限。

## 日常操作

安装时加了 `--aliases`，就能继续使用 `gh-repo` 和 `cf-domain`。下列命令也可分别以 `credport github` 和 `credport cloudflare` 开头。

```bash
gh-repo resolve --repo https://github.com/team/site --user alice
gh-repo api --repo https://github.com/alice/site GET 'repos/{owner}/{repo}/issues'
gh-repo run --repo https://github.com/alice/site -- gh pr list
gh-repo git --repo https://github.com/alice/site -- git fetch origin
cf-domain resolve --domain www.example.com
cf-domain api --domain www.example.com GET '/zones/{zone_id}/dns_records'
cf-domain run --domain www.example.com -- ./node_modules/.bin/wrangler whoami
```

- 组织仓库在每条命令上显式传 `--user`。提交姓名及邮箱使用已确认的映射。Git 操作不会修改全局账号。远程命令需明确 remote，克隆时写 `-- git clone [目标目录]`，仓库 URL 由外层指定。
- SSH 使用标准端口 22 并严格核验主机密钥。每次远程操作启动临时 Agent，只加载一个身份，结束时关闭。工具直接指定目标主机和公钥，忽略自定义 SSH 配置。依赖跳板机、自定义端口或已有常驻 Agent 的环境需另行适配。使用映射别名克隆后，后续远程操作也通过本工具执行。
- API 支持 GET、POST、PUT、PATCH、DELETE，请求体可用 `--data-file` 指定 JSON 文件。GitHub 限于目标仓库及 GET /user。Cloudflare 限于匹配的账户、Zone 及 GET /user/tokens/verify。Wrangler 命令必须来自可信来源，部署仍遵循项目发布流程。
- 将映射导出到新文件后编辑，用 `credport import --replace 文件路径` 整体替换。轮换单项凭据使用 `credport put --replace 引用`。删除映射不会销毁旧密文。配置在 `~/.config/credport/profiles.json`，密文在 `~/.config/credport/credentials/`。
- 本工具不包含共享项目、跨系统用户同步、AI 客户端或自动部署服务。多个系统用户可以导入同一份映射，分别恢复凭据。新机需要让助手沿用操作习惯时，可参考 [助手操作约定](USAGE-AI.md)。

## 从源码构建和测试

从源码根目录执行。构建使用明确的文件清单。测试使用临时目录、虚构配置和 OpenSSL 生成的一次性密钥，不连接 GitHub 或 Cloudflare。系统测试需要本机能访问 systemd 凭据服务及 Unix 套接字。

```bash
python3 build.py
python3 -I -m unittest discover -s tests -v
python3 -I tests/system_smoke.py
```
