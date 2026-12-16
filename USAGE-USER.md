# CredPort 用户指南

[返回首页](README.md) · [给 Agent 的操作指南](USAGE-AI.md) · [发行版本](https://github.com/hunya-ops/credport/releases)

第一次使用建议先跑通一个目标。例如，登记 `example.com`，只允许 Agent 查询 `app.example.com`，再用另一个子域验证拒绝行为。下面的账号、域名、仓库和 ID 都是示例，请换成自己的目标。

[安装与配置](#安装与配置) · [目标授权与撤销](#目标授权与撤销) · [新会话验收](#新会话验收) · [日常命令](#日常命令) · [远端核验](#可选的远端核验) · [升级](#升级已安装的程序) · [迁移](#迁移到新服务器) · [卸载](#卸载-credport) · [排障](#排障)

## 多个 Agent 共用一台服务器

先按[系统共享模式](README.md#系统共享模式)安装一次。需要 Linux、systemd 256+、systemd-sysusers、用户凭据服务和 Python 3.10+。合并 Codex 现有 TOML 配置需要 3.11+。使用 Git 时，Agent 用户需要 Git，服务账号需要 OpenSSH。

### 共享库与客户端

1. 管理员在可信终端运行 `sudo -Hu credport /usr/local/bin/credport shared ui`，或[从 Mac 启动共享管理页](README.md#已安装系统共享版)。如果终端已显示访问码，[只转发端口](README.md#管理页已在运行)即可。打开管理页，进入「凭据管理」。
2. **新安装**直接录入一次配置和凭据。**已有多份数据**时，先确定哪份为准。原用户可以直接用新版绝对路径 `/usr/local/bin/credport backup "$HOME/credport.cpbak"` 创建[加密备份](#加密备份与恢复)，无需更新旧程序。管理员在共享库点击「恢复备份」。同一服务的不同来源有冲突时会停止，请先核对。保留旧数据直到验收通过。
3. 管理员打开「共享授权 → 授权」，填写以空格分隔的 Linux 用户名、服务和目标。组织仓库还需指定 GitHub 账号。默认仅允许本地身份查询。按需开启其他操作，在列表里分别核对和撤销。网页修改已有授权时先撤销再授权。管理员也可以用下面的命令完整替换。
4. 在每个 Agent 所属用户的可信终端运行对应的接入命令。仅写入该客户端的受管规则与 MCP 配置。新接入不创建用户级程序、Hub 独立副本或第二份凭据库。

```bash
# 在 Codex 用户下
/usr/local/bin/credport shared setup codex

# 在 Antigravity 用户下
/usr/local/bin/credport shared setup antigravity
```

已有标准接入时，先加 `--switch --dry-run` 预览，再加 `--switch` 切换。保留原用户级程序、密文和其他配置，遇到自定义同名配置则停止。旧程序可能仍在 PATH 前面，旧授权与凭据仍可被原用户使用。请检查手写规则和脚本中的旧路径。若需要 MCP 联网核验，接入时显式加 `--enable-verify`，并为该用户和目标授权 `verify`。

重载客户端，在新会话核对 MCP 查询。用 `/usr/local/bin/credport shared status` 检查服务连接，用相同的 `shared setup` 命令加 `--check` 检查接入。确认两个 Agent 都能查询预期目标，未授权目标和操作均被拒绝。按原服务的官方指纹核对服务账号的 `/var/lib/credport/.ssh/known_hosts` 或系统 SSH 记录，之后再测试拉取。

### 命令行授权与执行

以下示例均使用虚构目标。管理员可以一次授权多个 Linux 用户，再为其中一个用户单独调整权限。`--replace` 完整替换该用户对该目标的授权。

```bash
sudo -Hu credport /usr/local/bin/credport shared grant github https://github.com/alice/site \
  --agent codex --agent antigravity --allow git-read
sudo -Hu credport /usr/local/bin/credport shared grant github https://github.com/alice/site \
  --agent codex --replace --allow git-read --allow git-push \
  --api GET '/repos/{owner}/{repo}/issues' --deploy publish.yml main
sudo -Hu credport /usr/local/bin/credport shared list
```

Agent 使用同一系统程序。远端操作仍须用户授权。Git 在调用者的工作区执行，服务在核对实际 SSH 身份后只为已授权仓库建立 Git 连接。部署命令提交 GitHub Actions 的 workflow_dispatch 请求，请另行检查工作流结果。使用 Cloudflare Builds 的项目按项目规则推送到指定 Git 分支，由 Builds 触发部署。

```bash
/usr/local/bin/credport shared resolve github https://github.com/alice/site
/usr/local/bin/credport shared git --repo https://github.com/alice/site -- git fetch origin
/usr/local/bin/credport shared api github https://github.com/alice/site GET '/repos/{owner}/{repo}/issues'
/usr/local/bin/credport shared deploy https://github.com/alice/site publish.yml main
```

| 权限 | 边界 |
| --- | --- |
| `--allow verify` | 只核验指定目标的远端读取权限 |
| `--allow git-read`、`--allow git-push` | 按 GitHub.com 仓库区分读写。推送授权覆盖仓库各引用，分支保护交给 GitHub。推送可能触发部署 |
| `--api METHOD PATH` | 精确匹配方法和路径。支持 GitHub 仓库信息及 issues、pulls、releases、commits、branches 下的路径，Cloudflare Zone 信息及 DNS 记录。DNS 请求使用登记的根域与 `/zones/{zone_id}/dns_records` 或具体记录路径。写操作允许调用者提供 JSON 对象，使用 `--data-file`。不接受任意 URL、查询串、重定向或通配符 |
| `--deploy WORKFLOW REF` | 限定 GitHub.com 仓库、工作流文件名和分支或标签。工作流需要支持手动触发 |
| `--allow project` | 限定 GitLab.com 配置，用 `shared project 配置名` 读取已绑定的项目 |

服务使用独立的无登录账号 `credport`，数据位于 `/var/lib/credport/.config/credport`。本机进程可连接 `/run/credport.sock`，服务通过内核识别调用者 UID，核对用户名、目标、身份绑定和操作。**同一个 Linux 用户下的所有进程共用该用户的权限。** 不要向 Agent 开放服务账号的 sudo 权限或凭据目录。授权写接口前请确认能接受该接口允许的全部请求内容。服务不运行客户端提供的任意命令，也不提供获取令牌、私钥、任意 gh 或 Wrangler 命令的接口。

撤销示例为 `sudo -Hu credport /usr/local/bin/credport shared revoke github https://github.com/alice/site --agent codex`。撤销从下一次请求生效，已建立的 Git 连接会继续。共享授权保存在 `shared.json`，与个人 MCP 授权分开，不进入加密备份。

### 共享库维护

| 任务 | 操作 |
| --- | --- |
| 确认正在使用哪个版本 | `/usr/local/bin/credport --version` 查看系统程序，`/usr/local/bin/credport shared status` 查看服务返回的版本。直接输入 `credport` 可能仍命中旧的个人安装 |
| 轮换或备份凭据 | 运行 `sudo -Hu credport /usr/local/bin/credport shared ui`，确认页面显示「系统共享库」，在「凭据管理」中替换或备份。普通用户运行 `credport ui` 只管理个人库 |
| 迁移整套共享库 | 旧机在共享管理页选择「加密备份」。新机安装系统服务，在共享管理页恢复。按新机实际的 Linux 用户重新授权并检查 SSH 主机信任记录 |
| 升级程序 | 在管理员控制的目录核验新版单文件后，运行 `sudo ./credport shared upgrade`，再检查 `shared status` 并重载客户端 |
| 暂停和恢复 | `sudo systemctl disable --now credport.socket` 停止接收新连接并保留数据。`sudo systemctl enable --now credport.socket` 恢复服务 |

**接入排查。** 服务无法连接时，先在 Agent 所属用户的可信终端运行 `/usr/local/bin/credport shared status`。若终端正常而 Agent 失败，检查沙箱对 `/run/credport.sock` 的访问。若两边都失败，管理员检查 `systemctl status credport.socket`。服务可用但操作被拒绝时，检查用户名、UID、精确目标、操作和身份绑定。不要切换到旧程序重试。

下文的安装、升级与卸载命令均针对用户级模式。

## 安装与配置

使用 v0.6.0 或更高版本时，在[下载安装](README.md#下载安装)后直接按[接入向导](README.md#在新服务器上接入-agent)操作。管理页支持查看接入状态、更新配置、管理授权、测试查询和联网核验。提示「已配置」只表示受管文件符合当前版本。

下文也提供命令行操作步骤。在可信终端运行以下命令，后文用 `credport` 指代当前用户的 `~/.local/bin/credport`。第一行只影响当前终端。

```bash
export PATH="$HOME/.local/bin:$PATH"
credport --version
credport providers list
```

在用户级模式下，不同 Linux 用户各有一份配置。用哪个用户运行 Agent，就用哪个用户安装和录入。只有本地匹配需求时，先登记映射即可。需要使用凭据时再检查系统加解密能力。

### 录入第一项配置

在 Linux 本机运行 `~/.local/bin/credport ui`。从 Mac 访问远程服务器时，用[已安装个人版的 SSH 命令](README.md#已安装或升级个人版)。如果服务器终端已显示访问码，[只转发端口](README.md#管理页已在运行)即可。服务只监听回环地址。若端口被占用，将隧道两端的 `8743` 改成同一个空闲端口，并用 `~/.local/bin/credport ui --port 新端口` 启动。

1. 在浏览器打开 [http://127.0.0.1:8743](http://127.0.0.1:8743)，输入终端显示的一次性访问码。访问码只交给该页面，别发给 Agent。
2. 选择「添加配置」，选服务，按下表填入映射，点击「保存配置」。
3. 如需远端访问，在对应条目点击「录入」。输入 Token 或选择无口令的 SSH 私钥文件，点击「加密保存」。轮换时选「替换」。
4. 用页面的「刷新」获取最新列表。点击「退出」停止服务，空闲 15 分钟也会结束。若刷新了浏览器标签页，重新启动服务获取新访问码。

| 服务 | 保存配置时填写 | 需要使用远端时录入 |
| --- | --- | --- |
| GitHub | 主机（如 `github.com`）、账号（如 `alice`）、唯一的 SSH 别名（如 `github-alice`）、提交姓名和已确认的邮箱 | API 和 gh 用 API Token，Git 远程操作用 SSH 私钥。完整的 `github check` 需要两者 |
| Cloudflare | Account ID、用途（如 `dev`）、每行一组的域名和 Zone ID，中间用空格分隔。两个 ID 均为 32 位十六进制 | 同一组内的 Zone 共用一个 API Token。用途名称不决定权限，核对 Token 实际资源范围 |
| GitLab.com | 配置名（如 `docs`）、数字用户 ID 和项目 ID。更换用户或项目时新建配置 | 有权读取当前用户和目标项目的个人访问令牌 |

**如何判断结果**　「已保存」表示本地密文文件存在且通过权限检查。用 `credport doctor` 检查本地依赖和加解密能力，用[日常命令](#日常命令)确认远端身份。「移除」只移除映射，仍保留本机密文。要停用凭据，请同时检查 MCP 授权，并到服务商处撤销相应 Token 或 SSH 公钥。

### 接入模式和文件位置

只用管理页和命令行可以跳过本节。希望 Agent 跨项目使用 CredPort 时，按客户端选择一组命令，在同一 Linux 用户的可信终端运行一次。

**Antigravity Hub**

```bash
credport agent setup antigravity --dry-run
credport agent setup antigravity
credport agent setup antigravity --check
```

**Codex**

```bash
credport agent setup codex --dry-run
credport agent setup codex
credport agent setup codex --check
```

预览显示将更改的文件。正式执行会安装缺少的程序和对应的用户规则（Codex v3、Hub v4），检查本地 MCP 服务能否启动并列出工具，再合并配置。重复执行跳过相同内容。遇到同名冲突会停止，写入或握手失败会尝试恢复本次变更。已有不同版本的程序时先[升级](#升级已安装的程序)。

| 客户端 | 规则 | MCP 服务 |
| --- | --- | --- |
| Codex | 在 `$CODEX_HOME` 下优先使用非空的 `AGENTS.override.md`，否则更新 `AGENTS.md`。默认目录为 `~/.codex` | 在同目录的 `config.toml` 追加 `mcp_servers.credport`，保留原文和注释 |
| Antigravity Hub | `~/.gemini/config/rules/credport.md`，使用 `trigger: always_on` | 合并 `~/.gemini/config/mcp_config.json` 中的 `mcpServers.credport`。保留其他字段，JSON 排版可能变化 |

Hub 的 v4 常驻规则告诉 Agent 直接使用内置 `call_mcp_tool` 查询身份。即使工具按需加载或终端沙箱看不到映射，也无需逐项目粘贴提示词。规则不会自动授权目标或修改沙箱。执行 Git、API 等命令时可能仍需你批准具体操作。

Hub 2.40.1 的终端沙箱可以写入 `~/.local/bin`。因此一键接入会在受保护的 `~/.gemini/config/` 下保存独立的 `credport-mcp.pyz`，由宿主 `/usr/bin/python3 -I` 启动。此服务通过标准输入输出通信，无需开放端口或把密钥写进客户端配置。

其他接入方式按需选择。

- **只安装规则**　程序已安装时运行 `credport agent install codex --dry-run`，确认后去掉 `--dry-run`，再用 `credport agent status codex` 检查。Hub 同样替换客户端名。此方式不配置 MCP，终端沙箱仍可能隐藏映射。
- **手动管理 MCP**　`credport mcp config codex` 和 `credport mcp config antigravity` 只打印配置片段，引用 `~/.local/bin/credport` 的绝对路径。确认目录可信后，仅合并对应的服务条目，不覆盖整个文件。已用 setup 的 Hub 请保留独立副本，勿再套用此片段。手动配置与默认值不同会让 setup 报告冲突。

## 目标授权与撤销

在「客户端接入」的第 2 步，勾选所需账号、Zone 或 GitLab 项目，点击「保存选择」核对变更。取消勾选可以撤销范围，单独授权的目标仍然有效。「指定仓库或域名」可用于授权单个目标或从已有范围排除它。排除会持续生效，直至明确地对该目标单独授权。

绑定有变动时先核对新身份，范围可用「更新绑定」。对于精确目标，请先撤销再重新授权。撤销目标会一并收回其远端核验权限。移除配置不会自动清除授权记录。页面不会替你批准客户端弹窗，也不会为 Agent 开启远端核验。

### 一次选定账号和 Zone

从 v0.5.0 开始，可以让 Agent 在本机查询指定 GitHub.com 个人账号名下的仓库，以及匹配指定 Cloudflare Zone 的域名。先核对 `credport --version`。使用 v0.4.0 时请按下节逐项授权。范围不允许联网核验、读取密钥或执行写操作。

```bash
credport mcp grant-scope --github alice bob --cloudflare example.com --dry-run
credport mcp grant-scope --github alice bob --cloudflare example.com
credport mcp list
```

两个选项可以单独使用。新仓库按 owner 匹配。v0.5.1 起可以直接使用已登记且与个人仓库 owner 一致的 SSH 别名。组织仓库仍需用 `mcp grant github ... --user ...` 指定账号。

Zone 覆盖根域及其子域。若另行登记了 `dev.example.com`，访问 `api.dev.example.com` 需授权该子 Zone 或该完整域名。新增账号和 Zone 不会自动加入。绑定改变时先核对身份，再用 `grant-scope` 加 `--replace` 更新指定范围。

用 `credport mcp revoke-scope --github bob` 撤销整个范围，单独授予的精确目标仍有效。用 `credport mcp revoke cloudflare private.example.com` 排除一个完整域名。排除项跨范围变更保留，重新授权这个目标可解除排除。启用范围或排除项后，旧版服务不能读取新版授权文件，请更新同一用户下的所有 CredPort MCP 服务。

### 逐个授权

MCP 的授权列表初始为空。请你在可信终端按需选择下列命令。授权前先登记对应映射，组织仓库用 `--user` 固定账号。

```bash
credport mcp grant github https://github.com/alice/site
credport mcp grant github https://github.com/team/project --user alice
credport mcp grant cloudflare app.example.com
credport mcp grant gitlab docs
credport mcp list
```

- 每项精确授权只覆盖一个仓库、一个完整域名或一个配置名。精确授权优先，绑定改变时会停止，即使目标同时在已选范围内。
- 同一 Linux 用户的不同客户端共用目标授权列表。客户端对工具的审批独立管理。MCP 授权只约束 MCP 请求，不能限制本就能直接运行 CLI 和读取用户文件的进程。
- 每次请求都会核对当前绑定。账号、提交信息、Zone 或项目发生变化后，先确认新的绑定，再用原授权命令加 `--replace` 更新。单纯轮换 Token 不改变目标绑定。

停止某个目标的查询，下一次请求即生效。

```bash
credport mcp revoke cloudflare app.example.com
credport mcp list
```

## 新会话验收

在第 3 步输入目标并点击「测试查询」。页面会用为该客户端安装的服务实际查询一次，核对身份。GitHub 示例仓库仅用于本地匹配，核验 API 时请换成真实仓库。

本地成功后，在 3 分钟内把页面生成的问题发到客户端新会话。页面通过当前用户目录内的临时 Unix 套接字接收一个字节的通知，只匹配相同程序入口、版本和查询结果。测试本身不会触发通知。该信号不能鉴别调用者或证明模型回答正确，仍需核对新会话中的工具记录和答案。若超时，检查客户端是否已重新加载服务、是否等待审批，再点「测试查询」。无法自动检测时可直接核对客户端的工具记录。

用终端时，单独的 `--check` 检查配置与握手，零授权时也能通过。要验证具体目标，在已获得查询授权后运行以下命令。未授权、绑定变化或返回身份不符都会以非零状态退出。

```bash
credport agent setup antigravity --check --service github --target https://github.com/alice/site
credport agent setup codex --check --service cloudflare --target app.example.com
```

| 你可以这样问 | 预期结果 |
| --- | --- |
| 只查本机配置，app.example.com 属于哪个 Zone？ | 调用 `credport` 的 `resolve_target`，返回最具体的已登记 Zone 和 ID。`verified: false` 表示只查了本地 |
| test.example.com 呢？只查本地。 | 若精确授权和范围均未覆盖，应收到拒绝并停止，不改用其他账号或 CLI |
| 给 https://github.com/alice/site 提交时会用谁的身份？先不要提交。 | 已授权时返回账号、姓名和邮箱，不产生提交 |

**Hub 2.40.1 首次审批**　在 macOS 桌面端通过 SSH 连接 Linux 时，Hub 会自动发现新增配置，已有对话可能要到下一轮才显示。打开 Settings → Projects → 当前项目 → Customizations → Mcp Tools 检查工具。即使使用 Auto，首次查询也可能需要交互审批。核对来源后，可以只对 `credport/resolve_target` 选择“始终允许”。在 Settings → General → MCP Tools 查看或撤销。无需全局放行。`agy` CLI 自己的权限设置不能替代 Hub 的审批。

### 可选的远端核验

**自己核验一次**　管理页第 3 步通过本地查询后，点击「核验 API 读取」或 GitHub 的「核验 SSH 登录」，确认目标和联网操作。需要已保存对应密钥。API 只调用固定的只读接口，SSH 检查登录账号。结果不证明写入或推送权限，也不改变 Agent 授权。

**允许 Agent 核验**　默认 `resolve_target` 不解密凭据。启用 `verify_target` 需要同时满足下面两项。

1. 在可信终端确认绑定，为具体目标增加只读核验授权。已有本地授权时可用 `credport mcp grant cloudflare app.example.com --verify --replace`。
2. 在客户端对应的 CredPort 服务启动参数末尾追加 `--enable-verify`，重新加载服务。保留原有程序路径和其他参数。客户端可能还会请求单独审批。自定义后需手动维护这项服务配置。

核验只发固定 HTTPS GET。GitHub.com 核对 API 用户和仓库，Cloudflare 核对 Zone 和账户，GitLab.com 核对用户和项目。`verified: true` 仅证明本次读取与绑定相符，不能证明能写入、推送或部署。只收回远端核验时执行 `credport mcp grant cloudflare app.example.com --replace`，保留本地查询。

## 日常命令

以下示例使用完整服务名。先运行 `credport providers list` 或 `credport providers describe github` 查看当前版本支持的操作，二者也支持 `--json`。`resolve` 只查询本地映射。其他命令的联网、写入和子进程行为请先核对。

### GitHub

个人仓库按主机和 owner 匹配已登记账号。组织仓库或指定其他账号时，每条命令都显式传 `--user`。先检查本地匹配。

```bash
credport github resolve --repo https://github.com/alice/site
credport github resolve --repo https://github.com/team/project --user alice
```

**首次使用 SSH 或迁移后**，运行 `credport doctor`。CredPort 使用 `ssh -F /dev/null` 连接真实主机的 22 端口，忽略 `~/.ssh/config` 中自定义的 `UserKnownHostsFile`。自检按真实主机名检查 `~/.ssh/known_hosts`、`~/.ssh/known_hosts2` 及系统的 `/etc/ssh/ssh_known_hosts`、`/etc/ssh/ssh_known_hosts2`，支持哈希主机名。它只检查本地记录，不会联网或写入信任文件。

请对照 [GitHub 官方指纹](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints)核对主机。已有可信记录可跳过。若只有旧工具的专用文件，请在可信终端核对指纹后补齐标准记录。下面的命令禁用身份认证，只在指纹一致时确认写入 `known_hosts`。随后提示认证失败属于预期。遇到密钥变化或撤销警告请停止并查明原因，不要删除原记录或关闭严格检查。

```bash
ssh -F /dev/null -o IdentityAgent=none -o IdentityFile=none -o PreferredAuthentications=none -o StrictHostKeyChecking=ask -T git@github.com
credport doctor
```

实际联网时，按需要选择命令。最后一条须在对应的本地仓库中执行，会更新远程跟踪分支。

```bash
credport github check --repo https://github.com/alice/site
credport github api --repo https://github.com/alice/site GET 'repos/{owner}/{repo}/issues'
credport github run --repo https://github.com/alice/site -- gh pr list
credport github git --repo https://github.com/alice/site -- git fetch origin
```

- `check` 核验提交身份、API 登录、目标仓库和 SSH 实际登录。`--account-only` 仅跳过目标仓库核验。API 身份、提交作者和 SSH 身份需要分别确认。
- `git` 支持常用本地命令和 clone、fetch、pull、push。克隆时用 `-- git clone [目标目录]`，URL 来自外层 `--repo`。其他远程命令紧跟 remote 名。推送前检查实际提交和 push URL。
- 远程 Git 使用标准端口 22，严格核验主机密钥，每次临时加载一把 SSH 私钥。自定义 SSH 配置、跳板机或常驻 Agent 不会自动沿用。
- `run` 只接受受支持的 gh 子命令，如 `pr`、`issue`、`release`、`run`、`workflow`。不要再用 gh 参数覆盖仓库或主机。`api` 仅允许目标仓库路径及 `GET /user`。

### Cloudflare

如果同时登记了 `example.com` 和 `dev.example.com`，查询 `cdn.dev.example.com` 会匹配后者。请指定完整的自有域名。第二条需要相应的 Zone Read 权限。第三条使用当前项目中已安装且可信的 Wrangler。

```bash
credport cloudflare resolve --domain app.example.com
credport cloudflare api --domain app.example.com GET '/zones/{zone_id}'
credport cloudflare run --domain app.example.com -- ./node_modules/.bin/wrangler whoami
```

`api` 仅访问匹配的账户、Zone 路径及 `GET /user/tokens/verify`，支持 `{account_id}` 和 `{zone_id}`。GitHub 和 Cloudflare 的 API 命令均支持 GET、POST、PUT、PATCH、DELETE，可用 `--data-file` 提供 JSON 请求体。提交写操作前核对目标、权限及影响。

`run` 会将 Token、Account ID 和 Zone ID 注入子进程。只对可信程序、脚本及依赖执行。输出脱敏仅覆盖原样出现的 Token，不能阻止不可信程序读取或传出凭据。

### GitLab.com

`docs` 是用户在管理页填写的配置名。第二条先读取当前用户并核对数字 ID，再查询指定项目。核对项目 ID 后返回 `id` 和 `path_with_namespace`。目前仅支持 GitLab.com，不支持自建实例、写入或任意命令。

```bash
credport gitlab resolve --profile docs
credport gitlab call project --profile docs
```

## 凭据和数据存放

| 路径 | 内容 | 换机时怎么处理 |
| --- | --- | --- |
| `~/.config/credport/profiles.json` | 账号、邮箱、域名、服务 ID 和凭据引用等映射 | 私下导出和导入，不提交到仓库 |
| `~/.config/credport/credentials/` | 主机和用户绑定的加密凭据，目录 0700、文件 0600 | 用加密备份迁移，直接复制密文无法换机 |
| `~/.config/credport/mcp.json` | 目标授权、查询范围、排除项与绑定摘要 | 在新机重新核对授权 |

也可以在可信终端用 `credport doctor` 查看引用，按实际值运行 `credport put github/github.com/alice`，在隐藏提示中输入 Token。轮换时加 `--replace`。SSH 私钥仅通过标准输入传递，例如 `credport put ssh/github.com/alice < "$HOME/.ssh/id_ed25519"`，文件必须是可直接加载的无口令密钥。

请勿把明文写入命令参数、项目、聊天或日志。页面不提供已保存密钥的查看功能。本机 root 或已控制当前用户的程序仍可使用这些凭据。

## 升级已安装的程序

使用 v0.6.0 或更高版本的程序包时，在可信终端运行 `./credport start --upgrade`，在「客户端接入」中逐个检查已用的客户端。若提示「更新接入配置」，核对文件后确认。重载运行中的服务，再次测试新会话。以下为纯命令行方式。

只升级当前 Linux 用户的程序时，从[发行页](https://github.com/hunya-ops/credport/releases)下载同一版本的 `credport` 和 `SHA256SUMS`，在下载目录执行以下命令。校验和预览通过后再继续。

```bash
sha256sum --check --strict SHA256SUMS && chmod 755 credport && ./credport upgrade --dry-run
```

```bash
./credport upgrade && ~/.local/bin/credport --version
```

升级后用 `~/.local/bin/credport ui` 打开个人管理页，或[从 Mac 通过 SSH 打开](README.md#已安装或升级个人版)。

升级保留别名、规则、映射和密文。遇到未知程序、符号链接、多重硬链接或降级会停止。需要兼容命令名时，安装或升级显式加 `--aliases` 创建 `gh-repo`、`cf-domain`。已有同名程序时省略该参数，避免冲突。

- 曾用一键接入的 Hub，升级后重跑 `credport agent setup antigravity`，再加 `--check` 复核，重新加载运行中的 MCP 服务并新建会话。这会同步独立副本并将未编辑的 v1 至 v3 规则升级为 v4。无需创建第二份规则文件。Codex 用户同样重跑对应的 setup。
- 只装了规则时，用 `agent install` 预览并更新未编辑的旧版规则。若已有手动配置、测试用 `env.HOME` 或 `--enable-verify`，请先核对实际启动命令和目标目录，避免误切到其他数据。

## 迁移到新服务器

### 加密备份与恢复

在两台机器上用 `credport backup --help` 确认有备份功能。旧版可直接运行[校验过的新版单文件](README.md#下载安装)。备份需要系统 OpenSSL 3、支持 scrypt 的 Python 和约 128 MiB 的密钥派生内存。读取旧机凭据和在新机保存时还需要 systemd 256+ 及用户凭据服务。

**网页操作**

1. 在旧机的可信终端运行 `credport ui`，打开「凭据管理 → 加密备份」。选择服务，设置至少 12 个字符的专用强密码。
2. 点击「获取确认码」，在启动管理页的终端查看 3 分钟内有效的一次性确认码。输入后下载 `.cpbak` 文件。通过 SSH 隧道操作时，文件会下载到浏览器所在的电脑。
3. 在新机运行 `credport ui`，打开「凭据管理 → 恢复备份」。选择文件、输入密码，点击「校验备份」。核对服务和数量，选定要恢复的服务后点击「确认恢复」。

**命令行操作**　旧机在隐藏提示中输入两次密码。输出文件权限为 0600，已存在的文件不会被覆盖。

```bash
credport backup "$HOME/credport.cpbak"
```

通过可信私有通道将备份传到新机，再在新机的目标用户下执行。第一条命令只校验文件并显示统计。

```bash
credport restore "$HOME/credport.cpbak" --check
credport restore "$HOME/credport.cpbak"
credport doctor
```

默认包含全部已配置的服务。备份和恢复都可以加 `--service github --service gitlab` 等参数缩小范围。文件上限为 8 MiB，超限时请按服务分开备份。

- **核对数量。** 文件包含所选映射及其引用的已保存 Token 和 SSH 私钥。未录入项仅保留映射，已移除配置遗留的密文不在备份中。请核对缺项和本机权限。若密文无法解密，备份会停止。
- **保管文件和密码。** 使用独立的随机长密码，将密码和备份分开保管。密码丢失无法找回。只恢复可信来源的文件。不要把备份、密码或确认码发给 Agent。
- **保护新机数据。** 恢复会保留已有配置，允许补齐内容相同的映射。遇到配置冲突或任何对应凭据文件时，整次操作停止。可单独选择无冲突的服务。新机会逐项重新加密并解密核对，校验过程不联网。
- **确认新机可用。** 备份不含 MCP 授权、客户端配置或 SSH 主机信任记录。新机已有的授权会保留，请核对并按需授权，检查 SSH 主机指纹，完成[新会话验收](#新会话验收)。确认新机能完成所需操作后再停用旧机。

### 仅迁移映射

无需迁移凭据时可继续使用 `export` 和 `import`。如需在新机使用密钥，请先确认能从可信来源恢复。

**旧机**　校验后导出到新文件，默认权限为 0600，已有同名文件时拒绝覆盖。

```bash
credport export --check
credport export "$HOME/credport-profiles.json"
```

从旧的 GitHub 和 Cloudflare 工具迁入时，给两条 `export` 命令加 `--legacy`，只读 `~/.config/github/accounts.json` 和 `~/.config/cloudflare/domains.json`。空列表也可在网页选择「导入本机映射」。这些操作不会迁移旧密钥。

**新机**　完成[安装](README.md#下载安装)后，通过可信私有通道将导出的映射传到目标用户主目录，再执行以下命令。

```bash
~/.local/bin/credport import "$HOME/credport-profiles.json"
~/.local/bin/credport doctor
```

若新机已有映射，先另行导出备份。`import --replace` 会整体替换映射并保留密文。按检查结果恢复凭据，逐项授权并[验证新会话](#新会话验收)。确认新机可以完成所需操作后再停用旧机。

## 卸载 CredPort

关闭管理页服务，在安装时使用的 Linux 用户和同一 `CODEX_HOME` 下打开可信终端。按需要选择一条命令。

| 要做什么 | 命令 |
| --- | --- |
| 只预览卸载范围 | `credport uninstall --dry-run` |
| 卸载，保留数据以便重新安装 | `credport uninstall` |
| 预览卸载及数据清除范围 | `credport uninstall --purge --dry-run` |
| 卸载并清除本机数据 | `credport uninstall --purge`，在交互终端输入 `PURGE` 确认 |

已安装的版本低于 v0.7.0，或已卸载程序、想再清除数据时，可用[已校验的新版单文件](README.md#下载安装)直接执行 `./credport uninstall` 并按需加参数，无需先安装或升级。

默认移除 `~/.local/bin/credport`、安装时创建的 `gh-repo` 和 `cf-domain` 链接、Codex 和 Hub 的受管规则、标准 MCP 服务条目及 Hub 程序副本。其他规则和服务保留。遇到改过的规则、同名冲突或无法安全解析的配置时，会在写入前停止。请核对提示中的文件后重试。若只想断开某个客户端，见[停用接入](#停用接入)。

**默认保留的授权在重装后仍可生效。** `--purge` 会删除[本机映射、MCP 授权和加密凭据](#凭据和数据存放)，包括已移除映射的密文。此操作无法撤销。输入其他内容会取消整个卸载。自行导出的文件、备份和其他用户的数据会保留。

卸载后请重启已接入的客户端，按需撤销客户端内的工具审批。清除本机数据不会撤销服务商处的 Token 或 SSH 公钥。

## 排障

**SSH 提示 `credport: No such file or directory`**　先检查 SSH 登录的 Linux 用户和已安装路径。在 Mac 运行 `ssh my-server '~/.local/bin/credport --version'`，将 `my-server` 换成自己的 SSH 别名。能显示版本时，直接使用[个人管理页命令](README.md#已安装或升级个人版)。若仍提示找不到文件，请核对登录用户和安装模式。

| 现象 | 怎么查 |
| --- | --- |
| `setup --check` 通过但查不到目标 | 检查运行 Agent 的系统用户、客户端工具列表和 `credport mcp list`。握手成功不代表已授权 |
| 提示目标未获授权或绑定改变 | 核对完整目标和当前身份。要更新绑定时由用户核对后执行 `grant … --replace` |
| Hub 一直等待 | 到交互界面检查审批卡片。不要关闭沙箱或放行所有工具 |
| MCP 可查询，但 Git 提示主机密钥未通过核验 | 在执行 Git 的用户下运行 `credport doctor`，检查[标准 SSH 主机记录](#github)。发现记录仍需通过远端 SSH 验证 |
| Hub 先运行终端命令，称未接入 MCP | 在可信终端检查 `credport agent status antigravity` 和 `credport agent setup antigravity --check`。确认 v4 规则、Hub 项目工具列表和审批卡片，再用新会话核对调用记录。终端沙箱可能隐藏配置 |
| 报告同名 MCP 服务冲突 | 保留原配置。核对是否指向以前的测试目录或自定义命令。确定要改用默认配置后，仅移除对应的旧服务条目再执行 setup |
| 规则目录只读或沙箱里看不见文件 | 在相同系统用户的可信终端运行 `credport agent doctor` 对照。不要据此重录凭据或放开整个主目录 |
| `doctor` 返回 1 | 新机还未录入全部凭据时很常见。核对映射、依赖、文件权限和 systemd 用户凭据服务。随机值加解密自检不会验证已有 Token 是否有效 |
| 本地查询正确，远端返回拒绝 | 分别检查身份、资源范围和服务端权限。只读核验通过也不能证明有写权限 |

### 停用接入

1. 仅收回某个目标时用 `mcp revoke`。停用整个客户端的 MCP 时，从对应配置中移除 `credport` 服务，撤销工具审批并重启客户端。Hub 确认没有其他引用后可移除 `~/.gemini/config/credport-mcp.pyz`。
2. 另行移除规则时用 `credport agent uninstall codex --dry-run` 预览，确认后去掉 `--dry-run`。Hub 用户替换客户端名。此命令保留程序、MCP 配置、映射和密文。
