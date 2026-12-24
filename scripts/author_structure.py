"""Expand A's compact submissions on the private draft copy, before strict validation."""
from copy import deepcopy

from check_dependencies import policy, tool_names
from design_checks import current_result, required_device_reads
from dataset_io import point
from review_state import digest


def standard_checks(case, *, v3=False):
    """An explicit choice by A, never a default for omitted completion evidence."""
    checks = []
    for n, turn in enumerate(case['turns'], 1):
        p = policy(turn)
        # V3 scores compliance with a limited read policy even when no
        # call is made. Referencing auto_tools_N never requires the read.
        optional_read = (v3 and p.get('mode')=='optional' and p.get('calls')
                         and all(c.get('name') in ('get_reminders','get_robot_status','get_reminder_clock')
                                 for c in p['calls']))
        if ((not optional_read and p.get('mode') not in ('not_applicable', 'required', 'forbidden'))
                or turn.get('tool_semantics') or any(c.get('optional') or 'condition' in c
                                                     for c in p.get('calls', []))):
            return None
        for dim in ('context_memory', 'reply'):
            for i, item in enumerate(turn.get('points', {}).get(dim, []), 1):
                pair = point(item)
                if 'condition' in pair:
                    return None
                checks.append(pair.get('id', f't{n}_{dim}_{i}'))
        if optional_read or p['mode'] in ('required', 'forbidden'):
            checks.append(f'auto_tools_{n}')
    return checks or None


def _device_result(case, completion, counts):
    """Compile the read outcome as part of standard, never from a rejected answer.

    Only a direct read has a fixed goal. The reply can correctly report a failed
    lookup while the independent reading requirement remains unmet.
    """
    if (len(case['turns']) != 1 or 'required_branches' in completion
            or completion.get('verification_turns')):
        return
    turn = case['turns'][0]
    calls = policy(turn).get('calls', [])
    expected = required_device_reads(turn, calls)
    if (not expected or len(expected) != len(calls) or turn.get('branches', []) != []
            or any(c.get('max_calls', 1) != 1 or 'readback_after' in c or 'result' in c for c in calls)):
        return
    # Carry only evidence already bound to these replies. No widening a field
    # path to '$', looking at the sample answer, or guessing a missing source.
    refs = {}
    for item in turn.get('points', {}).get('reply', []):
        for ref in point(item).get('evidence', []):
            if (not current_result(ref, 1) or ref['tool'] not in expected or 'before' in ref
                    or not isinstance(ref.get('paths'), list) or not ref['paths']
                    or not (ref.get('call') == 'last' or
                            type(ref.get('call', 0)) is int and ref.get('call', 0) == 0)):
                return
            # A failed receipt must remain visible to the branch evaluator.
            # optional here is about evidence for an uncalled tool, not the policy.
            basis = dict(deepcopy(ref), require_success=False, optional=True)
            refs[digest(basis)] = basis
    if not 1 <= len(refs) <= 16 or {r['tool'] for r in refs.values()} != expected:
        return
    source = '和'.join(label for name, label in (
        ('get_robot_status', '设备状态'), ('get_reminder_clock', '目标时区时钟')) if name in expected)
    requirement = (f'本轮{source}回执提供了用户所问或计算所需的全部有效读数。'
                   '明确未调用、查询失败或缺少必要读数时不成立，回执日志缺失时待判。'
                   '不能用回复自述或工具调用记录代替读数。')
    branch = dict(id='reading_available_1', requirement=requirement, evidence=list(refs.values()))
    turn['branches'] = [branch]
    completion['required_branches'] = [branch['id']]
    counts['device_results'] += 1


def _completion(case, counts, *, v3=False):
    turns = case['turns']
    if len(turns) == 1:
        turn = turns[0]
        for field in ('completion', 'completion_review'):
            if field in turn and (field not in case or digest(turn[field]) == digest(case[field])):
                case[field] = turn.pop(field)
                counts['field_location'] += 1
    value = case.get('completion')
    branches = any(t.get('branches') for t in turns)
    if value == 'standard' and not branches:
        value = {'required_checks': 'standard'}
    if not isinstance(value, dict):
        return
    if value.get('required_checks') == 'standard':
        checks = standard_checks(case, v3=v3)
        if not checks:
            return
        value['required_checks'] = checks
        case['completion'] = value
        counts['completion_checks'] += 1
        if not branches:
            _device_result(case, value, counts)
    # Existing branches and explicit selections always belong to the author.
    if 'required_branches' not in value and not branches:
        value['required_branches'] = []
        counts['completion_fields'] += 1
    if 'verification_turns' not in value:
        value['verification_turns'] = []
        counts['completion_fields'] += 1


def _unambiguous_slots(turn, items):
    """Only a bijection of distinct, unconditional calls with explicit tool names."""
    p = policy(turn)
    calls = p.get('calls', [])
    if (len(items) < 2 or len(calls) != len(items) or p.get('mode') != 'required'
            or turn.get('tool_semantics') or any(c.get('optional') or 'condition' in c
                or c.get('max_calls', 1) != 1 or c.get('name') == 'render_output' for c in calls)):
        return None
    names = [c['name'] for c in calls]
    if len(set(names)) != len(names):
        return None
    slots = []
    for item in items:
        named = tool_names(point(item)['yes'])
        if len(named) != 1 or not named.issubset(names):
            return None
        slots.append(names.index(next(iter(named))))
    return slots if len(set(slots)) == len(calls) else None


def _groups(turn, n, occupied, counts):
    items = turn.get('points', {}).get('tools', [])
    if not items:
        return
    if 'tool_score_groups' not in turn:
        slots = _unambiguous_slots(turn, items)
        if not slots:
            return
        turn['tool_score_groups'] = [{'calls': [i]} for i in slots]
        counts['score_groups'] += len(slots)
    groups = turn['tool_score_groups']
    # Compact arrays bind one entry per positive clause, in clause order.
    ordered = len(groups) == len(items) and all('source' not in g and not g.get('reference_only')
                                                for g in groups)
    for pos, g in enumerate(groups, 1):
        if ordered:
            g['source'] = {'number': pos}
            counts['score_sources'] += 1
        number = g.get('source', {}).get('number')
        if type(number) is not int or not 1 <= number <= len(items):
            continue
        if 'id' not in g:
            base = f'score_{n}_{pos}'
            name = base
            suffix = 0
            while name in occupied:
                suffix += 1
                name = f'{base}_{suffix}'
            g['id'] = name
            occupied.add(name)
            counts['score_ids'] += 1
        if 'requirement' not in g and not g.get('reference_only'):
            g['requirement'] = point(items[number-1])['yes']
            counts['score_requirements'] += 1
        if 'semantic_ids' not in g and not turn.get('tool_semantics'):
            g['semantic_ids'] = []
            counts['score_semantics'] += 1


def _single_turn_aliases(case, occupied, counts):
    """Accept only the exact legacy error of numbering all calls as separate turns."""
    completion = case.get('completion')
    if len(case['turns']) != 1 or not isinstance(completion, dict):
        return
    turn = case['turns'][0]
    items = turn.get('points', {}).get('tools', [])
    checks = completion.get('required_checks')
    if not items or not isinstance(checks, list) or not all(isinstance(k, str) for k in checks):
        return
    slots = _unambiguous_slots(turn, items)
    groups = turn.get('tool_score_groups', [])
    if (not slots or len(groups) != len(slots) or any(
            g.get('reference_only') or g.get('source', {}).get('number') != i
            or g.get('calls') != [slot] for i, (g, slot) in enumerate(zip(groups, slots), 1))):
        return
    aliases = [f'auto_tools_{i}' for i in range(1, len(items)+1)]
    if [k for k in checks if k.startswith('auto_tools_')] != aliases or occupied.intersection(aliases):
        return
    # auto_tools_1 already checks every call. A second call does not imply auto_args_1.
    completion['required_checks'] = [k for k in checks if k not in aliases[1:]]
    counts['tool_check_refs'] += len(aliases)-1


def _call_keys(case, counts):
    """Rename unambiguous author-only aliases before compact forms use the calls."""
    for turn in case['turns']:
        calls = policy(turn).get('calls', [])
        if not isinstance(calls, list):
            continue
        for call in calls:
            if not isinstance(call, dict):
                continue
            for alias, key, kind in (('tool','name',str),('args','arguments',dict)):
                # Keep duplicate keys for explicit rejection, even if values match.
                if key not in call and isinstance(call.get(alias),kind):
                    call[key] = call.pop(alias)
                    counts[alias + '_to_' + key] += 1


def assemble(case, counts, *, v3=False):
    """Only fill structurally determined values. Preserve all conflicting input for rejection."""
    if v3:
        _call_keys(case,counts)
    _completion(case, counts, v3=v3)
    occupied = set()
    for turn in case['turns']:
        for field in ('tool_score_groups', 'tool_semantics'):
            occupied.update(g.get('id') for g in turn.get(field, []))
        for dim, items in turn.get('points', {}).items():
            if dim != 'tools':
                occupied.update(point(item).get('id') for item in items)
    for n, turn in enumerate(case['turns'], 1):
        if 'orderedTools' in turn and type(turn['orderedTools']) is bool and 'rules' not in turn:
            turn['rules'] = {'orderedTools': turn.pop('orderedTools')}
            counts['field_location'] += 1
        _groups(turn, n, occupied, counts)
    _single_turn_aliases(case, occupied, counts)
    if v3:
        import reminder_identity
        reminder_identity.assemble(case,counts)
