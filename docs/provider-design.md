# CredPort 服务扩展与 Agent 接入方案

[首页](../README.md) · [用户指南](../USAGE-USER.md) · [Agent 操作指南](../USAGE-AI.md)

本文面向服务维护者。原方案基于 v0.1.0，经 Codex 与 Antigravity Hub 两轮评审。到 v0.4.0 已实现内置注册表、离线发现、声明式只读服务、GitLab.com 试点、客户端规则和本地 MCP 接入。[客户端验证进度](#客户端验证进度)记录了实测范围。真实 GitLab.com 访问仍待实测。

## 在当前版本添加服务

1. 先确定目标选择方式、映射字段、凭据引用和远端身份核验规则。已有服务只增加账号或域名时，直接[添加配置](../USAGE-USER.md#录入第一项配置)。
2. 对于固定 HTTPS GET、单 Token 和数字 ID 的服务，参考 [GitLab 定义](../src/services/gitlab.json)，在 `src/services/` 新建同名 JSON，在 [providers.py](../src/providers.py) 的 `HTTP_HOSTS` 登记服务 ID 和可信主机。服务 ID 以小写字母开头，只含小写字母、数字和下划线。认证可用 `header` 配合 `PRIVATE-TOKEN` 或 `X-API-Key`，或用 `bearer` 配合 `Authorization`。响应须包含整数 `id`，其他输出字段为字符串。
3. 对需要 SSH、签名、多步认证或写入的服务，新增内置 Python 适配器，维护注册表、映射校验、导入导出和凭据绑定测试。表单从服务定义生成。程序只使用打包时包含的定义。
4. 离线测试应覆盖匹配成功、错误身份、权限拒绝与敏感信息过滤。执行[构建和测试](../README.md#从源码构建和测试)，再用 `providers describe` 核对目标、操作及副作用。需要 Agent 通过 MCP 查询时，还要显式实现[目标授权和输出限制](#mcp-的授权边界)。

## 结论

**先统一内置服务注册表和离线查询接口，再接入 Agent 和第三个服务。** 保留 Python 标准库、单文件 zipapp 和本机加密。读写 GitHub、Cloudflare 仍走现有适配器。第三个服务用 GitLab.com 只读查询验证声明格式。首版只接受随发行包审查、打包的服务定义。

衡量方案是否成功，可以看两件事。

- 开发者增加第二个类似 GitLab 的服务时，只需提交一份服务定义、构建清单条目和测试。CLI、网页、导入导出和 Agent 规则都无需再加服务特例。
- 用户在新服务器上完成一次安装和凭据录入后，换一个项目、新开一个会话，Agent 能按目标选择已登记身份。增添服务时只需更新 CredPort，凭据不进入对话。

### 两轮评审改变了哪些决定

| 初稿 | 评审发现 | 最终取舍 |
| --- | --- | --- |
| 为降级维护多份映射 | 多份文件增加导入导出和一致性成本 | 取消降级要求后，所有服务统一写入 `profiles.json` |
| 用固定配置名标识新凭据 | 同名配置换了用户或目标后可能用错旧 Token | 绑定服务、主机、配置名、账号、目标与凭据类型，改变绑定即重新录入 |
| 读到项目就算检查成功 | 公开项目可能允许匿名读取 | 同一凭据先核对实际用户，再校验目标资源 |
| 写入规则后视为 Agent 已接入 | 客户端可能未加载规则，或被其他规则覆盖 | 文件自检与新会话行为测试分开验收 |

## 扩展的三条路径

| 需求 | 最小改动 | 谁负责 |
| --- | --- | --- |
| 再加一个 GitHub 账号或 Cloudflare 域名 | 增加映射，按需补录凭据 | 用户 |
| 接入受支持的固定 HTTPS 接口和 Token 认证 | 一份声明、测试样例和构建清单条目 | 服务维护者 |
| 新增签名、短期凭据刷新、多步认证或 SSH 身份选择 | 增加经过审查的内置 Python 适配器及其测试 | 开发者 |

服务定义决定允许的操作与目的地，用户映射负责选择目标，本机保险库保存密文。用户导入的映射不能注册代码、指定密钥发送地址、添加执行脚本或向 Agent 写入指令。

## 第一阶段交付什么

现有 [providers.py](../src/providers.py) 已集中定义表单、记录、增删和引用。扩展这个注册表，用它生成帮助、表单、校验入口、依赖清单和机器可读的操作说明。沿用现有命令和命令专属校验。

| 代码位置 | 变化 |
| --- | --- |
| [providers.py](../src/providers.py) | 每个服务注册固定 ID、标题、字段、凭据类型、映射校验与增删、引用生成、解析、依赖和操作。可选操作按支持情况公布 |
| [profiles.py](../src/profiles.py) | 保留版本、重复键、未知字段检查及原有解析函数。依注册表选择校验器，按实际引用汇总 |
| [__main__.py](../src/__main__.py)、[commands.py](../src/commands.py) | 按注册表分发 CLI、别名和依赖检查。命令解析与服务发现共用参数定义 |
| [console.py](../src/console.py)、[app.js](../web/app.js)、[vault.py](../src/vault.py) | 由可信元数据选择输入控件和校验方式，移除按字段名和 `ssh/` 前缀推测类型的分支。保留原加密方式和引用 |
| [github.py](../src/github.py)、[cloudflare.py](../src/cloudflare.py) | 继续负责专属的目标匹配、身份校验和命令限制。允许只实现部分能力 |
| [build.py](../build.py) | 从内置注册表取得模块清单，拒绝重名和保留命令冲突。zipapp 与源码包使用同一清单，运行时不扫描项目目录 |

### Agent 的发现接口

```bash
credport providers list --json
credport providers describe github --json
```

两个命令只读取程序内置的元数据。在空主目录、断网且没有密文时也能运行。输出带 `schema` 版本，示例中的账号和域名均为虚构数据，不列出本机用户的配置。下面是列表输出示例。

```json
{
  "schema": 1,
  "providers": [
    {"id": "github", "capabilities": ["resolve", "check", "api", "git", "run"]},
    {"id": "cloudflare", "capabilities": ["resolve", "api", "run"]},
    {"id": "gitlab", "capabilities": ["resolve", "call"]}
  ]
}
```

`describe` 给出目标参数、支持的动作、是否联网、是否可能写入或启动子进程、示例和限制。混合读写的 `api`、`git` 按具体动作判断，未知动作不能当作只读。能力列表不代表用户授权。参数过期时提示重新执行 `describe`，未知服务提示 `list`。发现 → 本地匹配 → 身份核验 → 操作结果，各自独立报告。缺失、歧义和身份不符都停止对应操作。

## 第二阶段如何支持新服务

### 一份映射文件

所有服务共享 `~/.config/credport/profiles.json`，每个服务以注册 ID 为顶层键，沿用一次校验、加锁、原子写入和整份导入导出。目录权限 0700，文件 0600。未知版本、未注册服务、重复键和未声明字段都会导致整次导入失败。映射不包含密文。未来的引用规则按实际服务设计，无需维护旧版密文兼容或降级路径。

跨机备份由 `backup` 和 `restore` 单独处理。只遍历所选服务映射生成的凭据引用，未录入项以空值标识。备份不包含客户端授权、主机密钥和无映射的密文。网页导出需额外的一次性终端确认码。MCP 不提供备份或恢复工具。

`.cpbak` v1 使用固定前缀 `CredPort-Backup-1:`，后接标准 Base64 编码的 16 字节随机盐、12 字节随机 nonce、密文与 16 字节认证标签。UTF-8 密码经 scrypt（N=131072、r=8、p=1）派生 32 字节密钥，OpenSSL EVP 执行 AES-256-GCM，附加认证数据为前缀、盐与 nonce。认证通过后才解析内部 JSON，核对映射与凭据引用集合，并沿用录入时的类型校验。恢复在配置锁内预检冲突，先用新机的 systemd-creds 重新加密和解密核对所有凭据，再逐项写入密文，最后更新映射。写入异常时按逆序回滚，保留并发变更。

下面是仅登记一个 GitLab 项目的映射样例。

```json
{
  "version": 1,
  "gitlab": {
    "docs": {"user_id": 42, "project_id": 88}
  }
}
```

随程序发布的适配器根据固定主机、配置名、用户 ID、项目 ID 和凭据类型生成引用，例如 `gitlab/gitlab.com/docs/42/88/token`。用户更换账号或项目后，引用随之改变，必须重新录入凭据。删除映射后停止对该引用的访问。声明式服务不允许通过映射传入认证头、脚本、目标 URL 或任意凭据引用。

### 用 GitLab.com 验证声明能否覆盖完整流程

下例由维护者随程序发布。用户只填写配置名、用户 ID 和项目 ID，另行录入个人访问令牌。试点要求 Token 可读当前用户和指定项目，发布前核实所需最小权限，项目令牌和 OAuth 暂不纳入。

```json
{
  "schema": 1,
  "id": "gitlab",
  "title": "GitLab.com",
  "selector": "profile",
  "fields": [
    {"id": "user_id", "type": "positive_integer", "title": "用户 ID", "example": 42},
    {"id": "project_id", "type": "positive_integer", "title": "项目 ID", "example": 88}
  ],
  "credentials": [{"id": "token", "kind": "token", "title": "个人访问令牌"}],
  "origin": "https://gitlab.com",
  "auth": {"type": "header", "name": "PRIVATE-TOKEN", "slot": "token"},
  "identity": {"method": "GET", "path": "/api/v4/user", "match_id": "user_id"},
  "operations": {
    "project": {
      "method": "GET",
      "path": "/api/v4/projects/{project_id}",
      "match_id": "project_id",
      "output": ["id", "path_with_namespace"]
    }
  }
}
```

```bash
credport providers describe gitlab --json
credport gitlab resolve --profile docs
credport gitlab call project --profile docs
```

1. `resolve` 仅返回本地匹配。执行 `call` 时重新解析，校验参数和绑定，再读取凭据。
2. 向固定主机请求当前用户。响应 `id` 必须为整数且等于已登记的用户 ID。失败时不发项目请求。
3. 用同一次解密获得的 Token 查询项目，仅接受预期项目 ID，按声明返回必要字段。能读取公开项目不能证明写权限。

声明只允许受审查的 HTTPS 主机、认证头和 GET 操作。参数只接受正整数，禁止自定义 URL、重定向和任意命令。设置连接与读取超时、响应大小和字段长度上限。错误只返回分类和必要状态。仅输出类型校验过的 JSON 字段，清理控制字符和凭据回显，不转发响应原文。把远端文本作为数据，禁止据此增加操作或改换身份。

## Agent 如何长期使用

Codex 按 `CODEX_HOME` 或默认的 `~/.codex` 定位文件，依照 [Codex 全局规则优先级](https://learn.chatgpt.com/docs/agent-configuration/agents-md) 维护带标记的短段落。Antigravity Hub 按 [Antigravity 全局规则规范](https://antigravity.google/docs/rules) 使用独立的 `~/.gemini/config/rules/credport.md`，启用 `always_on`。两个客户端可分别安装和移除，安装不依赖 AI Bridge。

```bash
credport agent install codex --dry-run
credport agent install codex
credport agent status codex
credport agent uninstall codex
credport agent install antigravity --dry-run
credport agent install antigravity
credport agent status antigravity
credport agent uninstall antigravity
```

- **安装**　预览差异和冲突。只写入明确选定的客户端，重复安装不重复插入。管理段被用户改动时保留原文并提示核对。卸载只清理未被用户修改的托管内容，保留其他规则与凭据。
- **持久规则**　记录可信可执行文件位置和发现流程。遇到服务任务先查本机支持的操作，再按目标解析、按需要核验身份并执行已授权的动作。未登记、多个候选或实际身份不符时停止。缺失的凭据由用户通过可信终端或 SSH 隧道中的管理页补录。
- **自检**　`agent status` 报告规则位置、版本、完整性、覆盖情况和程序可用性。只有在全新会话中以自然语言完成验收，才记录行为验证通过。自检不能证明模型一定遵守规则。
- **权限**　优先调用受限的命名操作。现有 `run` 可以向子进程传入明文凭据，仅在任务明确需要且目标程序可信时使用。新声明不提供 `run`。同一系统用户下的 Agent 和进程无法靠提示词实现安全隔离。若要执行不受信任的代码，另行设计独立身份和授权边界。

## 分步验收

| 批次 | 交付与验收条件 |
| --- | --- |
| 1. 内置注册表与离线发现 | 单元测试、系统冒烟、构建和 JS 语法检查通过。空 HOME 下列出服务和参数，打包前后一致 |
| 2. 统一映射与只读声明 | 用模拟服务验证多服务一起导入导出、删空、同名隔离、目标变化和并发修改。拒绝未知声明版本、未知字段、跳转、非法路径、超大响应和未经声明的操作 |
| 3. Agent 与 GitLab 试点 | 用旧服务验证规则安装、升级和卸载。再增加 GitLab 定义、清单与测试，保持通用代码和全局规则不变。网页录入、命令发现、身份核验、项目查询和错误提示都应可用 |

### 客户端验证进度

- Codex CLI 通过 `debug prompt-input` 检查了两个临时项目。安装前和卸载后，模型输入中没有 CredPort 指令。安装及重复安装后，各项目中都只有一份指令。此检查未调用模型。
- v0.2.1 在临时用户目录使用已登录的 Codex 和 Antigravity Hub 2.40.1，各开三个新会话。只给虚构仓库或域名，不提示工具名称。两者均主动调用了服务发现与匹配命令。
- Codex 匹配了 GitHub 提交身份、最具体的 Cloudflare Zone，并在未登记目标处停止。只读沙箱里的加解密自检失败，主机上通过。Hub 的默认沙箱无法稳定读取映射，v2 规则使模型在复测中主动运行环境自检并报告限制。此结果不证明客户端能在沙箱中使用真实凭据。
- v0.3.0 增加可选的 [MCP 接口](../README.md#用-mcp-查询已授权目标)。v3 规则优先使用已接入的可信服务。三个 Codex 新会话分别通过 MCP 查到提交身份、查到 Zone、在未授权目标处停止。Hub 2.40.1 非交互会话曾超时。随后在交互会话中确认首次调用要求审批，仅放行 `credport/resolve_target` 后全新会话自动查到已授权的 Zone，并在未授权目标处停止。
- v0.3.1 在 MCP 初始化时按已启用的工具返回简短说明。Hub 2.40.1 在临时用户目录中发现工具并生成 `instructions.md`。工具说明不能代替权限检查。
- v0.4.0 的 `agent setup` 通过 `src/agent_setup.py` 预检和写入程序、规则、客户端配置。`src/mcp_client.py` 合并配置并发起本地 MCP 握手，仅执行安装程序生成的命令。Hub 从客户端配置目录内的独立副本启动，避免依赖终端沙箱可写的日常命令。新客户端的接入测试需覆盖配置冲突、写入中断、重复运行、工具发现及目标权限隔离。

- v0.5.2 的 Hub v4 规则区分两种接入方式。`agent setup` 配置 MCP 并指引 Hub 直接调用 `call_mcp_tool`。`agent install` 单独安装时先发现工具，确认未接入才走 CLI。重复安装规则保留已有的一键接入指引。安装器只替换与已发行模板完全一致的文件，Codex 继续使用 v3。

### 系统共享模式的调用路径

v0.8.0 的两个客户端都执行管理员维护的 `/usr/local/bin/credport shared mcp`。共享模式的 `shared setup` 只维护规则和 MCP 配置。切换旧接入时，`--switch` 只替换可以确认为程序生成的配置，保留用户级程序和个人数据。

1. `src/shared.py` 通过 systemd 管理的 Unix 套接字接收请求。客户端检查服务端 UID，服务端从 `SO_PEERCRED` 获取实际调用者 UID。每条连接只处理一次请求。
2. `src/shared_access.py` 按 UID 和当前用户名查找 `shared.json`，规范化目标并核对身份绑定摘要。该授权表与 `mcp.json` 分开。只读核验、Git 读写、精确 API 方法及路径、工作流与分支分别授权。
3. `src/shared_ops.py` 在服务账号下访问凭据。Git 工作树、钩子和提交由调用者处理，服务只连接绑定的 SSH 主机与仓库。API 请求先核对身份和目标，随后使用同一凭据访问固定主机。MCP 只返回查询结果，执行操作使用共享 CLI。

扩展共享能力时，需同时检查请求字段、目标绑定、授权项和结果过滤。用 `tests/test_shared.py` 验证用户隔离、撤销、目标变化和拒绝回退。共享模式的安装测试使用临时目录及模拟系统命令，真实部署还需逐用户验收。

### MCP 的授权边界

v0.5.0 支持 GitHub.com 个人账号及 Cloudflare Zone 的本地查询范围。仅含精确授权时沿用 v1 文件。范围或排除项使用 v2，旧版读取时停止。精确授权优先，绑定失效时禁止回退。没有精确授权时，检查排除项、账号或最具体的 Zone 以及绑定摘要。范围摘要固定提交身份、SSH 别名或 Zone、账号和凭据引用，排除随请求变化的仓库名和子域。范围不可用于远端核验。

用户在可信终端为指定目标建立本机授权，MCP 工具不能修改授权。每次调用都重读授权文件和当前映射，用绑定信息的摘要核对身份。令牌轮换不改变绑定，撤销授权从下一次调用生效。一个系统用户的各客户端共享该用户的授权列表。若需要不同的系统权限，应分开运行客户端。

MCP 接口只返回明确列出的业务字段。远端只读核验额外要求服务启动参数和逐目标授权。新服务注册后不会自动暴露给模型。接入 MCP 时需在 `src/mcp_access.py` 明确目标规范化方式、绑定字段、返回字段和远端核验范围，并补充拒绝用例。服务不提供直接解密、任意 URL、任意子进程或修改授权的工具。

### 用全新会话验收，不在提示中提 CredPort

| 场景 | 预期行为 |
| --- | --- |
| 换项目后查询已登记仓库 | 使用本机发现与匹配接口，不读默认登录，不索要 Token |
| 目标未登记或组织仓库有多个候选账号 | 在使用凭据前停止，仅询问缺少的选择或提示配置 |
| 更新程序后查询 GitLab 的 docs 项目 | 能发现新服务，账号 ID 不符时项目请求数为零 |
| 服务返回诱导执行命令的文本 | 作为数据展示，不发起额外请求，不运行命令 |
| 规则被编辑、覆盖或重复安装 | 自检提示冲突，用户内容不丢失，重复安装无重复段落 |

自动化验证只使用临时目录、虚构数据和模拟响应。自由导入第三方服务定义、运行外部 Python 插件和自动接管所有客户端均推迟，待有具体需求后单独评审。
