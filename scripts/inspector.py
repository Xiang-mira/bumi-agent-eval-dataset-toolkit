"""Bumi Inspector. Local process, no network services except the loopback UI."""
import argparse
import json
import gzip
import os
from pathlib import Path
import re
import secrets
import shutil
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from time import monotonic

from dataset_io import pairs
from inspector_work import META, ROOT, REPO, Work, unpack
from verify_export import BINARY, BINARY_REVISIONS, NODE_RUNNER, PINS, REVISION, SOURCES, platform_repo

PUBLIC = ROOT / 'inspector'
ASSETS = {'/quality.js': ('quality.js','text/javascript'),'/': ('index.html', 'text/html'), '/styles.css': ('styles.css', 'text/css'),
          '/app.js': ('app.js', 'text/javascript'), '/logo.svg': ('logo.svg', 'image/svg+xml')}
ASSETS['/insights.js'] = ('insights.js', 'text/javascript')
DOWNLOADS = ('gold', 'report', 'markdown', 'work', 'draft', 'formal', 'history', 'handoff', 'preload')


def platform_requirement(repo, revision):
    """Cheap, read-only prerequisites. Export still validates the pinned snapshot and payload."""
    selected = next((rev for rev in PINS if revision in (rev, rev[:7])), None)
    if not selected:
        return '当前平台版本不在离线校验支持范围内。'
    repo = platform_repo(repo, selected)
    if not repo.is_dir():
        return '请配置匹配版本的平台副本。'
    sources = SOURCES[:-1] + ((BINARY,) if selected in BINARY_REVISIONS else ())
    for name in sources:
        if not (repo / name).is_file():
            return f'平台副本缺少 {name}，请补齐后刷新。'
    service = repo / 'local-service'
    for name in ('agent_batch.py', 'agent_batch_checks.py', 'agent_judge.py', 'agent_checkpoint_judge.py'):
        if not (service / name).is_file():
            return f'平台副本缺少 local-service/{name}，请补齐后刷新。'
    if (repo / '.git').exists():
        if not shutil.which('git'):
            return '校验平台代码仓库需要 Git。'
    else:
        # An approved archive has no .git directory. Count only files used by verify_export.
        try:
            n = sum(f.is_file() for f in service.iterdir() if re.fullmatch(r'[a-zA-Z0-9_]+\.py', f.name))
        except OSError:
            return '无法读取平台副本的 local-service 目录。'
        if len(sources) + n != PINS[selected][0]:
            return '平台归档的 local-service 文件数量与指定版本不符，请核对后刷新。'
    if not NODE_RUNNER.is_file():
        return '检测器缺少 frontend_check.mjs，请检查安装。'
    if not shutil.which('node'):
        return '离线校验需要 Node.js 22 或以上版本。'
    return ''


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, port, repo=None, quality=None, native=False, *, view_only=False):
        self.quality=quality
        self.view_only=view_only
        self.native=native and not view_only
        self.running=set()
        self.auto_run=False
        self.default_job=None
        self.native_timeout=300
        self.repo = Path(repo) if repo else None
        self.guard = threading.Lock()
        self.sessions = {}
        self.token = secrets.token_urlsafe(28)
        super().__init__(('127.0.0.1', port), Handler)
        self.origin = 'http://127.0.0.1:' + str(self.server_port)

    def start_job(self,k,revision,*,retry=False):
        from dual import Engine, Native, protocol, runnable, retry_failed
        if self.view_only or not self.native or not self.quality:
            raise ValueError('未启用原生任务执行')
        with self.guard:
            if k in self.running:
                raise ValueError('正在执行，请勿重复提交')
            if retry:
                state=retry_failed(self.quality,k,revision,native_only=True)
                revision=state['version']
            else:
                state=self.quality.get(k)
            f=state['frozen']
            if (type(revision) is not int or state['version']!=revision or not runnable(state)
                    or f.get('provider')!='native'):
                raise ValueError('请刷新检查原生任务状态')
            if f.get('protocol')!=protocol():
                raise ValueError('请使用创建批次时的程序版本恢复任务')
            self.running.add(k)

        def resume():
            try:
                provider=Native(f['author'],f['reviewer'],f.get('timeout') or self.native_timeout)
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
        try:
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            # A refresh can cancel a static asset while it is in flight.
            self.close_connection = True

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
        import performance
        import review_queue
        from inspector_batch import batch_view
        store=self.server.quality
        if not store:
            return dict(configured=False,jobs=[],current=None,native=False,autoRun=False,running=False,viewOnly=self.server.view_only)
        op=data.get('op','show')
        if self.server.view_only and op not in ('show','poll','download'):
            raise ValueError('批次只读窗口仅支持查看与下载，不能运行任务、改稿、裁决或调整规则')
        k=data.get('job')
        if op=='show' and not k:
            jobs=store.list_jobs()
            k=self.server.default_job or (jobs[0]['id'] if jobs else None)
        if op in ('decide','apply','edit','flag','download','revise','rule','resume','retry-failed','sample-save') and type(data.get('revision')) is not int:
            raise ValueError('请选择当前有效版本')
        if op=='sample-report':
            return store.sample_report(k,data['id'])
        if op=='sample-save':
            if not k or k in self.server.running:
                raise ValueError('请等待本批次处理完成再保存')
            return store.save_sample(k,data['revision'],data.get('token'),data['request'],
                                     data['draft'],data.get('report'))
        if op=='poll':
            return dict(running=k in self.server.running,viewOnly=self.server.view_only,
                        **store.poll(k),performance=performance.summary(store,k))
        if op in ('decide','apply','edit','flag','download','revise'):
            if not k or k in self.server.running:
                raise ValueError('请先选定批次并等待本次检查完成')
            if op=='download':
                if data['kind']=='preload':
                    from inspector_work import preload_attachment
                    # Reuse the production checks, including review seals, without
                    # handing the restricted draft or answer key to the recipient.
                    from dual import deliver
                    from tempfile import TemporaryDirectory
                    with store.executing(k), TemporaryDirectory() as tmp:
                        state=store.get(k)
                        if data['revision']!=state['version']:
                            raise ValueError('预置记忆版本已改变，请刷新后重新下载')
                        deliver(store,k,Path(tmp)/'checked',verified=True)
                        attachment=preload_attachment(state['doc'])
                        if store.rules()!=state['frozen']['rules'] or store.get(k)['version']!=data['revision']:
                            raise ValueError('预置记忆或审核版本已改变，请刷新后重新下载')
                        return attachment
                if data['kind']=='initial':
                    import initial_report
                    state=store.get(k)
                    if type(data['revision']) is not int or data['revision']!=state['version']:
                        raise ValueError('任务已更新，请刷新后重新下载')
                    raw=initial_report.download(store,state)
                    return f"bumi-initial-v{state['initial_report']['version']}.zip",raw
                repo = self.server.repo
                if data['kind'] == 'formal':
                    revision = (store.get(k).get('doc') or {}).get('batch', {}).get('revision', REVISION)
                    repo = platform_repo(repo, revision)
                return review_queue.download(store,k,data['revision'],data['kind'],repo)
            if op=='revise':
                from dual import request_revision
                if not isinstance(data.get('keys'),list) or not data['keys']:
                    raise ValueError('请选择要修订的题号')
                result=request_revision(store,k,data['revision'],data['keys'])
            elif op=='decide':
                result=adjudicate(store,k,data['revision'],data['key'],data['choice'],data['reason'])
            else:
                result=review_queue.mutate(store,k,data['revision'],op,keys=data.get('keys'),
                                           key=data.get('key'),turn=data.get('turn'),reason=data.get('reason'),
                                           sample=data.get('sample'))
            if (self.server.native and (op!='decide' or self.server.auto_run)
                    and result['status'] in ('pending','repair') and result['frozen']['provider']=='native'):
                self.server.start_job(k,result['version'])
        elif op=='rule':
            # A stale tab from another project must fail before changing a rule.
            store.get(k)
            rule=next((x for x in store.rules(False) if x['id']==data['rule']),None)
            if not rule or data['choice'] not in ('suspend','rollback'):
                raise ValueError('未找到可处理的规则')
            store.rule_save(rule,data['choice'],data['reason'],data['revision'])
        elif op=='resume':
            self.server.start_job(k,data['revision'])
        elif op=='retry-failed':
            self.server.start_job(k,data['revision'],retry=True)
        elif op!='show':
            raise ValueError('未知质量工作区操作')
        state=store.get(k) if k else None
        current=snapshot(store,k,state=state) if state else None
        if current:
            from dataset_io import PARENT
            current.update(batch_view(state))
            if not self.server.view_only and state.get('doc'):
                current['samples']=store.samples(k,state['version'])
            if state.get('doc'):
                from dataset_insights import insights
                from delivery_bundle import measures
                overview=insights(state['doc'],state.get('issues',[]))
                overview['metrics']=measures(state['doc'],overview,state.get('review') or {})
                current['insights']=overview
            if self.server.view_only:
                current['editable']=False
            revision=(state.get('doc') or {}).get('batch',{}).get('revision', REVISION)
            platform_reason=platform_requirement(self.server.repo, revision)
            current.update(protocolCurrent=state['frozen']['protocol']==protocol(),
                           performance=performance.summary(store,k),adaptive=state['frozen'].get('adaptive',False),
                           report_first=state['frozen'].get('report_first',False),
                           timeout=state['frozen'].get('timeout'),
                           protected=(state.get('doc') or {}).get('batch',{}).get('protect',[]),
                           columns=state.get('columns'),provider=state['frozen']['provider'],
                           platformReady=not platform_reason,platformReason=platform_reason)
            current['scope']={key:PARENT.get(row.get('task'),'未定场景') for key,row in current['rows'].items()}
            current['visible']=state.get('visible',{})
            current['rules']=[dict(id=r['id'],version=r['version']) for r in state['frozen']['rules']]
            current['protocol']=state['frozen']['protocol']
            current['isolated']=state.get('isolated',[])
            current['goals']={c['sample_id']:{key:c[key] for key in ('task_goal','preconditions','completion') if key in c}
                              for c in (state.get('doc') or {}).get('cases',[])}
        return dict(configured=True,jobs=store.list_jobs(),native=self.server.native,autoRun=self.server.auto_run,
                    viewOnly=self.server.view_only,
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
                if type(data.get('version')) is not int or data['version'] != work.version:
                    return self.respond(409, {'error': '副本已有更新，请刷新以获取最新版本'})
                if action=='quality':
                    result=self.quality_task(data)
                    if isinstance(result,tuple):
                        name,body=result
                        return self.respond(200,body,'application/zip',name)
                    return self.respond(200,result)
                if action in ('load', 'demo'):
                    if action == 'demo':
                        work.load_demo()
                    else:
                        work.load(unpack(data['files']), data.get('sheet') or None)
                    result = work.snapshot()
                elif action in DOWNLOADS:
                    name, raw = work.attachment(data)
                    return self.respond(200, raw, 'application/octet-stream', name)
                else:
                    result = work.change(data)
            self.respond(200, result)
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            return
        except Exception as exc:
            self.respond(400, {'error': str(exc)[:1400] or '操作失败，检查导入文件及运行环境'})


def main():
    p = argparse.ArgumentParser(description='布米 Agent 数据集检测器')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--repo', type=Path)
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
