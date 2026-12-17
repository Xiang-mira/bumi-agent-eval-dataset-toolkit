"""Pure projections on new model drafts, and scheduling of independent checks."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import time
from performance import scheduled
from copy import deepcopy
import json
import re

from dataset_io import iter_turns, TOOLS, PARENT, CTX, DIM, LEVELS


def derived_tier(turn):
    """Derive only from the selected primary dimension or unanimous active bases."""
    from review_state import reason_valid
    points = turn.get('points', {})
    primary = turn.get('primary')
    basis = turn.get('basis', {})
    if not isinstance(points, dict) or not isinstance(basis, dict):
        return None
    active = [name for name in DIM if points.get(name)]
    if primary is not None:
        if primary not in active:
            return None
        active = [primary]
    tiers = set()
    for name in active:
        if name == 'tools':
            policy = turn.get('tool_policy', {})
            if not isinstance(policy, dict):
                return None
            if policy.get('mode') in ('forbidden','optional'):
                continue
            calls = policy.get('calls')
            if (policy.get('mode') != 'required' or not isinstance(calls, list) or
                    not 1 <= len(calls) <= 3 or
                    any(not isinstance(c, dict) or c.get('condition') or c.get('optional') or
                        c.get('max_calls',1) != 1 for c in calls) or
                    turn.get('normal', list(range(len(calls)))) != list(range(len(calls)))):
                return None
            tiers.add(LEVELS[len(calls)-1])
        else:
            value = basis.get(name)
            if (not isinstance(value, list) or len(value) != 2 or value[0] not in LEVELS
                    or not reason_valid(value[1])):
                return None
            tiers.add(value[0])
    return next(iter(tiers)) if len(tiers)==1 else None


def local_label_fix(turn, risks):
    """Only draft a preview for a pure, mechanically verifiable label mismatch."""
    if not risks or any(r.get('code') not in ('DIFF-01','DIFF-03') or
                        r.get('decision') != 'repair' for r in risks):
        return None
    tier = derived_tier(turn)
    if tier is None or tier == turn.get('difficulty'):
        return None
    return {'difficulty': tier}


def canonical_draft(raw):
    """Never mutate receipts, existing files, human edits, or ambiguous references."""
    from author_structure import assemble
    doc = deepcopy(raw)
    counts = Counter()
    try:
        cases = doc['cases']
        ids = [c['sample_id'] for c in cases]
        if len(set(ids)) != len(ids) or not all(re.fullmatch(r'Session-[0-9]{3,}', x) for x in ids):
            return raw, {}
        names = {sid: f'Session-{i:03}' for i, sid in enumerate(ids, 1)}
        if any(k != v for k, v in names.items()):
            # Never silently turn a dangling source into a valid one or rewrite prose.
            other = deepcopy(doc)
            for case in other['cases']:
                case.pop('sample_id')
                for turn in case['turns']:
                    for ref in turn.pop('sources', []):
                        sid, sep, tid = ref.partition('/')
                        if sid not in names or not sep or not re.fullmatch(r'T[0-9]{2,}', tid):
                            return raw, {}
            if re.search(r'Session-[0-9]+', json.dumps(other, ensure_ascii=False)):
                return raw, {}
            for case in cases:
                sid = case['sample_id']
                case['sample_id'] = names[sid]
                counts['sessions'] += sid != names[sid]
                for turn in case['turns']:
                    if 'sources' in turn:
                        turn['sources'] = [names[r.split('/')[0]] + '/' + r.split('/')[1]
                                           for r in turn['sources']]
        if isinstance(doc.get('batch'),dict):
            for key,n in [('turns',sum(len(c['turns']) for c in cases)),('sessions',len(cases))]:
                if type(doc['batch'].get(key)) is not int or doc['batch'][key] != n:
                    doc['batch'][key] = n
                    counts['batch_counts'] += 1
        for case in cases:
            assemble(case, counts)
        seen = set()
        for row, (case, number, turn) in enumerate(iter_turns(doc), 2):
            sid = case['sample_id']
            refs = turn.get('sources')
            if (not turn.get('context') and turn.get('points',{}).get('context_memory')
                    and isinstance(refs,list) and refs and all(
                        isinstance(r,str) and r in seen and r.startswith(sid+'/') for r in refs)):
                turn['context'] = CTX[0]
                counts['memory_scope'] += 1
            seen.add(f'{sid}/T{number:02}')
            policy = turn.get('tool_policy', {})
            for field in ('normal', 'rules'):
                if field in policy and field not in turn:
                    turn[field] = policy.pop(field)
                    counts['field_location'] += 1
            for call in policy.get('calls', []):
                # get_robot_status has no parameters. Never infer a missing write argument.
                if call.get('name') == 'get_robot_status' and 'arguments' not in call:
                    call['arguments'] = {}
                    counts['empty_arguments'] += 1
            tier = derived_tier(turn)
            if tier and tier != turn.get('difficulty'):
                turn['difficulty'] = tier
                counts['difficulty'] += 1
            for group in turn.get('tool_score_groups', []):
                src = group.get('source')
                if not isinstance(src, dict):
                    continue  # Keep the malformed source for the localized TOOL-11 diagnostic.
                # Source always refers to the containing turn, not an earlier tool result.
                if 'row' not in src or (type(src.get('row')) is int and src['row'] != row):
                    src['row'] = row
                    counts['score_rows'] += 1
    except (KeyError, ValueError, AttributeError, IndexError, TypeError):
        return raw, {}
    return doc, dict(counts)


def check_plan(parts, total, quotas, *, request='', limit=10):
    """Validate independent groups and return a copy of the declared batch inventory."""
    import batch_plan
    if type(total) is not int or total < 1:
        raise ValueError('轮数必须为正整数')
    plan = batch_plan.plan(total, limit, parts)
    scope = batch_plan.declared_tools(plan, request)
    allowed = dict(scenes=set(PARENT.values()), tasks=set(PARENT), difficulty=set(LEVELS),
                   context=set(CTX), dimensions=set(DIM.values()), tools=set(TOOLS))
    memory = ('scenes', '个性化记忆')
    memory_dim = ('dimensions', DIM['context_memory'])
    contexts = [('context', name) for name in CTX]
    def bounds(q, n, group):
        if q is None:
            q = {}
        if not isinstance(q, dict) or set(q) - set(allowed):
            raise ValueError(f'{group} 配额类别或格式无效')
        result = {}
        for kind, labels in allowed.items():
            items = q.get(kind, {})
            if not isinstance(items, dict) or set(items) - labels:
                raise ValueError(f'{group} {kind} 配额类别或标签无效')
            for label in labels:
                cap = float('inf') if kind == 'tools' else n
                if cap == float('inf') and label not in items:
                    result[kind, label] = (0, cap)
                    continue
                value = items.get(label, [0, cap])
                pair = [value, value] if type(value) is int else value
                if (not isinstance(pair, list) or len(pair) != 2 or
                        not all(type(x) is int for x in pair) or not 0 <= pair[0] <= pair[1]
                        or pair[0] > cap):
                    raise ValueError(f'{group} {label} 配额范围无效')
                result[kind, label] = (pair[0], min(cap, pair[1]))
                if kind == 'tools' and pair[0] and scope is not None and label not in scope:
                    raise ValueError(f'{group} 需要 {label}，但整批 batch.tools 未声明该工具')
            if kind in ('scenes', 'tasks', 'difficulty') and not (
                    sum(result[kind, l][0] for l in labels) <= n <= sum(result[kind, l][1] for l in labels)):
                raise ValueError(f'{group} {kind} 配额与 {n} 轮冲突')
        # A task consumes a slot in its parent scene, and each turn has one tier.
        # Propagate those bounds before adding the independent groups together.
        def constrain(key, low, high):
            a,b = result[key]
            pair = max(low,a), min(high,b)
            if pair[0] > pair[1]:
                raise ValueError(f'{group} {key[1]} 与其他配额冲突')
            result[key] = pair

        def distribute(keys, low, high):
            floor = sum(result[key][0] for key in keys)
            ceiling = sum(result[key][1] for key in keys)
            for key in keys:
                a,b = result[key]
                constrain(key, low-ceiling+b, high-floor+a)
        children = {scene:[('tasks', t) for t,parent in PARENT.items() if parent==scene]
                    for scene in allowed['scenes']}
        for scene, tasks in children.items():
            constrain(('scenes',scene),sum(result[k][0] for k in tasks),sum(result[k][1] for k in tasks))
        # A memory task needs a preceding source inside its own group, whether
        # that source is in the same session or in a previous complete session.
        low = max(result[memory][0], result[memory_dim][0], sum(result[k][0] for k in contexts))
        if low >= n:
            raise ValueError(f'{group} 缺少记忆来源轮，请在组内先安排非记忆任务提供事实')
        constrain(memory,low,min(n-1,result[memory_dim][1],sum(result[k][1] for k in contexts)))
        for kind in ('scenes','difficulty'):
            distribute([(kind,label) for label in allowed[kind]],n,n)
        constrain(memory_dim,*result[memory])
        distribute(contexts,*result[memory])
        for scene, tasks in children.items():
            distribute(tasks,*result['scenes',scene])
        return result
    overall = bounds(quotas, total, '整批')
    groups = [bounds(p.get('quotas'), p['turns'], f'第{i}组') for i,p in enumerate(plan,1)]
    # MEM-04: once a memory session starts, every subsequent session must
    # contain a memory task. A later independent group starts from scratch.
    # A group containing only cross-session targets may start the tail, but
    # cannot follow it: its own first complete session must provide a source.
    same = contexts[0]
    earliest = max(0, len(groups)-1-overall[same][1])
    for i,g in enumerate(groups):
        if not g[memory][1]:
            earliest = max(earliest, i+1)
        elif not g[same][1]:
            earliest = max(earliest, i)
    for i,g in enumerate(groups[:earliest]):
        if g[memory][0]:
            raise ValueError(f'第{i+1}组后仍需单独的非记忆会话，请将记忆会话排在整批末尾')
        for key in (memory, memory_dim, *contexts):
            g[key] = (0,0)
    tail = False
    for g in groups[earliest:]:
        if tail:
            for key in (memory, memory_dim, same):
                g[key] = max(g[key][0],1),g[key][1]
        tail = tail or g[memory][0]>0
    for key, (low, high) in overall.items():
        if sum(g[key][0] for g in groups) > high or sum(g[key][1] for g in groups) < low:
            raise ValueError(f'{key[1]} 分组与总配额冲突')
    return scope


def pack(components, limit):
    """At most one turn per dependent component per isolated blind prompt."""
    if limit < 1:
        raise ValueError('每组轮数应为正数')
    total = sum(map(len, components))
    size = max(max(map(len, components), default=0), (total + limit - 1) // limit)
    bins = [[] for _ in range(size)]
    for block in sorted(components, key=len, reverse=True):
        # Assign each turn to a distinct least-filled bin, keeping loads within one.
        targets = sorted(range(size), key=lambda i: len(bins[i]))[:len(block)]
        for i, item in zip(targets, block, strict=True):
            bins[i].append(item)
    return bins


def run_groups(groups, worker, workers):
    """Refill from completed work; consumers use group IDs, never completion order."""
    ready = time.monotonic()
    if workers == 1 or len(groups) < 2:
        for n, group in enumerate(groups, 1):
            yield group, scheduled(ready, n, worker, group)
        return
    jobs = iter(enumerate(groups, 1))
    pending = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        def refill():
            while len(pending) < workers:
                entry = next(jobs, None)
                if entry is None:
                    break
                n, group = entry
                pending[pool.submit(scheduled, ready, n, worker, group)] = group
        refill()
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            # Surface any observed failure before scheduling more requests.
            results = [(pending.pop(f), f.result()) for f in done]
            refill()
            yield from results


def profile_job(store, job):
    """Summarize stored receipts only. Do not infer a model verdict from local checks."""
    import batch_plan
    import evidence
    store.history(job)
    store.audit_calls(job)
    state = store.get(job)
    calls = Counter()
    with store.connect() as db:
        for receipt, result in db.execute('SELECT receipt,result FROM calls WHERE job=?', (job,)):
            role = json.loads(receipt)['role']
            if role == 'author':
                payload = json.loads(result)
                role = ('unknown_author' if not isinstance(payload,dict) else
                        'combined' if 'blueprint' in payload and 'draft' in payload else
                        'retained' if 'blueprint' in payload and 'draft_sha256' in payload else
                        'draft' if 'draft' in payload or 'patches' in payload else
                        'design' if 'items' in payload or 'blueprint' in payload else 'unknown_author')
            calls[role] += 1
    doc = state.get('doc')
    conflict = None
    if not doc and state.get('draft_groups'):
        try:
            doc = batch_plan.merge(state['draft_groups'])
        except ValueError as error:
            conflict = str(error)
    sizes = []
    if doc:
        sizes = [len(g) for g in evidence.blind_groups(doc, state.get('visible'), state['limit'])]
    saved = sum(sizes) if doc else sum(1 for d in state.get('draft_groups', []) for _ in iter_turns(d))
    return dict(job=job, status=state['status'], target=state['target'], saved=saved,
                author_workers=state['frozen'].get('author_workers',1),
                reused_rows=state.get('reused',{}),local_previews=len(state.get('local_previews',[])),
                merge_error=conflict,
                completed_calls=sum(calls.values()), by_role=dict(calls),
                returns=len(state.get('author_returns', [])),
                local_fixes=len(state.get('normalizations', [])),
                estimated_blind_groups_for_saved_rows=sizes, model_requests_sent=0)
