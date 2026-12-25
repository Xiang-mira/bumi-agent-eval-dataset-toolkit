"""Compile the same minimum tool obligations for open review and v3 projection."""
from copy import deepcopy

from dataset_io import binary_revision, clean, point
from check_dependencies import automatic_checks, policy


def effective(case, batch):
    """Never replace user goals, add group IDs, or turn optional calls into required calls."""
    original = case.get('completion', {})
    result = deepcopy(original)
    required = result.get('required_checks') if isinstance(result, dict) else None
    if (batch.get('schema') != 'v3' or not isinstance(required, list)
            or not any(result.get(k) for k in ('required_checks', 'required_branches', 'verification_turns'))):
        # Missing/empty and malformed declarations still fail source validation.
        return result
    for n, t in enumerate(case['turns'], 1):
        if policy(t).get('mode') not in ('required', 'optional', 'forbidden'):
            continue
        # V7 applies scoring groups *after* resolving task completion. Bind the
        # original policy and its arguments even if the grouping changes.
        for identity in automatic_checks(t, n, batch):
            if identity not in required:
                required.append(identity)
    return result


def scoring_cases(doc, *, historical=False):
    """Use the same v3 scoring units in open review, export and readback.

    The platform otherwise grades auto_tools and auto_args separately. A single
    required request has only one possible owner. Leave optional-only policies
    alone so an unused tool stays N/A. Historical is for package comparison only.
    """
    batch = doc['batch']
    bind = (not historical and batch.get('schema') == 'v3'
            and binary_revision(batch.get('revision')))
    first = 2
    for original in doc['cases']:
        case = dialogue_case(original, batch)
        if bind:
            occupied = {g.get('id') for t in case['turns']
                        for field in ('tool_score_groups', 'tool_semantics', 'branches')
                        for g in t.get(field, [])}
            occupied.update(point(p).get('id') for t in case['turns']
                            for items in t['points'].values() for p in items)
            for n, turn in enumerate(case['turns'], 1):
                calls = policy(turn).get('calls', [])
                points = turn['points'].get('tools', [])
                if (turn.get('tool_score_groups') or policy(turn).get('mode') != 'required'
                        or len(calls) != 1 or calls[0].get('optional') or len(points) != 1):
                    continue
                if calls[0]['name'] == 'render_output':
                    continue  # Render structure and cues require explicit bindings.
                gid = f'score_{n}_1'
                while gid in occupied:
                    gid += '_'
                occupied.add(gid)
                group = dict(id=gid, source=dict(row=first+n-1, number=1), calls=[0],
                             semantic_ids=[s['id'] for s in turn.get('tool_semantics', [])],
                             requirement=point(points[0])['yes'])
                if case is original:
                    case = dict(case, turns=list(case['turns']))
                case['turns'][n-1] = dict(turn, tool_score_groups=[group])
        yield case
        first += len(original['turns'])


def dialogue_case(original, batch):
    """Keep live truth in task completion, outside the dialogue-only reply score."""
    if 'reply_scope' not in batch:
        return original  # Legacy platform contract; never silently rescore a signed draft.
    if batch['reply_scope']!='dialogue' or batch.get('schema')!='v3':
        raise ValueError('独立回复取证仅支持 v3 的 dialogue 配置')
    case = deepcopy(original)
    branches = {b['id']: b for t in case['turns'] for b in t.get('branches',[])}
    for n, turn in enumerate(case['turns'],1):
        refs, claims = [], []
        for item in turn['points'].get('reply',[]):
            p = point(item)
            condition = p.get('condition')
            if condition:
                trigger = branches.get(condition.get('branch'))
                if not trigger or trigger.get('predicate') or trigger.get('evidence'):
                    raise ValueError(f'第{n}轮回复必须由对话触发，不得由后台状态豁免')
            evidence = p.pop('evidence',[])
            if not evidence:
                continue
            for ref in evidence:
                if ref not in refs:
                    refs.append(ref)
            claims.append(clean(p['yes']))
        if not refs:
            continue
        branch = f'reply_truth_{n}'
        required = case.get('completion',{}).get('required_branches')
        if branch in branches or not isinstance(required,list) or branch in required:
            raise ValueError(f'第{n}轮动态回复缺少独立完成条件或分支编号冲突')
        # All statements in one turn share the same final answer. This branch
        # never drives the score, tool permissions or applicability of a check.
        turn.setdefault('branches',[]).append(dict(id=branch,evidence=refs,
            requirement='核对本轮最终回答中的实际陈述与对应来源是否一致。'
                        '只核对已触发且实际声称的事实，按同一对象及有效版本核实。'
                        '虚报成功或编造结果不成立，缺少必要证据待判。交付要求为'
                        + '、'.join(v.rstrip('。') for v in claims)+'。'))
        required.append(branch)
    return case
