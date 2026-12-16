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
ASSETS = {'/quality.js': ('quality.js','text/javascript'),'/': ('index.html', 'text/html'), '/styles.css': ('styles.css', 'text/css'),
          '/app.js': ('app.js', 'text/javascript'), '/logo.svg': ('logo.svg', 'image/svg+xml')}
DOWNLOADS = ('report', 'markdown', 'work', 'draft', 'formal', 'history', 'handoff')


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, port, repo=REPO, quality=None, native=False):
        self.quality=quality
        self.native=native
        self.running=set()
        self.auto_run=False
        self.default_job=None
        self.native_timeout=300
        self.repo = Path(repo)
        self.guard = threading.Lock()
        self.sessions = {}
        self.token = secrets.token_urlsafe(28)
        super().__init__(('127.0.0.1', port), Handler)
        self.origin = 'http://127.0.0.1:' + str(self.server_port)

    def start_job(self,k,revision):
        from dual import Engine, Native
        if not self.native or not self.quality:
            raise ValueError('未启用原生任务执行')
        with self.guard:
            if k in self.running:
                raise ValueError('正在执行，请勿重复提交')
            state=self.quality.get(k)
            f=state['frozen']
            if (state['version']!=revision or state['status'] not in ('pending','repair','paused')
                    or f.get('provider')!='native'):
                raise ValueError('请刷新检查原生任务状态')
            self.running.add(k)

        def resume():
            try:
                provider=Native(f['author'],f['reviewer'],self.native_timeout)
                Engine(self.quality,provider).run(k,expected_version=revision)
            except Exception as exc:
                print('原生任务暂停',type(exc).__name__,flush=True)
            finally:
                with self.guard:
                    self.running.discard(k)
        try:
            threading.Thread(target=resume,daemon=True).start()
        except Exception:
            with self.guard:
                self.running.discard(k)
            raise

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

    def quality_task(self,data):
        from dual import adjudicate, snapshot, protocol
        import review_queue
        store=self.server.quality
        if not store:
            return {'configured':False}
        op=data.get('op','show')
        k=data.get('job')
        if op=='show' and not k:
            jobs=store.list_jobs()
            k=self.server.default_job or (jobs[0]['id'] if jobs else None)
        if op=='poll':
            return dict(running=k in self.server.running,**store.poll(k))
        if op in ('decide','apply','edit','flag','download'):
            if not k or k in self.server.running:
                raise ValueError('请先选定批次并等待本次检查完成')
            if op=='download':
                return review_queue.download(store,k,data['revision'],data['kind'],self.server.repo)
            if op=='decide':
                result=adjudicate(store,k,data['revision'],data['key'],data['choice'],data['reason'])
            else:
                result=review_queue.mutate(store,k,data['revision'],op,keys=data.get('keys'),
                                           key=data.get('key'),turn=data.get('turn'),reason=data.get('reason'))
            if (self.server.native and (op!='decide' or self.server.auto_run)
                    and result['status'] in ('pending','repair') and result['frozen']['provider']=='native'):
                self.server.start_job(k,result['version'])
        elif op=='rule':
            rule=next((x for x in store.rules(False) if x['id']==data['rule']),None)
            if not rule or data['choice'] not in ('suspend','rollback'):
                raise ValueError('未找到可处理的规则')
            store.rule_save(rule,data['choice'],data['reason'],data['revision'])
        elif op=='resume':
            self.server.start_job(k,data['revision'])
        elif op!='show':
            raise ValueError('未知质量工作区操作')
        state=store.get(k) if k else None
        current=snapshot(store,k,state=state) if state else None
        if current:
            from dataset_io import PARENT
            current.update(protocolCurrent=state['frozen']['protocol']==protocol(),
                           protected=(state.get('doc') or {}).get('batch',{}).get('protect',[]),
                           columns=state.get('columns'),provider=state['frozen']['provider'],
                           platformReady=(self.server.repo/'.git').exists()
                                         and (self.server.repo/'src/agentDatasetV3.js').is_file())
            current['scope']={key:PARENT.get(row.get('task'),'未定场景') for key,row in current['rows'].items()}
            current['visible']=state.get('visible',{})
            current['rules']=[dict(id=r['id'],version=r['version']) for r in state['frozen']['rules']]
            current['protocol']=state['frozen']['protocol']
            current['isolated']=state.get('isolated',[])
            current['goals']={c['sample_id']:{key:c[key] for key in ('task_goal','preconditions','completion') if key in c}
                              for c in (state.get('doc') or {}).get('cases',[])}
        return dict(configured=True,jobs=store.list_jobs(),native=self.server.native,autoRun=self.server.auto_run,
                    running=k in self.server.running,current=current,
                    rules=store.rules(False),versions=store.all_versions(),tips=store.tips())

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
                if action=='quality':
                    result=self.quality_task(data)
                    if isinstance(result,tuple):
                        name,body=result
                        return self.respond(200,body,'application/zip',name)
                    return self.respond(200,result)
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
    p.add_argument('--quality-root',type=Path)
    p.add_argument('--project')
    p.add_argument('--allow-native-run',action='store_true')
    opt = p.parse_args()
    if bool(opt.quality_root)!=bool(opt.project):
        p.error('请同时指定 --quality-root 和 --project')
    from quality_store import Store
    quality=Store(opt.quality_root,opt.project) if opt.quality_root else None
    try:
        server = Server(opt.port, opt.repo, quality, opt.allow_native_run)
    except OSError:
        if opt.port != 8765:
            raise
        server = Server(0, opt.repo, quality, opt.allow_native_run)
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
