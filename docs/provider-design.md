# 服务扩展

`src/providers.py` 的注册表是 CLI、管理页和备份共同使用的服务清单。每项定义服务 ID、字段、凭据类型、目标参数、操作及其权限提示。配置文件只能提供数据。

| 服务 | 映射结构 | 凭据引用 |
| --- | --- | --- |
| GitHub | 主机 → 用户 → SSH 别名、姓名和邮箱 | `github/<host>/<user>`、`ssh/<host>/<user>` |
| Cloudflare | 引用 → 账户 ID 和域名到 Zone ID 的映射 | `cloudflare/account/<account_id>/<用途>` |
| GitLab | 配置名 → 用户 ID 和项目 ID | `gitlab/gitlab.com/<profile>/<user_id>/<project_id>/token` |

1. 先确定身份边界、不可编辑的字段和唯一引用。引用决定密文文件名和备份键，已发布的引用规则必须保持稳定。
2. 单 Token 的只读 HTTPS 服务可在 `HTTP_HOSTS` 注册固定主机，并按 `src/services/gitlab.json` 增加定义。`http_service.py` 只向声明的主机发送 GET，核验身份再核验资源 ID，拒绝重定向和未声明字段输出。
3. 复杂协议使用内置 Python 适配器，登记到 `NATIVE`，实现校验、记录枚举、保存、删除、摘要、命令执行与显式联网核验。`resolve` 必须离线，目标或身份不符时停止。管理页从字段定义生成表单。
4. 用虚构数据覆盖发现、目标冲突、身份不符、导入导出、备份、权限与输出脱敏。运行 README 中的构建和测试，检查单文件清单。禁止从用户配置加载代码、命令模板或任意认证地址。
