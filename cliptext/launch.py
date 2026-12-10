"""Open one loopback instance. Keep this Terminal window open while using it."""
import json
import signal
import socket
import threading
import urllib.error
import urllib.request
import webbrowser

import uvicorn

from .media import ROOT

PORT = 8766
URL = f'http://127.0.0.1:{PORT}'


def install_hangup_handler(server):
    signal.signal(signal.SIGHUP, server.handle_exit)


def existing_instance():
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'{URL}/api/config', timeout=2) as response:
            return json.load(response).get('app') == 'cliptext'
    except (urllib.error.URLError, ValueError, OSError):
        return False


def main():
    server_socket = socket.socket()
    try:
        server_socket.bind(('127.0.0.1', PORT))
    except OSError:
        server_socket.close()
        raise SystemExit(f'無法在 127.0.0.1:{PORT} 啟動片語。請確認連接埠未被占用。')
    print(f'片語已啟動：{URL}\n資料位置：{ROOT / "data"}\n使用時請保留本視窗。按 Control+C 可停止。', flush=True)
    from .app import create_app
    def open_when_ready():
        import time
        for _ in range(40):
            if existing_instance():
                webbrowser.open(URL)
                return
            time.sleep(0.25)
    threading.Thread(target=open_when_ready, daemon=True).start()
    config = uvicorn.Config(create_app(), host='127.0.0.1', port=PORT, log_level='warning')
    try:
        server = uvicorn.Server(config)
        install_hangup_handler(server)
        server.run(sockets=[server_socket])
    except KeyboardInterrupt:
        print('\n片語已停止。', flush=True)
    finally:
        server_socket.close()


if __name__ == '__main__':
    main()
