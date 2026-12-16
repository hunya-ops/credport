# CredPort

面向单个 Linux 用户的多账号凭据工具。按仓库、域名或配置名选择身份，在本机加密保存凭据，只在调用时解密。CLI 和按需启动的管理页打包在同一个文件中。

| 服务 | 选择依据 | 可用操作 |
| --- | --- | --- |
| GitHub | 完整仓库 URL，组织仓库另给 `--user` | 提交身份、SSH、gh、仓库 API |
| Cloudflare | 完整域名，优先最具体的域名标签 | 账户与 Zone API、向可信命令注入凭据 |
| GitLab.com | 配置名，绑定数字用户 ID 和项目 ID | 只读项目查询 |

三个服务均支持本地 `resolve` 和联网 `check`。匹配失败即停止。程序不切换全局账号，不创建常驻服务，不管理调用方的配置或权限。

## 快速开始

在 Linux 上使用 Python 3.13、systemd 256+ 的用户凭据功能和 OpenSSL 3。GitHub 另需 Git、gh 和 OpenSSH 客户端。安装不需要 pip、Node 服务或管理员身份。

从可信来源取得 `credport` 和 `SHA256SUMS`，在它们所在的目录运行以下命令。

```sh
sha256sum --check SHA256SUMS
chmod +x ./credport
./credport install
~/.local/bin/credport ui
```

已有 `.cpbak` 备份时，直接按[迁移和使用指南](USAGE-USER.md)校验、恢复，跳过手工建档。所有 Agent 以同一 Linux 用户调用已安装的 CLI，可直接引用[通用规则](USAGE-AI.md)。

## 数据边界

- 映射保存在 `~/.config/credport/profiles.json`，包含账号、域名和提交身份等元数据。密文单独保存在 `~/.config/credport/credentials/`。
- 密文绑定本机和用户。重装前应保存加密备份并核对所含凭据数量，单独复制映射或旧主机密文无法恢复凭据。
- 同一用户下能访问文件和系统解密接口的进程处在同一信任边界内。root 也能访问。调用授权、项目代码和子进程的可信性由操作者及运行环境负责。

## 从源码构建和测试

使用 Python 3.13.5 的项目虚拟环境。构建只读取明确列出的源码、服务定义与页面资源，生成 `dist/credport` 和 `dist/SHA256SUMS`。

```sh
.venv/bin/python3 -I build.py
(cd dist && sha256sum --check SHA256SUMS)
node --check web/app.js
.venv/bin/python3 -I -m unittest discover -s tests -v
.venv/bin/python3 -I tests/system_smoke.py
```

单元测试需要本机回环端口和临时 SSH Agent。系统测试使用临时 HOME 和虚构凭据，要求系统加解密可用。用 `tests/system_smoke.py --from-app /path/to/trusted-old-credport` 可让可信旧构建创建映射与加密备份，再由当前构建恢复并逐项比对。服务扩展见[开发说明](docs/provider-design.md)。
