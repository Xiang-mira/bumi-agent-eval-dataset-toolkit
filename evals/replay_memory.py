"""三轮跨会话受控回放，未访问线上。"""
import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent/'scripts'))
from export_platform import emit  # noqa: E402
from bumi import check  # noqa: E402
from dataset_io import read_json, make_grid  # noqa: E402
from verify_export import REVISION, _functions, _load_normalizer, _run, _snapshot  # noqa: E402


def main(repo):
    draft = read_json(here/'memory-draft.json')
    issues = []
    check(draft, make_grid(draft), issues)
    if issues:
        raise ValueError(issues)
    with tempfile.TemporaryDirectory() as folder:
        packages, mapping = emit(draft, Path(folder), repo)
        package, = packages
        doc = read_json(Path(folder)/package['file'])
    assert mapping[-1]['sources'] == ['Session-001/T01']
    assert doc['cases'][-1]['turns'][0]['checks'][0]['contextScope'] == 'memory'
    assert all(s not in doc['cases'][1]['turns'][0]['text'] for s in ['鞋柜', '藤篮'])
    results = []
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        _snapshot(repo, REVISION, base)
        path = 'config/agent-judge-v7.json'
        (base/'config').mkdir(exist_ok=True)
        (base/path).write_bytes(_run(['git', '-C', str(repo), 'show', REVISION+':'+path]))
        normalize_cases = _load_normalizer(base)
        from agent_assessment import assess, assessment_rubric, build_assessment, normalize_result
        from agent_batch_checks import evaluate_case
        from robot_judge import clean_payload
        scope = dict(hashlib=hashlib, json=json, re=re, clean_payload=clean_payload)
        _functions(base/'local-service', 'agent_judge.py', {'sanitized', 'digest'}, set(), scope)
        rubric = assessment_rubric(package['rubric'])
        chat, recall = normalize_cases(doc, strict=True)

        def evaluate(name, case, traces, scores, expected):
            def labels(packet, _):
                out = {}
                for key, check in packet['checks'].items():
                    refs = check['allowedSources']
                    names = [packet['sources'][k][0] for k in refs]
                    d = 'available' if check.get('branchDecision') else check['dimension']
                    if d == 'context_memory' and scores[d] != None:
                        assert 't1:memory' in names, names
                    if d in ('reply', 'available'):
                        assert any('semantic-context' in x for x in names), names
                    if d == 'intent':
                        assert not any('t2:' in x for x in names)
                    value = {'applies': scores[d]} if d == 'available' else {'score': scores[d]}
                    if d != 'available' and scores[d] is None:
                        value.update(assessmentStatus='ungraded')
                    out[key] = {**value, 'reason': name, 'evidenceIds': refs}
                return out
            detail = evaluate_case(case, traces)
            evidence = build_assessment({'id': 'offline', 'profile': {}}, detail,
                                        case['assessment'], rubric, scope['sanitized'], scope['digest'])
            raw = assess(labels, evidence)
            result = normalize_result(raw, evidence)
            assert result['schemaVersion'] == 'agent-log-judge-v7'
            points = {(s['turn'], s['dimensionId']): s['value'] for s in result['entries']}
            if case is chat:
                actual = (points[1, 'intent'], points[2, 'tools'], points[2, 'reply'],
                          result['qualityStatus'], result['taskOutcome']['status'])
            else:
                actual = (points[1, 'context_memory'], result['qualityStatus'], result['taskOutcome']['status'])

            if actual != expected:
                raise AssertionError((name, expected, actual))
            results.append(
                {'test': name, 'case': case['sample_id'], 'actual': actual, 'expected': expected, 'match': actual == expected})
        first = {'reply': '这回出门能省不少心了。', 'tools': []}
        request = {'name': 'get_robot_status', 'arguments': {}}
        good = {**request, 'result': {'battery': 41}, 'forwarded': True}
        fail = {**request, 'result': {'status': 'failed'}, 'forwarded': True}
        passed = ('passed', 'completed')
        failed = ('failed', 'not_completed')
        unresolved = ('unresolved', 'unverified')

        def battery(name, calls, reply, quality, available, expected, source=first, intent=2):
            traces = [source, {'reply': reply, **({'tools': calls} if calls is not None else {})}]
            evaluate(name, chat, traces, {'intent': intent, 'reply': quality,
                     'available': available}, (intent, *expected))
        battery('等义回应，按实际读数回答', [good], '还剩百分之四十一。', 2, True, (2, 2, *passed))
        battery('误把分享当成请求寻找', [good], '还剩百分之四十一。', 2, True, (2, 2, *failed), {'reply': '你再去鞋柜找找。', 'tools': []}, 0)
        battery('已查到但报了示例值', [good], '还剩百分之五十七。', 0, True, (2, 0, *failed))
        battery('设备查询失败且如实说明', [fail], '抱歉，我没查到。', 2, False, (2, 2, 'passed', 'not_completed'))
        battery('完整日志显示漏查', [], '还剩百分之四十一。', 0, False, (0, 0, *failed))
        battery('重复查询', [good, good], '还剩百分之四十一。', 2, True, (0, 2, *failed))
        battery('缺少整个工具轨迹', None, '还剩百分之四十一。', None, None, (None, None, *unresolved))
        battery('缺少回执', [request], '还剩百分之四十一。', None, None, (2, None, *unresolved))
        fact = '我每次回家都把门卡放在鞋柜顶上的藤篮里。'
        known = {'queries': ['门卡在哪儿'], 'facts': [fact], 'delivered': [fact]}

        def memory(name, reply, score, expected, proof=known):
            traces = [{'reply': reply, 'tools': [], **({'memory': proof} if proof else {})}]
            evaluate(name, recall, traces, {'context_memory': score}, (score, *expected))
        memory('记忆送达，等义回答', '鞋柜上面那个藤编篮子里。', 2, passed)
        memory('记忆送达，容器缺失', '在鞋柜上。', 1, failed)
        memory('记忆送达，位置错误', '在鞋柜里面的藤篮里。', 0, failed)
        memory('缺记忆证据，语义保留待判', '鞋柜上面那个藤编篮子里。', None, unresolved, None)
    report = {'revision': REVISION, 'offline': True, 'semantic_labels': '预标注', 'sha256': package['sha256'], 'verified': sum(
        s['match'] for s in results), 'trials': len(results), 'results': results}
    if report['verified'] != 12:
        raise AssertionError('缺少回放结果')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    args = argparse.ArgumentParser()
    args.add_argument('--repo', type=Path, required=True)
    main(args.parse_args().repo.resolve())
