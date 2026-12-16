"""Optional discovery check using a local Hub language_server and a disposable home."""
import argparse
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import tempfile
import time


APP = Path(__file__).resolve().parents[1] / 'dist/credport'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('language_server', type=Path, help='本机 Antigravity Hub 的 language_server 路径')
    binary = parser.parse_args().language_server.resolve(strict=True)
    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp)
        gemini = home / '.gemini'
        env = dict(PATH='/usr/bin:/bin', HOME=temp, LANG='C.UTF-8', TMPDIR=temp,
                   XDG_CONFIG_HOME=str(home / '.config'), XDG_CACHE_HOME=str(home / '.cache'))
        subprocess.run([APP, 'agent', 'setup', 'antigravity'], env=env, cwd=home,
                       timeout=45, check=True, stdout=subprocess.DEVNULL)
        command = [binary, '--standalone', '--persistent_mode', '--disable_telemetry', '--subclient_type=hub',
                   '--override_ide_name=antigravity', '--override_user_agent_name=antigravity',
                   '--override_ide_version=' + binary.parent.name.partition('-')[0], '--workspace_id=credport-test',
                   '--gemini_dir=' + str(gemini), '--app_data_dir=antigravity',
                   '--api_server_url=http://127.0.0.1:1', '--cloud_code_endpoint=http://127.0.0.1:1',
                   '--csrf_token=' + secrets.token_hex(32)]
        server = subprocess.Popen(command, cwd=home, env=env, stdin=subprocess.DEVNULL, start_new_session=True,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            directory = gemini / 'antigravity/mcp/credport'
            for _ in range(100):
                if server.poll() is not None:
                    raise SystemExit('隔离 Hub 进程提前退出。')
                try:
                    tool = json.loads((directory / 'resolve_target.json').read_text())
                    guidance = (directory / 'instructions.md').read_text()
                except (FileNotFoundError, ValueError):
                    time.sleep(.2)
                    continue
                if 'resolve_target' in str(tool) and 'resolve_target' in guidance:
                    print('PASS  Hub discovered CredPort resolve_target and server instructions')
                    return
                time.sleep(.2)
            raise SystemExit('Hub 未在隔离目录中发现查询工具和服务说明。')
        finally:
            if server.poll() is None:
                os.killpg(server.pid, signal.SIGTERM)
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(server.pid, signal.SIGKILL)
                    server.wait()


if __name__ == '__main__':
    main()
