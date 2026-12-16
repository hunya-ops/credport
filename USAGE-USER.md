# CredPort 使用指南

面向日常用户的完整操作手册与 CLI 参数参考。快速简介见 [README.md](README.md)，AI Agent 接入规范见 [USAGE-AI.md](USAGE-AI.md)。

## 目录

- [环境准备与安装](#环境准备与安装)
  - [依赖与安装](#依赖与安装)
  - [初始化与核对 SSH known\_hosts](#初始化与核对-ssh-known_hosts)
- [账号与凭据管理](#账号与凭据管理)
  - [GitHub 账号管理](#github-账号管理)
  - [Cloudflare 配置管理](#cloudflare-配置管理)
  - [凭据轮换与修改配置](#凭据轮换与修改配置)
- [GitHub 日常使用](#github-日常使用)
  - [仓库格式与路由规则](#仓库格式与路由规则)
  - [Git 命令 (`credport git`)](#git-命令-credport-git)
  - [gh 与 GitHub API (`credport gh`)](#gh-与-github-api-credport-gh)
  - [离线匹配与联网核验](#离线匹配与联网核验)
- [Cloudflare 日常使用](#cloudflare-日常使用)
  - [域名匹配规则](#域名匹配规则)
  - [离线匹配与联网核验](#离线匹配与联网核验-1)
  - [API 调用 (`credport cf api`)](#api-调用-credport-cf-api)
  - [向可信命令注入凭据 (`credport cf run`)](#向可信命令注入凭据-credport-cf-run)
- [查看、诊断与退出码](#查看诊断与退出码)
- [目录结构、配置格式、迁移与维护](#目录结构配置格式迁移与维护)
- [常见问题排查](#常见问题排查)

---

## 环境准备与安装

### 依赖与安装

运行时依赖：

- **Python 3.13**（仓库 `.python-version` 为 `3.13.5`）
- **Git** 与 **gh**（从 `PATH` 查找）
- **OpenSSH 客户端**：固定调用 `/usr/bin/ssh`、`/usr/bin/ssh-agent`、`/usr/bin/ssh-add`、`/usr/bin/ssh-keygen`

从源码构建并安装到 `~/.local/bin/credport`：

```sh
python3 -I build.py
(cd dist && sha256sum --check SHA256SUMS)   # macOS: (cd dist && shasum -a 256 -c SHA256SUMS)
mkdir -p ~/.local/bin
install -m 0755 dist/credport ~/.local/bin/credport
```

若使用预编译单文件产物 `credport` 与 `SHA256SUMS`，在二者所在目录执行校验并安装：

```sh
sha256sum --check SHA256SUMS               # macOS: shasum -a 256 -c SHA256SUMS
mkdir -p ~/.local/bin
install -m 0755 ./credport ~/.local/bin/credport
```

Linux 与 macOS 注意事项：

- 若 `~/.local/bin` 不在 `PATH` 中，请在 shell 配置文件中添加 `export PATH="$HOME/.local/bin:$PATH"`。
- macOS 需使用 macOS 12+（支持 `#!/usr/bin/env -S` 与内置 OpenSSH）；请使用 Homebrew 安装 Python 3.13（避免系统自带旧版 `/usr/bin/python3`），或使用 python.org 官方安装包并运行其自带的 `Install Certificates.command` 以配置 TLS 根证书。

### 初始化与核对 SSH known_hosts

CredPort 执行 SSH 时使用 `-F /dev/null`（忽略 `~/.ssh/config`），并强制开启 `StrictHostKeyChecking=yes` 与 `UpdateHostKeys=no`。`credport doctor` 会依次检查以下文件是否包含目标主机的记录：

- `~/.ssh/known_hosts`
- `~/.ssh/known_hosts2`
- `/etc/ssh/ssh_known_hosts`
- `/etc/ssh/ssh_known_hosts2`

对于 `github.com`，建议先拉取公钥并对照 [GitHub 官方公布的 SSH 主机密钥指纹](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints) 核对无误后再写入 `~/.ssh/known_hosts`：

```sh
mkdir -p ~/.ssh && chmod 700 ~/.ssh
ssh-keyscan github.com > /tmp/github_known_hosts
ssh-keygen -lf /tmp/github_known_hosts   # 对照官方指纹逐项核对
cat /tmp/github_known_hosts >> ~/.ssh/known_hosts
chmod 600 ~/.ssh/known_hosts
rm /tmp/github_known_hosts
```

对于自建 GitHub Enterprise 主机（如 `corp.example.com`），请向企业管理员获取并核对主机指纹后再写入 `~/.ssh/known_hosts`。

---

## 账号与凭据管理

配置保存在 `~/.config/credport/config.json`，凭据保存在 `~/.config/credport/secrets/`（`0600` 私有普通文件）。

### GitHub 账号管理

```sh
# 登记账号（默认 --host github.com；企业域名可指定 --host）
credport gh add alice --name "Alice Example" --email alice@example.com
credport gh add bob --host corp.example.com --name "Bob Example" --email bob@corp.example.com

# 录入 API Token（交互隐藏提示，或通过标准输入管道传入）
credport gh set-token alice
credport gh set-token bob --host corp.example.com

# 录入 SSH 私钥（仅接受标准输入管道，且必须为无口令私钥）
credport gh set-ssh alice < ~/.ssh/id_ed25519
credport gh set-ssh bob --host corp.example.com < ~/.ssh/id_ed25519_corp

# 删除账号（默认同时删除对应 Token 和 SSH 私钥；加 --keep-secrets 可保留凭据文件）
credport gh rm alice
credport gh rm bob --host corp.example.com --keep-secrets
```

录入规则：

- `gh set-token` 自动去除末尾 `\r\n`，要求 Token 非空、可打印且不含任何空白字符；支持 TTY 隐藏输入或 stdin 管道。
- `gh set-ssh` **只接受标准输入管道**（TTY 交互会被拒绝），文件大小须在 `1` 到 `65536` 字节之间，且**必须为无口令私钥**；写入前会通过临时 `ssh-agent` 加载校验并确认仅含唯一公钥。

### Cloudflare 配置管理

```sh
# 登记配置（可重复传入多个 --zone）
credport cf add dev \
  --account <32位account_id> \
  --zone example.com=<32位zone_id> \
  --zone example.org=<32位zone_id>

# 录入 API Token（交互隐藏提示或 stdin 管道；配置名查找忽略大小写）
credport cf set-token dev

# 删除配置（默认同时删除对应 Token；加 --keep-secrets 可保留）
credport cf rm dev
credport cf rm dev --keep-secrets
```

约束说明：

- 配置名忽略大小写唯一，允许字符 `[a-zA-Z0-9._-]`（首字符为字母或数字，最长 64 字符）。
- `account_id` 与 `zone_id` 必须是 32 位十六进制字符串（存储时会转为小写）。
- 同一根域名不能在多个 Cloudflare 配置中重复，且拒绝 `workers.dev` 与 `*.workers.dev`。

### 凭据轮换与修改配置

- **轮换 Token 或 SSH 私钥**：直接重新执行 `credport gh set-token`、`credport gh set-ssh` 或 `credport cf set-token`，会以原子写方式覆盖原文件并保持 `0600` 权限。
- **修改提交姓名/邮箱或增删 Zone**：可执行 `rm --keep-secrets` 后重新 `add`（凭据文件会保留并继续复用），或在保持文件所有者与 `0600` 权限的前提下直接编辑 `~/.config/credport/config.json`。

---

## GitHub 日常使用

### 仓库格式与路由规则

支持的仓库格式：

- `git@host:owner/repo` 或 `git@host:owner/repo.git`
- `https://host/owner/repo` 或 `https://host/owner/repo.git`
- `ssh://git@host/owner/repo` 或 `ssh://git@host/owner/repo.git`
- 简写 `owner/repo`（默认主机为 `github.com`）

为防止凭据误传或地址歧义，CredPort 明确拒绝内嵌凭据（如 `https://token@github.com/...`）、显式端口、查询参数（`?...`）、片段（`#...`）以及非 `git` 用户名的 `ssh://` URL。

身份匹配顺序：

1. 未传入 `-r` / `--repo` 时：本地 Git 命令与 `gh` 读取当前仓库的 `origin` remote；远程 Git 命令（`fetch`、`pull`、`push`、`ls-remote`）读取目标 remote 的 URL。
2. 未传入 `-u` / `--user` 时：按 `(host, owner)` 查找已登记账号（忽略大小写）。
3. **组织仓库或他人仓库**：如果未找到与 `owner` 同名的账号，CredPort 会直接停止且**不会回退到默认账号**；必须显式传入 `-u <user>`。

### Git 命令 (`credport git`)

语法（`-r` / `-u` 必须放在 Git 子命令之前）：

```sh
credport git [-r <repo>] [-u <user>] [--] <git子命令...>
```

常用示例：

```sh
# 克隆个人仓库（直接传入仓库 URL）
credport git clone git@github.com:alice/site.git

# 克隆组织仓库（必须显式指定 -u）
credport git -u alice clone git@github.com:my-org/project.git

# 通过 -r 指定仓库地址并克隆到指定目录
credport git -r git@github.com:alice/site.git clone ./my-site

# 日常本地与远程操作（在仓库目录内自动读取 remote）
credport git status
credport git add .
credport git commit -m "update"
credport git fetch origin
credport git pull origin main
credport git push origin main
credport git ls-remote origin

# 组织仓库推送
credport git -u alice push origin main
```

执行保护机制：

- 所有命令均注入 `user.name`、`user.email` 与 `user.useConfigOnly=true`，不会修改全局或仓库 `gitconfig`。
- 本地命令若显式传入 `-r`，会校验当前仓库至少有一个 remote URL 与 `-r` 指向同一仓库。
- 远程命令（`clone`、`fetch`、`pull`、`push`、`ls-remote`）会：
  - 启动一次性单密钥 `ssh-agent`（生命周期 1 小时，命令退出立即终止并清理临时目录）。
  - 统一使用 `git@<host>:<owner>/<repo>.git` SSH 地址（通过 `url.<ssh_url>.insteadOf=<url>` 改写）。
  - 设置 `submodule.recurse=false`。
  - 拒绝 `--all`、`--mirror`、`--multiple`、`--repo` 参数，并校验目标 remote 的所有 URL（`push` 时校验 push URL）指向同一仓库。
- `clone` 同时传入 `-r` 和位置 URL 时，会校验二者指向同一仓库，不一致立即停止。

### gh 与 GitHub API (`credport gh`)

语法：

```sh
credport gh [-r <repo>] [-u <user>] [--] <gh子命令...>
```

常用示例：

```sh
credport gh pr list
credport gh -u alice pr create
credport gh -r https://github.com/alice/site issue list
credport gh api repos/{owner}/{repo}/issues
credport gh -u alice -r git@github.com:my-org/project.git api repos/{owner}/{repo}
```

执行保护机制：

- **Token 注入规则**：`github.com` 及 `*.ghe.com` 注入 `GH_TOKEN`，其他自建 GitHub Enterprise 主机注入 `GH_ENTERPRISE_TOKEN`。
- 同时设置 `GH_HOST`、`GH_REPO`（`<host>/<owner>/<repo>`）、`GH_PROMPT_DISABLED=1`、`GH_NO_UPDATE_NOTIFIER=1`，并清理既有认证与调试环境变量。
- 在 `credport gh api` 中，会自动将首个端点路径参数里的 `{owner}` 和 `{repo}` 替换为解析结果。
- 禁止在被转发的 `gh` 参数中覆盖 `-R`、`--repo`、`--hostname`。
- 对子进程 `stdout` / `stderr` 执行实时脱敏，将当前 Token 替换为 `[REDACTED]`。

### 离线匹配与联网核验

`resolve`（离线，不读取凭据文件、不联网）与 `check`（联网核验）均输出 JSON：

```sh
# 离线匹配（-r / -u 可放在 resolve / check 前或后）
credport gh resolve
credport gh resolve -r git@github.com:alice/site.git
credport gh resolve -r git@github.com:my-org/project.git -u alice --json

# 联网核验（默认同时核验 API 用户、目标仓库及 SSH 登录账号）
credport gh check
credport gh check -r https://github.com/alice/site --only api
credport gh check -r git@github.com:alice/site.git --only ssh
credport gh check -u alice -r git@github.com:my-org/project.git --account-only
```

- `--only api` 仅核验 Token 与目标仓库；`--only ssh` 仅核验 SSH 登录账号。
- `--account-only` 跳过 API 对 `repos/{owner}/{repo}` 的核验，仅验证 Token 对应的用户身份。

---

## Cloudflare 日常使用

### 域名匹配规则

- 传入完整域名（不含协议与路径），支持 IDNA，自动去除首尾空白与末尾 `.` 并转为小写。
- 按**最长域名标签后缀匹配**：例如同时配置了 `example.com` 和 `app.example.com` 时，`api.app.example.com` 匹配 `app.example.com` 所属配置，而 `blog.example.com` 匹配 `example.com` 所属配置。
- 拒绝 `workers.dev` 与 `*.workers.dev`，未匹配时直接停止且不会回退到其他配置。

### 离线匹配与联网核验

```sh
credport cf resolve app.example.com
credport cf resolve app.example.com --json
credport cf check app.example.com
credport cf check app.example.com --json
```

`cf check` 会调用 `GET /client/v4/zones/{zone_id}`，核验返回的 Zone ID、根域名与 Account ID 是否与本地配置完全一致。

### API 调用 (`credport cf api`)

语法：

```sh
credport cf api <domain> <GET|POST|PUT|PATCH|DELETE> <path> [--data-file FILE]
```

常用示例：

```sh
credport cf api app.example.com GET '/zones/{zone_id}/dns_records'
credport cf api app.example.com GET '/user/tokens/verify'
credport cf api app.example.com POST '/zones/{zone_id}/dns_records' --data-file ./record.json
```

护栏与行为：

- 自动添加 `/client/v4` 前缀，并展开路径中的 `{account_id}` 与 `{zone_id}`。
- 仅允许以 `/` 开头的相对路径，拒绝协议、主机、片段、`\` 与路径跳转（`.` / `..`）。
- 作用域仅限 `/accounts/{account_id}`（及其子路径）、`/zones/{zone_id}`（及其子路径），以及不带查询参数的 `GET /user/tokens/verify`。
- `--data-file` 必须是可读且合法的 JSON 文件。
- 响应大小上限为 `2 MiB`，响应文本中的 Token 自动替换为 `[REDACTED]`。
- HTTP 状态码 `>= 400` 或 JSON 中 `success` 为 `false` 时返回退出码 `1`（HTTP `>= 400` 时错误信息输出到 `stderr`）。

### 向可信命令注入凭据 (`credport cf run`)

语法：

```sh
credport cf run <domain> -- <cmd...>
```

示例：

```sh
credport cf run app.example.com -- wrangler whoami
credport cf run app.example.com -- ./node_modules/.bin/wrangler deploy
```

CredPort 会先清理既有 `CLOUDFLARE_*`、`CF_*`、`WRANGLER_LOG`、`WRANGLER_LOG_SANITIZE`、`DEBUG` 等环境变量，再注入：

- `CLOUDFLARE_API_TOKEN`
- `CLOUDFLARE_ACCOUNT_ID`
- `CLOUDFLARE_ZONE_ID`

同时对子进程输出执行 Token 脱敏。**注意**：子进程本身可以读取注入的环境变量，请仅向可信程序传递凭据。

---

## 查看、诊断与退出码

### `credport ls` 与 `credport doctor`

```sh
credport ls [--json]
credport doctor [--json]
```

- `credport ls`：列出已登记的 GitHub 账号与 Cloudflare 配置及其凭据状态（不会读取凭据明文）。
- `credport doctor`：检查本机配置、凭据权限、外部工具与 SSH `known_hosts`，输出 JSON 包含以下字段：
  - `version`：当前 CredPort 版本号。
  - `config`：`ok`（有效且非空）、`missing`（尚未创建）、`empty`（存在但无账号）、`invalid`（格式/权限异常）。
  - `config_path`：配置文件路径。
  - `secrets`：各凭据文件状态，`ok`（存在且安全）、`missing`（缺失）、`unsafe`（权限、类型、硬链接或所有者不安全）。
  - `tools`：`git`、`gh`、`/usr/bin/ssh`、`/usr/bin/ssh-agent`、`/usr/bin/ssh-add`、`/usr/bin/ssh-keygen` 是否可用。
  - `known_hosts`：每个已登记 GitHub 主机是否存在可信记录。
  - `ready`：仅当 `config == "ok"`、所有工具可用、所有凭据均为 `ok` 且所有主机均有 `known_hosts` 记录时为 `true`。

### `--json` 错误格式

当命令参数在 `--` 之前包含 `--json` 时，CredPort 捕获的错误会以 JSON 对象写入 `stderr`：

```json
{"error": "具体错误说明"}
```

### 退出码汇总

| 退出码 | 含义 |
| --- | --- |
| `0` | 操作成功，或 `doctor` 全部检查项就绪 |
| `1` | 业务/路由/校验/权限/网络错误、`doctor` 存在未就绪项、`cf api` 返回 HTTP >= 400 或 `success: false` |
| `2` | CLI 参数解析错误（`argparse`） |
| `130` | 收到 `Ctrl+C`（`KeyboardInterrupt`）中断 |
| 子进程退出码 | `git`、`gh`、`cf run` 透传子进程退出码（若子进程被信号 `N` 终止则返回 `128 + N`） |

---

## 目录结构、配置格式、迁移与维护

### 目录结构与权限

```text
~/.config/credport/                 (建议 0700，校验禁止 group/other 写)
  config.json                       (0600，校验为当前用户普通单硬链接文件，禁止 group/other 写)
  secrets/                          (0700，严格校验 0077 掩码)
    gh-<user>.token                 (0600，github.com 账号 Token)
    gh-<user>.ssh                   (0600，github.com 账号无口令 SSH 私钥)
    gh-<host>-<user>.token          (0600，企业版 GitHub 账号 Token)
    gh-<host>-<user>.ssh            (0600，企业版 GitHub 账号无口令 SSH 私钥)
    cf-<profile>.token              (0600，Cloudflare 配置 Token)
```

### `config.json` 格式示例

顶层仅允许包含 `github` 和 `cloudflare` 两个对象，且禁止重复 JSON 键：

```json
{
  "github": {
    "alice": {
      "host": "github.com",
      "name": "Alice Example",
      "email": "alice@example.com"
    },
    "corp.example.com/bob": {
      "host": "corp.example.com",
      "name": "Bob Example",
      "email": "bob@corp.example.com"
    }
  },
  "cloudflare": {
    "dev": {
      "account_id": "0123456789abcdef0123456789abcdef",
      "zones": {
        "example.com": "fedcba9876543210fedcba9876543210",
        "app.example.com": "11112222333344445555666677778888"
      }
    }
  }
}
```

### 跨机备份与迁移

CredPort 不使用主机绑定加密，可直接打包迁移 `~/.config/credport/`（请妥善保管备份副本，内含私有凭据）：

1. 在目标机安装同版本或更新版本的 `~/.local/bin/credport`。
2. 将 `~/.config/credport/` 放到目标用户家目录下，并确保所有者为当前用户且权限正确：
   ```sh
   chmod 700 ~/.config/credport ~/.config/credport/secrets
   chmod 600 ~/.config/credport/config.json ~/.config/credport/secrets/*
   ```
3. 按前文步骤在新机器上核对并重建 `~/.ssh/known_hosts`。
4. 运行 `credport doctor` 确认所有项就绪。

### 升级与卸载

- **升级**：校验新版本 `dist/credport` 后，用 `install -m 0755 dist/credport ~/.local/bin/credport` 覆盖原文件即可，配置与凭据保留不变。
- **卸载**：执行 `rm -f ~/.local/bin/credport`；如需同时清除全部本地配置和凭据，请自行确认后再执行 `rm -rf ~/.config/credport`。

---

## 常见问题排查

- **提示未找到账号 / 组织仓库拒绝操作**：CredPort 不会回退到默认账号。确认已用 `credport gh add` 登记该账号；操作组织或他人仓库时请显式加上 `-u <user>`。
- **录入 SSH 私钥失败**：`credport gh set-ssh` 只接受通过 `< key_file` 传入的**无口令**私钥。若私钥带口令，请先在可信终端准备专用的无口令私钥再导入。
- **SSH 主机密钥核验失败或 `known_hosts` 缺失**：CredPort 强制 `StrictHostKeyChecking=yes` 且忽略 `~/.ssh/config`。请按[初始化与核对 SSH known_hosts](#初始化与核对-ssh-known_hosts)核对官方指纹并写入 `~/.ssh/known_hosts`。
- **提示路径类型、所有者或权限不安全（`unsafe`）**：请确保 `~/.config/credport` 和 `secrets/` 为 `0700` 目录，`config.json` 与凭据文件均为当前用户拥有的 `0600` 普通文件（非符号链接、无额外硬链接）。
- **macOS 下提示 Cloudflare API TLS 证书校验失败**：若使用的是 python.org 官方 Python 安装包，请运行其自带的 `Install Certificates.command`（通常位于 `/Applications/Python 3.13/`）以安装根证书，或改用 Homebrew 安装的 Python 3.13。
- **只使用部分服务时 `credport doctor` 返回 `1`**：`doctor` 要求配置中所有已登记账号的 Token、SSH 私钥、`known_hosts` 及全部工具都就绪才会返回 `0`。若只使用 Cloudflare 或仅使用 GitHub API，可运行 `credport doctor --json` 按需核对实际用到的字段（`secrets`、`tools`、`known_hosts`）。
