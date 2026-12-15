# CredPort

在 Linux 服务器上按目标选择凭据。给出仓库 URL、域名或项目配置名，CredPort 就能查到该用哪个身份。Token 和 SSH 私钥由服务器加密保存，日常查询无需把密钥交给 Agent。

**[用户指南](USAGE-USER.md) · [Agent 操作指南](USAGE-AI.md) · [下载 v0.5.3](https://github.com/hunya-ops/credport/releases/tag/v0.5.3) · [开发与扩展](docs/provider-design.md)**

| 我想做什么 | 从这里开始 |
| --- | --- |
| 让新服务器上的 Codex 或 Antigravity Hub 学会使用 CredPort | [复制接入提示词](#在新服务器上接入-agent) |
| 自己安装，用网页管理凭据 | [下载安装](#下载安装) → [录入第一项配置](USAGE-USER.md#录入第一项配置) |
| 只用终端操作 GitHub、Cloudflare 或 GitLab | [日常命令](USAGE-USER.md#日常命令) |
| 让 Agent 只查指定目标，或收回权限 | [目标授权与撤销](USAGE-USER.md#目标授权与撤销) |
| 从旧版本升级、迁移到新服务器，或排查调用失败 | [升级](USAGE-USER.md#升级已安装的程序) · [迁移](USAGE-USER.md#迁移到新服务器) · [排障](USAGE-USER.md#排障) |

## 支持哪些功能

| 服务 | 如何匹配 | Agent 通过 MCP 能查到 | 可信终端还能做什么 |
| --- | --- | --- | --- |
| GitHub | 完整仓库 URL，组织仓库显式指定账号 | GitHub.com 账号、提交姓名和邮箱 | 分别核验 API 与 SSH 身份，执行受支持的 Git、gh 和仓库 API 操作 |
| Cloudflare | 从域名逐级匹配已登记的最具体 Zone | Zone 域名和 Zone ID | 调用匹配的账户或 Zone API，向可信的 Wrangler 进程提供凭据 |
| GitLab.com | 本机配置名 | 数字用户 ID 和项目 ID | 核验当前用户，读取目标项目 ID 和路径。仅支持固定的只读请求 |

可以只配置一种服务。管理页支持添加配置、录入或轮换凭据、查看保存状态。映射可单独导出，凭据和 MCP 授权不会随之迁移。

**MCP 是 Agent 的查询接口。** 默认的 `resolve_target` 只查本机映射，不联网、不解密。可选的 `verify_target` 仅做远端只读核验。两者都不返回 Token 或私钥。推送代码、修改 DNS 或部署仍要使用有相应权限的命令行工具，并单独确认操作范围。

## 在新服务器上接入 Agent

**Antigravity Hub 用户只需接入一次。** 安装后运行 `~/.local/bin/credport agent setup antigravity`，即可在该 Linux 用户的各项目中使用同一份常驻规则和本地 MCP。无需给每个项目添加规则或重复提示工具名。[选定 GitHub 账号或 Cloudflare Zone](USAGE-USER.md#一次选定账号和-zone) 后，新增的个人仓库和匹配该 Zone 的子域也能查询。

把下面这段发给运行在目标 Linux 服务器上的 Agent。

> 请阅读 https://github.com/hunya-ops/credport/blob/main/USAGE-AI.md ，先检查当前用户和已有安装。请为当前客户端安装 CredPort，使用 agent setup 接入用户规则和本地 MCP，完成自检。保留已有的其他配置。告诉我如何自行录入凭据、授权目标和验证新会话，以后优先用 CredPort 查询。不要向我索取 Token、私钥或访问码。

你需要亲自完成三件事。

1. 用[管理页](USAGE-USER.md#录入第一项配置)添加目标映射。只查本地身份可以先不录入密钥，需要访问远端时再录入相应凭据。
2. 在可信终端[授权具体目标或选择账号和 Zone](USAGE-USER.md#目标授权与撤销)。初始列表为空。在客户端出现审批时核对工具名。
3. 新建会话，问“只查本机配置，`app.example.com` 对应哪个 Zone？”把域名换成自己的已授权目标。再问一个未授权的目标，确认 Agent 收到拒绝后停止。

## 下载安装

在运行 Agent 的**同一 Linux 用户**下操作。需要 `/usr/bin/python3` 3.10+，加解密需要 systemd 256+ 和可用的用户凭据服务。推荐 Debian 13 或 Ubuntu 26.04。合并已有 Codex TOML 需要 Python 3.11+。GitHub 命令另需 Git、GitHub CLI 和 OpenSSH 客户端。

从 [v0.5.3 发行页](https://github.com/hunya-ops/credport/releases/tag/v0.5.3) 核对来源。以下命令下载单文件程序并校验完整性，仅安装程序。已安装旧版本请看[升级步骤](USAGE-USER.md#升级已安装的程序)。

```bash
(
  set -eu
  download_dir=$(mktemp -d)
  cd "$download_dir"
  release=https://github.com/hunya-ops/credport/releases/download/v0.5.3
  curl -fsSLO --proto '=https' --proto-redir '=https' "$release/credport"
  curl -fsSLO --proto '=https' --proto-redir '=https' "$release/SHA256SUMS"
  sha256sum --check --strict SHA256SUMS
  chmod 755 credport
  ./credport install
  ~/.local/bin/credport --version
  unlink credport
  unlink SHA256SUMS
  rmdir "$download_dir"
)
```

看到 `credport 0.5.3` 后，按需接入一个客户端。仅使用命令行和网页的用户可跳过此步。

| 客户端 | 在可信终端运行 |
| --- | --- |
| Codex | `~/.local/bin/credport agent setup codex` |
| Antigravity Hub | `~/.local/bin/credport agent setup antigravity` |

加 `--dry-run` 预览变更，加 `--check` 只检查文件和本地 MCP 握手。已校验的单文件也可直接运行 `./credport agent setup codex` 或 `./credport agent setup antigravity` 完成首次安装。详见[接入模式和文件位置](USAGE-USER.md#接入模式和文件位置)。

**首次使用 GitHub 或迁移后**，请在登记映射后运行 `~/.local/bin/credport doctor`。CredPort 使用标准 SSH 主机记录。若旧工具指定了独立文件，请先[核对主机指纹](USAGE-USER.md#github)。MCP 握手成功只说明查询服务可用。

## 从 Mac 管理 Linux 服务器

将 `my-server` 换成你的 SSH 主机，确认登录用户与安装用户相同。在自己的终端运行并保持连接。

```bash
ssh -t -o ExitOnForwardFailure=yes -L 127.0.0.1:8743:127.0.0.1:8743 my-server '~/.local/bin/credport ui'
```

打开 [http://127.0.0.1:8743](http://127.0.0.1:8743)，把终端里的一次性访问码粘贴到页面。不要把访问码发给 Agent 或将端口暴露到公网。[查看每种服务要填什么](USAGE-USER.md#录入第一项配置)。

## 用 MCP 查询已授权目标

例如，已登记 `example.com` 后，如需让 Agent 查询其子域 `app.example.com`，请用户在同一账号的可信终端执行以下命令。示例均使用虚构目标。

```bash
~/.local/bin/credport mcp grant cloudflare app.example.com
~/.local/bin/credport mcp list
```

上面的授权只覆盖这个完整域名。也可以用 `credport mcp grant-scope --github alice --cloudflare example.com` 一次选定个人账号和 Zone。新仓库和匹配该 Zone 的子域自动获得本地查询权限。详见[范围与撤销](USAGE-USER.md#目标授权与撤销)。Hub 首次调用可能等待[交互审批](USAGE-USER.md#新会话验收)。[远端核验](USAGE-USER.md#可选的远端核验)仍须逐个目标授权。

## 从源码构建和测试

开发使用 Python 3.13.5。运行时只依赖 Python 标准库，管理页随单文件程序打包。源码包还包含测试和说明文档。

```bash
python3 build.py
python3 -I -m unittest discover -s tests -v
python3 -I tests/system_smoke.py
```

系统冒烟测试需要本机 systemd 用户凭据服务和 Unix 套接字。有 Codex CLI 时可运行 `python3 -I tests/agent_smoke.py` 检查指令和 MCP 发现，无需调用模型。新增凭据类型请先看[服务扩展设计](docs/provider-design.md)。
