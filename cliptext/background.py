"""Run one ClipText store with an optional, separate Tailscale ingress."""
import os
import socket
from contextlib import ExitStack
from pathlib import Path

import uvicorn

from .app import create_app

LOCAL_PORT = 8766
MOBILE_PORT = 8767


def main():
    jobs = Path(os.environ['CLIPTEXT_JOB_DIR'])
    if not jobs.is_absolute() or not jobs.is_dir():
        raise RuntimeError('ClipText job directory is missing; refusing to start with an empty database')
    host = os.environ.get('CLIPTEXT_MOBILE_HOST')
    owner = os.environ.get('CLIPTEXT_TAILSCALE_OWNER')
    if bool(host) != bool(owner):
        raise RuntimeError('ClipText mobile address and owner must both be configured')
    mobile = (MOBILE_PORT, host, owner) if host else None
    with ExitStack() as stack:
        listeners = []
        for port in (LOCAL_PORT, MOBILE_PORT) if mobile else (LOCAL_PORT,):
            listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(('127.0.0.1', port))
            listeners.append(listener)
        app = create_app(jobs, mobile=mobile)
        # Listener address, Host, and Serve identity are checked independently.
        config = uvicorn.Config(app, proxy_headers=False, log_level='warning')
        uvicorn.Server(config).run(sockets=listeners)


if __name__ == '__main__':
    main()
