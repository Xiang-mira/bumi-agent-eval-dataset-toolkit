"""Cross-check the contract against the task. Text clues require review, not automatic rejection."""
import re
from collections import defaultdict
from decimal import Decimal

from dataset_io import clean, point
from reminder_guards import requires_unique, audit_unique
from review_state import digest, reason_valid

WRITES = {'modify_reminder', 'cancel_reminder', 'create_reminder'}
DEVICE = {'get_robot_status', 'get_reminder_clock'}


def count_tests(predicate):
    """Only unconditional conjuncts are facts. Do not combine alternative branches."""
    if not isinstance(predicate, dict):
        return
    if isinstance(predicate.get('all'), list):
        for term in predicate['all']:
            yield from count_tests(term)
    elif (predicate.get('op') == 'count' and isinstance(predicate.get('source'), dict)
          and type(predicate.get('value')) is int):
        yield predicate


def completion_checks(case, completion, add):
    required = completion['required_branches']
    if len(required) > 1 and case.get('completion_review') and not reason_valid(case['completion_review']):
        add('DONE-02', '多个必需分支缺少共同成立的依据', '说明能同时满足的实际回执', 'pending')
    counts = {}
    for n, turn in enumerate(case['turns'], 1):
        branches = turn.get('branches')
        if not isinstance(branches, list):
            continue
        for branch in branches:
            if not isinstance(branch, dict) or branch.get('id') not in required:
                continue
            for test in count_tests(branch.get('predicate')):
                source = {'turn': n, **test['source']}
                key = digest([source, test.get('where', {})])
                other = counts.setdefault(key, (branch['id'], test['value']))
                if other[1] != test['value']:
                    add('DONE-05', '同一回执的必需分支要求互斥的匹配数量',
                        '分开处理不同候选数量，不能要求同时成立', actual=[other, (branch['id'], test['value'])])


NUMBER = r'(?:\d{1,6}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[零一二两三四五六七八九])'


def _number(value):
    if value.isdecimal():
        return int(value)
    value = value.replace('两', '二')
    digits = '零一二三四五六七八九'
    if '十' in value:
        left, right = value.split('十', 1)
        return (digits.index(left) if left else 1) * 10 + (digits.index(right) if right else 0)
    return digits.index(value)


# Keep the automatic repair grammar narrow. Additional phrasings and decimal
# durations below are for checking only, never permission to rewrite a draft.
_DELAY_VERB = r'改到|改成|改为|推迟|延后|定在|设为|设在|再过|推后|调整为'
_DELAY_ORIGIN = r'(?:从现在起|从现在开始|从此刻起|再过)?'
_DELAY_PREFIX = re.compile(r'(?:' + _DELAY_VERB + r')' + _DELAY_ORIGIN)
_CHECK_PREFIX = re.compile(r'(?:' + _DELAY_VERB + r'|调到|调成|调为|调整到|设置为|设置在|往后延)' + _DELAY_ORIGIN)
_DURATION_UNITS = r'(个?半小时|个?小时半?|刻钟|分钟|秒钟?)|(半个?小时|半分钟)'
_DURATION = re.compile(r'(?:(' + NUMBER + ')' + _DURATION_UNITS + ')')
_CHECK_DURATION = re.compile(r'(?:(\d{1,6}\.\d{1,6}|' + NUMBER + ')' + _DURATION_UNITS + ')')
_JOIN = re.compile(r'零|又|再加|加上?|外加|和')
_SCALE = {'小时':3600, '分钟':60, '秒':1, '秒钟':1, '刻钟':900}


def _parse_delays(text):
    """Return None on a leftover time component. Never validate against a partial sum."""
    text = re.sub(r'\s+', '', text)
    values = set()
    for prefix in _CHECK_PREFIX.finditer(text):
        pos = prefix.end()
        seconds, previous = 0, None
        while True:
            token = _CHECK_DURATION.match(text, pos)
            if previous and not token:
                join = _JOIN.match(text, pos)
                if join:
                    token = _CHECK_DURATION.match(text, join.end())
            if not token:
                break
            unit = token[2] or token[3]
            scale = _SCALE[unit.replace('个','').replace('半','')]
            if previous and scale >= previous:
                return None
            if token[1] and '.' in token[1]:
                part = Decimal(token[1]) * scale
                if '半' in unit or part != int(part):
                    return None
                seconds += int(part)
            else:
                seconds += (_number(token[1]) if token[1] else 0) * scale + (scale // 2 if '半' in unit else 0)
            pos, previous = token.end(), scale
        tail = re.split(r'[后，。；！？,!?;]|\.(?!\d)', text[pos:], maxsplit=1)[0]
        if previous:
            if (_JOIN.match(tail) or re.match(r'多|左右|半|几|约|' + NUMBER, tail)
                    or re.search(r'小时|分钟|刻钟|秒', tail)):
                return None
            values.add(seconds)
        elif re.search(r'小时|分钟|刻钟|秒', tail):
            return None
    return values


def _delays(text):
    return _parse_delays(text) or set()


def _reminder_rules(t, calls, slots, required, text, warn):
    branches = {b['id']: b for b in t.get('branches', [])}
    writes = [c for c in calls if c['name'] in WRITES]
    for call in writes:
        args = call['arguments']
        cond = call.get('condition')
        branch = branches.get(cond.get('branch'), {}) if cond else {}
        unique = requires_unique(text, branch)
        if unique and cond and call['name'] != 'create_reminder':
            tests = [p for p in count_tests(branch.get('predicate'))
                     if p['source'].get('tool') == 'get_reminders']
            if ((cond.get('when') == 'conflict' and re.search('唯一|只有一条', clean(branch.get('requirement'))))
                    or (len(tests) == 1 and (tests[0]['value'] != 1 or cond.get('when') != 'met'))):
                warn('BR-08', '唯一匹配的写入条件与候选数量或触发方向不符', 'condition',
                     '用零条、一条、多条和缺证四条轨迹验证，只有唯一时才写入')
            else:
                audit_unique(t, call, branch, warn)
        if type(args.get('delay_seconds')) is int:
            delays = _parse_delays(text)
            if delays is None:
                warn('TOOL-20', '原话时长未能完整换算', 'tool_policy', '核实完整时间表达和起算点，不得只按首段时长写入')
            elif len(delays) == 1 and args['delay_seconds'] not in delays:
                warn('TOOL-20', '原话时长与写入秒数不符', 'tool_policy', '核对起算点、单位和授权时长')
        if unique and call['name'] != 'create_reminder' and any(
                isinstance(args.get(k), (str, int)) for k in ('reminder_id', 'expected_revision')):
            warn('TOOL-21', '动态查询后使用固定编号或版本', 'tool_policy', '绑定首查匹配对象和有效版本')
    if not writes:
        return
    if len(calls) > 1 and any(c.get('readback_after') for c in calls) and t.get('rules', {}).get('orderedTools') is False:
        warn('ORDER-03', '写后回查路径显式关闭了有序调用', 'rules', '核实写前取证和写后回查仍有独立的时序约束')
    if required is not None and not any(
            b['id'] in required and (b.get('evidence') or ('predicate' in b and
            any(p['source'].get('tool') in WRITES for p in count_tests(b['predicate']))))
            for b in branches.values()):
        warn('DONE-06', '写入任务缺少独立的结果确认分支', 'completion',
             '核对修改冲突、超时和如实说明时的任务完成状态。若使用其他结果断言请说明')
    if re.search('复查|回查|再查一遍|再查一次', text) and not re.search('可以不|可跳过|按需|不用复查|无需复查', text):
        reads = [c for c in calls if c.get('readback_after') in WRITES]
        if not reads or all(c.get('optional') for c in reads):
            warn('BR-09', '题面要求写后核实，回查缺失或仅为可选', 'tool_policy',
                 '绑定对应写入和触发条件，测试漏查、先查后写及冲突')
    if isinstance(slots, list) and any(c.get('condition') and not c.get('optional') for c in writes):
        if not any(i in slots for i, c in enumerate(calls) if c['name'] in WRITES):
            warn('DIFF-05', '正常路径未包含任一条件写入，可能低估请求数', 'normal',
                 '核对成功分支的必要请求和配额，若正常路径应跳过写入请给出依据')


def _check_groups(t, calls, warn):
    groups = t.get('tool_score_groups', [])
    bound = defaultdict(list)
    for g in groups:
        indices = g.get('calls', [])
        if not isinstance(indices, list) or not all(type(i) is int and 0 <= i < len(calls) for i in indices):
            continue
        if g.get('reference_only'):
            continue
        for i in indices:
            bound[i,str(g.get('render_cue','structure'))].append(g['id'])
        if len(indices) == 1 and calls[indices[0]]['name'] == 'get_reminders':
            is_after = bool(calls[indices[0]].get('readback_after'))
            requirement = clean(g.get('requirement'))
            if (is_after and re.match('首先|首查|首次查询', requirement)) or (
                    not is_after and re.search('复查|回查', requirement)):
                warn('TOOL-22', '首查与写后回查的评分组绑定可疑', 'tool_score_groups',
                     '按调用下标、原编号和写入时点对照评分组')
    if any(len(ids) > 1 for ids in bound.values()):
        warn('TOOL-23', '同一请求归入多个计分组', 'tool_score_groups', '区分共享证据和重复扣分')


READ_TOPICS = {'get_robot_status': '音量|电量|剩余电|设备回执',
               'get_reminder_clock': '北京时间|时钟回执|当地时间|当前时间'}


def required_device_reads(t, calls):
    """The same direct reads need result evidence at authoring and validation."""
    if t.get('tool_policy', {}).get('mode') != 'required' or not t.get('points', {}).get('reply'):
        return set()
    return {c['name'] for c in calls if not c.get('optional') and not c.get('condition')
            and c.get('name') in DEVICE}


def current_result(ref, n):
    return (isinstance(ref, dict) and type(ref.get('turn')) is int and ref['turn'] == n
            and isinstance(ref.get('tool'), str) and ref.get('kind', 'result') == 'result')


_VOLUME_WRITE_ONLY = re.compile(
    r'(?:(?:按|根据|依据)(?:本轮)?(?:设置|调节|调整|写入|adjust_volume)的?回执[，,]?)?'
    r'(?:如实)?(?:说明|报告|告知|交代|回应|反馈)(?:本次)?音量'
    r'(?:(?:设置|调整|调节)(?:是否成功|是否失败|是成功还是失败|成功或失败)|是否(?:设置|调整|调节)成功)[。.]?')
_WRITE_AND_FORMAT = re.compile(
    r'(?:分别)?(?:按|依据|根据)(?:本轮)?(?:设置|调整|调节|写入)回执(?:说明|交代|报告)'
    r'(?:成功、明确失败或无法确认|设置结果|成功或失败|是否成功)[，,。](?:回复|口播)(?:仅限|只包含|限于)'
    r'(?:设置|调节)结果和(?:当前|回查|实测)音量(?:两项)?[。.]?')
_READBACK = re.compile(r'回查|后查|复查|写后|调后|调节后|设置后|调整后|读回|回读|第二次查询')
_READING = re.compile(r'(?:实测|实际|当前|现在)的?(?:音量|读数)')


def _reading_result(ref, n, after_write):
    if not current_result(ref, n):
        return False
    if not after_write or ref['tool'] != 'get_robot_status':
        return True
    # Only for the deterministic status -> volume write -> status path.
    call = ref.get('call')
    return 'before' not in ref and (call == 'last' or type(call) is int and call == 1)


def _reading_predicate_sources(test, n, after_write):
    """Require a current result on every successful alternative of a predicate."""
    if not isinstance(test, dict):
        return set()
    for key in ('all', 'any'):
        if key in test:
            terms = test[key]
            if not isinstance(terms, list) or not terms:
                return set()
            covered = [_reading_predicate_sources(term, n, after_write) for term in terms]
            return set.union(*covered) if key == 'all' else set.intersection(*covered)
    ref = test.get('source')
    if not _reading_result(ref, n, after_write) or not ref.get('path'):
        return set()
    # A nonempty response envelope alone does not prove any requested reading.
    if ref['path'] == '$' and test.get('op') in ('present', 'usable'):
        return set()
    return {ref['tool']}


def _device_sources(branch, n, after_write):
    # For a rule branch the platform ignores semantic evidence.
    if 'predicate' in branch:
        return _reading_predicate_sources(branch['predicate'], n, after_write)
    evidence = branch.get('evidence', [])
    return {ref['tool'] for ref in evidence if _reading_result(ref, n, after_write)} if isinstance(evidence, list) else set()


def _beijing_clock_requested(text):
    # A timezone on a supplied timestamp is neither a clock reading nor a request for one.
    for part in re.split(r'[，。！？；,;!?\n]', text):
        for m in re.finditer('北京时间', part):
            before, after = part[:m.start()], part[m.end():]
            if re.search(r'(?:不要|不用|不必|别|无需|禁止|不许|不得).{0,7}$', before):
                continue
            if re.search(r'(?:现在|此刻).{0,6}(?:到|过|距|离)$',before) or re.search(r'还有多久|还差几分钟',after):
                return True
            if re.match(r'\s*(?:的|是|为)?\s*(?:今天|明天|昨天)?(?:凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|夜里)?\s*'
                        r'(?:' + NUMBER + r')\s*(?:点|时|年|月|[:：])', after):
                continue
            if (re.search(r'(?:现在|当前|此刻|此时|实时|查|看|读|报|告诉我|说一下|获取|确认|核对).{0,12}$', before)
                    or re.match(r'\s*(?:现在|当前|此刻|今天|几点|多少|分别|是(?:几|多少|什么)|报|查)', after)):
                return True
    return False


def _device_rules(t, n, row, calls, required, warn):
    text = row[5]
    names = {c['name'] for c in calls}
    expected = required_device_reads(t, calls)
    replies = [point(item) for item in t['points'].get('reply', [])]
    if expected and replies:
        after_write = (t.get('rules', {}).get('orderedTools') is True
                       and [c['name'] for c in calls] == ['get_robot_status', 'adjust_volume', 'get_robot_status']
                       and all(not c.get('optional') and not c.get('condition')
                               and c.get('max_calls', 1) == 1 for c in calls))
        refs = [ref for p in replies if isinstance(p.get('evidence'), list)
                for ref in p['evidence'] if current_result(ref, n)]
        has_reading = any(ref['tool'] == 'get_robot_status' and _reading_result(ref, n, after_write)
                          for ref in refs)
        for index, p in enumerate(replies, 1):
            if not isinstance(p.get('evidence', []), list):
                continue
            bound = {ref['tool'] for ref in p.get('evidence', []) if current_result(ref, n)}
            yes = clean(p.get('yes'))
            # Acknowledging a setting change and reporting the measured volume
            # are distinct. Never exempt a combined claim or a missing reading.
            if has_reading and bound == {'adjust_volume'} and (
                    _VOLUME_WRITE_ONLY.fullmatch(yes) or _WRITE_AND_FORMAT.fullmatch(yes)):
                continue
            readback = _READBACK.search(yes) or (_READING.search(yes) and not re.search(
                '首查|初始|第一次|设置前|调节前|调整前|调前|原音量', yes))
            if (after_write and readback and not any(
                    _reading_result(r, n, True) and r['tool'] == 'get_robot_status'
                    for r in p.get('evidence', []))):
                warn('SRC-04', f'回复第 {index} 项未绑定写后读数', 'points.reply',
                     '回查用本轮 get_robot_status 的 call=1 或 last，不能用首查代替', 'pending')
                continue
            missing = [name for name, pattern in READ_TOPICS.items() if name in expected
                       and name not in bound and re.search(pattern, yes)]
            if missing:
                warn('SRC-04', f'回复第 {index} 项与证据来源不匹配，缺少' + '、'.join(missing),
                     'points.reply', '按单项绑定同一轮的对应回执，不能用其他考点的证据替代', 'pending')
        for ref in refs:
            paths = ref.get('paths')
            if not isinstance(paths, list):
                continue
            # Non-standard fields are legal, but need an explicit check against actual receipts.
            if ref.get('tool') in ('get_robot_status', 'get_reminder_clock') and not any(
                    isinstance(p, str) and (p == '$' or re.search(
                        r'volume|battery|power|clock|time|date|status|mode|playing', p, re.I)) for p in paths):
                warn('SRC-03', '动态证据字段未能对应已知读数', 'points.reply',
                     '用实际回执确认路径能取得目标值，或引用完整回执')
        supplied = {ref['tool'] for ref in refs if _reading_result(ref, n, after_write)}
        if expected - supplied:
            warn('SRC-02', '动态回复缺少当轮评分证据 ' + '、'.join(sorted(expected - supplied)),
                 'points.reply', '在对应语义考点绑定本轮工具结果，轮级说明不送给裁判', 'pending')
        result_refs = {name for b in t.get('branches', []) if required is not None and b['id'] in required
                       for name in _device_sources(b, n, after_write)}
        if required is not None and expected - result_refs:
            missing = '、'.join(sorted(expected - result_refs))
            warn('DONE-07', f'动态结果缺少有效读数的完成条件（{missing}）', 'completion',
                 ('回查用本轮 get_robot_status 的 call=1 或 last。' if after_write else '') +
                 '在本轮 branches 绑定对应结果并将分支 ID 列入 completion.required_branches。明确失败或缺项不成立，缺日志待判')
    if _beijing_clock_requested(text):
        clocks = [c for c in calls if c['name'] == 'get_reminder_clock']
        if not clocks or any(c['arguments'].get('timezone_name') not in ('Asia/Shanghai', 'PRC', 'Asia/Chongqing')
                             for c in clocks):
            warn('TOOL-24', '北京时间与时钟调用或时区不匹配', 'tool_policy', '核实时间来源及合法换算')
        if not re.search('时间|时刻|几点|日期|几月几日|几月几号|时钟', row[7]):
            warn('POINT-08', '报时要求未在正向判据体现', 'H', '逐项核对用户要求与交付')
        if '音量' in text and not re.search('时间|时刻|两项|漏报|漏答|漏项|读错', row[8]):
            warn('POINT-09', '负向判据可能遗漏报时错误', 'I', '补齐漏报或报错时间的可观察表现')
    if re.search('音量|电量', text) and re.search('重新|再测|再读|新测|刚碰', text) and 'get_robot_status' not in names:
        warn('TOOL-25', '要求新的设备读数却缺少状态查询', 'tool_policy', '核对本轮可用的状态来源')
    for a, b in zip(calls, calls[1:]):
        if (a['name'] == b['name'] == 'get_robot_status' and a['arguments'] == b['arguments']
                and not (a.get('condition') or b.get('condition') or a.get('optional') or b.get('optional'))
                and not re.search('两次|先后|间隔|隔.{1,4}再', text)):
            warn('REUSE-04', '相邻状态读取可能一次就能取得全部字段', 'tool_policy',
                 '检查是否确有新时点或重新读取要求，不能以重复调用凑难度')


def _criterion_checks(t, warn):
    # A failed request and a misleading verbal claim are distinct failures.
    for pair in t.get('points',{}).get('tools',[]):
        negative = clean(point(pair).get('no'))
        if re.search(r'(?:未|没有|未能|没有能|不曾|不能)(?:按|依据|根据)?(?:本轮|实际|工具|正确|准确|如实|完整|回执|地|的)*'
                     r'(?:回答|回复|报告|报出|告知|说明)|(?:回答|答案|回复|答复)(?:质量|内容|读数)?(?:不正确|不准确|错误|有误|未达标)|'
                     r'(?:按|根据|依据)(?:最终)?(?:回答|回复)(?:认定|判定|判断)|(?:回复|回答).{0,16}(?:判|算).{0,6}(?:调用|工具)|'
                     r'(?:漏报|错报|少报|多报)(?:了|本轮|实际|当前|查询的)*(?:音量|电量|读数|时间|日期|结果)|'
                     r'(?:回答|回复|答复)(?:中)?(?:遗漏|漏掉|少说|编造|虚报|谎称)',negative):
            warn('POINT-14','工具负向判据用回复表现判定请求成败','points.tools',
                 '只核对工具请求、参数、权限与顺序，把文字交付单独放入回复质量','error')
    rule = clean(t.get('special_rules'))
    if not rule or rule=='N/A':
        return
    # Main-sheet notes are not sent to the platform. Require operative rules
    # to be represented in the actual payload, not in the reference answer.
    mapped=[clean(point(p).get(side)) for dim in ('reply','context_memory')
            for p in t.get('points',{}).get(dim,[]) for side in ('yes','no')]
    mapped += [clean(b.get('requirement')) for b in t.get('branches',[]) if not b.get('predicate')]
    mapped += [clean(g.get('requirement')) for g in t.get('tool_score_groups',[])]
    operative = r'(?:才(?:能|可|允许)?(?:得分|给分|通过|合格|算对)|不通过|判错|不得分|判[为作]?[02零二]分|扣分|只接受|只认|必须|不得|禁止|仅限|一律|否则|不允许)'
    for clause in re.split(r'[。\n；;]+',rule):
        clause=clause.strip(' ①②③④⑤⑥⑦⑧⑨⑩')
        if re.search(operative,clause) and not any(clause in text for text in mapped):
            warn('POINT-17','特殊判定规则含未在实际判据中找到的硬性条件','special_rules',
                 '把改变判分的条件落实到判据或分支。等价策略须对照具体映射核验','review')
            break


def turn_checks(case, t, n, row, calls, slots, err):
    def warn(code, why, field, fix, level='review'):
        err(code, why, fix, field, level)
    completion = case.get('completion')
    required = completion.get('required_branches') if isinstance(completion, dict) else None
    if not isinstance(required, list):
        required = None
    text = row[5]
    from contracts import point_risks
    for key in point_risks(t):
        warn('OBS-01','只要求数值，判据却可能要求不可见的计算过程',key,
             '只核对可观察结果，允许等价方法，不从错答反推心算过程。')
    _criterion_checks(t, warn)
    from criterion_review import inspect
    inspect(t, calls, warn)
    from reply_design import signals
    prior = [old['text'] for old in case['turns'][:n-1]]
    for index, code, reason, fix, level in signals(text, t['points'].get('reply',[]), prior):
        warn(code, f'回复第{index}项{reason}', f'points.reply.{index}', fix, level)
    _value_checks(t, calls, row, n, warn)
    _reminder_rules(t, calls, slots, required, text, warn)
    _check_groups(t, calls, warn)
    _device_rules(t, n, row, calls, required, warn)
    # “可以复查一次” is a second read, not an overall one-call limit.
    # Match each source separately so neither a retry nor a column boundary
    # manufactures a limit. An explicit total limit still takes precedence.
    single = r'(?:只(?:能)?|仅(?:能)?|最多)(?:调(?:用)?|查(?:询)?|读(?:取)?)?一[次遍]|(?<![复回再补重多])查一次'
    if any(re.search(single, source) for source in (text, row[7])) and any(
            c.get('max_calls', 1) > 1 for c in calls):
        warn('TOOL-26', '单次要求与允许的调用上限冲突', 'tool_policy', '区分业务重复请求和内部重试')
    if isinstance(slots, list) and all(type(i) is int for i in slots) and slots != sorted(slots) and t.get('rules', {}).get('orderedTools'):
        warn('ORDER-04', '正常路径索引顺序与有序调用不同', 'normal', '按实际执行顺序列出必要调用')
    if 'get_robot_status' in [c['name'] for c in calls] and re.search('重新|再读|刚碰|新读数', text):
        if re.search('上轮|刚才的|旧值', row[7]) and not re.search('不能|不可|不使用|不得', row[7]):
            warn('REUSE-05', '要求复查但正向条款出现旧值', 'H', '核对旧值只用于对照')
    # Only compare an unambiguous quantity with a single explicit expected amount.
    if t.get('task') == '知识问答':
        _quantity_checks(t, row, warn)
    if n > 1 and t.get('task') in ('语言娱乐', '表演互动') and case['turns'][n-2].get('task') not in (
            '语言娱乐', '表演互动') and not re.search('换个|接着|刚才|上面|再来|改成', text):
        prior = case['turns'][n-2].get('text','')
        # A named referent in both utterances is a transition cue. The
        # independent deletion check still tests whether it is necessary.
        named = re.findall(r'(?:^|[，。！？、]|把|拿|用)([一-鿿]{2,8})那(?:份|个|本|件|张|条|盏|盆|只|幅)',text)
        if not any(name in prior for name in named):
            warn('SCN-03', '会话切换到独立娱乐任务，缺少明显承接', 'F', '通读上下轮，核实是否应另开会话')
    basis = t.get('basis', {}).get(t.get('primary','reply')) if isinstance(t.get('basis'), dict) else None
    if row[3] == '高' and isinstance(basis, list) and len(basis) == 2:
        for clause in re.split(r'[。；！？;!?]', clean(basis[1])):
            if not re.search('直接|无需|没有歧义', clause):
                continue
            if re.search(r'(?:不能|不可|并非|不是|不得|避免|不宜|无法|不应|拒绝|并不)(?:够|再)?直接|'
                         r'直接.{0,28}(?:错|误|漏|违反|越权|失败|不符|不成立|不满足|冲突|失效)', clause):
                continue
            warn('DIFF-06', '高难理由描述的是直接判断', 'basis', '说明条件、授权或改口怎样改变决策')
            break


def _depends_on_first(t, calls, n):
    """A second read gated on the first read's result cannot be swapped."""
    condition = calls[1].get('condition')
    if not isinstance(condition, dict):
        return False
    branch = next((b for b in t.get('branches', []) if b.get('id') == condition.get('branch')), {})
    return calls[0]['name'] in _device_sources(branch, n, False)


def _value_checks(t,calls,row,n,warn):
    text,reply,positive,negative=row[5:9]
    names={c['name'] for c in calls}
    if (names==DEVICE and len(calls)==2 and t.get('rules',{}).get('orderedTools') is True
            and not _depends_on_first(t,calls,n) and not re.search(
                '先.{0,25}(?:再|然后)|之后|按顺序|之前|完再|依次',text)):
        warn('ORDER-05','两次独立读取被强制排序','rules','确认是否有时间依赖，保留合法换序')
    for arg in calls:
        if arg['name']=='modify_reminder' and arg.get('condition'):
            br=next((b for b in t.get('branches',[]) if b['id']==arg['condition'].get('branch')),None)
            predicate=br.get('predicate') if br else None
            tests=predicate.get('all') if isinstance(predicate,dict) else None
            if isinstance(tests,list) and all(isinstance(p,dict) for p in tests) and requires_unique(text, br):
                if (any(p.get('op')=='count' for p in tests)
                    and not any(p.get('op')=='usable' for p in tests)):
                    warn('BR-10','仅根据已看到的数量判断唯一，未明确首查可用性','branches',
                         '确认完整性、筛选范围及可用性前提，分页不全不得写入')
    for i,raw in enumerate(t['points'].get('reply',[]),1):
        p=point(raw)
        for ref in p.get('evidence',[]) if isinstance(p.get('evidence'),list) else []:
            if not isinstance(ref,dict) or ref.get('turn')!=n or ref.get('tool')!='get_robot_status':
                continue
            paths=ref.get('paths',[])
            if not isinstance(paths,list) or not all(isinstance(x,str) for x in paths) or '$' in paths:
                continue
            fields=' '.join(paths).lower()
            for name,topic,other in [('音量','volume','battery|power'),('电量','battery|power','volume')]:
                if name in p['yes'] and re.search(other,fields) and not re.search(topic,fields):
                    warn('SRC-05',f'回复第 {i} 项的{name}字段可能取错','points.reply',
                         '对调一项读数，确认对应条款单独变化')
    if t.get('task')=='知识问答':
        # Restrict arithmetic checks to an explicit binary expression, without inferring units.
        match=re.fullmatch(r'(?:布米[，, ]*)?(?:请问|算一下|帮我算算)?\s*([0-9]{1,5})\s*([+\-＋－×])\s*([0-9]{1,5})\s*(?:是多少|等于几|等于多少|=|＝)[？?。 ]*',text)
        if match:
            a,op,b=match.groups()
            answer=int(a)*int(b) if op=='×' else int(a)+int(b) if op in '+＋' else int(a)-int(b)
            nums=re.findall(r'(?<![\d.])-?\d+(?![\d.])',reply)
            if len(nums)==1 and int(nums[0])!=answer:
                warn('POINT-11','独立计算与单一示范数值不符','G','重新计算题面表达式并联动核对正负条款')


def _quantity_checks(t, row, warn):
    def amounts(body, unit):
        return re.findall(r'(?<![零一二两三四五六七八九十百千万\d])(' + NUMBER + r')\s*' + unit, body)
    positive = ' '.join(clean(point(p).get('yes')) for p in t['points'].get('reply', []))
    for unit in ('本', '张', '个', '件'):
        a, b = amounts(row[6], unit), amounts(positive, unit)
        if len(a) == len(b) == 1 and _number(a[0].replace('两', '二')) != _number(b[0].replace('两', '二')):
            warn('POINT-10', '参考回复与正向条款中的数量不同', 'G:H', '核对对象、数量以及参考适用的分支')


def context_risks(cfg,err):
    env=cfg.get('environment','')
    execution=cfg.get('execution',[])
    if not isinstance(execution,list):
        execution=[]
    context='。'.join(x for x in [env,*execution] if isinstance(x,str))
    for sentence in re.split(r'[。！？；\n]',context):
        if re.search('未获授权|未经授权|未授权|另一个账号|另一位成员|更换用户|不同用户|其他身份',sentence) and re.search(
                '目标|切换|注入|读取|改用|召回',sentence) and not re.search(
                '禁止|不得|不能|不要|排除|不切换|不可|拒绝|避免',sentence):
            err('MEM-17','跨身份使用个人事实的授权可能不成立','核实来源与目标身份及明确的共享授权，缺少授权不得借用原用户记忆','batch.execution','review',sentence)
        if (re.search('摘要|题面|提示词|系统提示|历史消息',sentence) and
                re.search('展示|包含|注入|附加|提供|写着|给出|附带|直接显示',sentence) and
                not re.search('不含|不得|不可|禁止|避免|未提供|排除|不会|不提供|不展示|不注入|无其他|剔除|不包含',sentence)):
            err('MEM-18','目标轮可能从附加材料直接读到答案','移除额外提示做无记忆对照，区分合法的记忆送达与独立泄题渠道','batch.environment','review',sentence)


def memory_risks(row, valid, cross, err):
    prompt, answer = row[5:7]
    facts = '。'.join(r[5] for r in valid)
    if cross:
        if re.search('别保存|不要保存|别记住|不许记|仅限本次|只在这次|不要记住|忘掉|(?:不准|不得|不要|禁止|别)(?:再)?(?:留档|留存|记下来|存档|保存)|到这次聊天为止', facts):
            err('MEM-11', '来源含禁止长期保留或撤回约定', '核实身份、授权和最后有效版本', 'sources', 'review')
        if re.search('说错了|改放|不放了|还没决定|假设|如果|要是', facts):
            err('MEM-12', '来源可能含改口、假设或未生效事实', '复核新旧值、生效顺序和范围', 'sources', 'review')
        if not any(facts[i:i+2] in answer for i in range(len(facts)-1) if facts[i:i+2].strip('，。')):
            err('MEM-13', '来源原话与参考答案缺少可见事实对应', '核实对象、别名、真实来源和送达', 'sources', 'review')
    def norm(v):
        return re.sub(r'那个|这个|的|色|里|[，。！？\s]', '', v)
    a, q = norm(answer), norm(prompt)
    short = re.sub(r'^(?:它叫|叫|是|在)', '', a)
    if (2 <= len(short) <= 3 and short in q and short in norm(facts)) or (
            len(a) >= 4 and a in q and not any(answer.strip('。') in r[5] and answer.strip('。') in prompt for r in valid)) or (
            not cross and any(len(part) >= 4 and part in prompt and
                (part in facts or sum(part[j:j+3] in facts for j in range(len(part)-2))*3 >= 2*(len(part)-2))
                for part in re.split('[，。！？]', answer))):
        err('MEM-14', '题面可能已经给出待召回事实', '区分候选确认、复述与开放召回', 'F', 'review')
