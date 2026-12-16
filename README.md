# CredPort

面向单个 Linux / macOS 用户的多账号防串号凭据路由 CLI。按仓库或域名显式选择身份，只在子进程执行时注入凭据，不切换全局配置，不启动常驻服务。整个程序只依赖 Python 3.13 标准库，并可复现打包为单个可执行 zipapp（`dist/credport`）。

## 核心特性

- **显式防串号路由**：按目标仓库 URL 或完整域名精确匹配身份，匹配失败即停止，绝不回退到默认账号。
- **零全局污染与零常驻服务**：不修改全局 `gitconfig` 或 `~/.ssh/config`，不启动后台守护进程，启动子进程前清理既有认证与调试环境变量。
- **一次性单密钥 SSH 隔离**：远程 Git 操作会启动仅加载当前账号私钥的临时 `ssh-agent`，强制严格主机密钥校验，命令退出即销毁。
- **单文件可复现构建**：运行时零第三方依赖，仅用 Python 3.13 标准库打包为 `dist/credport`，附 `SHA256SUMS` 校验。
- **AI Agent 友好**：提供离线 `resolve` 与联网 `check`、结构化 `--json` 输出，以及子进程输出中的 Token 自动脱敏（`[REDACTED]`）。

## 支持的服务

| 服务 | 路由依据 | 隔离机制 | 主要命令 |
| --- | --- | --- | --- |
| GitHub | 仓库 URL 或当前目录 `origin`（组织仓库需显式传 `-u`，企业域名支持 `--host`） | 一次性单密钥 `ssh-agent` + 临时提交身份 + `GH_TOKEN` / `GH_ENTERPRISE_TOKEN`（输出脱敏） | `credport git ...`、`credport gh ...` |
| Cloudflare | 完整域名（最长域名标签后缀匹配，拒绝 `workers.dev`） | 限定账户/Zone 的 API 路径护栏 + 临时环境变量注入 + 输出脱敏 | `credport cf api ...`、`credport cf run ...` |

## 文档导航

- [使用指南](USAGE-USER.md)：完整安装、SSH 信任记录初始化、全部命令与参数参考、`config.json` 格式、跨机迁移升级及常见问题排查。
- [AI Agent 接入指南](USAGE-AI.md)：面向 Codex、Antigravity、Claude Code 等 Agent 的防串号规则模板、常用命令速查与权限边界说明。
- [仓库开发约定](AGENTS.md)：面向本仓库开发者与代码 Agent 的模块结构、设计约束与验证命令。

## 环境要求与安装

### 依赖

- **Python 3.13**（仓库 `.python-version` 固定为 `3.13.5`）
- **Git** 与 **gh**（通过 `PATH` 查找）
- **系统 OpenSSH 客户端**：固定调用 `/usr/bin/ssh`、`/usr/bin/ssh-agent`、`/usr/bin/ssh-add`、`/usr/bin/ssh-keygen`

### 从源码构建并安装

```sh
python3 -I build.py
(cd dist && sha256sum --check SHA256SUMS)   # macOS: (cd dist && shasum -a 256 -c SHA256SUMS)
mkdir -p ~/.local/bin
install -m 0755 dist/credport ~/.local/bin/credport
```

若从可信来源获取预编译的单文件产物 `credport` 和 `SHA256SUMS`，先校验哈希，再以同样方式安装到 `~/.local/bin/credport` 并赋予可执行权限（`chmod 0755`）。

### 平台说明

- **macOS**：
  - 系统自带 `/usr/bin/python3` 通常版本较旧，请使用 Homebrew 安装 Python 3.13 并确保其在 `PATH` 中；若使用 python.org 官方安装包，请运行其自带的 `Install Certificates.command` 以配置 TLS 根证书。
  - 需 macOS 12+（支持 `#!/usr/bin/env -S` 及内置 OpenSSH 客户端）。
  - 若 `~/.local/bin` 不在默认 `PATH` 中，请将其加入 shell 配置（例如 `export PATH="$HOME/.local/bin:$PATH"`）。

## 快速开始

```sh
# 1. 添加 GitHub 账号并录入凭据
credport gh add alice --name "Alice Example" --email alice@example.com
credport gh set-token alice
credport gh set-ssh alice < ~/.ssh/id_ed25519

# 2. 添加 Cloudflare 配置并录入凭据
credport cf add dev --account <32位account_id> --zone example.com=<32位zone_id>
credport cf set-token dev

# 3. 查看状态与环境自检
credport ls
credport doctor

# 4. 日常调用示例
credport git clone git@github.com:alice/site.git
credport git -u alice commit -m "update"
credport gh -u alice pr list
credport cf api app.example.com GET '/zones/{zone_id}/dns_records'
```

> 首次使用 GitHub SSH 前，请先确认 `~/.ssh/known_hosts`（或系统 `ssh_known_hosts`）已包含目标主机的可信主机密钥记录，详见[使用指南](USAGE-USER.md#初始化与核对-ssh-known_hosts)。

## 数据与安全边界

- **本地存储**：配置文件位于 `~/.config/credport/config.json`（`0600`），凭据位于 `~/.config/credport/secrets/`（目录 `0700`，文件 `0600` 普通文件，拒绝符号链接与多硬链接）。
- **迁移方式**：不依赖 `systemd-creds` 或主机绑定加密，可直接按同用户私有权限跨机迁移。
- **运行时防护**：启动时设置 `umask 0077` 并禁用 core dump（`RLIMIT_CORE=0`）；启动子进程前清理既有 GitHub、Git、SSH、Cloudflare 认证与调试环境变量，并在转发 `gh`、`cf run` 与 `cf api` 输出时将 Token 替换为 `[REDACTED]`。
- **信任边界**：同一系统用户下可访问 `~/.config/credport/` 的进程（以及 `root`）处于同一信任边界。请仅向可信程序注入凭据，输出脱敏不能防止恶意子进程主动外传凭据。

## 项目结构与测试验证

```text
src/
  __main__.py     CLI 入口、ls 与 doctor 子命令
  store.py        配置/凭据安全读写、环境清理与子进程脱敏执行
  ssh.py          一次性单密钥 ssh-agent 与严格 SSH 参数封装
  github.py       GitHub 多账号路由、git 与 gh 封装及核验
  cloudflare.py   Cloudflare 最长域名标签路由、API 护栏与 run 封装
build.py          单文件可复现 zipapp 构建脚本（产出 dist/credport 与 SHA256SUMS）
tests/            单元测试与端到端离线冒烟测试（均使用临时 HOME 与虚构数据）
```

本地验证命令：

```sh
python3 -I build.py
(cd dist && sha256sum --check SHA256SUMS)   # macOS: (cd dist && shasum -a 256 -c SHA256SUMS)
python3 -I -m unittest discover -s tests -v
python3 -I tests/system_smoke.py
```
