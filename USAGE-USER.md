# CredPort 使用指南

## 配置与凭据管理

配置保存在 `~/.config/credport/config.json`，凭据保存在 `~/.config/credport/secrets/`（`0600` 私有文件）。

### GitHub

```sh
# 登记账号（企业域名可加 --host corp.example.com）
credport gh add alice --name "Alice" --email alice@example.com

# 录入 API Token（隐藏提示或标准输入管道）和无口令 SSH 私钥
credport gh set-token alice
credport gh set-ssh alice < ~/.ssh/id_ed25519

# 删除账号（默认同时删除对应凭据，加 --keep-secrets 可保留）
credport gh rm alice
```

### Cloudflare

```sh
# 登记配置（可重复 --zone）
credport cf add dev --account <32位account_id> --zone example.com=<32位zone_id>

# 录入 API Token
credport cf set-token dev

# 删除配置
credport cf rm dev
```

### 查看与诊断

```sh
credport ls [--json]
credport doctor [--json]
```

## 日常使用

### Git

在仓库目录内会自动读取 `origin` 判断目标仓库；组织仓库找不到与 owner 同名的账号时会直接停止，需显式传入 `-u <user>`：

```sh
credport git clone git@github.com:alice/site.git
credport git -u alice clone git@github.com:my-org/project.git
credport git status
credport git add .
credport git commit -m "update"
credport git push origin main
credport git -u alice push origin main
```

远程操作（`clone`、`fetch`、`pull`、`push`、`ls-remote`）会自动启动一次性单密钥 `ssh-agent` 并注入本次提交身份，不修改全局 `gitconfig` 或 `~/.ssh/config`。

### gh 与 GitHub API

```sh
credport gh pr list
credport gh -u alice pr create
credport gh api repos/{owner}/{repo}/issues
credport gh resolve [-r <repo>] [-u <user>]
credport gh check [-r <repo>] [-u <user>] [--only api|ssh] [--account-only]
```

### Cloudflare

```sh
credport cf resolve app.example.com
credport cf check app.example.com
credport cf api app.example.com GET '/zones/{zone_id}/dns_records'
credport cf run app.example.com -- wrangler whoami
```
