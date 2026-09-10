import argparse
import fcntl
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path
import httpx
from .store import default_home


def runtime():
    home = default_home()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    return home


def client_info():
    home = runtime()
    info = json.loads((home / 'server.json').read_text())
    token = (home / 'access-token').read_text().strip()
    return info['url'], {'x-steward-token': token}


def ensure_server():
    home = runtime()
    with (home / 'launch.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            url, headers = client_info()
            if httpx.get(url + '/api/state', headers=headers, timeout=2, trust_env=False).status_code == 200:
                return url, headers
        except (OSError, ValueError, httpx.HTTPError):
            pass
        log = (home / 'server.log').open('a')
        os.chmod(home / 'server.log', 0o600)
        subprocess.Popen([sys.executable, '-m', 'steward.launch', 'serve'], cwd=str(Path(__file__).resolve().parent.parent), stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        log.close()
        for _ in range(80):
            time.sleep(.15)
            try:
                url, headers = client_info()
                if httpx.get(url + '/api/state', headers=headers, timeout=1, trust_env=False).status_code == 200:
                    return url, headers
            except (OSError, ValueError, httpx.HTTPError):
                pass
        raise RuntimeError('面板启动失败，请查看私有数据目录中的 server.log')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['serve', 'open', 'url', 'config'])
    args = parser.parse_args()
    if args.action == 'config':
        from .remote import Rclone
        os.execv(Rclone(runtime()).binary, Rclone(runtime()).command(['config']))
    if args.action == 'serve':
        import uvicorn
        from .api import create_app
        home = runtime()
        with (home / 'instance.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Bind once, then pass the same socket to uvicorn, avoiding port-selection races.
            sock = socket.socket()
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            preferred = 0
            try:
                from urllib.parse import urlparse
                preferred = urlparse(json.loads((home/'server.json').read_text())['url']).port or 0
            except (OSError,ValueError,KeyError):
                pass
            try:
                sock.bind(('127.0.0.1',preferred))
            except OSError:
                sock.bind(('127.0.0.1',0))
            sock.listen(128)
            port = sock.getsockname()[1]
            app = create_app()
            info = home / 'server.json'
            info.write_text(json.dumps(dict(pid=os.getpid(), url=f'http://127.0.0.1:{port}', started=time.time())))
            os.chmod(info, 0o600)
            uvicorn.Server(uvicorn.Config(app, access_log=False, log_level='warning')).run(sockets=[sock])
    else:
        url, headers = ensure_server()
        link = url + '/#access=' + headers['x-steward-token']
        if args.action == 'open':
            subprocess.run(['/usr/bin/open', link], check=True)
        else:
            print(link)


if __name__ == '__main__':
    main()
