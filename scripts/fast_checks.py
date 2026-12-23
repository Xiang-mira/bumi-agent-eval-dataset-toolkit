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
    if not active or (primary is not None and primary not in active):
        return None
    if 'complexity' in turn:
        profile = turn['complexity']
        if (not isinstance(profile,dict) or set(profile)!={'cognitive','execution'}
                or any(not isinstance(v,list) or len(v)!=2 or v[0] not in LEVELS
                       or not reason_valid(v[1]) for v in profile.values())):
            return None
        tier=max((v[0] for v in profile.values()),key=LEVELS.index)
        for name in ([primary] if primary else active):
            row=basis.get(name)
            if isinstance(row,list) and row and row[0]!=tier:
                return None
        return tier
    if primary is not None:
        active = [primary]
    tiers = set()
    for name in active:
        if name == 'tools' and name not in basis:
            policy = turn.get('tool_policy', {})
            if not isinstance(policy, dict):
                return None
            if policy.get('mode') in ('forbidden','optional'):
                continue
            calls = policy.get('calls')
            if (policy.get('mode') != 'required' or not isinstance(calls, list) or
                    not calls or
                    any(not isinstance(c, dict) or c.get('condition') or c.get('optional') or
                        c.get('max_calls',1) != 1 for c in calls) or
                    turn.get('normal', list(range(len(calls)))) != list(range(len(calls)))):
                return None
            tiers.add(LEVELS[min(2,len(calls)-1)])  # Legacy uncomplicated requests only.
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
            assemble(case, counts, v3=doc.get('batch',{}).get('schema')=='v3')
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
            # A forbidden policy can never imply a call. Do not touch an
            # explicit list, a conflicting value, or a read/write requirement.
            if policy.get('mode') == 'forbidden' and 'calls' not in policy:
                policy['calls'] = []
                counts['forbidden_calls'] += 1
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


def _cross_capacity(part, shared):
    """Only a complete target dialogue contributes to a long recall interval."""
    window = max(10,shared.get('short_term_window',10))
    preload = bool(shared.get('memory_preload'))
    if not part.get('session_lengths'):
        return max(0,part['turns']-window-int(not preload))
    total = pos = 0
    for j,n in enumerate(part['session_lengths']):
        rows = part.get('outline',[])[pos:pos+n]
        pos += n
        if not j and not preload:
            if any(r.get('context')==CTX[1] for r in rows):
                raise ValueError('跨会话记忆缺少前一会话来源或预置事实')
            continue
        # Only explicitly scheduled speakers constrain planning. At submission
        # the memory validator additionally excludes empty/repeated intervals.
        if not rows:
            total += max(0,n-window)
            continue
        for i,row in enumerate(rows):
            speaker = row.get('speaker')
            possible = max(sum(r.get('speaker',candidate)==candidate for r in rows[:i])
                           for candidate in ((speaker,) if speaker else ('A','B','C')))
            if row.get('context')==CTX[1] and possible<window:
                raise ValueError(f'跨会话记忆须在目标会话内先留满 {window} 个同身份完整轮次')
            total += int(possible>=window)
    return total


def check_plan(parts, total, quotas, *, request='', limit=10, workers=1):
    """Validate independent groups and return a copy of the declared batch inventory."""
    import batch_plan
    if type(total) is not int or total < 1:
        raise ValueError('轮数必须为正整数')
    plan = batch_plan.plan(total, limit, parts, workers=workers, quotas=quotas, request=request)
    scope = batch_plan.declared_tools(plan, request)
    shared = batch_plan.shared_context(plan, request, scope)
    allowed = dict(scenes=set(PARENT.values()), tasks=set(PARENT), difficulty=set(LEVELS),
                   context=set(CTX), dimensions=set(DIM.values()), tools=set(TOOLS))
    memory_dim = ('dimensions', DIM['context_memory'])
    contexts = [('context', name) for name in CTX]
    def bounds(q, n, group, *, coverage=None, lengths=None, batch=None, part=None):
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
        # Replaying a frozen plan must respect the actual slots as well as
        # any explicit quotas. An open slot belongs only to its own scene.
        if part and part.get('outline'):
            rows = part['outline']
            fixed = Counter(r['task'] for r in rows if r['task'])
            available = Counter(r['scene'] for r in rows if not r['task'])
            for t,scene in PARENT.items():
                constrain(('tasks',t),fixed[t],fixed[t]+available[scene])
            context_counts = Counter(r.get('context') for r in rows)
            for name in CTX:
                constrain(('context',name),context_counts[name],context_counts[name]+context_counts[None])
        children = {scene:[('tasks', t) for t,parent in PARENT.items() if parent==scene]
                    for scene in allowed['scenes']}
        for scene, tasks in children.items():
            constrain(('scenes',scene),sum(result[k][0] for k in tasks),sum(result[k][1] for k in tasks))
        ordinary = [('dimensions',label) for label in allowed['dimensions'] if label != memory_dim[1]]
        multi = 0
        if coverage:
            multi = coverage['multi_min']
            floors = coverage['memory_min']
            for scene, minimum in floors.items():
                constrain(('scenes',scene),minimum,n)
            constrain(memory_dim,sum(floors.values()),n)
        if batch:
            for key in [*ordinary,memory_dim,*contexts]:
                constrain(key,0,batch[key][1])
        mix = (part or {}).get('mix',{})
        peaks = mix.get('peaks',[])
        if peaks:
            # Only the peak is binding. high_target guides the author.
            constrain(('difficulty','低'),sum(k for k,v in zip(lengths,peaks) if v=='低'),n)
            constrain(('difficulty','中'),peaks.count('中'),n)
            constrain(('difficulty','高'),peaks.count('高'),sum(k for k,v in zip(lengths,peaks) if v=='高'))
        bands = mix.get('scenes',{})
        if bands:
            constrain(('dimensions',DIM['reply']),sum(b['reply'][0] for b in bands.values()),
                      sum(b['reply'][1] for b in bands.values()))
            multi = max(multi,sum(b['multi'][0] for b in bands.values()))
        if shared.get('memory') is False:
            if result[contexts[1]][0]:
                raise ValueError(f'{group} 已明确关闭记忆，不能要求跨会话记忆配额')
            result[contexts[1]] = (0,0)
        if part:
            cap = _cross_capacity(part,shared)
            constrain(contexts[1],0,cap)
        # Context is independent of the business scenario. A first-turn
        # short write or an isolation test can itself be a memory target.
        constrain(memory_dim,sum(result[k][0] for k in contexts),
                  sum(result[k][1] for k in contexts))
        dimensions = [*ordinary,memory_dim]
        for key in dimensions:
            other = [result[k][1] for k in dimensions if k!=key]
            constrain(key, max(n+multi-sum(other),multi-min(other)), n)
        distribute(contexts,*result[memory_dim])
        for kind in ('scenes','difficulty'):
            distribute([(kind,label) for label in allowed[kind]],n,n)
        for scene, tasks in children.items():
            distribute(tasks,*result['scenes',scene])
        visual={'capture_robot_camera','identify_visible_people','locate_target'}
        if result['tasks','看图识物'][0] and not any(
                (scope is None or tool in scope) and result['tools',tool][1] for tool in visual):
            raise ValueError(group+' 的看图识物需要本轮可用的视觉工具，请核对授权及工具配额')
        # Per-group feature routing is advisory. Enforce aggregate target feasibility only.
        if not part:
            tools={name.split('.')[0] for name in shared.get('coverage_targets',{}).get('features',[])}
            if tools.intersection([*TOOLS,'action']) and result['dimensions',DIM['tools']][1]==0:
                raise ValueError(group+' 指定了正向工具考点，但工具调用维度配额为零')
            for tool in tools.intersection(TOOLS):
                if result['tools',tool][1]==0:
                    raise ValueError(group+' 指定了正向考点，但工具配额为零 '+tool)
        return result
    from coverage_plan import preview
    coverage = preview(plan) if any('coverage' in p for p in plan) else None
    overall = bounds(quotas, total, '整批', coverage=coverage)
    groups = [bounds(p.get('quotas'), p['turns'], f'第{i}组', coverage=p.get('coverage'),
                     lengths=p.get('session_lengths'), batch=overall, part=p) for i,p in enumerate(plan,1)]
    # Memory can occur in every group. Check aggregate feasibility after
    # applying per-group windows so extra workers never manufacture capacity.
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


def group_plan(state):
    """Use the stored layout, even if a later release changes its default sizes."""
    if state.get('mode') != 'create':
        return []
    frozen = state.get('frozen', {}).get('plan')
    if frozen is not None:
        return frozen
    if state.get('parts') is not None:
        return state['parts']
    if 'draft_group_ids' in state:
        import batch_plan
        return batch_plan.plan(state['target'], state['limit'], None,
                               workers=state.get('frozen', {}).get('author_workers', 1),
                               quotas=state.get('quotas'),request=state.get('request',''))
    # Older automatic jobs had a five-turn starter followed by limit-sized groups.
    total, limit = state['target'], state['limit']
    first = min(total, limit, 5)
    return [dict(turns=first)] + [dict(turns=min(limit, total-i)) for i in range(first, total, limit)]


def group_progress(state):
    """Group numbers are frozen plan indices. A saved draft or early blind pass is not full QA."""
    plan = group_plan(state)
    drafts = state.get('draft_groups', [])
    if state.get('doc'):
        saved = list(range(1, len(plan)+1))
    else:
        saved = list(state.get('draft_group_ids', range(1, len(drafts)+1)))
    failed = dict(state.get('failed_groups', {}))
    if state.get('status') == 'author_rejected' and 'failed_groups' not in state:
        for note in state.get('author_returns', []):
            if note['group'] not in saved:
                failed[str(note['group'])] = '、'.join(note.get('errors', []))
    blind = state.get('group_blind', {})
    done = set(state.get('blind_groups_done', map(int, blind)))
    if 'blind_groups_done' not in state and (state.get('first_check') or {}).get('stage') == 'blind':
        done.add(1)
    counts = {}
    for i in saved:
        if i not in done or not 1 <= i <= len(plan) or str(i) in failed:
            continue
        size = plan[i-1]['turns']
        if 'group_blind' in state and len(blind.get(str(i), {}).get('proofs', {})) != size:
            continue
        counts[i] = size
    return dict(draft_group_ids=saved, failed_groups=failed, blind_groups_done=sorted(counts),
                blind_group_turns=sum(counts.values()))


def profile_job(store, job):
    """Summarize stored receipts only. Do not infer a model verdict from local checks."""
    import batch_plan
    import evidence
    store.history(job)
    store.audit_calls(job)
    state = store.get(job)
    calls = Counter()
    blind_sizes = {}
    with store.connect() as db:
        for key, receipt, result in db.execute('SELECT key,receipt,result FROM calls WHERE job=? ORDER BY rowid', (job,)):
            role = json.loads(receipt)['role']
            if role == 'blind':
                payload = json.loads(result)
                items = payload.get('items') if isinstance(payload,dict) else None
                blind_sizes[key] = len(items) if isinstance(items,list) else None
            elif role == 'author':
                payload = json.loads(result)
                role = ('unknown_author' if not isinstance(payload,dict) else
                        'combined' if 'blueprint' in payload and 'draft' in payload else
                        'retained' if 'blueprint' in payload and 'draft_sha256' in payload else
                        'draft' if 'draft' in payload or 'patches' in payload else
                        'design' if 'items' in payload or 'blueprint' in payload else 'unknown_author')
            calls[role] += 1
        # A cache hit, a failed attempt or a duplicate event cannot add a batch.
        # Older receipts still give exact batch sizes even without group telemetry.
        cross_group = set()
        for raw, in db.execute("SELECT data FROM perf WHERE job=? AND kind='request'", (job,)):
            event = json.loads(raw)
            if (event.get('group_blind') and event.get('issued') and event.get('ok')
                    and event.get('key') in blind_sizes and len(set(event.get('group_ids') or [])) > 1):
                cross_group.add(event['key'])
    doc = state.get('doc')
    conflict = None
    if not doc and state.get('draft_groups'):
        try:
            doc = batch_plan.merge(state['draft_groups'])
        except ValueError as error:
            conflict = str(error)
    # This baseline treats each author group separately, regardless of how
    # the running scheduler combined ready rows. Never report it as actual I/O.
    drafts = [doc] if doc else []
    if (len(group_plan(state)) > 1 and not state.get('cycle')
            and not state.get('visible') and state['purpose'] != 'holdout'):
        if not state.get('doc'):
            drafts = state.get('draft_groups', [])
        elif state.get('numbering'):
            grouped = {}
            for case in doc['cases']:
                number = state['numbering'][case['sample_id']+'/T01']['group']
                grouped.setdefault(number, []).append(case)
            drafts = [dict(batch=doc['batch'],cases=cases) for cases in grouped.values()]
    sizes = [len(g) for d in drafts for g in evidence.blind_groups(d, state.get('visible'), state['limit'])]
    saved = sum(1 for d in ([doc] if doc else state.get('draft_groups', [])) for _ in iter_turns(d))
    return dict(job=job, status=state['status'], target=state['target'], saved=saved,
                **group_progress(state),
                author_workers=state['frozen'].get('author_workers',1),
                reused_rows=state.get('reused',{}),local_previews=len(state.get('local_previews',[])),
                merge_error=conflict,
                completed_calls=sum(calls.values()), by_role=dict(calls),
                returns=len(state.get('author_returns', [])),
                local_fixes=len(state.get('normalizations', [])),
                blind_batch_sizes=list(blind_sizes.values()), cross_group_blind_requests=len(cross_group),
                separate_blind_requests_for_saved_rows=len(sizes),
                estimated_blind_groups_for_saved_rows=sizes, model_requests_sent=0)
