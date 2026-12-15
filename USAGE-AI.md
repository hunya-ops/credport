# 使用 credport 的助手操作约定

供新服务器选择性加入助手规则。工具路径为 `~/.local/bin/credport`。安装了别名时，`gh-repo` 等同于 `credport github`，`cf-domain` 等同于 `credport cloudflare`。

## GitHub

- 根据用户给出的完整仓库 URL 或目标 remote 确定仓库，注意区分 fetch 和 push URL。先运行 `credport github resolve --repo URL`。组织仓库或用户指定账号时显式传 `--user 账号`。身份不明确时先确认。
- 用 `credport github check --repo URL` 核验 Git、API 和 SSH 身份。API 使用 `credport github api --repo URL GET 'repos/{owner}/{repo}'`，仓库命令用 `credport github run --repo URL -- gh pr list`。不能切换全局登录或退回默认账号。
- 修改代码前查看当前分支跟踪的远程分支，使用 `credport github git --repo URL -- git fetch origin` 等命令核实更新，安全同步并保留现有改动。根据实际 remote 替换 origin。
- 新提交、推送均须在授权范围内，核对实际 author、committer 和待推送提交。保留原作者、修改历史或多个身份有冲突时单独核实，不重写已发布历史。

## Cloudflare

- 使用项目自有域名。先用 `credport cloudflare resolve --domain 域名` 确认匹配结果。API 使用 `credport cloudflare api --domain 域名 GET '/zones/{zone_id}'`，Wrangler 使用 `credport cloudflare run --domain 域名 -- ./node_modules/.bin/wrangler 子命令`。
- 只向可信程序传入凭据。不要输出 Token 或 SSH 私钥，不把明文写入命令参数、项目或日志。凭据缺失用 `credport doctor` 定位，再从可信来源导入。区分 Cloudflare API 权限、GitHub App 授权和 GitHub CLI 身份。
- Workers 关闭默认域名及预览地址。首次发布按授权配置自有域名与 GitHub 自动部署，后续发布通过已确认的 GitHub 部署分支。未验证上线时仅报告推送结果。
