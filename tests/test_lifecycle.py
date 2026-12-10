import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from threading import Event

import pytest

from cliptext.media import MediaError, run


def test_download_is_stopped_while_unknown_size_grows(tmp_path):
    script = "import time,sys; f=open(sys.argv[1],'wb'); f.write(b'x'*4096); f.flush(); time.sleep(10)"
    start = time.monotonic()
    with pytest.raises(MediaError, match='500 MB'):
        run([sys.executable, '-c', script, str(tmp_path / 'source.mp4.part')], Event(), timeout=5, size_directory=tmp_path, max_bytes=1024)
    assert time.monotonic() - start < 4


def test_hangup_uses_graceful_server_exit(tmp_path):
    # Simulated server, real OS SIGHUP: handler must request cleanup rather than terminate.
    from cliptext.launch import install_hangup_handler
    class Server:
        should_exit = False
        force_exit = False
        def handle_exit(self, signum, frame):
            self.should_exit = True
    server = Server()
    previous = signal.getsignal(signal.SIGHUP)
    try:
        install_hangup_handler(server)
        os.kill(os.getpid(), signal.SIGHUP)
        assert server.should_exit is True
    finally:
        signal.signal(signal.SIGHUP, previous)


def test_downloader_blocks_private_destinations_before_connect():
    script = '''
import sys,socket
from cliptext.download import public_network_only
sys.addaudithook(public_network_only)
for address in [('127.0.0.1',9),('192.168.1.1',80),('::1',9)]:
    try:
        public_network_only('socket.connect',(None,address))
    except OSError as e:
        assert str(e)=='CLIPTEXT_NETWORK_BLOCKED'
    else:
        raise AssertionError('private destination permitted')
with socket.socket() as sock:
    try:
        sock.connect(('127.0.0.1',9))
    except OSError as e:
        assert str(e)=='CLIPTEXT_NETWORK_BLOCKED'
    else:
        raise AssertionError('socket reached loopback')
public_network_only('socket.connect',(None,('8.8.8.8',443)))
print('blocked before connect')
'''
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'blocked before connect'


def test_launcher_detects_existing_local_service_even_with_broken_proxy(monkeypatch):
    import json
    import threading
    import urllib.request
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from cliptext import launch

    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({'app':'cliptext'}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1',0), Health)
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    monkeypatch.setattr(launch,'URL',f'http://127.0.0.1:{server.server_port}')
    monkeypatch.setattr(urllib.request,'_opener',None)
    monkeypatch.setattr(urllib.request,'getproxies',lambda:{'http':'http://127.0.0.1:1'})
    monkeypatch.setattr(urllib.request,'proxy_bypass',lambda host:False)
    try:
        assert launch.existing_instance() is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
