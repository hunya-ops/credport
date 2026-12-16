"""Short-lived local observation of a matching lookup, never an authorization signal."""
import os
from pathlib import Path
import socket
import sys
import time

import mcp_access
import profiles
from runtime import VERSION
import vault


def address(client, result):
    vault.private_path(profiles.BASE, directory=True)
    key = mcp_access.fingerprint([VERSION, client, result])[:24]
    return profiles.BASE / ('.check-' + key)


def notify(result):
    # Probes are not evidence of a second caller. Never send a target or identity.
    if os.environ.get('CREDPORT_PROBE'):
        return
    program = Path(sys.argv[0])
    if program == Path.home() / '.gemini/config/credport-mcp.pyz':
        client = 'antigravity'
    elif program == Path.home() / '.local/bin/credport':
        client = 'codex'
    else:
        return
    try:
        path = address(client, result)
        if path.is_socket():
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
                sender.setblocking(False)
                sender.sendto(b'1', str(path))
    except (OSError, vault.StorageError):
        pass  # Monitoring is optional and must never prevent a lookup.


class Observation:
    def __init__(self):
        self.listener = None

    def start(self, client, result):
        self.close()
        self.path = address(client, result)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            listener.setblocking(False)
            listener.bind(str(self.path))
        except OSError:
            listener.close()
            raise
        self.listener = listener
        self.deadline = time.monotonic() + 180

    def poll(self):
        if self.listener is None or time.monotonic() >= self.deadline:
            self.close()
            return 'expired'
        try:
            if self.listener.recv(2) == b'1':
                self.close()
                return 'observed'
        except BlockingIOError:
            pass
        return 'waiting'

    def close(self):
        if self.listener is not None:
            self.listener.close()
            self.listener = None
            if self.path.is_socket():
                self.path.unlink(missing_ok=True)
