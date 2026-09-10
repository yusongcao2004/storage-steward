"""Use rclone for provider protocols, never destructive sync or shell interpolation."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from .local import relative


class Rclone:
    def __init__(self, home):
        self.home = Path(home)
        self.config = self.home / 'rclone.conf'
        self.binary = os.environ.get('STORAGE_STEWARD_RCLONE') or shutil.which('rclone') or str(Path.home() / 'Documents/Codex/StorageStewardRuntime/bin/rclone')

    def available(self):
        return Path(self.binary).is_file()

    def command(self, args):
        if not self.available():
            raise ValueError('rclone 尚未安装，请运行安装脚本')
        return [self.binary, '--config', str(self.config), '--contimeout', '15s', '--timeout', '60s', '--retries', '1', '--low-level-retries', '2', *args]

    def run(self, args, tick=lambda: None, timeout=1800):
        # Logs may contain provider details; never return raw stderr or tokens to UI/MCP.
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            p = subprocess.Popen(self.command(args), stdout=out, stderr=err)
            started = time.monotonic()
            try:
                while p.poll() is None:
                    tick()
                    if time.monotonic() - started > timeout:
                        raise ValueError('云端操作超时')
                    time.sleep(.1)
            except BaseException:
                p.terminate()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
                raise
            if p.returncode:
                raise ValueError(f'云端操作失败（rclone 退出码 {p.returncode}）；检查连接与权限后重试')
            out.seek(0)
            data = out.read(16 * 1024 * 1024 + 1)
            if len(data) > 16 * 1024 * 1024:
                raise ValueError('单次云端列表过大，请缩小目录范围')
            return data

    def remotes(self):
        if not self.available() or not self.config.exists():
            return []
        return [n[:-1] for n in self.run(['listremotes']).decode().splitlines() if n.endswith(':')]

    def google_auth_args(self, client_id='', client_secret='', allow_shared=False):
        """Keep credentials out of argv, and answer rclone's 2026 OAuth setup explicitly."""
        import configparser
        conf = configparser.ConfigParser(interpolation=None)
        conf.read(self.config)
        if conf.has_section('google') and conf.get('google', 'type', fallback='') != 'drive':
            raise ValueError('google 连接名称已被其他服务使用，请在高级配置中处理')
        client_id, client_secret = client_id.strip(), client_secret.strip()
        if client_id:
            if not re.fullmatch(r'[A-Za-z0-9_-]+\.apps\.googleusercontent\.com', client_id) or not client_secret or len(client_secret) > 512 or any(ord(c) < 32 for c in client_secret):
                raise ValueError('请填写有效的 Google 桌面应用 Client ID 和 Client Secret')
        elif client_secret:
            raise ValueError('Client Secret 必须与 Client ID 一起填写')
        own_id = client_id or conf.get('google', 'client_id', fallback='')
        if not own_id and allow_shared is not True:
            raise ValueError('请先配置个人 Google 授权客户端，或明确选择临时共用授权；共用客户端将在 2026 年停用')
        if not conf.has_section('google'):
            conf.add_section('google')
        conf['google']['type'] = 'drive'
        conf['google']['scope'] = 'drive'
        if client_id:
            conf['google']['client_id'] = client_id
            conf['google']['client_secret'] = client_secret
        fd, temp = tempfile.mkstemp(prefix='.rclone-', dir=self.home)
        try:
            with os.fdopen(fd, 'w') as out:
                conf.write(out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp, self.config)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return ['config', 'update', 'google', 'config_is_local=true', 'config_refresh_token=true',
                'config_change_team_drive=false', 'config_shared_client_id=' + ('false' if own_id else 'true'), '--no-output']

    def ref(self, storage, rel=''):
        name = storage['remote']
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,50}', name):
            raise ValueError('连接名称不合法')
        base = relative(storage.get('root', ''), True)
        part = relative(rel, True)
        return name + ':' + '/'.join(x for x in (base, part) if x)

    def usage(self, storage):
        try:
            d = json.loads(self.run(['about', self.ref(storage), '--json'], timeout=30))
            return {k: d.get(k) for k in ('total', 'used', 'free')}
        except ValueError:
            return dict(total=None, used=None, free=None)

    def listing(self, storage, rel='', recursive=False):
        args = ['lsjson', self.ref(storage, rel)]
        if recursive:
            args += ['--recursive', '--files-only', '--max-depth', '12']
        data = json.loads(self.run(args, timeout=120))
        paths = [f['Path'] for f in data]
        if len(paths) != len(set(paths)):
            raise ValueError('云盘含同路径重名项目，需先在原云盘消除歧义')
        return data

    def stat(self, storage, rel):
        d = json.loads(self.run(['lsjson', self.ref(storage, rel), '--stat'], timeout=30))
        if d.get('IsDir') or d.get('IsBucket'):
            raise ValueError('需要普通云端文件')
        return {k: d.get(k) for k in ('Size', 'ModTime', 'ID', 'MimeType')}

    def digest(self, storage, rel, tick=lambda: None):
        # rclone writes to a pipe; use a reader thread with bounded queue so cancellation is responsive.
        import queue
        import threading
        q = queue.Queue(maxsize=4)
        stopped = threading.Event()
        p = subprocess.Popen(self.command(['cat', self.ref(storage, rel)]), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        def reader():
            try:
                while not stopped.is_set():
                    b = p.stdout.read(1024 * 1024)
                    while not stopped.is_set():
                        try:
                            q.put(b, timeout=.1)
                            break
                        except queue.Full:
                            pass
                    if not b:
                        break
            finally:
                p.stdout.close()
        threading.Thread(target=reader, daemon=True).start()
        h = hashlib.sha256()
        try:
            while True:
                tick()
                try:
                    b = q.get(timeout=.2)
                except queue.Empty:
                    continue
                if not b:
                    break
                h.update(b)
            if p.wait(10):
                raise ValueError('云端内容读回失败')
            return h.hexdigest()
        finally:
            stopped.set()
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()

    def copy(self, src, dst, tick=lambda: None):
        self.run(['copyto', src, dst, '--immutable', '--ignore-existing'], tick)
