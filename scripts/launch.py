"""One-time local configuration and one-command native authoring + quality review."""
import argparse
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser

import dual
from fast_checks import check_plan, profile_job
from dataset_io import read_json, save
from inspector import REPO, Server
from native_session import Native, Unavailable
from qa_contract import profile
from quality_store import Store

DEFAULT_AUTHOR = 'gpt-6.2-sol'
DEFAULT_REVIEWER = 'gpt-6.3-astra'
RUNNABLE = ('pending', 'repair', 'paused')
FORMAT = 'bumi-local-launch-v1'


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
               ('OPENAI_API_KEY', 'CODEX_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_API_BASE')}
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
            result = set()
            while True:
                event = events.get(timeout=max(0, until-time.monotonic()))
                if event is None or 'error' in event:
                    raise Unavailable('无法读取原生型号，请检查 Codex CLI 登录和网络。')
                if event.get('id') == 1:
                    send('initialized')
                    send('model/list', 2, limit=100)
                elif event.get('id') == 2:
                    data = event['result']
                    result.update(x['model'] for x in data['data'])
                    if not data.get('nextCursor'):
                        return sorted(result)
                    send('model/list', 2, limit=100, cursor=data['nextCursor'])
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
                    repo=str((args.repo or REPO).expanduser().resolve()), timeout=args.timeout,
                    tool_contract=str(args.tool_contract.resolve()) if args.tool_contract else None)
    write_json(target, settings)
    return dict(config=str(target), **settings)


def create(store, cfg, args):
    if not args.request.strip():
        raise ValueError('需要明确的建集需求。')
    provider = Native(cfg['author'], cfg['reviewer'], cfg['timeout'])
    contract = cfg.get('tool_contract')
    state = dual.job(store, args.name or f"评测集 · {args.turns} 轮", provider,
                     mode='create', turns=args.turns, request=args.request, limit=args.limit,
                     parts=read_json(args.plan) if args.plan else None,
                     quotas=read_json(args.quotas) if args.quotas else None,
                     tool_contract=read_json(contract) if contract else None)
    return state['id']


def service_file(store, key):
    if not re.fullmatch('[0-9a-f]{32}', key):
        raise ValueError('批次编号不正确。')
    return store.path/'launch'/(key+'.json')


def active(store, key):
    # The kernel lock is authoritative. Never reopen a stale port after an unclean exit.
    marker = service_file(store, key)
    try:
        with store.executing('inspector-'+key):
            return None
    except ValueError:
        if not marker.is_file():
            raise ValueError('本批检测器正在启动，请稍后重试。') from None
        return read_json(marker)


def signal(store, key, info, command):
    # The local control channel cannot address other processes or start arbitrary jobs.
    directory = service_file(store, key).parent
    token = info['instance']
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise ValueError('检测器实例记录已损坏。')
    request = directory/(token+'.'+command)
    request.touch()
    return request


def serve(cfg, key, port, ready):
    store = Store(cfg['root'], cfg['project'])
    marker = service_file(store, key)
    with store.executing('inspector-'+key):
        with Server(port, Path(cfg['repo']), store, True) as host:
            host.default_job = key
            host.auto_run = True
            host.native_timeout = cfg['timeout']
            host.timeout = .3
            instance = uuid.uuid4().hex
            stop = marker.with_name(instance+'.stop')
            resume = marker.with_name(instance+'.resume')
            info = dict(job=key, pid=os.getpid(), instance=instance, url=host.origin+'/?job='+key)

            def start():
                state = store.get(key)
                if state['frozen'].get('provider') != 'native':
                    raise ValueError('本入口只支持原生作业。')
                if state['status'] in RUNNABLE and key not in host.running:
                    host.start_job(key, state['version'])

            try:
                start()
                write_json(marker, info)
                ready(info)
                while True:
                    host.handle_request()
                    if stop.exists() and not host.running:
                        break
                    if resume.exists():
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


def background(cfg, key, port):
    """Start a detached inspector; pass only local project settings and job identity."""
    with tempfile.TemporaryDirectory(prefix='bumi-start-') as directory:
        answer = Path(directory)/'ready.json'
        kwargs = (dict(creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
                  if os.name == 'nt' else dict(start_new_session=True))
        proc = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), '_serve'],
                                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        with proc.stdin:
            proc.stdin.write(json.dumps([cfg, key, port, str(answer)]).encode())
        until = time.monotonic()+20
        while time.monotonic() < until:
            if answer.is_file():
                data = read_json(answer)
                if 'error' in data:
                    raise ValueError(data['error'])
                return data
            if proc.poll() is not None:
                raise ValueError('检测器进程已退出，请使用 resume 任务编号 --foreground 诊断。')
            time.sleep(.1)
        raise ValueError('检测器启动未确认，保留批次。请用 resume 恢复，避免重复建集。')


def show(info, no_browser=False):
    if not re.fullmatch(r'http://127\.0\.0\.1:[0-9]+/\?job='+info['job'], info['url']):
        raise ValueError('本机检测器地址无效。')
    result = {k: info[k] for k in ('job','pid','url')}
    if not no_browser:
        try:
            opened = webbrowser.open(info['url'])
        except (webbrowser.Error, OSError):
            opened = False
        if not opened:
            result['notice'] = '浏览器未自动打开，请访问上面的本机地址。'
    print(json.dumps(result, ensure_ascii=False), flush=True)


def run(args):
    if args.cmd == 'check-plan':
        parts = read_json(args.plan) if args.plan else None
        quotas = read_json(args.quotas) if args.quotas else None
        check_plan(parts, args.turns, quotas)
        return dict(valid=True, turns=args.turns, model_requests_sent=0)
    if args.cmd == 'models':
        return dict(models=models())
    if args.cmd == 'setup':
        return configure(args)
    if not args.config.is_file():
        raise ValueError('还未配置，请先运行 launch.py setup --root 工作目录 --project 项目名。')
    cfg = read_json(args.config)
    if not isinstance(cfg, dict) or cfg.get('format') != FORMAT:
        raise ValueError('配置文件格式不正确，请重新 setup。')
    store = Store(cfg['root'], cfg['project'])
    if args.cmd == 'list':
        return store.list_jobs()
    if args.cmd == 'profile':
        return profile_job(store, args.job)
    key = create(store, cfg, args) if args.cmd == 'create' else args.job
    try:
        state = store.get(key)
        current = active(store, key)
        if args.cmd == 'stop':
            if current:
                signal(store, key, current, 'stop')
            return dict(job=key, status='空闲后停服' if current else '未运行')
        if args.cmd == 'resume' and state['frozen']['protocol'] != dual.protocol():
            # Run pinned jobs only from the matching, locally archived release.
            old = state['frozen']['protocol']
            archived = {'1b0258a594727249b4a88ed3e476cf8b1789aac48d29e857e75c88a49ff11199',
                        'b20aca1827f95c4ac2e7915df3bec8f02034f4b1d8c0de9608d95e01e88d6740',
                        '4d2060b6acfccec431996a20fb3402ebf5c7a32123d8439cf0e083f7018f57cf',
                        '039591660b297e84d47c4acb93727f8887322dcceede0f6ebd2e40eb90448fa1'}
            saved = default_config().parent/'versions'/old[:16]/'scripts'/'launch.py'
            if old not in archived or not saved.is_file():
                raise ValueError('需要与批次冻结版本一致的程序')
            command = [sys.executable, '-B', '-X', 'utf8', str(saved), '--config',
                       str(args.config.resolve()), 'resume', key, '--port', str(args.port)]
            if args.no_browser:
                command.append('--no-browser')
            if args.foreground:
                command.append('--foreground')
            if subprocess.call(command):
                raise ValueError('原版恢复失败，已保留批次')
            return
        if current:
            if state['status'] in RUNNABLE:
                signal(store, key, current, 'resume')
            show(current, args.no_browser)
        elif args.foreground:
            serve(cfg, key, args.port, lambda data: show(data, args.no_browser))
        else:
            show(background(cfg, key, args.port), args.no_browser)
    except (OSError, ValueError, Unavailable) as error:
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
    commands.add_parser('profile', help='只读统计已完成调用与题量').add_argument('job')
    setup = commands.add_parser('setup', help='保存项目、原生型号及环境配置')
    setup.add_argument('--root', type=Path, required=True)
    setup.add_argument('--project', required=True)
    setup.add_argument('--author', default=DEFAULT_AUTHOR)
    setup.add_argument('--reviewer', default=DEFAULT_REVIEWER)
    setup.add_argument('--timeout', type=int, default=900)
    setup.add_argument('--repo', type=Path, help='可选的评测平台 Git 副本')
    setup.add_argument('--tool-contract', type=Path)
    commands.add_parser('list', help='列出已保存的批次')
    for cmd, title in [('create','一键建集、质检并打开检测器'), ('resume','恢复批次并打开检测器')]:
        p = commands.add_parser(cmd, help=title)
        p.add_argument('--port', type=int, default=0, help='默认自动分配本机端口')
        p.add_argument('--no-browser', action='store_true')
        p.add_argument('--foreground', action='store_true', help='前台运行，Ctrl+C 结束')
        if cmd == 'create':
            p.add_argument('--name')
            p.add_argument('--turns', type=int, required=True)
            p.add_argument('--request', required=True)
            p.add_argument('--limit', type=int, default=10)
            p.add_argument('--plan', type=Path)
            p.add_argument('--quotas', type=Path)
        else:
            p.add_argument('job')
    commands.add_parser('stop', help='待本批检测器空闲后停服').add_argument('job')
    args = parser.parse_args(argv)
    args.config = args.config.expanduser().resolve()
    if not 0 <= getattr(args, 'port', 0) <= 65535:
        parser.error('端口应为 0 到 65535')
    return args


if __name__ == '__main__':
    if sys.argv[1:] == ['_serve']:
        # Read settings once, then release the launcher pipe. Native workers open their
        # own stdio streams and can finish or resume after the calling terminal exits.
        settings, job_id, listen_port, reply_path = json.loads(sys.stdin.buffer.read())
        sys.stdin.close()
        try:
            serve(settings, job_id, listen_port, lambda info: write_json(Path(reply_path), info))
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
