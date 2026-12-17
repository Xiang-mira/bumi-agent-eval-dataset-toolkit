"""Plan and join whole case groups. Internal probes never contribute to quotas."""
from copy import deepcopy
from collections import Counter
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import coverage_plan

from dataset_io import make_grid, point, CTX, DIM, LEVELS, PARENT, REV, SCENES, TOOLS
from review_state import digest, flatten
from sample_cases import mapped_case, remap_batch, _REF

_TOOL_LIST = re.compile(
    r'(?<![A-Za-z0-9_.])(?:batch\.)?tools\s*(?:=(?!=)|(?:为|必须同序为|同序为|[:：])(?=\s*\[))\s*')


# Only direct assignments are planning input. Quoted examples and unrelated
# dotted keys must not grant an identity or enable memory for all groups.
_SHARED = re.compile(
    r'(?<![A-Za-z0-9_.])(?:batch\.)?(identity|timezone|memory|schema|revision)\s*=(?!=)\s*')
# Free-form metadata belongs to the commission, never to the first author
# that happens to finish. Require a qualified name for these common words.
_METADATA = re.compile(r'(?<![A-Za-z0-9_.])batch\.(environment|profile|date|initial_state)\s*=(?!=)\s*')
_LITERAL = re.compile(
    r'(?s:```.*?(?:```|$)|~~~.*?(?:~~~|$)|`[^`]*`)|'
    r'''"(?:[^"\\]|\\.)*"|(?<![A-Za-z0-9])'(?:[^'\\]|\\.)*'|“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』''')
_BARE = re.compile(r'[A-Za-z0-9_+./:@-]+')
_SHARED_FIELDS = ('identity','profile','timezone','memory','initial_state','date','environment',
                  'tools','schema','revision')


def blind_context(doc):
    """Separate private queues when authors disagree about grants or shared facts."""
    cfg = doc['batch']
    fields = {k:cfg[k] for k in _SHARED_FIELDS if k in cfg}
    if fields.get('revision') == REV[:7]:
        fields['revision'] = REV
    return digest(fields)


def _assignments(text, pattern):
    """A literal containing a sample assignment is data, not a declaration."""
    literals = iter(_LITERAL.finditer(text))
    literal = next(literals, None)
    for match in pattern.finditer(text):
        while literal and match.start() >= literal.end():
            literal = next(literals, None)
        if not literal or match.start() < literal.start():
            yield match


def _unique_metadata(pairs):
    obj = dict(pairs)
    if len(obj)!=len(pairs):
        raise ValueError('共享条件字段重复')
    return obj


def _declared_value(text, match, label):
    key = match[1]
    start = match.end()
    if text.startswith('"', start) or (
            key in ('profile','initial_state') and text.startswith(('{','['),start)):
        try:
            value, end = json.JSONDecoder(object_pairs_hook=_unique_metadata).raw_decode(text,start)
            json.dumps(value,ensure_ascii=False,allow_nan=False).encode('utf8')
        except ValueError as exc:
            raise ValueError(f'{label} batch.{key} 声明不完整') from exc
    else:
        if match.re is _METADATA:
            raise ValueError(f'{label} batch.{key} 须以 JSON 字符串或受支持的结构明确声明')
        token = _BARE.match(text, start)
        if not token:
            raise ValueError(f'{label} batch.{key} 请明确赋值，文本用 JSON 双引号')
        value, end = token[0], token.end()
        if key == 'memory' and value in ('true', 'false'):
            value = value == 'true'
    if (match.re is _METADATA and end<len(text) and
            not re.match(r'[\s,，。;；！、]',text[end])):
        raise ValueError(f'{label} batch.{key} 声明不完整')
    if end < len(text) and re.match(r'[A-Za-z0-9_@=+"%]', text[end]):
        raise ValueError(f'{label} batch.{key} 声明不完整')
    if key == 'memory':
        if type(value) is not bool:
            raise ValueError(f'{label} batch.memory 请使用布尔值 true 或 false')
    elif isinstance(value,(dict,list)):
        if not value:
            raise ValueError(f'{label} batch.{key} 请明确提供内容或省略')
    elif not value.strip() or value.strip() != value:
        raise ValueError(f'{label} batch.{key} 不可为空或带首尾空白')
    elif key == 'timezone':
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f'{label} batch.timezone 需要有效的时区标识') from exc
    return value


def _agrees(field, a, b):
    if field == 'revision' and a in (REV, REV[:7]) and b in (REV, REV[:7]):
        return True
    return digest(a) == digest(b)  # bool and int are distinct in a JSON contract.


def shared_context(parts, request, tool_scope):
    """Freeze explicit batch conditions before dispatch. Never guess a grant."""
    context = dict(schema='v3', revision=REV[:7])
    parts = parts or []
    declarations = [('整批', request)] + [
        (f'第{i}组', part.get('request', '')) for i, part in enumerate(parts, 1)]
    for label, text in declarations:
        for match in (*_assignments(text, _SHARED), *_assignments(text, _METADATA)):
            key = match[1]
            value = _declared_value(text, match, label)
            if key in context and not _agrees(key, context[key], value):
                raise ValueError(f'{label} batch.{key} 与整批声明或平台版本不一致')
            if key != 'revision' or value == REV:
                context[key] = value
    scope = declared_tools(parts, request)
    if tool_scope is not None:
        frozen = declared_tools([dict(tools=tool_scope)])
        if scope is not None and frozen != scope:
            raise ValueError('整批 batch.tools 与冻结工具清单不一致')
        scope = frozen
    if scope is not None:
        context['tools'] = scope
    return context


def context_failures(doc, context, *, planned=False):
    """Apply only uncontroversial defaults on a private draft; reject edits atomically."""
    batch = doc.get('batch') if isinstance(doc, dict) else None
    if not isinstance(batch, dict):
        return ['需要完整的 batch、cases 底稿']
    problems = []
    if planned:
        for field in ('environment','date','profile','initial_state'):
            if field in batch and field not in context:
                problems.append(f'batch.{field} 未由整批声明。不得自设共享条件，将本会话的执行步骤放到 execution')
    for key, value in context.items():
        if key in batch and not _agrees(key, batch[key], value):
            prefix = 'MAP-01 ' if key in ('schema','revision') else ''
            problems.append(f'{prefix}batch.{key} 与冻结声明不符，须保持 ' +
                            json.dumps(value, ensure_ascii=False))
    if not problems:
        for key, value in context.items():
            if key not in batch:
                batch[key] = deepcopy(value)
    return problems


def declared_tools(parts, request=''):
    """Resolve explicit list declarations only. Quotas and examples cannot grant capabilities."""
    scope=None
    def bind(names,label):
        nonlocal scope
        if not isinstance(names,list) or any(not isinstance(t,str) or t not in TOOLS for t in names):
            raise ValueError(f'{label} batch.tools 应为不含未知工具的数组')
        if len(names)!=len(set(names)):
            raise ValueError(f'{label} batch.tools 有重复工具')
        if scope is not None and scope!=names:
            raise ValueError(f'{label} batch.tools 与其他声明不一致，请统一整批工具清单与顺序')
        scope=list(names)
    def parse(text,label):
        for match in _assignments(text, _TOOL_LIST):
            try:
                names,end=json.JSONDecoder().raw_decode(text,match.end())
            except ValueError as exc:
                raise ValueError(f'{label} batch.tools 必须是合法的 JSON 数组') from exc
            if re.match(r'[A-Za-z0-9_@=+"%]|\s*\+\s*\[',text[end:]):
                raise ValueError(f'{label} batch.tools 必须是单个完整 JSON 数组')
            bind(names,label)
    parse(request,'整批')
    for i,part in enumerate(parts or [],1):
        label=f'第{i}组'
        if 'tools' in part:
            bind(part['tools'],label)
        parse(part.get('request',''),label)
    return scope


def tool_failures(doc,scope):
    """Exact frozen inventory is checked even if no tool happens to be called."""
    if scope is None:
        return []
    batch=doc.get('batch') if isinstance(doc,dict) else None
    if not isinstance(batch,dict) or batch.get('tools')!=scope:
        return ['batch.tools 与冻结声明不符，必须同序为 '+json.dumps(scope,ensure_ascii=False)]
    return []


def volumes(total, maximum, *, workers=1):
    """Balance independent requests without fragmenting a small batch."""
    if type(total) is not int or total<1 or type(maximum) is not int or maximum<1:
        raise ValueError('轮数应为正整数')
    if type(workers) is not int or not 1 <= workers <= 8:
        raise ValueError('出题并发数应在 1 到 8 之间')
    groups = (total + maximum - 1) // maximum
    if groups > 1:
        groups = max(groups, min(workers, total // 5))
    size, remainder = divmod(total, groups)
    for i in range(groups):
        yield size + (i < remainder)


def _exact(quotas, axis, allowed):
    """Leave ranges and malformed input to the common feasibility check."""
    values = quotas.get(axis, {})
    if not isinstance(values, dict) or not set(values) <= set(allowed):
        return None
    targets = {}
    for key, value in values.items():
        if (isinstance(value, list) and len(value) == 2 and all(type(x) is int for x in value)
                and 0 <= value[0] <= value[1]):
            if value[0] != value[1]:
                continue  # A range must not suppress an exact quota on a different label.
            value = value[0]
        if type(value) is not int or value < 0:
            return None
        targets[key] = value
    return targets


def _take(slots, count, *, tail=False, spread=False):
    """Partition an exact count once. A slot cannot serve two exclusive labels."""
    capacity = sum(slots)
    if not 0 <= count <= capacity:
        raise ValueError('自动分组无法同时满足整批配额，请核对数量或明确指定 --plan')
    result = [0] * len(slots)
    indices = reversed(range(len(slots))) if tail else range(len(slots))
    for i in indices:
        available = slots[i]
        amount = (count * available + capacity // 2) // capacity if spread and capacity else count
        result[i] = min(available, amount)
        slots[i] -= result[i]
        count -= result[i]
        capacity -= available
    return result


def _memory_sizes(sizes, total, maximum, low, high, same_cap, cross_min):
    """Fit source turns and reserve a same-session target in each later memory group."""
    minimum = (total + maximum - 1) // maximum
    fallback = None
    for groups in range(min(len(sizes), total-low), minimum-1, -1):
        base, extra = divmod(total, groups)
        balanced = [base+1] * extra + [base] * (groups-extra)
        for width in range(1, min(groups, same_cap+1)+1):
            # Cross-session quotas alone do not prohibit additional same-session targets.
            count = max(low, cross_min + width - 1)
            if count > min(high, total-groups):
                break
            if count > width * (maximum-1):
                continue
            small = (base-1)*width
            if (balanced[-1] > 1 and small + max(0, width+extra-groups) >= count):
                return balanced, count
            if small + min(width, extra) >= count:
                return balanced[::-1], count
            # A strict cross-session tail may fit only with an uneven layout.
            # Prefer a balanced solution if any lower concurrency permits one.
            if fallback is None and width < groups:
                tail = count + width
                head = total - tail
                if groups-width <= head <= (groups-width)*maximum:
                    a,b = divmod(head, groups-width)
                    c,d = divmod(tail, width)
                    split = [a+1]*b + [a]*(groups-width-b) + [c]*(width-d) + [c+1]*d
                    fallback = split, count
    if fallback:
        return fallback
    raise ValueError('自动分组无法为记忆配额保留组内来源轮，请调整分组上限或明确指定 --plan')


def _auto_parts(total, maximum, workers, quotas):
    sizes = list(volumes(total, maximum, workers=workers))
    plain = [dict(turns=n, request='') for n in sizes]
    if len(sizes) == 1 or not isinstance(quotas, dict) or not quotas:
        return plain
    scenes = _exact(quotas, 'scenes', SCENES)
    tasks = _exact(quotas, 'tasks', PARENT)
    context = _exact(quotas, 'context', CTX)
    dimensions = _exact(quotas, 'dimensions', DIM.values())
    difficulty = _exact(quotas, 'difficulty', LEVELS)
    memory = PARENT['记忆检索']
    memory_dim = DIM['context_memory']
    # Scene, task, context and the memory dimension constrain the same slots.
    # Do not turn an interval or an unspecified label into a new hard quota.
    linked = None not in (scenes, tasks, context, dimensions)
    if linked:
        fixed = {scene: sum(tasks[t] for t in children) for scene, children in SCENES.items()
                 if all(t in tasks for t in children)}
        fixed.update(scenes)
        if set(SCENES) - set(fixed) == {memory}:
            fixed[memory] = total - sum(fixed.values())
        def limits(axis, key):
            value = quotas.get(axis, {}).get(key, [0,total])
            return (value,value) if type(value) is int else value

        def axis_bounds(axis, keys):
            pairs = [limits(axis,key) for key in keys]
            return sum(a for a,_ in pairs), sum(b for _,b in pairs)

        # Reserve only what is necessary. Ranges stay whole-batch constraints.
        ordinary = [label for label in DIM.values() if label != memory_dim]
        bounds = [limits('scenes',memory), limits('dimensions',memory_dim),
                  axis_bounds('tasks',SCENES[memory]), axis_bounds('context',CTX),
                  (max(0,total-axis_bounds('dimensions',ordinary)[1]),total)]
        if memory in fixed:
            bounds.append((fixed[memory],fixed[memory]))
        required = max(low for low,_ in bounds)
        ceiling = min(high for _,high in bounds)
        if required > ceiling:
            raise ValueError('记忆场景、任务、上下文与维度配额冲突，请核对 --quotas 或明确指定 --plan')
        if required:
            sizes, required = _memory_sizes(sizes, total, maximum, required, ceiling,
                                            limits('context',CTX[0])[1], limits('context',CTX[1])[0])
    assigned = [{} for _ in sizes]

    def set_counts(axis, label, values):
        for q, value in zip(assigned, values, strict=True):
            q.setdefault(axis, {})[label] = value

    if linked:
        available = list(sizes)
        reserved = _take([n-1 for n in sizes], required, tail=True)
        for i, n in enumerate(reserved):
            available[i] -= n
        # Keep related tasks together. Leave conversation turns near the end for
        # memory sources, without manufacturing an extra user requirement.
        order = [s for s in SCENES if s not in (memory,'闲聊与陪伴')] + ['闲聊与陪伴',memory]
        for scene in order:
            children = [t for t in SCENES[scene] if t in tasks]
            if scene=='闲聊与陪伴' and '日常交流' in children and any(reserved):
                # Keep natural fact providers available when memory sessions start.
                children.sort(key=lambda t:t=='日常交流')
            if scene == memory:
                slots = list(reserved)
            else:
                need = scenes.get(scene, sum(tasks[t] for t in children))
                slots = _take(available, need)
            if scene in scenes:
                set_counts('scenes', scene, slots)
            for task in children:
                set_counts('tasks', task, _take(slots, tasks[task]))
        if context:
            # Each memory group after the first must begin with a session that
            # supplies its own fact and uses it in that same session (MEM-04).
            start = next((i for i,n in enumerate(reserved) if n), len(sizes))
            minimum = [int(i > start) for i in range(len(sizes))]
            slots = [n-m for n,m in zip(reserved, minimum, strict=True)]
            if CTX[0] in context:
                extra = _take(slots, context[CTX[0]] - sum(minimum), tail=True)
                set_counts('context', CTX[0], [a+b for a,b in zip(minimum, extra, strict=True)])
            if CTX[1] in context:
                set_counts('context', CTX[1], _take(slots, context[CTX[1]]))
        free = [n-m for n,m in zip(sizes, reserved, strict=True)]
        for label in DIM.values():
            if label not in dimensions:
                continue
            count = dimensions[label]
            # Cover non-memory turns first when every ordinary dimension is
            # bounded. Additional scoring dimensions may overlap on a turn.
            if label == memory_dim:
                values = reserved
            elif set(DIM.values()) - set(quotas.get('dimensions',{})) <= {memory_dim}:
                first = _take(free, min(count, sum(free)), spread=True)
                remaining = [n-a for n,a in zip(sizes, first, strict=True)]
                extra = _take(remaining, count-sum(first), spread=True)
                values = [a+b for a,b in zip(first, extra, strict=True)]
            else:
                values = _take(list(sizes), count, spread=True)
            set_counts('dimensions', label, values)
    if difficulty:
        free = list(sizes)
        for label in LEVELS:
            if label in difficulty:
                set_counts('difficulty', label, _take(free, difficulty[label], spread=True))
    # Tool counts are not turn counts and never grant tool use.
    return [dict(turns=n, request='', **({'quotas': q} if q else {}))
            for n, q in zip(sizes, assigned, strict=True)]


def plan(total, maximum, parts, *, workers=1, quotas=None, offset=0):
    if type(total)!=int or total<1 or type(maximum)!=int or maximum<1:
        raise ValueError('轮数和分组大小应为正整数')
    if type(workers)!=int or not 1<=workers<=8:
        raise ValueError('出题并发数应在 1 到 8 之间')
    if parts is None:
        import session_plan
        parts = session_plan.compose(total, maximum, quotas, offset)
        if parts is None:
            # No complete scene inventory. Preserve specialist and flexible briefs.
            parts = _auto_parts(total, maximum, workers, quotas)
    if (not isinstance(parts,list) or not parts or
        any(not isinstance(p,dict) or set(p)-{'request','turns','quotas','tools','session_lengths','coverage','quality','mix','outline'} or
            type(p.get('turns'))!=int or not 1<=p['turns']<=32 or
            not isinstance(p.get('request',''),str) for p in parts)
        or sum(p['turns'] for p in parts)!=total):
        raise ValueError('计划的各组需要完整依赖且轮数之和须等于目标')
    return coverage_plan.validate_parts(parts)


def merge(parts,quotas=None):
    if not parts:
        raise ValueError('没有完整会话')
    batch={}
    cases=[]
    reference=None
    rows=0
    for doc in parts:
        config=doc['batch']
        # Never merge unrelated identities, tool grants, clocks or execution contexts.
        for k,v in config.items():
            if k in ('sessions','turns','execution','quotas','purpose','notes'):
                continue
            if k in ('resolutions','followups','protect','mode','sample_note'):
                raise ValueError('新建分组不得自带豁免、保护、复核或抽样记录')
            if k in batch and not _agrees(k, batch[k], v):
                raise ValueError('分组间批次前提不一致 '+k)
            batch[k]=deepcopy(v)
        if reference is not None:
            for k in _SHARED_FIELDS:
                if (k in reference) != (k in config) or not _agrees(k, reference.get(k), config.get(k)):
                    raise ValueError('合并不能替其他分组增加授权或更改前提 '+k)
        reference=config
        renumber={c['sample_id']:f'Session-{len(cases)+i:03d}' for i,c in enumerate(doc['cases'],1)}
        if len(renumber)!=len(doc['cases']):
            raise ValueError('分组内出现重复题号')
        for case in doc['cases']:
            cases.append(mapped_case(case,renumber,rows+2))
            rows+=len(case['turns'])
        if config.get('execution'):
            local={'execution':config['execution']}
            remap_batch(local,renumber,group=True)
            batch.setdefault('execution',[]).extend(local['execution'])
    batch.update(sessions=len(cases),turns=rows)
    if quotas:
        batch['quotas']=quotas
    return dict(batch=batch,cases=cases)


def _verified_turn(before, after, mapping):
    """Compare dialogue and score text against original tokens, independent of mapped_case."""
    def matches(original, current, dialogue):
        if not isinstance(original,str) or not isinstance(current,str):
            return False
        start=0
        chunks=[]
        for token in _REF.finditer(original):
            if dialogue and not re.match(r'\s*/?\s*T\d{2,}(?!\d)',original[token.end():],re.I):
                continue  # Bare IDs in speech may be product or parcel numbers.
            target=mapping.get('Session-'+token[2])
            if not target:
                return False
            chunks.extend((original[start:token.start(2)],target.removeprefix('Session-')))
            start=token.end(2)
        chunks.append(original[start:])
        return ''.join(chunks)==current
    if any(not matches(before.get(k,''),after.get(k,''),True) for k in ('text','reply')):
        return False
    left,right=before.get('points',{}),after.get('points',{})
    if left.keys()!=right.keys():
        return False
    for dim, pairs in left.items():
        if len(pairs)!=len(right[dim]):
            return False
        for old,new in zip(pairs,right[dim]):
            a,b=point(old),point(new)
            if any(not matches(a.get(k),b.get(k),False) for k in ('yes','no')):
                return False
    return True


def numbering(parts, merged):
    """Verify the actual rewrite, including the target of each backward reference."""
    offset = 0
    result = {}
    for index, part in enumerate(parts, 1):
        mapping = {}
        seen = {}
        for n, case in enumerate(part['cases'], 1):
            local = f'Session-{n:03d}'
            if case['sample_id'] != local:
                raise ValueError('分组会话编号须从 Session-001 连续递增')
            mapping[local] = f'Session-{offset+n:03d}'
        for case in part['cases']:
            sid = case['sample_id']
            current = merged['cases'][offset]
            if current['sample_id'] != mapping[sid] or len(current['turns']) != len(case['turns']):
                raise ValueError('合并会话编号或轮次不匹配')
            for n, (before, after) in enumerate(zip(case['turns'], current['turns'], strict=True), 1):
                local = f'{sid}/T{n:02d}'
                key = f'{mapping[sid]}/T{n:02d}'
                refs = before.get('sources', [])
                if (any(r not in seen for r in refs) or [seen[r] for r in refs] != after.get('sources', [])
                        or not _verified_turn(before,after,mapping)):
                    raise ValueError('合并前后的题面、判据或来源引用不一致 '+key)
                result[key] = dict(group=index, local=local, global_key=key,
                                   local_sources=list(refs), sources=list(after.get('sources', [])))
                seen[local] = key
            offset += 1
    if offset != len(merged['cases']):
        raise ValueError('合并会话数量不匹配')
    return result


def group_failures(doc, parts, tool_scope=None, *, first_group=1, designs=None, request=""):
    """Recheck the original per-group limits after joining or revising complete cases."""
    failures=tool_failures(doc,tool_scope if tool_scope is not None else declared_tools(parts))
    if failures:
        return failures
    if not parts:
        return []
    from bumi import check_targets
    rows = make_grid(doc)
    if designs is not None and len(designs)!=len(rows):
        return ['逐轮考点数量与当前题稿不一致']
    cases = iter(doc['cases'])
    offset = 0
    for index, part in enumerate(parts, first_group):
        group, count = [], 0
        while count < part['turns']:
            case = next(cases, None)
            if case is None or not case['turns']:
                return [f'第{index}组缺少完整会话']
            group.append(case)
            count += len(case['turns'])
        if count != part['turns']:
            return [f'第{index}组与已冻结的会话边界不一致']
        failures.extend(coverage_plan.issues(part, group, index))
        if designs is not None and part.get('quality')=='integrated':
            # A locked witness must remain valid after local resubmission,
            # renumbering, approved edits and at release, not only on first draft.
            import language_checks
            try:
                language_checks.verify(group,designs[offset:offset+count],request+' '+part.get('request',''))
            except ValueError as exc:
                failures.append(str(exc))
        if part.get('quotas'):
            findings = []
            local = dict(batch=dict(doc['batch'], quotas=part['quotas']), cases=group)
            check_targets(local, rows[offset:offset+count], findings)
            failures.extend(f"第{index}组 {issue['code']} {issue['reason']}" for issue in findings)
        offset += count
    if next(cases, None) is not None or offset != len(rows):
        return ['合并后的题稿与已冻结的分组数量不匹配']
    return failures


def classify(old,updated,problems,approved=False):
    """Prohibit weakening an objective as a way of 'fixing' a rubric."""
    if approved:
        return
    if old.get('text')!=updated.get('text') or old.get('task')!=updated.get('task'):
        raise ValueError('改动用户原话或考查任务需要明确授权')
    if set(old.get('points',{}))-set(updated.get('points',{})):
        raise ValueError('不得删除原有考查维度')
    if old.get('difficulty')!=updated.get('difficulty') and not any(
            p['code'].startswith('DIFF-') or p['field'] in ('difficulty','D') or p['code']=='DIFF-01' for p in problems):
        raise ValueError('未经定档纠错授权，不得改变难度')
    for dimension,ps in old.get('points',{}).items():
        if len(updated.get('points',{}).get(dimension,[]))<len(ps) and not any(
            p['code'] in ('POINT-05','TOOL-23') for p in problems):
            raise ValueError('不能通过删除条款消除告警')


def summary(doc,issues,changed):
    rows=make_grid(doc)
    keys=set(flatten(doc))
    by_key={p['key'] for p in issues if p.get('key')}
    if any(not p.get('key') for p in issues):
        by_key=keys
    return dict(sessions=len(doc['cases']),turns=len(rows),affected=len(keys&by_key),
                changed=len(set(changed)&keys),difficulty=dict(Counter(r[3] for _,r in rows)),
                scenes=dict(Counter(r[1] for _,r in rows)),
                tasks=dict(Counter(r[2] for _,r in rows)),
                quotas=doc['batch'].get('quotas',{}))
