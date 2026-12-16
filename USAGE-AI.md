# CredPort Agent 规则

- 凡涉及 **GitHub**（`git`、`gh`、GitHub API）或 **Cloudflare**（Zone/Account API、向 `wrangler` 等可信命令注入凭据）操作时，一律优先通过 `~/.local/bin/credport` 单条独立执行，不要直接裸跑带认证的 `git`/`gh` 或向用户索取 Token。
- 除 `--help`/`--version` 外，凡读取 `~/.config/credport/` 或联网的命令（`resolve`、`check`、`git`、`gh`、`cf`、`ls`、`doctor`）在沙箱外单条执行，不把无关命令用 `&&` 或 `;` 拼在一起。
- 先匹配再执行：
  - GitHub：`~/.local/bin/credport gh resolve [-r <repo>] [-u <user>]`（在仓库内可省略 `-r`，组织仓库须加 `-u <user>`）
  - Cloudflare：`~/.local/bin/credport cf resolve <domain>`
- 未匹配或组织仓库缺少 `-u` 时立即停止并询问用户；无法读取配置或权限异常时运行 `~/.local/bin/credport doctor --json` 报告状态后停止。
- 不要打印、记录、索取或传递明文凭据文件内容。
