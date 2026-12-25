"""One-time local configuration and one-command native authoring + quality review."""
import argparse
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser

import archived_versions
import batch_plan
import coverage_plan
import dual
import native_transport
import performance
from fast_checks import check_plan, profile_job
from dataset_io import read_json, save
from inspector import Server
from verify_export import configured_repo, platform_repo
from native_session import Native, Unavailable, catalog_page
from qa_contract import profile
from quality_store import Store, project_root

DEFAULT_AUTHOR = 'gpt-6.2-sol'
DEFAULT_REVIEWER = 'gpt-6.3-astra'

FORMAT = 'bumi-local-launch-v1'
_create_lock = threading.Lock()


def default_config():
    return Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')/'bumi-eval-dataset'/'launch.json'


def write_json(path, content):
    """Publish local settings and launcher coordination files in one rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staging = Path(temp.name)
    try:
        save(staging, content)
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def models():
    """Ask the Codex catalog only. No thread/start, no model turn, no provider fallback."""
    cli = shutil.which('codex')
    if not cli:
        raise Unavailable('未发现 Codex CLI。请安装、登录并确认 codex 在 PATH 中。')
    events = queue.Queue()
    with tempfile.TemporaryDirectory(prefix='bumi-catalog-') as workspace:
        env = {k: v for k, v in os.environ.items() if k.upper() not in
               ('OPENAI_API_KEY', 'CODEX_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_API_BASE',
                'CODEX_THREAD_ID', 'CODEX_SESSION_ID', 'CODEX_TOOL_CALL_ID', 'CODEX_APP_TOOLS_PIPE_PATH')
               and not k.startswith('BUMI_')}
        native_transport.apply(env)
        proc = subprocess.Popen([cli, 'app-server', '--stdio', '-c', 'model_provider="openai"'],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd=workspace, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

        def read():
            try:
                for line in proc.stdout:
                    events.put(json.loads(line))
            except (OSError, ValueError):
                pass
            finally:
                events.put(None)

        def send(method, index=None, **params):
            request = {'method': method, 'params': params}
            if index is not None:
                request['id'] = index
            proc.stdin.write((json.dumps(request)+'\n').encode())
            proc.stdin.flush()

        thread = threading.Thread(target=read, daemon=True)
        thread.start()
        try:
            send('initialize', 1, clientInfo={'name': 'bumi_catalog', 'version': '1.0.0'},
                 capabilities={'experimentalApi': True})
            until = time.monotonic()+30
            result, cursors = set(), set()
            while True:
                event = events.get(timeout=max(0, until-time.monotonic()))
                if not isinstance(event,dict) or 'error' in event:
                    raise Unavailable('无法读取原生型号，请检查 Codex CLI 登录和网络。')
                if event.get('id') == 1:
                    send('initialized')
                    send('model/list', 2, limit=100)
                elif event.get('id') == 2:
                    cursor = catalog_page(event.get('result'), result, cursors)
                    if not cursor:
                        return sorted(result)
                    send('model/list', 2, limit=100, cursor=cursor)
        except queue.Empty:
            raise Unavailable('读取原生型号超时，请检查 Codex CLI 登录和网络。') from None
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            thread.join(timeout=2)
            proc.stdout.close()


def configure(args):
    target = args.config
    if target.exists():
        existing = read_json(target)
        if not isinstance(existing, dict) or existing.get('format') != FORMAT:
            raise ValueError('此路径已有其他文件，请换用新的 --config 路径。')
    if not args.project.strip():
        raise ValueError('需要项目名。')
    Native(args.author, args.reviewer, args.timeout)
    if args.tool_contract:
        profile(read_json(args.tool_contract))
    if args.repo and not args.repo.is_dir():
        raise ValueError('--repo 应指向本机评测平台 Git 副本。只需工作稿时可省略。')
    settings = dict(format=FORMAT, root=str(args.root.expanduser().resolve()),
                    project=args.project.strip(), author=args.author, reviewer=args.reviewer,
                    repo=str(platform_repo(args.repo).resolve()), timeout=args.timeout,
                    repo_explicit=bool(args.repo or os.environ.get('BUMI_PLATFORM_REPO')),
                    tool_contract=str(args.tool_contract.resolve()) if args.tool_contract else None)
    write_json(target, settings)
    return dict(config=str(target), **settings)


@contextmanager
def creation_settings(args):
    """Scope CLI overrides to job creation. The runner reads the frozen settings."""
    settings = {}
    if args.workers is not None:
        settings['BUMI_WORKERS'] = str(args.workers)
    if getattr(args,'adaptive',False):
        settings['BUMI_ADAPTIVE'] = '1'
    previous = {name: os.environ.get(name) for name in settings}
    try:
        os.environ.update(settings)
        yield
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _quotas(args):
    pool=getattr(args,'task_pool',None)
    if pool and args.plan:
        raise ValueError('指定完整分组时请把每组的二级任务配额直接写进 --plan')
    quotas=read_json(args.quotas) if args.quotas else None
    if not (pool or args.plan or quotas) and re.search(
            r'(?:^|[，。；\s])(?:整批)?(?:要求|需|须)?覆盖[四4](?:个)?(?:一级)?场景[、及和与\s]*[九9](?:个)?(?:二级)?任务(?=[，。；\s]|$)',
            batch_plan._LITERAL.sub('',args.request)):
        pool=list(coverage_plan.PARENT)
    return coverage_plan.task_quotas(args.turns,quotas,pool)


def create(store, cfg, args):
    if not args.request.strip():
        raise ValueError('需要明确的建集需求。')
    provider = Native(cfg['author'], cfg['reviewer'], cfg['timeout'])
    contract = cfg.get('tool_contract')
    with _create_lock, creation_settings(args):
        state = dual.job(store, args.name or f"评测集 · {args.turns} 轮", provider,
                         mode='create', turns=args.turns, request=args.request, limit=args.limit,
                         report_first=not args.auto_repair,
                         auto_apply=not (args.auto_repair or args.report_only),
                         parts=read_json(args.plan) if args.plan else None,
                         quotas=_quotas(args),
                         tool_contract=read_json(contract) if contract else None)
    return state['id']


class ViewStore(Store):
    """Inspect an existing project without creating, upgrading or writing its database."""
    def __init__(self,root,project):
        self.path=project_root(root,project)
        self.db=self.path/'quality.sqlite3'
        if not self.db.is_file():
            raise ValueError('未找到已有项目，请核对本机配置和批次编号。')

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.db.resolve().as_uri()+'?mode=ro',uri=True,timeout=15)) as db:
            # Old databases may predate progress and timing. Missing telemetry
            # stays empty and only exists within this connection.
            tables={name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'perf' not in tables:
                db.execute('CREATE TEMP TABLE perf(job TEXT,kind TEXT,at REAL,data TEXT)')
            if 'progress' not in tables:
                db.execute('CREATE TEMP TABLE progress(job TEXT,stage TEXT,done INTEGER,total INTEGER)')
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            yield db


def service_lock(key, view):
    return ('inspector-view-' if view else 'inspector-') + key


def service_file(store, key, *, view=False):
    if not re.fullmatch('[0-9a-f]{32}', key):
        raise ValueError('批次编号不正确。')
    return store.path/'launch'/(key+('.view.json' if view else '.json'))


def active(store, key, *, view=False):
    # The kernel lock is authoritative. Never reopen a stale port after an unclean exit.
    marker = service_file(store, key, view=view)
    for attempt in range(6):
        try:
            with store.executing(service_lock(key,view)):
                return None
        except ValueError:
            try:
                info = read_json(marker)
                if info.get('job')!=key or bool(info.get('viewOnly'))!=view:
                    raise ValueError('检测器批次或查看模式不匹配。')
                return info
            except FileNotFoundError:
                # Startup publishes the marker after locking. Shutdown unlinks it before unlocking.
                if attempt == 5:
                    raise ValueError('本批检测器正在启动或停止，请稍后重试。') from None
                time.sleep(.04)


def signal(store, key, info, command):
    # The local control channel cannot address other processes or start arbitrary jobs.
    directory = service_file(store, key).parent
    token = info['instance']
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise ValueError('检测器实例记录已损坏。')
    request = directory/(token+'.'+command)
    request.touch()
    return request


def serve(cfg, key, port, ready, *, view=False):
    store = (ViewStore if view else Store)(cfg['root'], cfg['project'])
    marker = service_file(store, key, view=view)
    with store.executing(service_lock(key,view)):
        with Server(port, configured_repo(cfg), store, native=not view, view_only=view) as host:
            host.default_job = key
            host.auto_run = not view
            host.native_timeout = cfg['timeout']
            host.timeout = .3
            instance = uuid.uuid4().hex
            stop = marker.with_name(instance+'.stop')
            resume = marker.with_name(instance+'.resume')
            info = dict(job=key, pid=os.getpid(), instance=instance, url=host.origin+'/?job='+key,viewOnly=view)

            def start():
                state = store.get(key)
                if state['frozen'].get('provider') != 'native':
                    raise ValueError('本入口只支持原生作业。')
                if dual.runnable(state) and key not in host.running:
                    host.start_job(key, state['version'])

            try:
                if view:
                    store.history(key)
                else:
                    start()
                write_json(marker, info)
                ready(info)
                while True:
                    host.handle_request()
                    if stop.exists() and not host.running:
                        break
                    if not view and resume.exists():
                        resume.unlink(missing_ok=True)
                        try:
                            start()
                        except ValueError:
                            # Another tab may just have changed the revision. Do not replay.
                            pass
            except KeyboardInterrupt:
                pass
            finally:
                marker.unlink(missing_ok=True)
                stop.unlink(missing_ok=True)
                resume.unlink(missing_ok=True)


def background(cfg, key, port, *, view=False):
    """Start a detached inspector; pass only local project settings and job identity."""
    with tempfile.TemporaryDirectory(prefix='bumi-start-') as directory:
        answer = Path(directory)/'ready.json'
        kwargs = (dict(creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
                  if os.name == 'nt' else dict(start_new_session=True))
        proc = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), '_serve'],
                                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        with proc.stdin:
            proc.stdin.write(json.dumps([cfg, key, port, str(answer), view]).encode())
        until = time.monotonic()+20
        while time.monotonic() < until:
            if answer.is_file():
                data = read_json(answer)
                if 'error' in data:
                    raise ValueError(data['error'])
                return data
            if proc.poll() is not None:
                action = 'view' if view else 'resume'
                raise ValueError(f'检测器进程已退出，请使用 {action} 任务编号 --foreground 诊断。')
            time.sleep(.1)
        if view:
            raise ValueError('只读检测器启动未确认，请用 view 重新查看。')
        raise ValueError('检测器启动未确认，保留批次。请用 resume 恢复，避免重复建集。')


def show(info, no_browser=False):
    if not re.fullmatch(r'http://127\.0\.0\.1:[0-9]+/\?job='+info['job'], info['url']):
        raise ValueError('本机检测器地址无效。')
    result = {k: info[k] for k in ('job','pid','url')}
    if info.get('viewOnly'):
        result.update(viewOnly=True,model_requests_sent=0)
    if not no_browser:
        try:
            opened = webbrowser.open(info['url'])
        except (webbrowser.Error, OSError):
            opened = False
        if not opened:
            result['notice'] = '浏览器未自动打开，请访问上面的本机地址。'
    print(json.dumps(result, ensure_ascii=False), flush=True)


def run_archived(args, state):
    """Use only the original launcher for a pinned mutating operation."""
    saved = archived_versions.launcher(default_config().parent/'versions', state['frozen']['protocol'])
    if args.cmd == 'revise' and not state['frozen'].get('report_first'):
        raise ValueError('此批次未启用首审后按需修订，请用原版程序查看待办')
    command = [sys.executable, '-B', '-X', 'utf8', str(saved), '--config', str(args.config),
               args.cmd, args.job, '--port', str(args.port)]
    if args.no_browser:
        command.append('--no-browser')
    if args.foreground:
        command.append('--foreground')
    if args.cmd == 'revise':
        command.extend(['--revision', str(args.revision)])
        command.extend(['--all'] if args.all else ['--keys', *args.keys])
    if subprocess.call(command):
        raise ValueError('原版操作失败，已保留批次')


def run(args):
    if args.cmd == 'check-plan':
        parts = read_json(args.plan) if args.plan else None
        quotas = _quotas(args)
        with _create_lock, creation_settings(args):
            width = performance.settings(Native(DEFAULT_AUTHOR, DEFAULT_REVIEWER))['author_workers']
        history = {}
        if parts is None and dual.session_plan.scenes_for(args.turns,quotas) and args.config.is_file():
            cfg = read_json(args.config)
            if (isinstance(cfg,dict) and cfg.get('format')==FORMAT and
                    (project_root(cfg['root'],cfg['project'])/'quality.sqlite3').is_file()):
                history = dual.topic_history.snapshot(ViewStore(cfg['root'],cfg['project']),'production')
        plan = batch_plan.plan(args.turns, args.limit, parts, workers=width, quotas=quotas,
                               request=args.request,offset=history.get('offset',0))
        if args.config.is_file():
            settings=read_json(args.config)
            if isinstance(settings,dict) and settings.get('format')==FORMAT and settings.get('tool_contract'):
                batch_plan.include_actions(plan,args.request,profile(read_json(settings['tool_contract'])),explicit_parts=parts)
        check_plan(plan, args.turns, quotas, request=args.request, limit=args.limit, workers=width)
        return dict(valid=True, turns=args.turns, author_workers=width, plan=plan,quotas=quotas,
                    coverage=coverage_plan.preview(plan,quotas,environment=batch_plan.shared_context(plan,args.request,None)), model_requests_sent=0,
                    history_batches=history.get('batches',0))
    if args.cmd == 'models':
        return dict(models=models())
    if args.cmd == 'setup':
        return configure(args)
    if not args.config.is_file():
        raise ValueError('还未配置，请先运行 launch.py setup --root 工作目录 --project 项目名。')
    cfg = read_json(args.config)
    if not isinstance(cfg, dict) or cfg.get('format') != FORMAT:
        raise ValueError('配置文件格式不正确，请重新 setup。')
    view = args.cmd == 'view' or (args.cmd == 'stop' and args.view)
    # Inspect the original project before any schema migration or job change.
    project = (cfg['root'], cfg['project'])
    if args.cmd == 'list' and not (project_root(*project)/'quality.sqlite3').is_file():
        return []
    if args.cmd in ('resume','revise','retry-failed'):
        source = ViewStore(*project)
        source.history(args.job)
        original = source.get(args.job)
        if original['frozen']['protocol'] != dual.protocol():
            if args.cmd=='retry-failed':
                raise ValueError('旧批次协议不同，保留原记录。请按原始需求在当前版本新建批次。')
            return run_archived(args, original)
    read_only = view or args.cmd in ('list','profile','report','stop')
    store = (ViewStore if read_only else Store)(*project)
    if args.cmd == 'list':
        return store.list_jobs()
    if args.cmd == 'profile':
        report = profile_job(store, args.job)
        state = store.get(args.job)
        report.update(version=state['version'], initial_report=state.get('initial_report'),
                      eligible=state.get('eligible', []) if state['status']=='reviewed' else [])
        report['performance'] = performance.summary(store, args.job)
        if args.requests:
            report['requests'] = [row for row in performance.records(store, args.job) if row['kind']=='request']
        return report
    if args.cmd == 'report':
        import initial_report
        if args.out.suffix.lower() != '.zip':
            raise ValueError('请用 --out 指定新的 .zip 文件')
        state = store.get(args.job)
        archive = initial_report.download(store, state)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open('xb') as target:
            target.write(archive)
        return dict(job=args.job, path=str(args.out), initial_report=state['initial_report'], model_requests_sent=0)
    key = create(store, cfg, args) if args.cmd == 'create' else args.job
    if args.cmd=='retry-failed':
        dual.retry_failed(store,key,args.revision,native_only=True)
    if args.cmd == 'revise':
        current_state = store.get(key)
        keys = current_state.get('eligible', []) if args.all else args.keys
        if not keys:
            raise ValueError('没有可请求修订的题目')
        dual.request_revision(store, key, args.revision, keys)
    try:
        state = store.get(key)
        current = active(store, key, view=view)
        if args.cmd == 'stop':
            if current:
                signal(store, key, current, 'stop')
            return dict(job=key, status='空闲后停服' if current else '未运行')
        if current:
            if not view and dual.runnable(state):
                signal(store, key, current, 'resume')
            show(current, args.no_browser)
        elif args.foreground:
            serve(cfg, key, args.port, lambda data: show(data, args.no_browser),view=view)
        else:
            show(background(cfg, key, args.port,view=view), args.no_browser)
    except (OSError, ValueError, Unavailable, sqlite3.Error) as error:
        if view:
            raise ValueError(f'{error} 请核对只读检测器配置和批次编号。') from error
        raise ValueError(f'{error} 可用 resume {key} 恢复。') from error


def parse(argv=None):
    parser = argparse.ArgumentParser(description='一次配置，原生建集与自动质检，打开本机检测器。')
    parser.add_argument('--config', type=Path, default=default_config(), help='本机项目配置路径')
    commands = parser.add_subparsers(dest='cmd', required=True)
    commands.add_parser('models', help='仅查询 Codex 原生型号，不提交题目')
    check = commands.add_parser('check-plan', help='本地预检分组、配额和明确声明的工具')
    check.add_argument('--turns', type=int, required=True)
    check.add_argument('--plan', type=Path)
    check.add_argument('--quotas', type=Path)
    check.add_argument('--task-pool', nargs='+', choices=list(coverage_plan.PARENT), help='须覆盖的二级任务，不授予权限')
    check.add_argument('--request', default='', help='与 create 使用同一份原始要求')
    check.add_argument('--limit', type=int, default=10, choices=range(1,33))
    check.add_argument('--workers', type=int, choices=range(1,9), help='与 create 使用同一并发上限')
    report = commands.add_parser('profile', help='只读统计题量、调用、并发与耗时')
    report.add_argument('job')
    report.add_argument('--requests', action='store_true', help='附加已结束的逐请求计时，包含失败和缓存命中')
    initial = commands.add_parser('report', help='只读下载首次原稿和质检报告，不发起模型请求')
    initial.add_argument('job')
    initial.add_argument('--out', type=Path, required=True, help='新的 ZIP 文件路径')
    setup = commands.add_parser('setup', help='保存项目、原生型号及环境配置')
    setup.add_argument('--root', type=Path, required=True)
    setup.add_argument('--project', required=True)
    setup.add_argument('--author', default=DEFAULT_AUTHOR)
    setup.add_argument('--reviewer', default=DEFAULT_REVIEWER)
    setup.add_argument('--timeout', type=int, default=900)
    setup.add_argument('--repo', type=Path, help='可选的评测平台 Git 副本')
    setup.add_argument('--tool-contract', type=Path)
    commands.add_parser('list', help='列出已保存的批次')
    for cmd, title in [('create','一键建集、质检并打开检测器'), ('resume','恢复批次并打开检测器'),
                       ('retry-failed','仅重新生成退回的出题组，合并后整批质检'),
                       ('view','用当前检测器只读查看已有批次，不启动或恢复模型任务'),
                       ('revise','按题号请求修订或重建考点，准备预览后等待确认')]:
        p = commands.add_parser(cmd, help=title)
        p.add_argument('--port', type=int, default=0, help='默认自动分配本机端口')
        p.add_argument('--no-browser', action='store_true')
        p.add_argument('--foreground', action='store_true', help='前台运行，Ctrl+C 结束')
        if cmd == 'create':
            p.add_argument('--name')
            p.add_argument('--turns', type=int, required=True)
            p.add_argument('--request', required=True)
            p.add_argument('--limit', type=int, default=10)
            p.add_argument('--workers', type=int, choices=range(1, 9),
                           help='本批次出题和质检共享的并发上限，默认 8 路')
            p.add_argument('--adaptive', action='store_true',
                           help='允许在本批次的并发上限内动态调整，默认关闭')
            mode = p.add_mutually_exclusive_group()
            mode.add_argument('--preview-only', '--auto-repair', dest='auto_repair', action='store_true',
                              help='仅准备预览，等待用户应用。--auto-repair 为旧版同义参数')
            mode.add_argument('--report-only', action='store_true', help='首审后停止，按需请求修订')
            p.add_argument('--plan', type=Path)
            p.add_argument('--quotas', type=Path)
            p.add_argument('--task-pool', nargs='+', choices=list(coverage_plan.PARENT), help='须覆盖的二级任务，不授予权限')
        else:
            p.add_argument('job')
            if cmd in ('revise','retry-failed'):
                p.add_argument('--revision', type=int, required=True, help='list 返回的当前任务版本')
            if cmd == 'revise':
                choice = p.add_mutually_exclusive_group(required=True)
                choice.add_argument('--keys', nargs='+', help='需要修订的题号')
                choice.add_argument('--all', action='store_true', help='全部可修订的题目')
    stop = commands.add_parser('stop', help='待本批检测器空闲后停服')
    stop.add_argument('job')
    stop.add_argument('--view', action='store_true', help='只关闭本批次的只读查看服务')
    args = parser.parse_args(argv)
    args.config = args.config.expanduser().resolve()
    if not 0 <= getattr(args, 'port', 0) <= 65535:
        parser.error('端口应为 0 到 65535')
    return args


if __name__ == '__main__':
    if sys.argv[1:] == ['_serve']:
        # Read settings once, then release the launcher pipe. Native workers open their
        # own stdio streams and can finish or resume after the calling terminal exits.
        settings, job_id, listen_port, reply_path, view = json.loads(sys.stdin.buffer.read())
        sys.stdin.close()
        try:
            serve(settings, job_id, listen_port, lambda info: write_json(Path(reply_path), info),view=view)
        except Exception as exc:
            write_json(Path(reply_path), {'error': str(exc)})
            raise SystemExit(1) from None
    else:
        try:
            output = run(parse())
            if output is not None:
                print(json.dumps(output, ensure_ascii=False))
        except (OSError, ValueError, KeyError, TypeError, Unavailable) as exc:
            sys.exit(f'启动失败，{exc}')
