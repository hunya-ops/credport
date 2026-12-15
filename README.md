# CredPort

CredPort 在本机加密保存凭据。GitHub 按仓库 URL 选择账号、提交身份与 SSH 密钥，Cloudflare 按域名匹配最具体的 Zone，GitLab.com 按配置名核验用户并查询项目。各服务可以单独使用。

## 在新服务器上接入 Agent

可以把这句话交给新服务器上的 Codex 或 Antigravity Hub。

> 请按 https://github.com/hunya-ops/credport/blob/v0.4.0/USAGE-AI.md 安装 CredPort，用 agent setup 为当前客户端接入规则和本地 MCP，再核对结果。以后先用 CredPort 匹配目标。告诉我在哪里录入凭据和授权，别在聊天里索要密钥。

需要 Linux、`/usr/bin/python3` 3.10+ 和支持用户凭据的 systemd 256+。推荐 Debian 13 或 Ubuntu 26.04。以运行 Agent 的日常开发用户执行。若两个客户端使用不同的 Linux 账号，各自安装并录入凭据。

### 下载安装

从 [v0.4.0 发行页](https://github.com/hunya-ops/credport/releases/tag/v0.4.0) 下载单文件程序和校验和。以下命令在临时目录校验后执行，任一步失败就停止。校验和用于发现传输损坏，下载前仍需核对仓库和版本。

```bash
(
  set -eu
  download_dir=$(mktemp -d)
  cd "$download_dir"
  release=https://github.com/hunya-ops/credport/releases/download/v0.4.0
  curl -fsSLO --proto '=https' --proto-redir '=https' "$release/credport"
  curl -fsSLO --proto '=https' --proto-redir '=https' "$release/SHA256SUMS"
  sha256sum --check --strict SHA256SUMS
  chmod 755 credport
  ./credport install
  unlink credport
  unlink SHA256SUMS
  rmdir "$download_dir"
)
```

也可以从可信源码根目录构建安装。

```bash
python3 build.py
./dist/credport install
```

安装后运行 `~/.local/bin/credport --version`、`~/.local/bin/credport providers list --json` 和 `~/.local/bin/credport doctor`。首次运行 `doctor` 可能提示映射或凭据缺失。由用户在[管理页面](#从-mac-管理-linux-服务器)录入，随后重新检查。Agent 无需接收 Token、SSH 私钥或一次性访问码。普通 `install` 只安装程序，已有同名不同内容的程序不会被覆盖。

### 一键接入规则和 MCP

在可信终端按客户端选择一条命令。若刚下载并校验了单文件程序，也可直接用 `./credport agent setup 客户端` 完成首次安装，省去单独的 `install`。

| 客户端 | 命令 | 配置 |
| --- | --- | --- |
| Codex | `~/.local/bin/credport agent setup codex` | 在 `$CODEX_HOME/config.toml` 追加 `mcp_servers.credport`，保留原文和注释。默认目录为 `~/.codex` |
| Antigravity Hub | `~/.local/bin/credport agent setup antigravity` | 合并 `~/.gemini/config/mcp_config.json` 的 `mcpServers.credport`，保留其他服务和字段。JSON 排版可能变化 |

- 加 `--dry-run` 预览文件和冲突。执行时安装 v3 规则，启动本机 MCP 检查握手及工具列表，再写入客户端配置。重复执行会跳过相同内容。写入或握手失败时尝试恢复本次改动，同时保留并发编辑。
- 加 `--check` 只核对程序、规则、配置与本机 MCP 握手。映射可见性、加解密能力和可见的目标授权数单独显示。即使检查通过，仍需用户[授权具体目标并在新会话验收](#用-mcp-查询已授权目标)。命令不会批准客户端权限、授权目标、启用远端核验或改动别名。
- 已有程序版本不符时先[升级](#升级已安装的程序)。同名服务配置不同（包括测试用 `env.HOME`）、规则被编辑、配置格式异常时停止。请核对后保留手动接入，或仅移除确认不用的同名配置再执行。文件和安装目录应由当前用户持有且其他用户不可写。合并已有 Codex TOML 需要 Python 3.11+ 的 `tomllib`，3.10 可创建新配置或手动合并。

Hub 2.40.1 的默认终端沙箱允许写入 `~/.local/bin`。因此 `setup` 将经过核对的程序另存到 `~/.gemini/config/credport-mcp.pyz`，由宿主 `/usr/bin/python3 -I` 启动。此目录在实测的 Hub 终端中受保护。替换日常命令不会直接替换这份副本。请从可信来源运行安装包，避免为其他进程开放该配置目录。

### 仅安装 Codex 规则

```bash
~/.local/bin/credport agent install codex --dry-run
~/.local/bin/credport agent install codex
~/.local/bin/credport agent status codex
```

按 [Codex 指令加载顺序](https://learn.chatgpt.com/docs/agent-configuration/agents-md)，规则写入 `$CODEX_HOME`（默认 `~/.codex`）下非空的 `AGENTS.override.md`，否则写入 `AGENTS.md`。预览会显示选择的文件。若临时覆盖文件稍后移走，请再次检查状态。规则段被编辑或被其他文件覆盖时，工具会报告冲突。

### 仅安装 Antigravity Hub 规则

```bash
~/.local/bin/credport agent install antigravity --dry-run
~/.local/bin/credport agent install antigravity
~/.local/bin/credport agent status antigravity
```

按 [Antigravity 全局规则规范](https://antigravity.google/docs/rules)，在默认规则目录创建 `~/.gemini/config/rules/credport.md`，以 `trigger: always_on` 启用。不会修改现有的 `AGENTS.md`、`GEMINI.md` 或 Hub 设置。文件已存在且内容不同时保留原文。其他读取该规则目录的 Antigravity 客户端也会看到此规则。命令中的 `antigravity-hub` 与 `antigravity` 等效。

### 用 MCP 查询已授权目标

MCP 是可选的接入方式。客户端使用标准输入输出启动本机安装的 `credport mcp serve`，不监听端口。适合终端沙箱不能直接读取映射的情况。服务进程需要能读取当前用户的 CredPort 配置。默认只有本地查询能力，初始授权列表为空。

**1. 在可信终端授权。** 先通过管理页登记映射。下面是虚构目标，按需选择并替换为实际值。授权精确到仓库、完整域名或配置名，授权域名的子域名需要单独登记授权。

```bash
~/.local/bin/credport mcp grant github https://github.com/alice/site
~/.local/bin/credport mcp grant github https://github.com/team/project --user alice
~/.local/bin/credport mcp grant cloudflare app.example.com
~/.local/bin/credport mcp grant gitlab docs
~/.local/bin/credport mcp list
```

同一系统用户的所有 CredPort MCP 实例共用 `~/.config/credport/mcp.json`。每个请求都重新检查授权和身份绑定。目标对应的账号、提交信息、Zone 或项目改变后，查询会停止。核对后可用 `mcp grant ... --replace` 更新授权。授权不会随映射导出。此限制仅适用于 MCP 接口，同一系统用户直接执行 CLI 时仍拥有该用户的权限。

**2. 检查客户端配置。** 已运行 `agent setup` 可直接开始新会话。手动接入时，以下命令只输出配置片段，直接使用 `~/.local/bin/credport` 的绝对路径。请先确认该程序及其目录可信。Hub 优先使用上方的 `setup` 隔离副本。保留其他服务，同名项冲突时先核对。

| 客户端 | 生成配置 | 接入位置 |
| --- | --- | --- |
| Codex | `~/.local/bin/credport mcp config codex` | 将 TOML 段加入 `$CODEX_HOME/config.toml`，默认在 `~/.codex` |
| Antigravity Hub | `~/.local/bin/credport mcp config antigravity` | 在 [MCP 设置](https://antigravity.google/docs/mcp/) 中确认配置文件，通常是 `~/.gemini/config/mcp_config.json`，仅合并 `mcpServers.credport` |

Codex 也可在没有同名配置时使用 `codex mcp add credport -- "$HOME/.local/bin/credport" mcp serve`。两种配置方式选一种。启用 v3 规则后新建会话，用自然语言询问已授权仓库的提交身份或域名匹配的 Zone。核对工具调用记录中的 `credport` 服务和 `resolve_target`。

**Antigravity Hub 2.40.1 首次审批**（macOS 桌面端通过 SSH 连接 Linux 实测）

1. 在可信终端安装规则、合并 MCP 配置。默认终端沙箱可能看不到这些配置、映射和 systemd 用户服务。Hub 会自动发现配置变更，下一轮或新会话可用。在 Settings → Projects → 当前项目 → Customizations → Mcp Tools 确认发现 `credport`。
2. 首次查询请用交互会话。即使使用 Auto，Hub 也会对只读工具请求审批。非交互会话可能一直等待。核对工具和程序来源后，可仅对 `credport/resolve_target` 选择“始终允许”。在 Settings → General → MCP Tools 核对或撤销这一条授权。不要放行所有工具或关闭沙箱。
3. 新建会话，分别询问已授权与未授权的目标。实测前者无需再次审批即可查询，后者仍被 CredPort 拒绝。Hub 的工具审批与 CredPort 的逐目标授权相互独立。它们都不授权部署或推送。

`agy` CLI 1.5.31 与 Hub 共用 MCP 服务配置，但 CLI 的 `~/.gemini/antigravity-cli/settings.json` 不管理 Hub 审批。沙箱里的 `agy mcp list` 可能显示空列表，先在可信终端复核。

**3. 按需启用远端核验。** 本地工具 `resolve_target` 不解密凭据，返回 GitHub 账号、姓名和邮箱，Cloudflare Zone 名和 ID，或 GitLab 用户和项目 ID。若还要核验远端只读访问，在可信终端对具体目标再次授权，同时给客户端配置中的服务启动参数追加 `--enable-verify` 并重启服务。

```bash
~/.local/bin/credport mcp grant cloudflare app.example.com --verify --replace
~/.local/bin/credport mcp config codex --enable-verify
```

两项授权都满足后，`verify_target` 使用本机凭据执行固定 HTTPS GET。GitHub.com 核对 API 用户和仓库，Cloudflare 核对账户与 Zone，GitLab.com 核对用户和项目。调用结果不含密钥、凭据引用或远端响应原文。`verified: true` 仅代表本次读取及匹配成功，不代表有写权限或通过了 SSH 核验。

**4. 撤销。** `~/.local/bin/credport mcp revoke cloudflare app.example.com` 从下次调用起生效。要保留本地查询同时收回远端核验，用原来的 `grant` 命令加 `--replace` 并省略 `--verify`。停用 MCP 时，仅移除客户端的 `credport` 配置并重启客户端。若使用 Hub，撤销对应的工具审批，确认没有其他引用后可移除 `~/.gemini/config/credport-mcp.pyz`。规则、映射和密文分别管理。

### 检查 Agent 的访问权限

在 Agent 的执行环境里运行 `~/.local/bin/credport agent doctor --json`。遇到失败，用相同用户在可信终端运行 `~/.local/bin/credport agent doctor` 对照。自检只用随机值测试加解密，不解密已有凭据。Agent 版只给出汇总，不列出账号、域名和引用。普通 `credport doctor` 会列出各引用的本地状态。

| 操作 | 需要的权限与检查项 |
| --- | --- |
| `providers list`、`providers describe` | 能执行程序即可。两个命令都不需要用户映射 |
| `resolve` | 需要读取 `~/.config/credport/profiles.json`。检查 `mapping` 和 `can_resolve` |
| 使用凭据 | 需要读取对应密文、访问 systemd 用户凭据服务。检查 `credential_files` 和 `systemd_creds` |
| 核验远端身份或执行远端操作 | 还需要指定工具、目标网络权限与相应授权。自检不发起远端请求 |

`not_found` 只表示当前进程未找到文件，沙箱可能隐藏路径。`permission_denied` 表示系统拒绝访问，`unreadable` 表示其他读取错误，`invalid` 表示映射内容无效。仅当 `mapping` 为 `ok` 时，才能根据 `resolve` 判断具体目标是否登记。映射内容为空时显示 `empty`。无法检查凭据文件时，`credential_files` 为 `null`。

若仅 Agent 失败，先核对执行用户、主目录和沙箱权限。Antigravity Hub 可能看不到映射，Codex 只读沙箱可能无法访问 systemd。需要额外权限时，只申请执行该任务所需的操作。不要关闭沙箱、开放整个用户目录或重新录入凭据。自检返回 1 表示有检查未通过，仍可使用已通过的本地能力。

### 验证与移除

安装后在新项目中新建会话，请 Agent 查询一个已登记的仓库，检查它是否调用本机的服务发现和匹配命令。再使用未登记的目标，确认它停止并说明缺项。`status` 只检查本机程序和用户级规则文件，项目指令、客户端设置和已有身份规则仍可能影响实际行为。

移除规则时先运行 `~/.local/bin/credport agent uninstall codex --dry-run` 预览，Antigravity Hub 请将 `codex` 换为 `antigravity`。去掉 `--dry-run` 执行。其他指令、程序、映射和密文均保留。

## 升级已安装的程序

在可信的新版源码目录构建后，用**新构建的程序**执行升级。已有发行包时先核对来源和校验和，再从解压目录执行相同的 `./dist/credport` 命令。

```bash
python3 build.py
./dist/credport upgrade --dry-run
./dist/credport upgrade
~/.local/bin/credport --version
~/.local/bin/credport providers list
```

`upgrade` 在本地检查已有安装，用同目录临时文件原子替换 `~/.local/bin/credport`。预览只检查目标。重复执行相同构建不会改写文件。同版本的不同构建可显式更新。遇到降级、未知程序、符号链接或多重硬链接会停止。安装程序不会下载更新，版本标识只用于识别格式，无法认证下载来源。

升级保留已有别名、映射、密文和 Agent 规则。需要补齐别名时，在预览和升级命令中都加上 `--aliases`。若目标名称已被其他工具占用，去掉该参数可保留原命令。升级后按需要执行 `credport agent status codex` 或 `credport agent status antigravity` 核对规则。

使用一键接入的客户端，升级后再次执行对应的 `agent setup`，同步规则和 Hub 独立副本，再重新加载运行中的服务。启用了 `--enable-verify` 或自定义参数的服务由用户手动维护，`setup` 不会改写这些配置。

从 v0.2.x 更新时，程序升级会保留原来的 v1 或 v2 规则。请对已启用的客户端再次执行上方的 `agent install` 预览和安装命令，随后用 `agent status` 确认规则为 v3，并新建会话。只有与旧版完全一致的托管内容才会原位更新。遇到手动编辑的规则会停止并保留原文。升级不自动配置 MCP 或增加授权。

## 查询本机支持的服务

从源码目录执行 `python3 build.py` 后即可查询，无需先导入映射。安装后可将 `./dist/credport` 换成 `credport`。

```bash
./dist/credport providers list
./dist/credport providers describe github
./dist/credport providers describe cloudflare --json
```

两条查询命令都支持 `--json`，只读取程序内置定义。列表列出服务和操作，详情包含目标参数、命令示例、使用限制及操作可能产生的影响。已支持的操作仍需在实际任务中核验身份和权限。Agent 可参考[助手操作约定](USAGE-AI.md)。

## GitLab.com 只读查询

在管理页添加 GitLab.com 配置，填写配置名、GitLab 数字用户 ID 和项目 ID，再单独录入有权读取当前用户及目标项目的个人访问令牌。配置名如 `docs`，用实际名称替换示例。

```bash
credport providers describe gitlab --json
credport gitlab resolve --profile docs
credport gitlab call project --profile docs
```

`resolve` 只查本机映射。`call project` 先请求 `GET /api/v4/user`，仅在用户 ID 一致时读取项目，核对项目 ID 后输出 `id` 和 `path_with_namespace`。更换账号或项目时新建配置并录入对应令牌。此服务不支持自建实例、写入或任意命令。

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

通过可信通道把构建输出的版本化发行包和 `~/credport-profiles.json` 分开传到新机的主目录。发行包含程序、源码、文档和测试。映射含个人及基础设施信息，请单独保管，不要放进公开仓库。只需程序时也可直接携带 `dist/credport`。

### 2. 在新机安装

推荐 Debian 13 或其他使用 systemd 256 及以上版本的 Linux 服务器。需要 `/usr/bin/python3`（3.10+，只用标准库）和可用的 `systemd-creds --user` 主机加密。GitHub 还需要 Git、GitHub CLI 与 OpenSSH 客户端。Cloudflare API 不依赖 Node.js，运行 Wrangler 时再按项目锁文件安装依赖。

以日常开发用户执行。每个系统用户的配置和凭据彼此独立。

```bash
cd "$HOME"
archive=credport-0.4.0.tar.gz
tar -xzf "$archive"
cd "${archive%.tar.gz}/dist"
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

## 添加只读 HTTP 服务

扩展范围、凭据绑定和 Agent 验收用例见[服务扩展与 Agent 接入方案](docs/provider-design.md)。

1. 参考 [GitLab 定义](src/services/gitlab.json)，在 `src/services/` 添加同名 JSON 文件。定义仅含固定主机、正整数绑定字段、单个 Token 的认证方式、身份校验和命名 GET 操作。响应必须是包含整数 `id` 的对象，其他输出字段须为字符串。
2. 在 [providers.py](src/providers.py) 的 `HTTP_HOSTS` 登记服务标识与已核对的主机。服务标识使用小写字母开头的字母、数字和下划线。即使配置文件或当前项目中存在同名 JSON，程序也只使用构建时打包的定义。
3. 为服务增加离线测试，执行构建和验证。Web 表单、凭据绑定、`resolve`、`call` 和发现接口由定义生成。

目前支持 `header` 配合 `PRIVATE-TOKEN` 或 `X-API-Key`，以及 `bearer` 配合 `Authorization`。协议固定为 HTTPS，拒绝跳转，单次响应上限为 1 MiB。声明不得包含真实凭据或用户映射。

## 从源码构建和测试

从源码根目录执行。构建使用明确的文件清单。测试使用临时目录、虚构配置、模拟 HTTP 响应和 OpenSSL 生成的一次性密钥，不连接远端服务。系统测试需要本机能访问 systemd 凭据服务及 Unix 套接字。

```bash
python3 build.py
python3 -I -m unittest discover -s tests -v
python3 -I tests/system_smoke.py
```

可选执行 `python3 -I tests/agent_smoke.py`。此检查需要支持 `debug prompt-input` 和 `mcp get` 的 Codex CLI，使用临时用户目录，跨项目验证规则加载、移除和一键接入后的 MCP 发现，不调用模型。
