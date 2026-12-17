"""Compile a whole commission to complete dialogues before any scheduling.

Only dependencies can join dialogues. Worker counts are intentionally absent.
The wire format remains compatible with resumable, signed author receipts.
"""
from collections import Counter
from math import ceil

from dataset_io import CTX, DIM, LEVELS, PARENT, SCENES

MEMORY = PARENT['记忆检索']
CHAT = PARENT['日常交流']


def _bounds(value, total):
    if type(value) is int:
        value = [value, value]
    if (not isinstance(value, list) or len(value) != 2 or
            any(type(x) is not int for x in value) or not 0 <= value[0] <= value[1] or value[0] > total):
        raise ValueError('配额须为非负整数或有序的整数区间，最小值不超过总轮数')
    return value[0], min(total, value[1])


def _exact(q, n):
    result = {}
    for key, v in q.items():
        a, b = _bounds(v, n)
        if a == b:
            result[key] = a
    return result


def scenes_for(total, q):
    """Use exact scene totals or an exhaustive inventory of authorized tasks."""
    if total < 10 or not isinstance(q, dict):
        return None
    raw = q.get('scenes', {})
    tasks = q.get('tasks', {})
    if (not isinstance(raw, dict) or not isinstance(tasks, dict) or set(raw)-set(SCENES)
            or set(tasks)-set(PARENT)):
        return None
    counts = _exact(raw, total)
    fixed = _exact(tasks, total)
    if sum(fixed.values()) == total:
        by_task = Counter()
        for task, number in fixed.items():
            by_task[PARENT[task]] += number
        for scene in SCENES:
            if scene in raw:
                low, high = _bounds(raw[scene], total)
                if not low <= by_task[scene] <= high:
                    raise ValueError(f'{scene} 与二级任务配额不一致')
            counts[scene] = by_task[scene]
    if sum(counts.values()) == total and sum(v > 0 for v in counts.values()) >= 3:
        return {k: counts.get(k, 0) for k in SCENES}
    return None


def _ordinary_lengths(n, cap, offset):
    """A mix of short, medium and sustained conversations, rounded as one batch."""
    if n <= 1 or cap == 1:
        return [1] * n
    # Draw from the entire length spectrum. Lengths above the request capacity
    # redistribute to the shorter bands instead of splitting an existing story.
    pattern = (2, 5, 8, 3, 5, 4, 8, 5, 3, 6, 2, 5, 7, 4, 5, 3, 9, 5, 3, 5)
    desired = [v for v in pattern if v <= cap]
    count = max(ceil(n / cap), min(n // 2, round(n * len(desired) / sum(desired))))
    if n >= 14 and cap >= 6:
        count = max(count, 3)
    sizes = [desired[i % len(desired)] for i in range(count)]
    if n >= 14 and cap >= 6:
        sizes[:3] = [2, 5, min(cap, 8)]
    delta = n - sum(sizes)
    while delta:
        larger = delta > 0
        candidates = [i for i, v in enumerate(sizes) if v < cap] if larger else [
            i for i, v in enumerate(sizes) if v > 2]
        if not candidates:  # odd total at a two-turn cap
            sizes[-1] += delta
            break
        def loss(i):
            v = sizes[i]
            protect = (i == 0 and v <= 3 and larger) or (i == 2 and v <= 6 and not larger)
            return protect, abs(v + (1 if larger else -1) - 5), i
        sizes[min(candidates, key=loss)] += 1 if larger else -1
        delta += -1 if larger else 1
    shift = offset % count
    return sizes[shift:] + sizes[:shift]


def _memory(total, n, q, cap):
    """Reserve the local source and enforce the MEM-04 tail, including ranges."""
    if not n:
        return []
    ctx = q.get('context', {})
    if not isinstance(ctx, dict):
        raise ValueError('记忆配额须按上下文类型填写')
    lo_s, hi_s = _bounds(ctx.get(CTX[0], [0, n]), total)
    lo_c, hi_c = _bounds(ctx.get(CTX[1], [0, n]), total)
    # Resolve equivalent ranges before freezing. With genuine flexibility
    # choose the least cross-session exposure compatible with the brief.
    cross = max(lo_c, n - hi_s)
    same = n - cross
    if cross > hi_c or same < lo_s:
        raise ValueError('记忆场景与上下文配额冲突')
    if cap < 2:
        raise ValueError('记忆题需要组内更早的事实来源，请提高单次轮数上限')
    minimum = ceil(n / (cap - 1))
    limit = min(total - n, same + int(cross > 0))
    if minimum > limit:
        raise ValueError('记忆题缺少来源轮或无法在单次轮数上限内完整安排，请调整上限或配额')
    # A source and its dependent turns form one indivisible request. Vary
    # local lengths while reserving a local target in each later request.
    width = min(limit, max(minimum, round((n - cross*.65) / 3.5)))
    sizes = [n // width + int(i < n % width) for i in range(width)]
    for i in range(0, width-1, 2):
        if sizes[i] > 1 and sizes[i+1] < cap-1 and sizes[i] <= sizes[i+1]:
            sizes[i] -= 1
            sizes[i+1] += 1
    result = []
    for i, size in enumerate(sizes):
        reserve = int(i>0 or same>=width)
        remote = min(cross,size-reserve)
        cross -= remote
        result.append((size - remote, remote))
    if cross:
        raise ValueError('跨会话记忆缺少可独立提供的来源')
    return result


def _scene_runs(lengths, remaining, offset):
    """Reserve two distinct scenes in the chosen conversations before filling any."""
    remaining = Counter(remaining)
    labels = [s for s in SCENES if s != MEMORY]
    labels = labels[offset % len(labels):] + labels[:offset % len(labels)]
    eligible = [i for i, n in enumerate(lengths) if n > 1]
    target = round(len(eligible) * .60)
    if eligible:
        target = max(1, target)
    # Use sustained dialogues as bridges. Short ones can probe a single concept.
    order = sorted(eligible, key=lambda i: (-lengths[i], i))
    runs = [[] for _ in lengths]
    def take(scene, count):
        remaining[scene] -= count
        return [scene] * count
    for i in order[:target]:
        choices = sorted((s for s in labels if remaining[s]), key=lambda s: -remaining[s])
        if len(choices) < 2:
            break
        for scene in choices[:2]:
            runs[i] += take(scene, 1)
    for i in sorted(range(len(runs)), key=lambda j: (bool(runs[j]), -lengths[j])):
        while len(runs[i]) < lengths[i]:
            avail = [s for s in labels if remaining[s]]
            # Prefer compact runs with few transitions and avoid using a long
            # mixed dialogue as a block of one subject with one token exception.
            scene = max(avail, key=lambda s: (s in runs[i] and runs[i].count(s) < ceil(lengths[i]*.60),
                                              remaining[s], -runs[i].count(s)))
            room = lengths[i] - len(runs[i])
            if len(set(runs[i])) >= 2 and scene in runs[i] and runs[i].count(scene) < ceil(lengths[i]*.60):
                room = min(room, ceil(lengths[i]*.60)-runs[i].count(scene))
            runs[i] += take(scene, min(remaining[scene], room))
        names = list(dict.fromkeys(runs[i]))
        if (i+offset) % 2:
            names.reverse()
        runs[i] = [s for s in names for _ in range(runs[i].count(s))]
    return runs


def _task_slots(scene, n, tasks):
    """Allocate explicit task counts without inventing any undeclared capability."""
    options = SCENES[scene]
    stated = {k: _bounds(tasks[k], n) for k in options if k in tasks}
    low = sum(a for a, _ in stated.values())
    if low > n:
        raise ValueError(f'{scene} 的二级任务数量超过场景容量')
    # Leave unconstrained slots open to the author only when the brief does
    # not enumerate the entire family. Exact exclusions still apply locally.
    flexible = [k for k in options if k not in stated]
    counts = {k:a for k,(a,b) in stated.items()}
    if flexible:
        counts[flexible[0] if len(flexible)==1 and all(a==b for a,b in stated.values()) else ''] = n - low
    else:
        for _ in range(n-low):
            valid = [k for k in options if counts[k] < stated[k][1]]
            if not valid:
                raise ValueError(f'{scene} 的二级任务配额不足以覆盖该场景')
            counts[min(valid, key=counts.get)] += 1
    return counts


def _assign_tasks(parts, scenes, q):
    tasks = q.get('tasks', {})
    remaining = {s:_task_slots(s,n,tasks) for s,n in scenes.items()}
    # A declared conversational task can naturally supply a memory fact.
    sources = [p['outline'][0] for p in parts if p['quotas']['scenes'][MEMORY]]
    for slot in sources:
        if slot['scene'] == CHAT and remaining[CHAT].get('日常交流',0):
            slot['task'] = '日常交流'
            remaining[CHAT]['日常交流'] -= 1
    for p in parts:
        assigned = Counter()
        previous = None
        streak = 0
        for slot in p['outline']:
            available = remaining[slot['scene']]
            if 'task' not in slot:
                options = [t for t, n in available.items() if n]
                # Let confirmation, readback and clarification stay with the
                # original task long enough to form a meaningful conversation.
                task = max(options, key=lambda t: (t==previous and streak<3, available[t], -assigned[t]))
                available[task] -= 1
                slot['task'] = task
            streak = streak+1 if slot['task']==previous else 1
            previous = slot['task']
            assigned[slot['task']] += 1
        if tasks:
            p['quotas']['tasks'] = {t:assigned[t] for t in tasks}


def _task_ranges(parts, q):
    """Distribute only the remaining headroom over genuinely open slots."""
    from batch_plan import _take
    for task, value in q.get('tasks',{}).items():
        if type(value) is int:
            continue
        scene = PARENT[task]
        slots = [sum(r['scene']==scene and not r['task'] for r in p['outline']) for p in parts]
        assigned = [p['quotas']['tasks'][task] for p in parts]
        remaining = min(sum(slots), value[1]-sum(assigned))
        if remaining > 0:
            for p, count, extra in zip(parts, assigned, _take(slots,remaining,spread=True), strict=True):
                if extra:
                    p['quotas']['tasks'][task] = [count,count+extra]


def _explicit(parts, q, total):
    """Allocate user-specified totals once. Never interpret tool counts as grants."""
    from batch_plan import _take
    sizes = [p['turns'] for p in parts]
    memory = [p['quotas']['scenes'][MEMORY] for p in parts]
    def assign(axis, label, counts):
        for p, count in zip(parts, counts, strict=True):
            p['quotas'].setdefault(axis,{})[label] = count
    dims = _exact(q.get('dimensions',{}), total)
    ordinary = [n-m for n,m in zip(sizes, memory)]
    if DIM['context_memory'] in dims:
        if dims[DIM['context_memory']] != sum(memory):
            raise ValueError('上下文与记忆维度必须与记忆场景题数相符')
        assign('dimensions',DIM['context_memory'],memory)
    # When all ordinary dimensions have limits, cover each ordinary slot once
    # before distributing overlapping dimensions. Assign the tool-scored
    # slots preferentially to real action-bearing tasks.
    complete = set(DIM.values()) - set(q.get('dimensions',{})) <= {DIM['context_memory']}
    capacity = ordinary[:]
    for label in [DIM['tools'], DIM['intent'], DIM['reply']]:
        if label not in dims:
            continue
        count = dims[label]
        if label == DIM['tools']:
            preferred = [sum(r['task'] in ('设备管理','提醒管理','实时查询','交互控制','看图识物','表演互动')
                             or not r['task'] and r['scene'] == PARENT['设备管理'] for r in p['outline'])
                         for p in parts]
            assigned = _take(preferred, min(count, sum(preferred)), spread=True)
            if complete:
                capacity = [a-b for a,b in zip(capacity,assigned)]
        else:
            assigned = [0]*len(parts)
        if complete:
            primary = _take(capacity,min(count-sum(assigned),sum(capacity)),spread=True)
            assigned = [a+b for a,b in zip(assigned, primary)]
        slots = [n-a for n,a in zip(sizes,assigned)]
        extra = _take(slots,count-sum(assigned),spread=True)
        assign('dimensions',label,[a+b for a,b in zip(assigned,extra)])
    # A full user distribution supersedes default difficulty. Avoid spreading
    # one high turn into every session solely because the total permits it.
    levels = _exact(q.get('difficulty',{}),total)
    if set(levels)<=set(LEVELS) and sum(levels.values())==total:
        import ability_mix
        ability_mix.assign_explicit(parts,{k:levels.get(k,0) for k in LEVELS})
        return
    free = sizes[:]
    for label in LEVELS:
        if label in levels:
            values = _take(free,levels[label],spread=True)
            assign('difficulty',label,values)


def compose(total, maximum, quotas, offset=0):
    scenes = scenes_for(total, quotas)
    if scenes is None:
        return None
    for name in ('dimensions','difficulty','context'):
        if not isinstance(quotas.get(name,{}),dict):
            raise ValueError('配额类别须为对象')
    cap = min(32,maximum)
    tail = _memory(total, scenes[MEMORY], quotas, cap)
    ordinary = {s:n for s,n in scenes.items() if s != MEMORY}
    source_scenes = []
    for _ in tail:
        choices = [s for s,n in ordinary.items() if n]
        source = max(choices, key=lambda s: (s==CHAT, ordinary[s]))
        ordinary[source] -= 1
        source_scenes.append(source)
    lengths = _ordinary_lengths(sum(ordinary.values()),cap,offset)
    runs = _scene_runs(lengths,ordinary,offset)
    parts = []
    def add(sizes, slots, same=0, cross=0):
        counts = Counter(r['scene'] for r in slots)
        local = dict(scenes={s:counts[s] for s in SCENES}, context={CTX[0]:same,CTX[1]:cross})
        parts.append(dict(turns=len(slots),request='',session_lengths=sizes,quotas=local,
                          quality='integrated',outline=slots))
    for run in runs:
        add([len(run)],[dict(scene=s) for s in run])
    for src,(same,cross) in zip(source_scenes, tail, strict=True):
        slots = [dict(scene=src)] + [dict(scene=MEMORY, context=CTX[0]) for _ in range(same)]
        slots += [dict(scene=MEMORY, context=CTX[1]) for _ in range(cross)]
        add([1+same]+([cross] if cross else []),slots,same,cross)
    _assign_tasks(parts,scenes,quotas)
    if total<=cap and len(parts)>1:
        # One direct author call when the complete design fits. The same ordered
        # material is still bound to local references and individual review slots.
        local = dict(scenes=scenes,context={k:sum(p['quotas']['context'][k] for p in parts) for k in CTX})
        if quotas.get('tasks'):
            local['tasks'] = {k:sum(p['quotas']['tasks'][k] for p in parts) for k in quotas['tasks']}
        parts = [dict(turns=total,request='',quality='integrated',quotas=local,
                      session_lengths=[n for p in parts for n in p['session_lengths']],
                      outline=[r for p in parts for r in p['outline']])]
    _task_ranges(parts,quotas)
    _explicit(parts,quotas,total)
    import ability_mix
    ability_mix.assign(parts,quotas)
    _design(parts,offset)
    return parts


# A common event gives different decisions a shared context. These suggestions
# never supply user facts, tool permission, an expected answer or a scoring key.
_EVENTS = (
    '市集备货与包装', '读书会分工', '社区运动日', '出游换乘', '校园展览', '家庭聚餐',
    '花园养护', '排练与舞台提示', '整理旧照片', '手工课堂', '布置书房', '志愿服务交接',
    '观星活动', '参观自然馆', '搬家清点', '准备野餐', '动物观察日', '自制桌游',
    '家庭节能计划', '图书漂流', '周末骑行', '露营准备', '录制讲解', '整理旅行笔记',
)
_CONCEPTS = (
    '比例与份数', '分类标准与反例', '距离速度', '时间换算', '光影方向', '容量与体积',
    '生长条件与对照', '声音传播', '先后顺序与证据', '周长与面积', '承重与稳定',
    '信息来源可靠性', '方位与参照物', '浮沉与密度', '估算与误差', '热传递',
    '动物习性', '组合与排列', '能量消耗', '周期与余数', '路线比较', '保温与散热',
    '事实与推测', '单位换算',
)
_ANGLES = {
    '知识与学习': [('找出必要条件','把相关性当因果'),('比较可行解释','只验证一个假设'),
               ('核对单位与范围','忽略适用范围'),('区分已知与未知','超出证据下结论')],
    '玩乐与互动': [('控制线索披露','提前泄露关键内容'),('保持创作限制','只顾形式遗漏意思'),
                 ('接续互动规则','重置已完成的进度'),('切换受众','沿用错误语气或角色')],
    '行动与办事': [('区分查询与执行','擅自改变状态'),('识别具体目标','选择同名错误对象'),
               ('按证据确认结果','把尝试当作成功'),('分清生效时点','混淆起算点和截止点')],
    '闲聊与陪伴': [('辨认情绪与诉求','以建议替代理解'),('选择回应范围','替用户作决定'),
                 ('辨别说话角色','将转述当作指令'),('把握交付边界','增加无关承诺')],
    '个性化记忆': [('绑定人物和对象','张冠李戴'),('定位有效版本','取用已失效事实'),
                ('核对事实缺口','编造未提供的信息'),('区分长期与临时','把例外推广到以后')],
}
_TASK_ANGLES = {
    '实时查询': [('定位所需时点','混淆今天和指定日期'),('选择有效信息源','把过期消息当现值'),
               ('辨认可查范围','用估计值代替实时结果'),('核对时区','混用两地时间')],
    '看图识物': [('按画面区分目标','混淆相邻物体'),('核对可见属性','虚构遮挡部分'),
               ('选择位置参照','左右关系颠倒'),('识别证据边界','把描述当作画面')],
    '交互控制': [('区分换话题和结束会话','将换话题当作休眠'),('区分台词与指令','把引用当执行授权'),
               ('判断需要停止的范围','误停无关任务'),('辨认互动边界','继续已结束的话题')],
    '表演互动': [('区分叙述与实际动作','把扮演变成真实执行'),('核对角色和对象','越过当前角色'),
               ('衔接前序进度','重做已经完成的部分'),('核对出场时机','漏掉开始条件')],
    '提醒管理': [('辨认事项和对象','误选相近事项'),('区分新建和查询','未获授权就写入'),
               ('核对时长和基准','混淆相对时长和时刻'),('核实写入结果','把尝试当作成功')],
    '设备管理': [('识别目标设备状态','处理了错误的属性'),('区分读取和改变','把查询当作设置'),
               ('核实当前回执','拿旧状态代替当前结果'),('限定操作范围','擅自改变其他设置')],
    '记忆管理': [('界定保存范围','将一次安排长期化'),('处理更新','同时保留互斥旧值'),
               ('区分提及与授权','把举例当作新偏好'),('标明例外边界','未区分常态与临时状态')],
}

# Reusing a setting in a large batch requires a different observable test.
# Add a real discriminating condition rather than numbering duplicate topics.
_VARIANTS = (
    ('区分本人和代述者','用别人的偏好替代本人要求'),
    ('比较调整前后的有效条件','继续沿用已失效的前提'),
    ('只完成证据足够的部分','一项缺证就丢掉可完成的部分'),
    ('判断必要条件是否齐备','把可选条件当成必需'),
    ('找出例外适用的边界','把特殊情况当成一般规则'),
    ('区分举例与实际目标','错误执行示例中的内容'),
    ('比较相同对象的两种用途','按另一种用途作答'),
    ('区分当前目标与后续安排','提前执行尚未生效的事项'),
)


_HARD = (
    ('证据不足与合理结论','把未证实的推断当事实'),('多目标取舍','漏掉独立目标或优先级'),
    ('条件分支','遗漏不满足条件时的行为'),('相似对象消歧','按显眼线索选错对象'),
    ('范围和规则冲突','对例外套用一般规则'),('时点与有效期','错误应用前后时点'),
    ('证据来源区分','把转述或假设当授权'),('意图变更','继续已被撤回的目标'),
    ('顺序依赖','前提未满足就继续'),('约束组合','分别满足却未同时满足'),
)


def _design(parts, offset):
    seen = Counter()
    assigned = set()
    hard = offset
    index = -1
    for p in parts:
        rows = p['outline']
        mix = p.get('mix',{})
        explicit = p['quotas'].get('difficulty',{}).get('高',0)
        count = mix.get('high_target',explicit if type(explicit) is int else explicit[0])
        priorities = []
        start = 0
        for j,size in enumerate(p['session_lengths']):
            stop = start+size
            if rows[start]['scene']!=MEMORY:
                index += 1
            has_transition = False
            concept_start = start
            for i in range(start,stop):
                r = rows[i]
                if r['scene']==MEMORY:
                    link = 'memory'
                elif i==start:
                    link = 'start'
                elif size>=6 and i==stop-1:
                    link = 'distant'
                elif (size>=4 and not has_transition and rows[i-1]['scene']!=r['scene']
                      and i>start+1 and i<stop-1):
                    link = 'transition'
                    has_transition = True
                else:
                    link = 'dependent'
                r['link'] = link
                r['topic'] = _EVENTS[(index+offset) % len(_EVENTS)]
                if r['scene']==PARENT['知识问答'] and r['task'] in ('','知识问答'):
                    if i==start or rows[i-1]['scene']!=r['scene'] or rows[i-1]['task']!=r['task'] or i-concept_start>=3:
                        concept_start = i
                        concept = _CONCEPTS[(seen['concept']+offset) % len(_CONCEPTS)]
                        seen['concept'] += 1
                    r['topic'] += '·' + concept
                angles = _TASK_ANGLES.get(r['task'],_ANGLES[r['scene']])
                key = r['task'] or r['scene']
                k = (seen[key]+offset) % len(angles)
                r['skill'],r['trap'] = angles[k]
                seen[key] += 1
            peaks = mix.get('peaks')
            if not peaks or peaks[j]=='高':
                priorities.append(list(reversed(range(start,stop))))
            start = stop
        while count and any(priorities):
            for order in priorities:
                if not order or not count:
                    continue
                r = rows[order.pop(0)]
                r['skill'],r['trap'] = _HARD[hard % len(_HARD)]
                r['challenge'] = True
                count -= 1
                hard += 1
        for row in rows:
            subject = row['task'] or row['scene']
            base = (row['topic'],subject)
            goal = row['skill'],row['trap']
            options = _HARD if row.get('challenge') else _TASK_ANGLES.get(subject,_ANGLES[row['scene']])
            if (*base,*goal) in assigned:
                start = (len(assigned)+offset) % len(options)
                rotated = options[start:] + options[:start]
                alternatives = [v for v in rotated if (*base,*v) not in assigned]
                if alternatives:
                    goal = alternatives[0]
                else:
                    for decision, error in _VARIANTS:
                        candidate = (row['skill']+'，'+decision,row['trap']+'，'+error)
                        if (*base,*candidate) not in assigned:
                            goal = candidate
                            break
            assigned.add((*base,*goal))
            row['skill'],row['trap'] = goal


def _sessions(part):
    offset = 0
    for size in part['session_lengths']:
        yield part['outline'][offset:offset+size]
        offset += size


# Planning hints belong only to the author. They neither supply facts nor
# replace the actual source and effect that the reviewer must establish.
_BRIDGES = {
    '知识与学习': ('必要条件→能否下结论', '候选方案差异→可行的解释', '适用范围→可排除的反例'),
    '闲聊与陪伴': ('具体遭遇→要回应的感受', '关系和顾虑→沟通措辞中必须体现的界限', '转述者与求助者→实际回应对象'),
    '玩乐与互动': ('已用线索→下一条可用线索', '角色分工→应由谁接续', '词义或素材限制→合法表达范围'),
    '行动与办事': ('目标对象→允许处理的范围', '触发门槛→是否满足条件'),
    '实时查询': ('地点与时段→查询范围', '候选对象→所需的有效信息'),
    '看图识物': ('定位参照→图中目标', '筛选条件→符合条件的可见特征'),
    '交互控制': ('进行中的两个环节→应停止哪一项', '角色约定→台词或真实指令'),
    '表演互动': ('角色与段落→接续内容', '入场约定→表演时机'),
    '提醒管理': ('事项或时点→本轮所指的提醒', '时间边界→可用时段'),
    '设备管理': ('待核对的属性→应读取的状态', '达标门槛→对实际读数的判断'),
}

# Each contrast makes the failure observable. These never license a write or
# require redundant evidence, tool calls or a verbal account of reasoning.
_CONTRASTS = {
    '证据不足与合理结论':'部分可判、部分缺证，盲猜和全拒都漏项',
    '多目标取舍':'资源或范围冲突时，优先级决定保留项',
    '条件分支':'设使分支结果不同的输入，漏一层条件会走错分支',
    '相似对象消歧':'候选对象共享显眼特征，须联合另两条线索',
    '范围和规则冲突':'安排落入例外且与常规结论相反的对象',
    '时点与有效期':'选择新旧规则结论不同的时点，核对生效及失效边界',
    '证据来源区分':'同一事项有相反说法，需结合来源与生效条件',
    '意图变更':'局部变更保留其他约束，照旧或全撤都会错',
    '顺序依赖':'后一步取决于前一步结果，倒序会得出不同处理',
    '约束组合':'让每个单独可行的候选违反不同条件，须联合筛选',
}


def guide_layout(part, layout):
    """Suggest a necessary earlier input and a test for each hard decision.

    Sources are local to each session. Prefer a related turn, with a small
    penalty for repeatedly making the same user message carry extra facts.
    Only the author sees these hints. The signed outline and allowed source
    sets stay unchanged, including on imported and resumed plans.
    """
    if not part.get('outline'):
        return
    pos = 0
    for session in _sessions(part):
        used, variants = Counter(), Counter()
        for row in session:
            aid = layout[pos]
            pos += 1
            if row.get('challenge'):
                aid['contrast'] = _CONTRASTS.get(row['skill'].split('，')[0],
                                                '每个关键条件都应能改变一项可观察的交付')
            if row['link'] not in ('dependent','distant'):
                continue
            # A memory question is not a source for a new ordinary fact.
            choices = [t for t in aid['allowed_continues'] if session[t-1]['link']!='memory']
            if not choices:
                continue
            def cost(t):
                other = session[t-1]
                return (used[t]>=2, other['scene']!=row['scene'], other['task']!=row['task'], used[t], -t)
            source = min(choices,key=cost)
            used[source] += 1
            name = row['task'] if row['task'] in _BRIDGES else row['scene']
            effects = _BRIDGES[name]
            aid['bridge'] = dict(source=source, effect=effects[variants[name] % len(effects)])
            variants[name] += 1


def validate(part):
    """Validate an imported layout as strictly as the automatically generated one."""
    rows = part.get('outline')
    if 'outline' not in part:
        return
    if (part.get('quality')!='integrated' or not isinstance(rows,list)
            or len(rows)!=part['turns'] or not isinstance(part.get('quotas'),dict)):
        raise ValueError('outline 应为综合计划的逐轮考点，须与会话长度和总轮数一致')
    counts = Counter()
    for j,session in enumerate(_sessions(part)):
        for i,r in enumerate(session):
            if (not isinstance(r,dict) or set(r)-{'scene','task','link','topic','skill','trap','context','challenge'}
                    or not all(isinstance(r.get(k),str) and 0<len(r[k].strip())<=100
                               for k in ('scene','topic','skill','trap','link'))
                    or r['scene'] not in SCENES or not isinstance(r.get('task'),str)
                    or (r['task'] and PARENT.get(r['task'])!=r['scene']) or type(r.get('challenge',False)) is not bool):
                raise ValueError('outline 场景、二级任务或考点字段无效')
            if r['scene']==MEMORY:
                if (r['link']!='memory' or r.get('context') not in CTX or
                        not (i if r['context']==CTX[0] else j)):
                    raise ValueError('记忆考点缺少对应的同会话或跨会话来源')
            elif ('context' in r or (not i and r['link']!='start') or
                  (i and r['link'] not in ('dependent','transition','distant'))
                  or (r['link']=='distant' and i<3)):
                raise ValueError('普通考点需区分开场、真实承接、远距离承接和自然转场')
            counts[r['scene']] += 1
        if len(session)>1 and not any(r['link'] in ('memory','dependent','distant') for r in session):
            raise ValueError('多轮会话不能只有自然转场')
    if (not isinstance(part['quotas'].get('scenes'),dict)
            or any(part['quotas']['scenes'].get(s,0)!=counts[s] for s in SCENES)):
        raise ValueError('会话场景与整批考点分配不一致')
    for key,field in [('tasks','task'),('context','context')]:
        declared = part['quotas'].get(key,{})
        if not isinstance(declared,dict):
            raise ValueError('任务和记忆配额应为对象')
        for label,v in declared.items():
            low,high = _bounds(v,part['turns'])
            fixed = sum(r.get(field)==label for r in rows)
            free = sum(not r['task'] and PARENT.get(label)==r['scene'] for r in rows) if field=='task' else 0
            if fixed>high or fixed+free<low:
                raise ValueError(f'考点设计无法满足{label}配额')


def align(part, rows):
    if 'outline' not in part:
        return
    for i,(r,t) in enumerate(zip(part['outline'],rows,strict=True),1):
        if PARENT.get(t.get('task'))!=r['scene'] or (r['task'] and r['task']!=t.get('task')):
            raise ValueError(f"第{i}轮应为{r['task'] or r['scene']}，按已规划的会话顺序出题")


def submitted(part,cases,index):
    if 'outline' not in part:
        return []
    turns = [t for c in cases for t in c['turns']]
    if len(turns)!=part['turns']:
        return [f'第{index}个请求的轮数与整批设计不一致']
    try:
        align(part,turns)
    except ValueError as err:
        return [str(err)]
    errors = []
    for i,(r,t) in enumerate(zip(part['outline'],turns,strict=True),1):
        if r['link']=='memory' and t.get('context') and t['context']!=r['context']:
            errors.append(f"第{index}个请求第{i}轮须按{r['context']}绑定真实来源")
    return errors


def preview(parts):
    planned = [p for p in parts if p.get('outline')]
    if not planned:
        return {}
    sessions = [rows for p in planned for rows in _sessions(p)]
    ordinary = [r for r in sessions if len(r)>1 and not any(t['scene']==MEMORY for t in r)]
    rows = [t for r in sessions for t in r]
    return dict(ordinary_dialogues=len(ordinary),
                mixed_dialogues=sum(len({t['scene'] for t in r})>=2 for r in ordinary),
                long_dialogues=sum(len(r)>=6 for r in sessions),
                dependencies=dict(Counter(t['link'] for t in rows)),
                challenge_types=dict(Counter(t['skill'] for t in rows if t.get('challenge'))),
                scoped_tasks=dict(Counter(t['task'] for t in rows if t['task'])),
                open_task_slots=sum(not t['task'] for t in rows))


GUIDE = (
    ' 整批已排定，每次按完整会话直接交题。part.outline 按 slot 逐轮对应。scene 固定，task 非空必须原样采用，'
    '留空只在允许的二级任务内选。不要复述规划字段。topic 为同一事件中的选材方向，skill 与 trap 是要区分的决定和错误，'
    '服从用户指定的材料和任务范围，允许等价题材，不引入额外工具或权限。交互控制中实际休眠或结束会话只可放在末轮。'
    '有办事目标且授权适用时，分别考查目标选择、工具决定与独立的结果交付，能分别判错才同时计分。'
    ' link=start 是开场。transition 是可独立作答的自然转场，仍用 continues。memory 按 context 写真实来源。'
    ' 先倒推 dependent 和 distant 的承接。layout.bridge 建议来源轮 source 和“独有条件→受影响的判断”，'
    '可按实际任务替换。先在来源用户原话中自然埋入该条件，后续只给增量，不在本轮或其他轮给齐。'
    '删来源保留其余原话后，对象、行动或答案必须改变或需澄清。若用同一泛答、代词或照抄仍能答对，'
    '重设问题及判据。continues 指实际来源，distant 至少相隔三轮。'
    ' challenge 建议高难位置，contrast 提示如何构造反例。按实际主考定档，非工具高难需综合条件，'
    '让忽略关键条件的捷径在本题确实出错且能被判据识别。只换说法、改口或复述整套安排不算高难。'
)
