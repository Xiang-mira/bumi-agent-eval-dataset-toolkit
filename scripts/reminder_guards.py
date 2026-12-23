"""Check the source and truth conditions of a unique-reminder authorization.

Unknown evidence must never make a write mandatory. Unsupported predicates
are sent to review instead of being treated as passing counterexamples.
"""
import re

UNIQUE = re.compile(r'(?:(?:只|仅|恰好|正好|刚好)(?:有|查到|查出|找到|搜到|匹配到?|命中|剩下?)?|唯一)'
                    r'\s*[一1]\s*[条个]|仅当.{0,16}唯一|(?:结果|匹配|提醒|记录|候选)(?:是|为)?唯一')


def requires_unique(text, branch):
    return (bool(UNIQUE.search(text)) or branch.get('id') == 'unique'
            or bool(UNIQUE.search(str(branch.get('requirement', '')))))


_UNSUPPORTED = object()


def _source_matches(src, ref, write):
    origin = ref.get('origin') or {}
    return (isinstance(src, dict) and isinstance(origin, dict)
            and src.get('tool') == origin.get('tool', 'get_reminders') == 'get_reminders'
            and src.get('turn') == ref.get('turn')
            and src.get('call', 0) == origin.get('call', 0)
            and src.get('before', write) == write)


def _evaluate(node, ref, write, state, count):
    """Three-valued selection on the same list and filter as the write."""
    if not isinstance(node, dict):
        return _UNSUPPORTED
    for mode in ('all', 'any'):
        if mode in node:
            parts = node[mode]
            if not isinstance(parts, list) or not parts:
                return _UNSUPPORTED
            values = [_evaluate(p, ref, write, state, count) for p in parts]
            if _UNSUPPORTED in values:
                return _UNSUPPORTED
            decisive = mode == 'any'
            return decisive if decisive in values else None if None in values else not decisive
    if 'not' in node:
        v = _evaluate(node['not'], ref, write, state, count)
        return not v if type(v) is bool else v
    src = node.get('source')
    if not _source_matches(src, ref, write):
        return _UNSUPPORTED
    if node.get('op') == 'usable' and src.get('path') in ('$', 'reminders'):
        return None if state == 'missing' else state != 'failed'
    if (node.get('op') == 'count' and src.get('path') == 'reminders'
            and node.get('where', {}) == ref.get('where', {}) and type(node.get('value')) is int):
        return count == node['value'] if state == 'complete' else None
    return _UNSUPPORTED


def selection(turn, call, state, count):
    cond = call.get('condition') or {}
    args = call.get('arguments', {})
    ident = args.get('reminder_id')
    ref = ident.get('$tool_state') if isinstance(ident, dict) else None
    if not isinstance(ref, dict) or not isinstance(cond, dict) or cond.get('when') not in ('met','conflict'):
        return None
    # Even a perfectly matched count and write can both target the wrong title.
    text = str(turn.get('text', ''))
    titles = re.findall(r'提醒(?:写的是|内容是|名称是|名叫)[“「"]?([^。！？，；,.!?;”」"]{1,60})', text)
    titles += re.findall(r'[“「"]([^”」"]{1,60})[”」"]的?提醒', text)
    where = ref.get('where', {})
    if (len(set(titles)) == 1 and isinstance(where, dict)
            and where.get('text') != titles[0].strip()):
        return None
    # A single ID lookup cannot establish uniqueness across a list of names.
    if isinstance(where, dict) and where.get('text'):
        calls = turn.get('tool_policy', {}).get('calls', [])
        reads = [c for c in calls if c.get('name') == 'get_reminders']
        origin = ref.get('origin') or {}
        index = origin.get('call', 0) if isinstance(origin, dict) else None
        if type(index) is int and 0 <= index < len(reads) and 'reminder_id' in reads[index].get('arguments', {}):
            return None
    b = next((b for b in turn.get('branches', []) if b.get('id') == cond.get('branch')), {})
    val = _evaluate(b.get('predicate'), ref, call['name'], state, count)
    if val is _UNSUPPORTED:
        return None
    # False here means "not mandatory", including unknown platform states.
    return val is not None and val == (cond['when'] == 'met')


def _thresholds(node):
    if isinstance(node, dict):
        if node.get('op') == 'count' and type(node.get('value')) is int:
            yield node['value']
        for field in ('all','any','not'):
            yield from _thresholds(node.get(field))
    elif isinstance(node, list):
        for term in node:
            yield from _thresholds(term)


def audit_unique(turn, call, branch, warn):
    predicate = branch.get('predicate')
    if predicate is None:
        # A documented semantic branch may be necessary for fuzzy matches.
        return
    # Equality predicates partition the integers into their thresholds and
    # a residual class. Include a witness outside all declared thresholds.
    limits = {0, 1, 2, *_thresholds(predicate)}
    limits.add(max(limits)+1)
    probes = [('complete', n) for n in sorted(limits)] + [('partial',1), ('failed',1), ('missing',0)]
    for state, count in probes:
        result = selection(turn, call, state, count)
        if result is None:
            warn('BR-13', '唯一条件无法按题面对象、查询范围、筛选条件和查询序号核验', 'branches',
                 '核对计数与原编号是否同源。复杂分支需给出独立对照和授权依据', 'pending')
            return
        if result != (state == 'complete' and count == 1):
            witness = {'partial':'分页未查全', 'failed':'查询失败', 'missing':'缺少回执'}.get(state, f'完整查询 {count} 条')
            warn('BR-13', f'{witness}时，写入条件与唯一授权冲突', 'branches',
                 '仅允许完整且唯一的同一查询结果触发写入', 'error')
            return
    replies = turn.get('points', {}).get('reply', [])
    if replies and re.search(r'多条|好几条|没有.{0,8}告诉|先问|查不到|没找到', turn['text']):
        if all(isinstance(p, dict) and p.get('condition') == call.get('condition') for p in replies):
            warn('BR-12', '全部回复考点仅在允许写入时生效，非唯一时的回答要求未被核对',
                 'points.reply', '为查无、多条、失败和待确认的实际答复保留适用判据', 'error')
