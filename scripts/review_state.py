"""Shared review decisions for the CLI, browser and exported issue list."""
import hashlib
import re
import json
from dataset_io import iter_turns, key
from check_structure import finding

CATEGORIES = {
    '难度定位': 'DIFF',
    '维度与判据': 'DIM POINT SCORE REVIEW',
    '话术与场景': 'LANG SCN ROW',
    '记忆证据': 'MEM WHO IDENTITY PRELOAD SEC',
    '工具与分支': 'AUTH REUSE ORDER BR TOOL SRC ARG GROUP EVID PATH TIME END VIS',
    '会话关联': 'LINK REF ID',
    '批次与导出': 'SYNC DONE PROTECT MAP CASE SIZE QUOTA INPUT EXPORT CFG SCOPE FORMAT PLATFORM',
}
MODULES = {
    '难度定位': 'scoring.md', '维度与判据': 'scoring.md', '话术与场景': 'scenarios.md',
    '记忆证据': 'memory.md', '工具与分支': 'tools.md', '会话关联': 'dataset-rules.md',
    '批次与导出': 'platform.md',
}
FIELDS = ('resolutions', 'followups')


def digest(x):
    raw = json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def category(code):
    prefix = code.split('-')[0]
    return next((label for label, codes in CATEGORIES.items() if prefix in codes.split()), '批次与导出')


def location(i):
    return '/'.join(filter(None, [i.get('session'), i.get('turn')]))


def flatten(doc):
    return {c['sample_id'] + f'/T{n:02}': t for c, n, t in iter_turns(doc)}


def sources(t):
    src = t.get('sources', [])
    return [v for v in src if isinstance(v, str)] if isinstance(src, list) else []


def unreviewed_batch(batch):
    if not isinstance(batch, dict):
        return {}
    return {k: v for k, v in batch.items() if k not in FIELDS}


def reason_valid(value):
    if not isinstance(value, str):
        return False
    body = re.sub(r'[\W_]+', '', value, flags=re.UNICODE).casefold()
    return (len(body) >= 4 and any(c.isalpha() for c in body) and len(set(body)) > 1
            and body not in {'没问题', '已核验', '正确', '确认', '无误', '符合要求', '已经确认',
                             '已核验通过', '同上', 'todo', 'tbd', '通过', '已通过', '待补充'})


def signature(doc):
    return digest({**doc, 'batch': unreviewed_batch(doc.get('batch', {}))})


def runtime_changed(old, new):
    if any(old.get(k)!=new.get(k) for k in ("speaker_c_reason","memory_preload","short_term_window","history_isolation_plan","preload_confirmation")):
        return True
    return any(old['batch'].get(k) != new['batch'].get(k) for k in
               ('timezone', 'revision', 'schema', 'identity', 'profile', 'environment', 'tools',
                'initial_state', 'date', 'memory', 'execution'))


def affected(old, doc):
    """Walk both old and new edges, including dependencies several sessions away."""
    before = flatten(old)
    after = flatten(doc)
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    edges = {}
    for data in (before, after):
        last = {}
        for k, t in data.items():
            sid = k.split('/')[0]
            refs = [v for v in sources(t)]
            if sid in last:
                refs.append(last[sid])
            for ref in refs:
                edges.setdefault(ref, set()).add(k)
            last[sid] = k
    # Case-level goals or exported branches can affect later completion decisions.
    old_cases = {c['sample_id']: {k: v for k, v in c.items() if k != 'turns'} for c in old['cases']}
    for c in doc['cases']:
        sid = c['sample_id']
        if sid in old_cases and old_cases[sid] != {k: v for k, v in c.items() if k != 'turns'}:
            changed.update(k for k in list(after) if k.startswith(sid + '/'))
    if runtime_changed(old, doc):
        changed.update(after)
    touched = set(changed)
    todo = list(changed)
    while todo:
        for target in edges.get(todo.pop(), set()) - touched:
            touched.add(target)
            todo.append(target)
    return changed, (touched - changed) & set(after)


def expire_reviews(old, new):
    """A multi-turn repair must not carry stale justifications along with a rewritten question."""
    before = flatten(old)
    for k, t in flatten(new).items():
        ref = before.get(k)
        if ref and t != ref and t.get('review') and t.get('review') == ref.get('review'):
            t['review'] = ''


def mark_followups(old, new):
    changed, linked = affected(old, new)
    cfg = new['batch']
    refs = set(old['batch'].get('followups', [])) | linked
    if runtime_changed(old, new):
        refs.update(flatten(new))
    old_cases = {c['sample_id']: {k: v for k, v in c.items() if k != 'turns'} for c in old['cases']}
    for case in new['cases']:
        sid = case['sample_id']
        if sid in old_cases and old_cases[sid] != {k: v for k, v in case.items() if k != 'turns'}:
            refs.update(sid + f'/T{i:02}' for i in range(1, len(case['turns']) + 1))
    # A revised downstream turn also needs a new review if its evidence changed.
    for k, t in flatten(new).items():
        if any(x in changed for x in sources(t)):
            refs.add(k)
    if refs:
        cfg['followups'] = sorted(refs & set(flatten(new)))
    return changed, linked


def annotate(doc, rows, issues):
    """An acknowledgement never changes a hard error or an evidence gap."""
    cfg = doc.get('batch', {}) if doc else {}
    cfg = cfg if isinstance(cfg, dict) else {}
    decisions = cfg.get('resolutions', {})
    follow = cfg.get('followups', [])
    if not isinstance(decisions, dict) or not isinstance(follow, list) or not all(isinstance(x, str) for x in follow):
        finding(issues, 'CFG-02', '复核记录格式错误', '重新导入修订前的副本')
        decisions = {}
        follow = []
    follow = set(follow)
    existing = {location(x) for x in issues if x['code'] == 'LINK-01'}
    for num, r in rows:
        if key(r) in follow and key(r) not in existing:
            finding(issues, 'LINK-01', '来源或前文已更改，本轮需要复核', '对照前文检查事实、指代、判据和后续分支', 'review', num, r, '前文与来源')
    hashes = {}
    if doc:
        base = digest(unreviewed_batch(cfg))
        for c in doc['cases']:
            meta = digest({k: v for k, v in c.items() if k != 'turns'})
            previous = ''
            for n, t in enumerate(c['turns'], 1):
                refs = [hashes.get(v) for v in sources(t)]
                previous = digest([base, meta, previous, t, refs])
                hashes[c['sample_id'] + f'/T{n:02}'] = previous
    whole = signature(doc) if doc else digest(rows)
    for issue in issues:
        code = issue['code']
        issue['category'] = category(code)
        issue['module'] = 'references/' + MODULES[issue['category']]
        signature_fields = [code, location(issue), issue.get('field'), issue.get('reason'), issue.get('actual')]
        issue['id'] = digest(signature_fields + [hashes.get(location(issue), whole)])[:24]
        reason = decisions.get(issue['id'])
        if issue['level'] == 'review' and reason_valid(reason):
            issue.update(level='info', reviewed=True, decision=reason.strip())


def blockers(issues):
    return [i for i in issues if i.get('level') in ('error', 'pending', 'review')]
