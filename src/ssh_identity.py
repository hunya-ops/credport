"""One temporary, single-key agent per Git SSH operation."""
from contextlib import contextmanager
from pathlib import Path
import subprocess
import tempfile
import time

from runtime import ConfigError, clean_environment
from vault import read_secret


@contextmanager
def identity(key):
    # No filenames from the SSH key, no inherited agent and no passphrase prompt.
    with tempfile.TemporaryDirectory(prefix='credport-', dir='/tmp') as directory:
        socket = Path(directory) / 'agent.sock'
        public = Path(directory) / 'identity.pub'
        env = clean_environment()
        env.update(SSH_AUTH_SOCK=str(socket), SSH_ASKPASS_REQUIRE='never')
        proc = subprocess.Popen(['/usr/bin/ssh-agent', '-D', '-t', '1h', '-a', str(socket)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=env)
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise ConfigError('无法启动临时 SSH Agent。')
                if socket.is_socket():
                    break
                time.sleep(0.05)
            else:
                raise ConfigError('临时 SSH Agent 启动超时。')
            add = subprocess.run(['/usr/bin/ssh-add', '-'], input=key, env=env,
                                 capture_output=True, timeout=15)
            if add.returncode:
                raise ConfigError('无法加载 SSH 私钥。请通过可信管道提供无口令的私钥内容。')
            listing = subprocess.run(['/usr/bin/ssh-add', '-L'], env=env, capture_output=True, timeout=5)
            fields = listing.stdout.split()
            if listing.returncode or len(listing.stdout.splitlines()) != 1 or len(fields) < 2:
                raise ConfigError('无法确认临时 Agent 中的唯一 SSH 公钥。')
            public.write_bytes(b' '.join(fields[:2]) + b'\n')
            yield socket, public
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


@contextmanager
def mapped_ssh(profile):
    reference = f"ssh/{profile['host']}/{profile['user']}"
    with identity(read_secret(reference)) as (socket, public):
        yield ['/usr/bin/ssh', '-F', '/dev/null', '-o', 'HostName=' + profile['host'],
               '-o', 'IdentityAgent=' + str(socket), '-i', str(public), '-o', 'IdentitiesOnly=yes',
               '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no',
               '-o', 'ConnectTimeout=10', '-o', 'ConnectionAttempts=1']
