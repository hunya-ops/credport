# CredPort

在一台 Linux 服务器上安装一次 CredPort，让 Codex 和 Antigravity Hub 共用一个加密凭据库。管理员按 Linux 用户、目标和操作授权。Agent 可以查询身份、拉取或推送代码、调用受限 API、触发指定的部署工作流。

**不同 Linux 用户共用凭据时，选择[系统共享模式](#系统共享模式)。** 需要各自独立保管凭据时，选择[用户级安装](#下载安装)。两种模式可以并存，已有数据和授权不会自动合并。

**[用户指南](USAGE-USER.md) · [Agent 操作指南](USAGE-AI.md) · [发行版本](https://github.com/hunya-ops/credport/releases) · [开发与扩展](docs/provider-design.md)**

| 我想做什么 | 从这里开始 |
| --- | --- |
| 一次安装，让不同 Linux 用户的 Agent 共用凭据 | [系统共享模式](#系统共享模式) |
| 已安装或升级，想从 Mac 打开管理页 | [通过 SSH 打开管理页](#从-mac-管理-linux-服务器) |
| 把已有的独立安装切到共享库 | [备份、恢复、切换和验收](USAGE-USER.md#共享库与客户端) |
| 为一个 Linux 用户接入 Antigravity Hub 或 Codex | [启动接入向导](#下载安装) → [配置和验证](#在新服务器上接入-agent) |
| 自己安装，用网页管理凭据 | [下载安装](#下载安装) → [录入第一项配置](USAGE-USER.md#录入第一项配置) |
| 在旧机加密导出凭据，在新机恢复 | [加密备份与恢复](USAGE-USER.md#迁移到新服务器) |
| 只用终端操作 GitHub、Cloudflare 或 GitLab | [日常命令](USAGE-USER.md#日常命令) |
| 让 Agent 只查指定目标，或收回权限 | [目标授权与撤销](USAGE-USER.md#目标授权与撤销) |
| 从旧版本升级、迁移到新服务器，或排查调用失败 | [升级](USAGE-USER.md#升级已安装的程序) · [迁移](USAGE-USER.md#迁移到新服务器) · [排障](USAGE-USER.md#排障) |
| 卸载 CredPort | [卸载和清除数据](USAGE-USER.md#卸载-credport) |

## 支持哪些功能

下表列出用户级命令的能力。系统共享模式只开放[明确授权的操作](USAGE-USER.md#命令行授权与执行)，不向客户端提供 Token、SSH 私钥或任意命令执行接口。

| 服务 | 如何匹配 | Agent 通过 MCP 能查到 | 可信终端还能做什么 |
| --- | --- | --- | --- |
| GitHub | 完整仓库 URL，组织仓库显式指定账号 | GitHub.com 账号、提交姓名和邮箱 | 分别核验 API 与 SSH 身份，执行受支持的 Git、gh 和仓库 API 操作 |
| Cloudflare | 从域名逐级匹配已登记的最具体 Zone | Zone 域名和 Zone ID | 调用匹配的账户或 Zone API，向可信的 Wrangler 进程提供凭据 |
| GitLab.com | 本机配置名 | 数字用户 ID 和项目 ID | 核验当前用户，读取目标项目 ID 和路径。仅支持固定的只读请求 |

可以只配置一种服务。管理页支持添加配置、录入或轮换凭据、查看保存状态。换机时在「凭据管理」中选择「加密备份」和「恢复备份」，或使用 `credport backup` 和 `credport restore`。可按服务迁移映射、Token 和 SSH 私钥。MCP 授权留在原机，`export` 和 `import` 仍只处理映射。

**MCP 是 Agent 的查询接口。** 默认的 `resolve_target` 只查本机映射，不联网、不解密。可选的 `verify_target` 仅做远端只读核验。两者都不返回 Token 或私钥。推送代码、修改 DNS 或部署仍要使用有相应权限的命令行工具，并单独确认操作范围。

## 系统共享模式

从 v0.8.0 起，Codex 和 Antigravity Hub 即使分属不同 Linux 用户，也可以共用一份程序、一套映射和一个加密凭据库。每个客户端只需接入一次。管理员可在同一页面授权多个账号，分别控制身份查询、联网核验、Git 拉取和推送、API 方法与路径、部署工作流和分支。

需要 Linux、systemd 256+ 和 Python 3.10+。从[发行页](https://github.com/hunya-ops/credport/releases)取得支持共享模式的版本，或[从源码构建](#从源码构建和测试)。在管理员控制的目录中核验来源和校验值，避免以管理员身份运行其他用户可修改的程序。校验通过后再安装。

```bash
sha256sum --check --strict SHA256SUMS && chmod 755 credport
./credport shared install --dry-run
sudo ./credport shared install
/usr/local/bin/credport shared status
sudo -Hu credport /usr/local/bin/credport shared ui
```

1. 管理员在[管理页](http://127.0.0.1:8743)录入或恢复一次凭据，在「共享授权」选择 Linux 用户、仓库或域名及允许的操作。默认只允许查询已授权目标的身份。
2. 在各自的 Linux 用户下运行 `/usr/local/bin/credport shared setup codex` 或 `/usr/local/bin/credport shared setup antigravity`。已有用户级接入时先看[切换步骤](USAGE-USER.md#共享库与客户端)。
3. 重载客户端，在新会话验证允许和拒绝的目标。后续轮换凭据只需操作一次。升级、备份或暂停服务见[共享库维护](USAGE-USER.md#共享库维护)。

## 下载安装

**以下步骤适用于用户级独立安装。** 接入向导需要 v0.6.0 或更高版本。需要 `/usr/bin/python3` 3.10+，合并已有 Codex TOML 需要 3.11+。使用密钥时还需要 systemd 256+ 和用户凭据服务。

在[发行页](https://github.com/hunya-ops/credport/releases)核对版本与来源，把同一版本的 `credport` 和 `SHA256SUMS` 放在一个空目录。若发行页只有旧版，可以直接[从当前源码构建](#从源码构建和测试)，在 `dist` 目录运行以下命令。

```bash
sha256sum --check --strict SHA256SUMS && chmod 755 credport && ./credport start
```

首次运行会安装到 `~/.local/bin/credport` 并启动向导。已有旧版时，用校验过的新版执行 `./credport start --upgrade`。日常管理用 `~/.local/bin/credport ui`。只装命令行可用 `./credport install`。

打开 [http://127.0.0.1:8743](http://127.0.0.1:8743)，输入当前终端显示的一次性访问码。如果已在远程服务器运行 `./credport start`，保持该终端打开，在 Mac 上[只建立 SSH 隧道](#管理页已在运行)。访问码和密钥只在自己的可信终端或该页面输入。

## 在新服务器上接入 Agent

打开「客户端接入」，先核对页面显示的 Linux 用户。

1. **选择客户端。** 选择 Antigravity Hub 或 Codex，核对待写入的文件并确认。已有的自定义配置若有冲突，原文件会保留。
2. **选择允许查询的目标。** 点击「添加配置」，按[字段说明](USAGE-USER.md#录入第一项配置)登记身份。勾选账号或域名后点击「保存选择」。只查身份无需提供密钥。要限制到一个仓库或域名，用「指定仓库或域名」。
3. **验证新会话。** 点击「测试查询」，核对本地返回的身份。把页面生成的问题发到客户端新会话，首次调用时核对并审批 `credport/resolve_target`。对照页面状态、工具调用记录和实际回答。需要推送时，另行核验 SSH 登录。

同一用户的客户端共享目标授权。个人账号下的新仓库和匹配已授权 Zone 的子域可自动匹配。组织仓库请指定目标和账号。查看[范围规则与撤销](USAGE-USER.md#目标授权与撤销)或[命令行接入方式](USAGE-USER.md#接入模式和文件位置)。

## 从 Mac 管理 Linux 服务器

将 `my-server` 换成你的 SSH 别名或 `用户名@主机`。在 Mac 终端按下面的情况选一条命令，保持连接，打开 [http://127.0.0.1:8743](http://127.0.0.1:8743)，输入启动管理页的终端显示的一次性访问码。

### 已安装或升级个人版

用安装 CredPort 的 Linux 用户登录。下面的命令同时启动个人管理页和 SSH 隧道。

```bash
ssh -t -o ExitOnForwardFailure=yes -L 127.0.0.1:8743:127.0.0.1:8743 my-server '~/.local/bin/credport ui'
```

首次安装请在服务器的[下载目录](#下载安装)运行 `./credport start`。安装完成后，个人版固定使用 `~/.local/bin/credport`，无需保留下载文件。

### 管理页已在运行

如果服务器终端已显示一次性访问码，在 Mac 另开终端，只转发端口即可。个人库和共享库都适用。

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8743:127.0.0.1:8743 my-server
```

### 已安装系统共享版

仅管理员使用下面的命令启动共享管理页。连接后确认页面显示「系统共享库」。

```bash
ssh -t -o ExitOnForwardFailure=yes -L 127.0.0.1:8743:127.0.0.1:8743 my-server 'sudo -Hu credport /usr/local/bin/credport shared ui'
```

不要把访问码发给 Agent 或将端口暴露到公网。[查看每种服务要填什么](USAGE-USER.md#录入第一项配置)。

## 用 MCP 查询已授权目标

例如，已登记 `example.com` 后，如需让 Agent 查询其子域 `app.example.com`，请用户在同一账号的可信终端执行以下命令。示例均使用虚构目标。

```bash
~/.local/bin/credport mcp grant cloudflare app.example.com
~/.local/bin/credport mcp list
```

上面的授权只覆盖这个完整域名。也可以用 `credport mcp grant-scope --github alice --cloudflare example.com` 一次选定个人账号和 Zone。新仓库和匹配该 Zone 的子域自动获得本地查询权限。详见[范围与撤销](USAGE-USER.md#目标授权与撤销)。Hub 首次调用可能等待[交互审批](USAGE-USER.md#新会话验收)。[远端核验](USAGE-USER.md#可选的远端核验)仍须逐个目标授权。

## 卸载

从 v0.7.0 起，运行 `~/.local/bin/credport uninstall` 即可卸载当前用户的程序、命令链接和客户端接入。默认保留映射、MCP 授权和加密凭据。加 `--dry-run` 只预览，加 `--purge` 可在终端确认后清除本机数据。详见[卸载范围和旧版用法](USAGE-USER.md#卸载-credport)。

## 从源码构建和测试

开发使用 Python 3.13.5。无需第三方 Python 包，管理页随单文件程序打包。加密备份使用系统 OpenSSL 3 的 libcrypto 和 Python 标准库的 scrypt。源码包还包含测试和说明文档。

```bash
python3 build.py
python3 -I -m unittest discover -s tests -v
python3 -I tests/system_smoke.py
```

系统冒烟测试需要本机 systemd 用户凭据服务和 Unix 套接字。有 Codex CLI 时可运行 `python3 -I tests/agent_smoke.py` 检查指令和 MCP 发现，无需调用模型。有本机 Hub 时运行 `python3 -I tests/hub_smoke.py /path/to/language_server`，用临时用户目录检查工具发现。新增凭据类型请先看[服务扩展设计](docs/provider-design.md)。
