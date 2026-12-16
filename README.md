# CredPort

面向单个 Linux 用户的多账号防串号凭据路由 CLI。按仓库或域名显式选择身份，只在子进程执行时注入凭据，不切换全局配置，不启动常驻服务。整个程序只依赖 Python 3.13 标准库并打包为单个可执行 zipapp。

| 服务 | 路由依据 | 主要命令 |
| --- | --- | --- |
| GitHub | 仓库 URL / 当前目录 `origin`（组织仓库另给 `-u`） | `credport git ...`、`credport gh ...` |
| Cloudflare | 完整域名（最长域名标签匹配） | `credport cf api ...`、`credport cf run ...` |

## 快速开始

```sh
python3 -I build.py
install -m 0755 dist/credport ~/.local/bin/credport
```

依赖：Python 3.13、Git、gh、OpenSSH 客户端（`ssh`、`ssh-agent`、`ssh-add`、`ssh-keygen`）。

### 配置示例

```sh
# 添加 GitHub 账号与凭据
credport gh add alice --name "Alice" --email alice@example.com
credport gh set-token alice
credport gh set-ssh alice < ~/.ssh/id_ed25519

# 添加 Cloudflare 配置与凭据
credport cf add dev --account <32位account_id> --zone example.com=<32位zone_id>
credport cf set-token dev

# 查看与自检
credport ls
credport doctor
```

详细用法见 [使用指南](USAGE-USER.md)，AI Agent 调用约束见 [Agent 规则](USAGE-AI.md)。

## 数据边界

- 配置文件保存在 `~/.config/credport/config.json`（`0600`），凭据保存在 `~/.config/credport/secrets/`（目录 `0700`，文件 `0600` 私有文件）。
- 不依赖 `systemd-creds` 或主机绑定加密，可直接按同用户私有权限跨机迁移；同一 Linux 用户下能访问该目录的进程处于同一信任边界。

## 测试

```sh
python3 -I build.py
(cd dist && sha256sum --check SHA256SUMS)
python3 -I -m unittest discover -s tests -v
python3 -I tests/system_smoke.py
```
