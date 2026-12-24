"""按完整会话抽测。轮数与来源依赖是硬条件，覆盖多样性用于择优。"""
import re
from copy import deepcopy
from functools import lru_cache

from dataset_io import PARENT, DIM


# 短写 S001 必须带轮次。普通编号 S001 和编号中的数字都不改。
_REF = re.compile(
    r"(?<![A-Za-z0-9_])(Session-|S(?=\d{3,}\s*/?\s*T\d{2,}(?!\d)))"
    r"(\d{3,})(?=\s*/?\s*T\d{2,}(?!\d)|[^A-Za-z0-9_]|$)", re.I,
)


def _rewrite(case, visit):
    """仅处理题目中的人读引用，跳过机器 ID、工具实参和条件表达式。"""
    def dialogue(match):
        # A bare product or tracking number in speech is not a session reference.
        suffix=match.string[match.end():]
        return visit(match) if re.match(r'\s*/?\s*T\d{2,}(?!\d)',suffix,re.I) else match[0]

    def walk(value, prose=False, *, memory=False):
        if isinstance(value, str) and prose:
            return _REF.sub(dialogue if prose=='dialogue' else visit, value)
        if isinstance(value, dict):
            return {k: walk(v, 'dialogue' if k in {'text','reply'} and isinstance(v,str) else
                                    k in {"task_goal", "expected_behavior", "text", "reply",
                                     "basis", "yes", "no", "requirement", "review",
                                     "evidence", "sources", "points", "source", "last_mention", "special_rules"}
                                    or (memory and k == "scope") or (prose and k in DIM),
                            memory=k == 'memory')
                    if k not in {"arguments", "rules", "predicate", "preconditions", "result"}
                    else deepcopy(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, prose, memory=memory) for v in value]
        return value

    # A target ID can also be a local ID. Every text field, including [yes, no]
    # pairs inside each dimension of points, must pass through the mapping once.
    return walk(case)


def _graph(cases):
    """以整数位集保存直接依赖与传递依赖，允许同一会话引用更早的轮次。"""
    seen, positions, ancestors, links = set(), {}, [], [0] * len(cases)
    for i, case in enumerate(cases):
        sid = case.get("sample_id")
        if not isinstance(sid, str) or not re.fullmatch(r"Session-\d{3,}", sid) or sid in positions:
            raise ValueError(f"第 {i+1} 个会话的编号缺失、重复或格式错误")
        if not isinstance(case.get("turns"), list) or not case["turns"]:
            raise ValueError(f"{sid} 缺少完整轮次")
        positions[sid] = i
        deps = set()
        for n, turn in enumerate(case["turns"], 1):
            here = f"{sid}/T{n:02}"
            refs = turn.get("sources", [])
            if not isinstance(refs, list):
                raise ValueError(f"{here} 的 sources 应为来源轮次列表")
            for ref in refs:
                if not isinstance(ref, str) or ref not in seen:
                    raise ValueError(f"{here} 的来源缺失或不早于目标轮 {ref}")
                deps.add(positions[ref.split("/")[0]])
            seen.add(here)

        # 裸会话号也可出现在审校文字中，避免来源被抽掉后旧号指向另一题。
        def remember(match):
            key = "Session-" + match[2]
            if key in positions:
                deps.add(positions[key])
            return match[0]

        _rewrite(case, remember)
        deps.discard(i)
        closure = 1 << i
        for j in deps:
            links[i] |= 1 << j
            links[j] |= 1 << i
            closure |= ancestors[j]
        ancestors.append(closure)
    return links, ancestors


def _bits(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


def _features(cases):
    """会话长度按本批实际长度排序分组，避免把历史配额套给新题。"""
    lengths = sorted({len(case["turns"]) for case in cases})
    buckets = {n: rank * 3 // len(lengths) for rank, n in enumerate(lengths)}
    tokens = {}
    features = []
    for case in cases:
        labels = {("length", buckets[len(case["turns"])])}
        for turn in case["turns"]:
            task = turn.get("task")
            labels.update({("scene", PARENT.get(task)), ("task", task),
                           ("level", turn.get("difficulty")), ("memory", turn.get("context"))})
            labels.update(("dimension", d) for d, items in turn.get("points", {}).items() if items)
            policy = turn.get("tool_policy", {})
            labels.update(("tool", c.get("name")) for c in policy.get("calls", []))
            labels.add(("mode", policy.get("mode")))
        features.append(sum(tokens.setdefault(label, 1 << len(tokens))
                            for label in sorted(filter(lambda item: item[1], labels))))
    groups = {name: sum(bit for (kind, _), bit in tokens.items() if kind == name)
              for name in {kind for kind, _ in tokens}}

    @lru_cache(maxsize=8192)
    def score(mask):
        # 二级任务和工具种类较多，按各类在原题库中的覆盖比例比较。
        return sum((mask & group).bit_count() * 1000 // group.bit_count()
                   for group in groups.values())

    return features, groups.get("scene", 0), score


def _choose(cases, target):
    links, ancestors = _graph(cases)
    weights = [len(case["turns"]) for case in cases]
    total = sum(weights)
    all_cases = (1 << len(cases)) - 1
    if target == total:
        return all_cases
    if target > total:
        raise ValueError(f"无法抽取 {target} 轮，全部会话共 {total} 轮，少 {target-total} 轮")
    # 原顺序的每个前缀都满足依赖，上方最近可行值至多超过一个会话。
    limit = target + max(weights) - 1
    features, scenes, score = _features(cases)
    descendants = [0] * len(cases)
    for i in reversed(range(len(cases))):
        descendants[i] |= 1 << i
        for j in _bits(links[i] & ((1 << i) - 1)):
            descendants[j] |= descendants[i]

    # 按轮数、已覆盖一级场景保留一个代表。先保证精确解不丢，再比较其他覆盖。
    empty = {(0, 0): (0, 0)}

    def add(options, count, labels, chosen):
        key = (count, labels & scenes)
        old = options.get(key)
        if old is None or score(labels) > score(old[0]):
            options[key] = (labels, chosen)

    def components(remaining):
        while remaining:
            part = todo = remaining & -remaining
            while todo:
                i = (todo & -todo).bit_length() - 1
                todo &= todo - 1
                new = links[i] & remaining & ~part
                todo |= new
                part |= new
            remaining ^= part
            yield part

    def solve(mask):
        if not mask:
            return empty
        # 独立部分按轮数合并。若两个目标共用同一来源，仍可各自取舍。
        parts = list(components(mask))
        if len(parts) > 1:
            options = empty
            for part in parts:
                choices = solve(part)
                combined = dict(options)
                for (n, _), (labels, chosen) in options.items():
                    for (m, _), (extra, ids) in choices.items():
                        if m and n + m <= limit:
                            add(combined, n + m, labels | extra, chosen | ids)
                options = combined
            return options

        def priority(i):
            up = (ancestors[i] & mask).bit_count()
            down = (descendants[i] & mask).bit_count()
            return min(up, down), (links[i] & mask).bit_count()

        # 选择会话必须带上所有来源。排除会话则只能排除依赖它的目标。
        pivot = max(_bits(mask), key=priority)
        options = dict(solve(mask & ~descendants[pivot]))
        required = mask & ancestors[pivot]
        weight = labels = 0
        for i in _bits(required):
            weight += weights[i]
            labels |= features[i]
        if weight <= limit:
            for (n, _), (extra, ids) in solve(mask ^ required).items():
                if n + weight <= limit:
                    add(options, n + weight, labels | extra, required | ids)
        return options

    choices = solve(all_cases)
    exact = [(s.bit_count(), score(f), mask) for (n, s), (f, mask) in choices.items() if n == target]
    if exact:
        return max(exact)[-1]
    counts = {n for n, _ in choices}
    lower = max(n for n in counts if n < target)
    upper = min(n for n in counts if n > target)
    hints = [f"{upper} 轮（多 {upper-target} 轮）"]
    if lower:
        hints.insert(0, f"{lower} 轮（少 {target-lower} 轮）")
    raise ValueError(f"保留完整会话及来源后无法抽取 {target} 轮，可选 " + "、".join(hints))


_RANGE = r'Session-\d{3,}(?: 至 Session-\d{3,})?'
_SCOPE = re.compile(rf'^【适用会话 ({_RANGE}(?:、{_RANGE})*)】')


def _scope_label(sessions):
    """Do not expand an old group's scope over newly inserted sessions."""
    ranges = []
    for sid in sorted(set(sessions), key=lambda s: int(s[8:])):
        if ranges and int(sid[8:]) == int(ranges[-1][1][8:]) + 1:
            ranges[-1][1] = sid
        else:
            ranges.append([sid, sid])
    names = '、'.join(a if a == b else a+' 至 '+b for a,b in ranges)
    return '【适用会话 '+names+'】'


def remap_batch(batch, mapping, *, group=False):
    """Rewrite explicit references. Never guess the meaning of a removed prose step."""
    def rename(m):
        old = 'Session-' + m[2]
        if old not in mapping:
            raise ValueError('执行说明提及未入选的 ' + old + '，请先拆分步骤并核实依赖')
        return m[1] + mapping[old].split('-')[1]

    for field in ('protect', 'followups', 'execution'):
        if field not in batch:
            continue
        steps = batch[field]
        if not isinstance(steps, list) or not all(isinstance(x, str) for x in steps):
            raise ValueError(field + ' 须为文本列表')
        scoped = field=='execution'
        default = _scope_label(mapping.values()) if group and scoped else ''
        updated = []
        for step in steps:
            label = default
            marker = _SCOPE.match(step) if scoped else None
            if marker:
                # Generated ranges may be clipped for sampling. Never clip or
                # discard a reference in the instruction itself.
                kept = []
                for part in marker[1].split('、'):
                    endpoints = part.split(' 至 ')
                    lo,hi = int(endpoints[0][8:]),int(endpoints[-1][8:])
                    if lo>hi or (group and any(sid not in mapping for sid in endpoints)):
                        raise ValueError('无效的执行说明会话范围 '+part)
                    kept.extend(new for old,new in mapping.items() if lo<=int(old[8:])<=hi)
                if not kept:
                    continue
                label = _scope_label(kept)
                step = step[marker.end():]
            if not step.strip():
                raise ValueError(field+' 不得包含空白步骤')
            if not group and re.fullmatch(r'Session-\d{3,}(?:/T\d{2,})?', step) and step.split('/')[0] not in mapping:
                continue
            updated.append(label + _REF.sub(rename, step))
        batch[field] = updated


def mapped_case(case, mapping, first_row):
    def replace(match):
        ref = 'Session-' + match[2]
        if ref not in mapping:
            raise ValueError(f'重编号后仍有未关联的会话引用 {ref}，请核对来源')
        return match[1] + mapping[ref].split('-')[1]

    updated = _rewrite(case, replace)
    updated['sample_id'] = mapping[case['sample_id']]
    for row, t in enumerate(updated['turns'], first_row):
        for group in t.get('tool_score_groups', []):
            if isinstance(group.get('source'), dict):
                group['source']['row'] = row
    return updated


def align_append(base, new, protect):
    """Match unchanged sessions in order, allowing only ID/reference and source-row shifts."""
    from review_state import digest
    mapping, matched = {}, []
    cursor, row = 0, 2
    for old in base['cases']:
        while cursor < len(new['cases']):
            c = new['cases'][cursor]
            candidate = {**mapping, old['sample_id']: c['sample_id']}
            proposed = mapped_case(old, candidate, row)
            cursor += 1
            row += len(c['turns'])
            if digest(proposed) == digest(c):
                mapping = candidate
                matched.append(proposed)
                break
        else:
            return base, protect, {}
    if all(k == v for k, v in mapping.items()):
        return base, protect, {}
    aligned = deepcopy(base)
    aligned['cases'] = matched
    remap_batch(aligned['batch'], mapping)
    for field in ('protect', 'execution', 'followups'):
        if field in base['batch'] and new['batch'].get(field) == base['batch'][field]:
            new['batch'][field] = deepcopy(aligned['batch'][field])
    moved = []
    for item in protect or []:
        sid, sep, turn = item.partition('/')
        if sid not in mapping:
            raise ValueError('未找到指定保护对象 ' + item)
        moved.append(mapping[sid] + sep + turn)
    return aligned, moved, mapping


def sample(doc, turns):
    """返回一个独立的、按原会话顺序重编号的精确轮数副本。"""
    if type(turns) is not int or turns < 1:
        raise ValueError("抽测轮数必须是正整数")
    cases = doc.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("缺少可用会话")
    chosen = _choose(cases, turns)
    selected = [cases[i] for i in _bits(chosen)]
    mapping = {c["sample_id"]: f"Session-{i:03}" for i, c in enumerate(selected, 1)}

    batch = deepcopy(doc.get("batch", {}))
    batch.update(turns=turns, sessions=len(selected))
    batch.pop("resolutions",None)
    remap_batch(batch, mapping)
    if "quotas" in batch:
        batch.pop("quotas")
        batch["sample_note"] = "抽测副本按完整会话选题，已移除原批次配额，覆盖按抽测实际统计。"
    result = {"batch": batch, "cases": [], "renumber": mapping}
    if 'quality_pending' in doc:
        result['quality_pending'] = deepcopy(doc['quality_pending'])
    if 'renumber' in doc:
        origins = doc.get('origin_map', doc['renumber'])
        result['origin_map'] = {original: mapping[parent] for original, parent in origins.items()
                                if parent in mapping}
    row = 2
    for case in selected:
        result['cases'].append(mapped_case(case, mapping, row))
        row += len(case['turns'])
    for field in ('short_term_window','history_isolation_plan','speaker_c_reason'):
        if field in doc:
            result[field]=deepcopy(doc[field])
    wanted={m.get('fact') for case in result['cases'] for t in case['turns'] for m in t.get('memory',[])}
    if doc.get('memory_preload'):
        result['memory_preload']=[deepcopy(x) for x in doc['memory_preload'] if x['id'] in wanted]
    result['batch'].pop('coverage_targets',None)
    return result
