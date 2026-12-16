# CredPort

在 Linux 服务器上按目标选择凭据。给出仓库 URL、域名或项目配置名，CredPort 就能查到该用哪个身份。Token 和 SSH 私钥由服务器加密保存，日常查询无需把密钥交给 Agent。

**[用户指南](USAGE-USER.md) · [Agent 操作指南](USAGE-AI.md) · [发行版本](https://github.com/hunya-ops/credport/releases) · [开发与扩展](docs/provider-design.md)**

| 我想做什么 | 从这里开始 |
| --- | --- |
| 接入 Antigravity Hub 或 Codex | [启动接入向导](#下载安装) → [配置和验证](#在新服务器上接入-agent) |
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

## 下载安装

**接入向导需要 v0.6.0 或更高版本。** 在运行客户端的 Linux 用户下操作。若 Codex 和 Hub 分属两个用户，请分别启动各自的管理页。需要 `/usr/bin/python3` 3.10+，合并已有 Codex TOML 需要 3.11+。只有使用密钥时才需要 systemd 256+ 和用户凭据服务。

在[发行页](https://github.com/hunya-ops/credport/releases)核对版本与来源，把同一版本的 `credport` 和 `SHA256SUMS` 放在一个空目录。若发行页只有旧版，可以直接[从当前源码构建](#从源码构建和测试)，在 `dist` 目录运行以下命令。

```bash
sha256sum --check --strict SHA256SUMS && chmod 755 credport && ./credport start
```

首次运行会安装到 `~/.local/bin/credport` 并启动向导。已有旧版时，用校验过的新版执行 `./credport start --upgrade`。日常管理用 `~/.local/bin/credport ui`。只装命令行可用 `./credport install`。

打开 [http://127.0.0.1:8743](http://127.0.0.1:8743)，输入当前终端显示的一次性访问码。使用远程服务器时请先[建立 SSH 隧道](#从-mac-管理-linux-服务器)。访问码和密钥只在自己的可信终端或该页面输入。

## 在新服务器上接入 Agent

打开「客户端接入」，先核对页面显示的 Linux 用户。

1. **选择客户端。** 选择 Antigravity Hub 或 Codex，核对待写入的文件并确认。已有的自定义配置若有冲突，原文件会保留。
2. **选择允许查询的目标。** 点击「添加配置」，按[字段说明](USAGE-USER.md#录入第一项配置)登记身份。勾选账号或域名后点击「保存选择」。只查身份无需提供密钥。要限制到一个仓库或域名，用「指定仓库或域名」。
3. **验证新会话。** 点击「测试查询」，核对本地返回的身份。把页面生成的问题发到客户端新会话，首次调用时核对并审批 `credport/resolve_target`。对照页面状态、工具调用记录和实际回答。需要推送时，另行核验 SSH 登录。

同一用户的客户端共享目标授权。个人账号下的新仓库和匹配已授权 Zone 的子域可自动匹配。组织仓库请指定目标和账号。查看[范围规则与撤销](USAGE-USER.md#目标授权与撤销)或[命令行接入方式](USAGE-USER.md#接入模式和文件位置)。

## 从 Mac 管理 Linux 服务器

将 `my-server` 换成客户端所在的 SSH 用户和主机。下面假设已校验的可执行文件放在服务器的 `~/credport`。在 Mac 终端运行命令并保持连接。

```bash
ssh -t -o ExitOnForwardFailure=yes -L 127.0.0.1:8743:127.0.0.1:8743 my-server '~/credport start'
```

已安装时将末尾命令改为 `~/.local/bin/credport ui`。若服务已在运行，只需另开终端执行 `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8743:127.0.0.1:8743 my-server`。在 Mac 打开 [管理页](http://127.0.0.1:8743)，输入服务器终端显示的一次性访问码。不要把访问码发给 Agent 或将端口暴露到公网。[查看每种服务要填什么](USAGE-USER.md#录入第一项配置)。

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

系统冒烟测试需要本机 systemd 用户凭据服务和 Unix 套接字。有 Codex CLI 时可运行 `python3 -I tests/agent_smoke.py` 检查指令和 MCP 发现，无需调用模型。有本机 Hub 时运行 `python3 -I tests/hub_smoke.py /path/to/language_server`，用临时用户目录检查工具发现。新增凭据类型请先看[服务扩展设计](docs/provider-design.md)。
