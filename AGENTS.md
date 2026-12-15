# CredPort

- Python 3.13.5，使用项目内的 `.venv`。运行时只依赖标准库。页面资源随可执行文件打包，无需 Node 服务。
- 新增服务时，先定义映射结构和引用规则，维护 `src/providers.py` 的适配器、`src/profiles.py` 的校验和导入导出测试。界面从服务定义生成表单。
- 映射与密文分开保存。不得把用户配置、凭据、访问码或调试日志带进工作区和发行包。只用临时目录及虚构数据测试。
- 通过 `python3 build.py` 构建。运行 `python3 -I -m unittest discover -s tests -v` 和 `python3 -I tests/system_smoke.py`。改动页面后还需检查 `web/app.js` 语法。
