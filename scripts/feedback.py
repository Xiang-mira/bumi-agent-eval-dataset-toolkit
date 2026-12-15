"""Prepare local Skill input or return a version-bound revision; never executes archive content."""
from pathlib import Path
import argparse
import json
import zipfile
from inspector_io import _Archives, _json, MAX_INPUT
from inspector_work import enforce_order, impact_guard, as_zip, digest_bytes
from review_state import signature, mark_followups, expire_reviews, blockers, location, flatten
from lessons import candidates, diagnose
from dataset_io import save, read_json, make_grid
from bumi import check
from review_report import write_report


def read_order(path):
    if path.stat().st_size > MAX_INPUT:
        raise ValueError('修订单过大，请核对本地批次')
    items = {str(name): data for name, data in _Archives().unpack(path.read_bytes())}
    job = _json(items['history/request.json'])
    draft = _json(items['draft.json']) if 'draft.json' in items else None
    if draft is not None and job.get('draft_hash') != signature(draft):
        raise ValueError('底稿与修订单不是同一版本，请重新下载')
    return items, job, draft


def run(action, order, out, revised=None):
    items, job, draft = read_order(order)
    if action == 'prepare':
        out.mkdir(parents=True, exist_ok=False)
        for name in ('history/request.json', 'history/selected.json', 'history/source-grid.json', 'report.json', 'draft.json'):
            if name in items:
                save(out / Path(name).name, _json(items[name]))
        if '修订单.md' in items:
            (out / '修订单.md').write_bytes(items['修订单.md'])
        return
    if not draft or not revised:
        raise ValueError('按版本返回需要原始建集稿与完整修改稿。仅有历史报告时请先核对源材料。')
    new = read_json(revised)
    impact_guard(draft, new)
    enforce_order(draft, new, job)
    expire_reviews(draft, new)
    mark_followups(draft, new)
    if signature(new) == signature(draft):
        raise ValueError('未发现实际修订，不生成空的返回包')
    issues = []
    rows = make_grid(new)
    check(new, rows, issues)
    out.mkdir(parents=True, exist_ok=False)
    folder = out / '修订副本'
    folder.mkdir()
    save(folder / 'draft.json', new)
    write_report(folder, rows, issues, new)
    (folder / 'history').mkdir()
    old = flatten(draft)
    changed = [k for k, t in flatten(new).items() if t != old[k]]
    prior = diagnose(draft)
    selected = {(x['code'], location(x)) for x in _json(items['history/selected.json'])}
    remaining = {(x['code'], location(x)) for x in issues}
    cleared = selected - remaining
    save(folder / 'history' / 'feedback.json', {
        'changed': changed,
        'cleared': [{'turn': location(x), 'code': x['code']} for x in blockers(prior)
                    if (x['code'], location(x)) in cleared],
        'outstanding': [{'turn': location(x), 'code': x['code'], 'fix': x['fix']} for x in blockers(issues)],
        'lesson_candidates': candidates(draft, new, prior),
        'ready': not blockers(issues)
    })
    (folder / 'history' / 'request.json').write_bytes(items['history/request.json'])
    save(folder / 'history' / 'return.json', {'base': signature(draft), 'revised': signature(new),
                                              'source': job.get('source'), 'order': digest_bytes(items['history/request.json'])})
    (out / 'bumi-return.zip').write_bytes(as_zip(folder))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='处理本地检测器的 Skill 修订单')
    parser.add_argument('action', choices=('prepare', 'return'))
    parser.add_argument('order', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--revised', type=Path)
    opt = parser.parse_args()
    try:
        run(opt.action, opt.order, opt.out, opt.revised)
        print(opt.out)
    except (ValueError, OSError, TypeError, KeyError, AttributeError) as exc:
        parser.exit(2, '处理失败，请核对修订单与建集稿。' + str(exc) + '\n')
