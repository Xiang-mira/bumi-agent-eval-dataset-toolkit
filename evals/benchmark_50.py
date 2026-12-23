"""One isolated, version-bound 50-turn trial. Preview by default, never sweep or repeat."""
import argparse
from collections import Counter
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from zipfile import ZipFile, BadZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import dual
import initial_report
import launch
import native_transport
import performance
import transport_check
from dataset_io import PARENT, read_json
from fast_checks import profile_job
from review_state import digest, flatten

VOLUMES = [5, 5, 10, 8, 10, 6, 6]
QUOTAS = read_json(Path(__file__).resolve().parents[1]/'docs/quotas-50.json')['scenes']
NAME = 'single-8'


def client_version():
    exe = shutil.which('codex')
    if not exe:
        raise ValueError('未找到原生客户端')
    return subprocess.check_output([exe, '--version'], text=True, timeout=10).strip()


def inspect_package(store, state):
    raw = initial_report.download(store, state)
    with ZipFile(BytesIO(raw)) as package:
        if package.testzip() or not package.read('report.md').strip() or not package.read('dataset.xlsx'):
            raise ValueError('首审文件不可读')
        draft = json.loads(package.read('draft.json'))
        draft.pop('quality_pending')
        report = json.loads(package.read('report.json'))
        rows = report['rows']
    if (state['cycle'] or state.get('checkedVersion') != dual.contracts.version(state)
            or draft != state['source'] or len(rows) != 50
            or list(flatten(draft)) != [row['key'] for row in rows]
            or any(not row['blind'] or not row['review'] for row in rows)
            or report['issues'] != state['issues'] or report['summary']['checked'] != 50):
        raise ValueError('原稿与首审报告不一致')
    initial_report._inspect(store, state)
    return raw


def measure(store, key, out):
    state = store.get(key)
    stats = performance.summary(store, key)
    profile = profile_job(store, key)
    items = flatten(state['doc']) if state.get('doc') else {}
    scenes = Counter(PARENT[t['task']] for t in items.values())
    requests = [r for r in performance.records(store, key) if r['kind']=='request' and r['issued']]
    full = set(items)==set(state['seals'])==set(state['review']) and len(items)==50
    valid = False
    failure = state.get('error','')[:250]
    if full:
        try:
            archive = inspect_package(store, state)
            (out/'initial-report.zip').write_bytes(archive)
            valid = True
        except (ValueError, KeyError, TypeError, BadZipFile, OSError) as error:
            failure = '报告校验失败。'+str(error)[:180]
    first = [r['first_text_s'] for r in requests if r.get('first_text_s') is not None]
    checks = {'首审覆盖50轮': full, '报告可读取': valid, '符合四场景50轮分配': scenes==QUOTAS,
              '共享并发上限8路': stats['limit']==8 and 0<stats['peak']<=8,
              '首审交付不超过600秒': bool(stats.get('within_10m')),
              '未自动修订': not any(r['role']=='repair' for r in requests)}
    # Use the same verified progress as profile, even if the batch never merged.
    # A group may require several independent blind requests, or reuse receipts.
    report_s = stats['milestones'].get('report')
    stats.update(job=key, status=state['status'], saved=profile['saved'], by_role=profile['by_role'],
                 draft_group_ids=profile['draft_group_ids'], failed_groups=profile['failed_groups'],
                 blind_groups_done=profile['blind_groups_done'], blind_group_turns=profile['blind_group_turns'],
                 group_blind_requests=sum(bool(r.get('group_blind')) for r in requests),
                 blind_batch_sizes=profile['blind_batch_sizes'],
                 cross_group_blind_requests=profile['cross_group_blind_requests'],
                 separate_blind_requests_for_saved_rows=profile['separate_blind_requests_for_saved_rows'],
                 merge_error=profile['merge_error'],
                 within_8m=None if not valid or report_s is None else 0 <= report_s <= 480,
                 scenes=dict(scenes), returns=profile['returns'], sealed=len(state['seals']),
                 failure=failure, failed_checks=[k for k,v in checks.items() if not v],
                 report_verified=valid, batch_passed=valid and state['status']=='passed',
                 first_text_median_s=statistics.median(first) if first else None,
                 first_text_max_s=max(first, default=None), missing_first=len(requests)-len(first),
                 transport_fallbacks=sum(bool(r.get('transport_fallback')) for r in requests),
                 input_chars=sum(r['input_chars'] for r in requests),
                 output_chars=sum(r.get('output_chars') or 0 for r in requests),
                 timeout_count=sum(r.get('code')=='timeout' for r in requests),
                 qualified=all(checks.values()))
    return stats, requests


def run(spec, cfg, out, execute=False, *, probe=None, resume=False):
    if (spec.get('turns')!=50 or spec.get('mode')!='create' or spec.get('limit',10)!=10
            or [g['turns'] for g in spec['parts']]!=VOLUMES
            or spec.get('quotas',{}).get('scenes')!=QUOTAS
            or set(spec)-{'mode','turns','parts','limit','request','quotas','tool_contract'}):
        raise ValueError('需要四场景按 docs/quotas-50.json 分配、七组、50 轮的新建计划')
    dual.check_plan(spec['parts'], 50, spec['quotas'], request=spec['request'], limit=10, workers=8)
    provider = launch.Native(cfg['author'], cfg['reviewer'], cfg['timeout'])
    fixed = dict(spec=digest(spec), author=provider.author, reviewer=provider.reviewer,
                 timeout=provider.timeout, protocol=dual.protocol(), transport=native_transport.mode(),
                 workers=8, batches=1, turns=50, groups=VOLUMES, deadline_s=600)
    if not execute and not resume:
        print(json.dumps(dict(**fixed, model_requests_sent=0,
                              probe_ready=bool(probe and transport_check.ready(probe,cfg)))))
        return
    if not probe or not transport_check.ready(probe, cfg):
        raise ValueError('请先在相同网络和模型条件下完成并发传输小样')
    fixed.update(client=client_version(), probe=digest(probe))
    store = launch.Store(out, 'benchmark')
    with store.executing('benchmark'):
        fp = out/'conditions.json'
        jobs = store.list_jobs()
        if fp.is_file() and read_json(fp)!=fixed:
            raise ValueError('试验条件有变化，不得混用或重新计时')
        if jobs:
            if len(jobs)!=1 or jobs[0]['title']!=NAME or not fp.is_file():
                raise ValueError('目录中已有其他试验')
            state = store.get(jobs[0]['id'])
        else:
            if resume or (out/'result.json').exists():
                raise ValueError('缺少原批次，不能以新批次代替')
            launch.write_json(fp, fixed)
            env = dict(BUMI_AUTHOR_WORKERS='8', BUMI_REVIEW_WORKERS='8', BUMI_WORKERS='8',
                       BUMI_ADAPTIVE='0', BUMI_COMPACT_INPUT='1', BUMI_COMPACT_OUTPUT='1')
            previous = {k:os.environ.get(k) for k in env}
            try:
                os.environ.update(env)
                state = dual.job(store, NAME, provider, purpose='development', report_first=True, **spec)
            finally:
                for k,v in previous.items():
                    if v is None:
                        os.environ.pop(k,None)
                    else:
                        os.environ[k]=v
        key = state['id']
        f = state['frozen']
        if (not f.get('report_first') or state['purpose']!='development' or state['cycle']
                or f['protocol']!=fixed['protocol'] or f['transport']!=fixed['transport']
                or f['adaptive'] or any(f[k]!=8 for k in ('workers','author_workers','review_workers'))):
            raise ValueError('试验与原批次不符')
        print(NAME, key, state['status'], flush=True)
        try:
            if (not jobs or resume) and not state.get('initial_report') and state['status'] in ('pending','paused'):
                dual.Engine(store, provider).run(key, expected_version=state['version'])
        finally:
            row, requests = measure(store, key, out)
            launch.write_json(out/'requests.json', requests)
            launch.write_json(out/'result.json', dict(conditions=fixed, result=row, independent_quality='pending'))
            print(json.dumps(row, ensure_ascii=False), flush=True)
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spec', type=Path, required=True)
    parser.add_argument('--config', type=Path, default=launch.default_config())
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--probe', type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--run', action='store_true', help='仅建一批，已存在则读取结果')
    action.add_argument('--resume', action='store_true', help='仅恢复同一批次并沿用起始时间')
    args = parser.parse_args()
    result = run(read_json(args.spec), read_json(args.config), args.out, args.run,
                 probe=read_json(args.probe) if args.probe else None, resume=args.resume)
    return 0 if result is None or result['qualified'] else 1


if __name__=='__main__':
    sys.exit(main())
