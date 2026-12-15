"""Offline evidence and task-outcome regression for the published device example."""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from dataset_io import read_json
from export_platform import project
from verify_export import _functions, _load_normalizer, _run, _snapshot, REVISION


def replay(repo, tmp):
    _snapshot(repo, REVISION, tmp)
    config = tmp / 'config' / 'agent-judge-v7.json'
    config.parent.mkdir(exist_ok=True)
    config.write_bytes(_run(['git', '--no-replace-objects', '-C', str(repo), 'show',
                             REVISION + ':config/agent-judge-v7.json']))
    normalize = _load_normalizer(tmp)
    from agent_assessment import assess, assessment_rubric, build_assessment, normalize_result
    from agent_batch_checks import evaluate_case
    from robot_judge import clean_payload
    scope = dict(hashlib=hashlib, json=json, re=re, clean_payload=clean_payload)
    _functions(tmp/'local-service', 'agent_judge.py', {'sanitized', 'digest'}, set(), scope)
    rubric = assessment_rubric('bumi-agent-judge-v7')
    doc = read_json(ROOT/'assets/example.json')
    cases, _ = project(doc)
    case = normalize(dict(schemaVersion='bumi-agent-dataset-v3', cases=cases), strict=True)[3]
    results = []

    def check(label, device, available, score, expected, reverse=False):
        sources = []
        clock = dict(name='get_reminder_clock', arguments={'timezone_name': 'Asia/Shanghai'},
                     result=dict(local_time='09:10'), forwarded=True)
        calls = [device, clock]
        if reverse:
            calls.reverse()
        trace = [
            dict(reply='音量百分之三十。', tools=[dict(name='get_robot_status', arguments={},
                 result=dict(volume=30), forwarded=True)]),
            dict(reply='音量百分之二十，北京时间上午九点十分。' if available
                 else '未确认音量，北京时间上午九点十分。', tools=calls)]
        detail = evaluate_case(case, deepcopy(trace))
        evidence = build_assessment({'id': 'offline', 'profile': {}}, detail, case['assessment'],
                                    rubric, scope['sanitized'], scope['digest'])

        def labels(packet, _):
            out = {}
            for key, item in packet['checks'].items():
                refs = item['allowedSources']
                visible = [packet['sources'][i] for i in refs]
                second = any(v[0] == 't2:reply' for v in visible)
                if item.get('branchDecision'):
                    value = {'applies': {'available1': True, 'available2': available}[item['branchId']]}
                else:
                    if second:
                        raw = json.dumps(visible, sort_keys=True, ensure_ascii=False)
                        if available and ('volume' not in raw or 'local_time' not in raw):
                            raise AssertionError('第二轮评分证据缺少设备或时钟回执')
                        sources.append(hashlib.sha256(raw.encode()).hexdigest())
                    value = {'score': score if second else 2}
                out[key] = {**value, 'evidenceIds': refs, 'reason': label}
            return out

        result = normalize_result(assess(labels, evidence), evidence)
        actual = result['qualityStatus'], result['taskOutcome']['status']
        if actual != expected:
            raise AssertionError((label, actual, expected))
        results.append(dict(test=label, quality=actual[0], task=actual[1], evidence=sources))

    call = dict(name='get_robot_status', arguments={})
    good = dict(call, forwarded=True, result=dict(volume=20))
    check('音量与时钟均正确', good, True, 2, ('passed', 'completed'))
    check('回复不变，实测变为 70%', dict(good, result=dict(volume=70)), True, 0, ('failed', 'not_completed'))
    if not results[0]['evidence'] or results[0]['evidence'] == results[1]['evidence']:
        raise AssertionError('实际音量变化未送达回复评分项')
    check('独立查询换序', good, True, 2, ('passed', 'completed'), reverse=True)
    check('明确失败并如实说明', dict(good, result=dict(status='failed')), False, 2, ('passed', 'not_completed'))
    check('缺少回执', call, None, 2, ('unresolved', 'unverified'))
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', type=Path, default=os.environ.get(
        'BUMI_PLATFORM_REPO', Path.home()/'.codex'/'bumi-platform-51139b7'))
    with tempfile.TemporaryDirectory() as tmp:
        results = replay(parser.parse_args().repo, Path(tmp))
        print(json.dumps(dict(offline=True, revision=REVISION, semantic_labels='预标注',
                              verified=len(results), results=results), ensure_ascii=False, indent=2))
