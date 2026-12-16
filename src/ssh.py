"""Ephemeral single-key ssh-agent per Git SSH operation."""
from contextlib import contextmanager
from pathlib import Path
import subprocess
import tempfile
import time

import store


@contextmanager
def single_key_agent(key_bytes):
    with tempfile.TemporaryDirectory(prefix='credport-', dir='/tmp') as tmp:
        tmp_dir = Path(tmp).resolve()
        sock = tmp_dir / 'agent.sock'
        pub = tmp_dir / 'identity.pub'
        env = store.clean_env()
        env.update(SSH_AUTH_SOCK=str(sock), SSH_ASKPASS_REQUIRE='never')
        proc = subprocess.Popen(['/usr/bin/ssh-agent', '-D', '-t', '1h', '-a', str(sock)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=env)
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise store.CredPortError('无法启动临时 SSH Agent。')
                if sock.is_socket():
                    break
                time.sleep(0.05)
            else:
                raise store.CredPortError('临时 SSH Agent 启动超时。')
            add = subprocess.run(['/usr/bin/ssh-add', '-'], input=key_bytes, env=env,
                                 capture_output=True, timeout=15)
            if add.returncode:
                raise store.CredPortError('无法加载 SSH 私钥，请提供无口令的私钥内容。')
            listing = subprocess.run(['/usr/bin/ssh-add', '-L'], env=env, capture_output=True, timeout=5)
            fields = listing.stdout.split()
            if listing.returncode or len(listing.stdout.splitlines()) != 1 or len(fields) < 2:
                raise store.CredPortError('无法确认临时 Agent 中的唯一 SSH 公钥。')
            pub.write_bytes(b' '.join(fields[:2]) + b'\n')
            yield sock, pub
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def validate_ssh_key(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 65536:
        raise store.CredPortError('SSH 私钥必须为 1 到 65536 字节。')
    if not raw.endswith(b'\n'):
        raw += b'\n'
    with single_key_agent(raw):
        pass
    return raw


@contextmanager
def mapped_ssh(host, key_bytes):
    with single_key_agent(key_bytes) as (sock, pub):
        yield ['/usr/bin/ssh', '-F', '/dev/null', '-o', f'HostName={host}',
               '-o', f'IdentityAgent={sock}', '-i', str(pub), '-o', 'IdentitiesOnly=yes',
               '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no',
               '-o', 'ConnectTimeout=10', '-o', 'ConnectionAttempts=1']
