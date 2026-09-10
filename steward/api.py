import hmac
import json
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from .engine import Engine


def public_plan(plan):
    # Resource forks and ACL sidecars are private recovery data, not dashboard payloads.
    p = {k:v for k,v in plan.items() if k != 'manifest'}
    p['rows'] = [{k:v for k,v in row.items() if k not in ('metadata','restore_metadata')} for row in plan['rows']]
    return p


def create_app(home=None, seed=True):
    engine = Engine(home, seed)
    token_path = engine.store.home / 'access-token'
    if not token_path.exists():
        token_path.write_text(secrets.token_urlsafe(32))
        os.chmod(token_path, 0o600)
    token = token_path.read_text().strip()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine, app.state.token = engine, token
    app.state.connection = {'state': 'idle'}
    web = Path(__file__).resolve().parent.parent / 'web'

    @app.middleware('http')
    async def guard(request, call_next):
        host = request.headers.get('host', '')
        if not re.fullmatch(r'(127\.0\.0\.1|localhost)(:\d+)?', host):
            return JSONResponse({'error': '仅允许本机访问'}, 403)
        origin = request.headers.get('origin')
        if origin and origin != 'http://' + host:
            return JSONResponse({'error': '拒绝跨站请求'}, 403)
        if request.url.path.startswith('/api/'):
            if not hmac.compare_digest(request.headers.get('x-steward-token', ''), token):
                return JSONResponse({'error': '请通过插件打开面板以取得本机访问授权'}, 401)
            if int(request.headers.get('content-length', '0')) > 2 * 1024**2:
                return JSONResponse({'error': '请求过大'}, 413)
        result = await call_next(request)
        result.headers['Cache-Control'] = 'no-store'
        result.headers['X-Content-Type-Options'] = 'nosniff'
        result.headers['Referrer-Policy'] = 'no-referrer'
        result.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return result

    @app.exception_handler(ValueError)
    @app.exception_handler(OSError)
    @app.exception_handler(KeyError)
    @app.exception_handler(TypeError)
    def error(request, exc):
        return JSONResponse({'error': str(exc)}, 400)

    @app.get('/')
    def index():
        return FileResponse(web / 'index.html')

    @app.get('/app.js')
    def js():
        return FileResponse(web / 'app.js', media_type='text/javascript')

    @app.get('/style.css')
    def css():
        return FileResponse(web / 'style.css', media_type='text/css')

    @app.get('/api/state')
    def state():
        return dict(version='0.1.0', storages=engine.storages(), scans=engine.store.all('scan'), scanning=list(engine.scanning),
                    plans=[public_plan(p) for p in engine.store.all('plan')[-50:][::-1]], rules=engine.store.all('rule'), connection=app.state.connection,
                    rclone=engine.cloud.available(), file_count=engine.store.count_files())

    @app.get('/api/files')
    def files(storage: str = '', q: str = '', limit: int = 200, offset: int = 0):
        return engine.files(storage, q, max(1, limit), max(0, offset))

    @app.get('/api/events')
    def events():
        return engine.store.events()

    @app.get('/api/remotes')
    def remotes():
        return engine.cloud.remotes()

    @app.get('/api/inspect/{fid}')
    def inspect(fid: str):
        return engine.inspect(fid)

    @app.post('/api/local')
    def local(data: dict):
        return engine.add_local(**data)

    @app.post('/api/remote')
    def remote(data: dict):
        return engine.add_remote(**data)

    @app.post('/api/scan/{sid}')
    def scan(sid: str):
        return engine.scan(sid)

    @app.post('/api/plan')
    def plan(data: dict):
        return public_plan(engine.plan(**data))

    @app.post('/api/suggest')
    def suggest(data: dict):
        return public_plan(engine.suggest(**data))

    @app.post('/api/approve/{pid}')
    def approve(pid: str, data: dict):
        return public_plan(engine.approve(pid, data['digest']))

    @app.post('/api/execute/{pid}')
    def execute(pid: str):
        return public_plan(engine.execute(pid))

    @app.post('/api/control/{pid}')
    def control(pid: str, data: dict):
        return engine.control(pid, data['action'])

    @app.post('/api/release/{pid}')
    def release(pid: str, data: dict):
        return public_plan(engine.release(pid, data['digest'], data['phrase']))

    @app.post('/api/restore/{pid}')
    def restore(pid: str):
        return public_plan(engine.restore(pid))

    @app.post('/api/protect/{fid}')
    def protect(fid: str, data: dict):
        return engine.protect(fid, **data)

    @app.post('/api/rule')
    def rule(data: dict):
        return engine.rule(**data)

    @app.post('/api/duplicates')
    def duplicates(data: dict):
        return engine.duplicates(data['file_ids'])

    @app.post('/api/connect/google')
    def connect(data: dict):
        if app.state.connection['state'] == 'authorizing':
            return app.state.connection
        if any(s['kind'] == 'remote' and s.get('remote') == 'google' for s in engine.store.all('storage')):
            raise ValueError('Google 账号已经绑定；切换账号请使用新的连接名称，以免改变既有归档目标')
        args = engine.cloud.google_auth_args(**data)
        # Let rclone open Google's authorization screen. Capture no credentials in logs or catalog.
        app.state.connection = {'state': 'authorizing', 'started': time.time()}
        def auth():
            try:
                engine.cloud.run(args, timeout=300)
                os.chmod(engine.cloud.config, 0o600)
                engine.cloud.listing(dict(remote='google', root=''))
                app.state.connection = {'state': 'configured', 'remote': 'google'}
            except Exception:
                app.state.connection = {'state': 'failed', 'error': '授权未完成或连接测试失败。请重试；已有账号可从高级连接设置接入。'}
        threading.Thread(target=auth, daemon=True).start()
        return app.state.connection

    @app.post('/api/connect/webdav')
    def webdav(data: dict):
        from urllib.parse import urlparse
        if app.state.connection['state'] == 'authorizing':
            raise ValueError('请先完成当前 Google 授权，再添加其他云盘')
        name = data['name']
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', name) or name in engine.cloud.remotes():
            raise ValueError('连接名称不合法或已存在')
        parsed = urlparse(data['url'])
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('请填写经过核实的 HTTPS WebDAV 服务地址')
        # Secrets go through stdin, not command-line arguments, catalog, or request logs.
        proc = subprocess.run(engine.cloud.command(['obscure', '-']), input=data['password'].encode(), capture_output=True, timeout=10)
        if proc.returncode:
            raise ValueError('凭据存储失败')
        import configparser
        conf = configparser.ConfigParser(interpolation=None)
        conf.read(engine.cloud.config)
        conf[name] = dict(type='webdav', url=data['url'], vendor='other', user=data['username'], **{'pass': proc.stdout.decode().strip()})
        fd = os.open(engine.cloud.config, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as out:
            conf.write(out)
        os.chmod(engine.cloud.config, 0o600)
        try:
            engine.cloud.listing(dict(remote=name, root=''))
        except ValueError:
            raise ValueError('配置已保存但连接测试失败；请通过高级配置修正地址或凭据')
        return {'state': 'configured', 'remote': name}

    return app
