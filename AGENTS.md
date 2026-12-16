# CredPort

- Python 3.13，运行时只依赖标准库，通过 `python3 -I build.py` 打包为单个可执行 zipapp `dist/credport`，支持 Linux 与 macOS。
- 核心模块位于 `src/`：`__main__.py`、`store.py`、`ssh.py`、`github.py`、`cloudflare.py`。
- 保持单人防串号路由定位，不要把真实用户配置、私钥、Token 或调试日志带进工作区和发行包；测试一律使用临时 `HOME` 和虚构数据。
- CLI 命令、参数、路由规则或安全边界变更时，同步更新 `README.md`、`USAGE-USER.md`、`USAGE-AI.md`。
- 验证命令：`python3 -I build.py`、`(cd dist && sha256sum --check SHA256SUMS)`（macOS 用 `(cd dist && shasum -a 256 -c SHA256SUMS)`）、`python3 -I -m unittest discover -s tests -v`、`python3 -I tests/system_smoke.py`。
