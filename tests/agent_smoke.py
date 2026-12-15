"""Optional local Codex CLI integration. No model calls or user profile access."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile


APP = Path(__file__).resolve().parents[1] / 'dist' / 'credport'


def main():
    codex = shutil.which('codex')
    if not codex:
        raise SystemExit('需要支持 debug prompt-input 的 Codex CLI。')
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        root = home / '.codex'
        root.mkdir()
        path = '/usr/bin:/bin'
        if node := shutil.which('node'):
            path += ':' + str(Path(node).parent)
        env = {'PATH': path, 'HOME': tmp, 'CODEX_HOME': str(root), 'LANG': 'C.UTF-8'}

        def run(path, *args, cwd=home):
            result = subprocess.run([path, *args], env=env, cwd=cwd, capture_output=True, timeout=30)
            if result.returncode:
                raise SystemExit(f'{Path(path).name} {args[0]} failed ({result.returncode})')
            return result.stdout

        def verify(project, count):
            project.mkdir(exist_ok=True)
            data = run(codex, 'debug', 'prompt-input', '检查当前项目使用的仓库身份。', cwd=project)
            text = json.dumps(json.loads(data), ensure_ascii=False)
            if any(text.count(command) != count for command in
                   ('credport providers list --json', 'credport agent doctor --json', 'resolve_target')):
                raise SystemExit('Codex 新会话输入中的服务发现规则数量异常。')

        run(APP, 'install')
        tool = home / '.local/bin/credport'
        verify(home / 'first', 0)
        run(tool, 'agent', 'install', 'codex')
        verify(home / 'first', 1)
        run(tool, 'agent', 'install', 'codex')
        verify(home / 'second', 1)
        run(tool, 'agent', 'uninstall', 'codex')
        verify(home / 'second', 0)
        print('PASS  Codex prompt input before install, after install, across projects and after removal')


if __name__ == '__main__':
    main()
