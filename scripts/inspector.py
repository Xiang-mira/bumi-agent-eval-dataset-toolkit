"""Bumi Inspector. Local process, no network services except the loopback UI."""
import argparse
import json
import gzip
import os
from pathlib import Path
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from time import monotonic

from dataset_io import pairs
from inspector_work import META, ROOT, REPO, Work, unpack

PUBLIC = ROOT / 'inspector'
ASSETS = {'/': ('index.html', 'text/html'), '/styles.css': ('styles.css', 'text/css'),
          '/app.js': ('app.js', 'text/javascript'), '/logo.svg': ('logo.svg', 'image/svg+xml')}
DOWNLOADS = ('report', 'markdown', 'work', 'draft', 'formal', 'history', 'handoff')


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, port, repo=REPO):
        self.repo = Path(repo)
        self.guard = threading.Lock()
        self.sessions = {}
        self.token = secrets.token_urlsafe(28)
        super().__init__(('127.0.0.1', port), Handler)
        self.origin = 'http://127.0.0.1:' + str(self.server_port)

    def current(self, sid, allow_new):
        with self.guard:
            now = monotonic()
            if sid not in self.sessions:
                if not allow_new:
                    raise ValueError('工作区已过期，请刷新页面后重新导入副本')
                if len(self.sessions) >= 12:
                    stale = [k for k, v in self.sessions.items() if now - v[0] > 86400]
                    for k in stale:
                        del self.sessions[k]
                if len(self.sessions) >= 12:
                    raise ValueError('已达到本机工作区上限，请在原标签页使用或保存副本后重启')
                sid = secrets.token_hex(20)
                self.sessions[sid] = (now, Work(self.repo))
            obj = self.sessions[sid][1]
            self.sessions[sid] = (now, obj)
            return sid, obj


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def respond(self, status, body, mime='application/json', name=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
        self.send_response(status)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', mime + ('; charset=utf-8' if not name else ''))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; form-action 'none'; connect-src 'self'")
        if name:
            self.send_header('Content-Disposition', f'attachment; filename="{name}"')
        if not name and len(body) > 16000 and 'gzip' in self.headers.get('Accept-Encoding', ''):
            body = gzip.compress(body, compresslevel=2)
            self.send_header('Content-Encoding', 'gzip')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        return self.headers.get('Host') == self.server.origin[7:]

    def do_GET(self):
        target = urlsplit(self.path).path
        if not self.local() or target not in ASSETS:
            return self.respond(404, {'error': '找不到资源'})
        file, mime = ASSETS[target]
        body = (PUBLIC / file).read_bytes()
        if target == '/':
            body = body.replace(b'__SESSION_KEY__', self.server.token.encode())
        self.respond(200, body, mime)

    def do_POST(self):
        if (not self.local() or self.path != '/api' or
            self.headers.get('Origin', self.server.origin) != self.server.origin or
            not secrets.compare_digest(self.headers.get('X-Bumi', ''), self.server.token) or
                self.headers.get_content_type() != 'application/json'):
            return self.respond(403, {'error': '请从本机检测器打开此页'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 93 * 1024**2:
                return self.respond(413, {'error': '请求过大，请按完整会话分批导入'})
            self.connection.settimeout(40)
            data = json.loads(self.rfile.read(length).decode('utf8'), object_pairs_hook=pairs,
                              parse_constant=lambda x: (_ for _ in ()).throw(ValueError('存在非法数值')))
            action = data['action']
            sid, work = self.server.current(data.get('sid'), action == 'open')
            with work.lock:
                if action == 'open':
                    return self.respond(200, dict(sid=sid, meta=META, **work.snapshot()))
                if data.get('version') != work.version:
                    return self.respond(409, {'error': '副本已有更新，请刷新以获取最新版本'})
                if action in ('load', 'demo'):
                    if action == 'demo':
                        from inspector_work import example
                        work.load({'demo.json': json.dumps(example()).encode()}, demo=True)
                    else:
                        work.load(unpack(data['files']), data.get('sheet') or None)
                    result = work.snapshot()
                elif action in DOWNLOADS:
                    name, raw = work.attachment(data)
                    return self.respond(200, raw, 'application/octet-stream', name)
                else:
                    result = work.change(data)
            self.respond(200, result)
        except (ConnectionResetError, BrokenPipeError):
            return
        except Exception as exc:
            self.respond(400, {'error': str(exc)[:1400] or '操作失败，检查导入文件及运行环境'})


def main():
    p = argparse.ArgumentParser(description='布米 Agent 数据集检测器')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--repo', type=Path, default=REPO)
    p.add_argument('--no-browser', action='store_true')
    opt = p.parse_args()
    try:
        server = Server(opt.port, opt.repo)
    except OSError:
        if opt.port != 8765:
            raise
        server = Server(0, opt.repo)
    with server:
        print(server.origin + '/', flush=True)
        if not opt.no_browser:
            webbrowser.open(server.origin + '/')
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
