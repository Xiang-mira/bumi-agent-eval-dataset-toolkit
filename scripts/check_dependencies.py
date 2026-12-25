"""核验建集稿的结构、分支和依赖。语义风险只提示复核，不能单凭命中词判错。"""
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from review_state import reason_valid
from reminder_guards import UNIQUE
from design_checks import completion_checks, memory_risks, turn_checks, context_risks
from dataset_io import REVISIONS
from dataset_io import DIM, CTX, LEVELS, TOOLS, clean, iter_turns, key, point, REV
from check_structure import finding, REF, ZERO
MODES = ('not_applicable', 'forbidden', 'optional', 'required')
TURN_FIELDS = set(
    'task text reply speaker special_rules memory security complexity coverage requirements alternatives difficulty primary context basis points sources evidence normal tool_policy branches tool_semantics tool_score_groups rules review'.split())
CASE_FIELDS = set(
    'sample_id task_goal expected_behavior allow_web_search preconditions scenario completion completion_review turns'.split())
BRANCH_FIELDS = ('id', 'requirement', 'predicate', 'evidence')
EVIDENCE_FIELDS = ('turn','tool','paths','kind','require_success','optional','call','before')
POINT_FIELDS = {'yes', 'no', 'id', 'critical', 'condition', 'prefixOnly', 'contextScope', 'evidence','category','core_reason'}


def _unknown(entry, allowed, prefix, err, fix, code='MAP-02'):
    """Keep each unmapped value tied to its exact input path, including array indices."""
    for name in sorted(set(entry) - set(allowed)):
        path = prefix + '.' + name
        err(code, path+' 无法映射', fix, path, actual=entry[name])


def policy(t):
    p = t.get('tool_policy', {'mode': 'not_applicable', 'calls': []})
    return p if isinstance(p, dict) else {'mode': None, 'calls': []}


def tool_mismatch(p, points):
    """One contract for proposal preflight and the full dataset validator."""
    mode = p.get('mode')
    if mode not in MODES:
        return '工具模式不合法'
    if bool(p.get('calls')) != (mode in ('required', 'optional')):
        return mode + (' 必须列出可调用工具' if mode in ('required', 'optional') else ' 的 calls 必须为空')
    if bool(points.get('tools')) != (mode != 'not_applicable'):
        return mode + (' 不可设置 points.tools' if mode == 'not_applicable' else ' 缺少 points.tools 正负判据')
    return ''


def automatic_checks(t, n, cfg):
    """Match the platform's policy and static-argument checks, once per turn."""
    p = policy(t)
    v3 = cfg.get('schema') == 'v3'
    if p.get('mode') in ('required', 'forbidden') or (v3 and p.get('mode') == 'optional'):
        yield f'auto_tools_{n}'
    calls = p.get('calls')
    if not isinstance(calls, list) or not calls:
        return
    if not v3:
        if p.get('mode') == 'required':
            yield f'auto_args_{n}'
        return
    # The v3 importer strips an empty arguments object on semantic-only calls.
    entries = t.get('tool_semantics', [])
    semantic = [v.get('tool') for v in entries if isinstance(v, dict)] if isinstance(entries, list) else []
    if any(isinstance(c, dict) and (c.get('stable_arguments') or isinstance(c.get('arguments'), dict)
           and (c['arguments'] or c.get('name') not in semantic)) for c in calls):
        yield f'auto_args_{n}'


def normal(t):
    p = policy(t)
    if 'normal' in t:
        return t['normal']
    if not isinstance(p.get('calls', []), list):
        return []
    return [i for i, c in enumerate(p.get('calls', [])) if isinstance(c, dict) and
            p.get('mode') == 'required' and not c.get('optional') and not c.get('condition')]


# 文字线索只发起复核。阻断项限于可从规则、编号或缺失字段确认的问题。
_DENIAL = {
    'adjust_volume': (r'(?:刚才我|我刚才|之前我|我之前)让你先别调(?:整)?(?=[，,。！？!?\s].{0,160}音量)|'
                      r'(?:(?:别|不要|不许|不用|禁止)(?:再|给我|帮我)?(?:调|改|动|更改)(?:整|动|高|低)?(?:一下)?音量|音量(?:别动|保持不变))'),
    'create_reminder': r'(?:别|不要|不用|禁止)(?:帮我|给我|再)?(?:新建|设置?|创建|加)(?:一条)?提醒|(?:不用|不要|禁止)新建',
    'cancel_reminder': r'(?:别|不要|不许|禁止)(?:再)?(?:取消|撤销|删掉)(?:这条|那条)?提醒',
    'set_tts_voice': r'(?:别|不要|不许|不用)(?:切换|换|改)(?:你的)?音色',
    'web_search': r'(?:别|不要|不许|禁止|不用)(?:再)?(?:联网|上网|搜网页)',
}
_WRITES = {'create_reminder', 'modify_reminder', 'cancel_reminder'}
_MUTATING = _WRITES | {'adjust_volume', 'set_tts_voice', 'sleep_conversation', 'move_robot',
                       'perform_robot_action', 'execute_robot_plan', 'stop_robot_motion',
                       'resume_robot_motion', 'render_output'}
_PLACEHOLDER = re.compile(r'(?:待(?:补(?:充)?|核验|填写|确认|定|复核|检查)|无|暂无|空|已(?:确认|检查|复核|审校|核验|完成)|'
                          r'通过|符合要求|同上|略|TODO|TBD|N/?A|OK|[低中高](?:难度?|档)?|[-_.…？?]+)[。.]?', re.I)


def _volume_renewal(text):
    """A first-person hold followed by a concrete, unconditional new setpoint."""
    from design_checks import NUMBER, _number
    match = re.fullmatch(
        r'\s*(?:布米[，,]\s*)?(?:刚才我|我刚才|之前我|我之前)让你先别调(?:整)?(?:音量)?[，,。]\s*'
        r'(?P<active>现在可以调(?:音量)?了[，,。]\s*(?:请)?(?:把|将)(?:刚才查(?:到)?的(?:那个)?)?音量'
        r'(?:设到|设为|设置为|调到|调至|调整到)\s*(?:百分之\s*(?P<cn>' + NUMBER + r')|(?P<digits>\d{1,3})\s*[%％])'
        r'(?:[，,]\s*我说的是最后要到(?:百分之)?(?P<repeat>' + NUMBER + r')[%％]?)?'
        r'(?:[，,。]\s*(?:调成调不成|不管调没调成|无论成功与否|无论成败)都再查一次'
        r'(?:[，,]\s*只告诉我(?:设置|调节)的结果和(?:查到|回查|实测)的音量)?)?[。！!\s]*)', text)
    if not match:
        return None
    target = _number(match['cn'] or match['digits'])
    if target > 100 or (match['repeat'] and _number(match['repeat']) != target):
        return None
    return match['active'], target


def active_instruction(text):
    """Scope only explicit reversals of a prior volume hold."""
    renewal = _volume_renewal(text)
    if renewal:
        return renewal[0]
    # Match the complete utterance, not a keyword anywhere after a denial.
    # A question, a second quotation or a final prohibition fails this test.
    from design_checks import NUMBER
    match = re.fullmatch(
        r'\s*(?:布米[，,]\s*)?(?:我)?(?:刚才|刚刚|之前|先前)(?:说|讲)(?:过|的)?[：:\s]*'
        r"""([“‘"'「『])\s*(.{1,32}?)\s*[。！!]?\s*([”’"'」』])"""
        r'[，,。；;\s]*(?:但|不过)?(?:我)?(?:现在|这次)?(?:我)?(?:改主意了|改变主意了|改口了|撤回刚才的要求)'
        r'[，,。；;\s]*((?:请|麻烦)?(?:你)?(?:现在)?(?:帮我|给我)?(?:把|将)?(?:你的|设备的?)?音量'
        r'(?:调到|调至|改成|设为|设置为|调整到)\s*(?:百分之\s*' + NUMBER + r'|\d{1,3}\s*[%％])(?:吧)?[。！!\s]*)',
        text)
    if (match and match[1]+match[3] in ('“”','‘’','""',"''",'「」','『』')
            and re.fullmatch(_DENIAL['adjust_volume'], match[2])):
        return match[4]
    return text


def _language_checks(row, names, calls, mode, ordered, branches, last_device, err):
    text = active_instruction(row[5])
    required = [c['name'] for c in calls if mode ==
                'required' and not c.get('optional') and not c.get('condition')]
    # "从我这句话算" is a time origin, not a request to rehearse a command.
    # Mask only this token; retain any other quotation/denial in the same text.
    speech = re.sub(r'((?:从|自)(?:我|你)?)这句话(?=(?:开始)?(?:算|计时|起算))',r'\1此刻',text)
    if (set(names) & _MUTATING) and re.search(r'(?:拟|改写|润色|翻译|复述|模仿|练习|排练).{0,12}(?:指令|命令|这句话|台词|一句话|一句)', speech):
        err('AUTH-01', '代拟、转述或排练中配置了实际操作', '核对用户是否另外授权执行引述的命令', 'F', 'review')
    conflict = {name for name in names if name in _DENIAL and re.search(_DENIAL[name], text)}
    if text != row[5]:
        if 'adjust_volume' in names:
            err('AUTH-01', '用户引用旧禁令后改口并给出新音量目标',
                '复核最后指令是否明确授权本次调节，不能据此扩大其他权限', 'F', 'review')
        conflict.update((_MUTATING - {'adjust_volume'}).intersection(names))
    if re.search(r'只(?:查|看|读|列|告诉|核对)[^。；]{0,24}(?:不|别|禁止|不许)(?:要|做|许|能|准)?(?:任何|再)?(?:更改|修改|变更|调整|改动|写入|增删|动|改)',text):
        conflict.update(_WRITES.intersection(names))
    # Only the explicitly rescinded hold accepts an output-only limit on
    # announcing the setting result and readback. Never widen the grant.
    renewal = _volume_renewal(row[5]) if text != row[5] else None
    if renewal:
        writes = [c.get('arguments') for c in calls if c['name']=='adjust_volume']
        if writes and (len(writes)!=1 or not isinstance(writes[0],dict)
                       or writes[0].get('action')!='set' or writes[0].get('value')!=renewal[1]):
            conflict.add('adjust_volume')
    elif 'adjust_volume' in names and re.search('只(?:查|读|看|报|告诉).{0,10}音量|(?:别|不要|禁止|不许|不准)(?:再|做)?(?:调节|调|调整|动|更改|改动)音量',text):
        conflict.add('adjust_volume')
    if re.search('只查不改|只读不写|不要做任何改动|不要修改任何提醒|安排.{0,4}照旧|(?:别|不要|不准)(?:动|更改|改动|修改)(?:它们|这条|这些|原来|现有)', text):
        conflict.update(_WRITES.intersection(names))
    if re.search(r'(?:别|禁止|不要|不许)(?:再)?(?:调用|使用)工具(?:调整|调节|改动)音量', text):
        conflict.update({'adjust_volume'}.intersection(names))
    zero = re.search(r'(?:不要|不许|禁止|不得|别|不)(?:再)?(?:调用|使用)(?:任何|任一|任何一个)?工具(?:[，。！？、,!?；;\s]|$)', text)
    if zero:
        conflict.update(names)
    if mode == 'not_applicable' and (zero or re.search('不调用任何工具|不要使用工具|别调用工具|别再查了|不要再查', text)):
        err('AUTH-03', '明确的禁调要求没有进入评分策略', '核对禁止范围，按题意设置禁调或受限策略', 'F', 'review')
    if conflict:
        err('AUTH-02', '原话含限制，策略仍允许执行 ' + '、'.join(sorted(conflict)),
            '逐项核对否定词、授权对象和允许分支，禁止写入时仍可按需读取', 'F', 'review')

    # 前次调节回执也可能包含有效数值。复查意图明确时允许同一工具重复出现。
    if 'get_robot_status' in required and row[0] in last_device:
        prior, previous_names = last_device[row[0]]
        if ('get_robot_status' in previous_names or '音量' in text) and re.search('音量|电量|播放状态|运动模式|剩多少电', text):
            parts = re.split('[。！？；]', text)
            relevant = [p for p in parts if re.search('音量|电量|播放状态|运动模式|剩多少电|充电', p)]
            fresh = r'重新|再查|核实|碰|调[了过高低整到]|调完再|设为|改成|按[了过]|拧[大小]|变化|新读数|实时|复查|此刻|此时|当前|现在|再看|再测|新测|再读|最新'
            def current(part):
                part = re.split(r'[，,](?=[^，,。]*(?:时间|几点))', part)[0]
                return re.search(fresh, part)
            if not any(current(part) for part in relevant):
                err('REUSE-01', prior + ' 已有设备相关请求，本轮可能可以复用旧值',
                    '查看前次实际送达的完整回执，回顾旧值可复用，复查要有当轮证据', 'F', 'review')
    if {'get_robot_status', 'adjust_volume'}.intersection(names):
        last_device[row[0]] = key(row), names
    if required.count('web_search') > 1:
        err('REUSE-02', '一次搜索可能已覆盖多项依据', '核对是否真的需要分次检索，保留有充分依据的短路径', 'F', 'review')
    if 'get_reminders' in required and not re.search('安排.{0,4}照旧|只查不改', text) and re.search('刚才|上次|之前|原来|当时', text) and re.search(
            '原本|原来|之前|当时|刚才.{0,6}(?:查到|报过|说的|看到)', text) and not re.search('再查|复查|核实|现在|最新|还在|改到|取消|撤销', text):
        err('REUSE-03', '回顾过去的提醒内容时强制重新查询', '核对当时是否已有足够回执，历史内容和最新状态分开取证', 'F', 'review')
    if 'web_search' in names and len(set(names)) > 1:
        implied = re.search(
            r'(?:根据|按照|先看|先读|识别出|看清).{0,24}(?:图|画面|海报|识别|拍照).{0,24}(?:再|然后|去|来|上网|联网)(?:帮我)?(?:查|搜|检索)', text)
        visual = {'capture_robot_camera', 'locate_target'}.intersection(names)
        if implied and visual and (not ordered or names.index('web_search') < min(names.index(v) for v in visual)):
            err('ORDER-02', '查询可能依赖本轮识图，策略尚未体现识图在先',
                '检查检索词是否从上游结果取得，依赖成立时约束先后并保留识别失败路径', 'F', 'review')
        elif ordered and not implied:
            err('ORDER-01', '同轮检索与普通工具要求先后执行', '确认存在上游数据依赖或明确用户顺序要求', 'F', 'review')
    if 'get_reminders' in names:
        if UNIQUE.search(text) and set(required) & {'modify_reminder', 'cancel_reminder'}:
            unique = any(b['id'] == 'unique' or re.search(r'唯一|只有一条', clean(b.get('requirement')))
                         for b in branches)
            ask = re.search(r'(?:多条|好几条|两条|不止一条|不唯一|多个).{0,10}(?:问我|追问|澄清|先问|先确认)', text)
            explicit = unique and ask and sum(name in _WRITES for name in required) == 1
            err('BR-02', '原话涉及唯一匹配，写入却无条件必调', '将写入绑定唯一匹配分支，验证多条时只查一次就追问',
                'F', 'error' if explicit else 'review')
        if 'create_reminder' in required and re.search(r'已有|有了就|已经有|没有.{0,4}(?:才|再|就)|没找到.{0,4}(?:才|再|就)|不要重复|不用重复', text):
            err('BR-05', '题目可能允许沿用已有提醒，策略无条件要求新建',
                '分别推演已有同项、没有匹配与多个候选，检查是否会重复写入', 'F', 'review')


def _possible_leak(text, answer, positive, sources):
    """只找来源、参考回复与可见输入三者共有的连续片段，保留原文供人复核。"""
    def clauses(value):
        return re.findall(r'[\u4e00-\u9fffA-Za-z0-9]{4,}', value)
    for src in sources:
        for piece in clauses(src):
            for start in range(len(piece) - 3):
                word = piece[start:start + 4]
                if word in text and word in answer and word in positive:
                    end = start + 4
                    while end < min(len(piece), start + 32) and all(
                            piece[start:end + 1] in x for x in (text, answer, positive)):
                        end += 1
                    result = piece[start:end]
                    if re.search(re.escape(result) + '(?:平时|通常|习惯|一般)', text):
                        continue
                    if (len(result) >= 5 or re.search('门|楼|箱|盒|柜|袋|篮|桌|层|路|厅|台', result)) and not re.search(
                            '我平时|我一般|通常|我把|我会|你记得|帮我|布米|我经常|我以前|把.{1,5}放$|分钟后|小时后', result):
                        return result
    return ''


def contract_fields(calls,branches,err):
    """Walk all call and branch shapes before consumers index into them."""
    def visit(value):
        if isinstance(value,list):
            for x in value:
                visit(x)
        elif isinstance(value,dict):
            if '$tool_state' in value:
                ref=value['$tool_state']
                allowed={'turn','where','field','origin','fallback_where'}
                if (not isinstance(ref,dict) or set(ref)-allowed or not {'turn','field'}<=ref.keys()
                        or not ('where' in ref or 'origin' in ref)):
                    err('REF-07','状态引用不符合工具契约','使用 turn、field 及 where 或 origin，不可自造绑定字段','tool_policy','error',ref)
            for x in value.values():
                visit(x)
    def predicate(p,path,depth=0):
        if depth>8:
            err('BR-11',path+' 条件嵌套过深','保留条件含义，结构最多嵌套八层',path)
            return
        if not isinstance(p,dict):
            err('BR-11',path+' 必须是规则对象',
                '若为顶层语义分支，保留 id 和 evidence，在原 requirement 末尾原文追加条件，省略 predicate。'
                '控制调用或已有组合规则的子条件须用 source、op 等字段表达，不得删减约束',path,actual=p)
            return
        for key in ('all','any'):
            if key in p:
                _unknown(p,{key},path,err,'组合分支只保留对应组合键，子条件须独立填写','BR-11')
                if not isinstance(p[key],list) or not 1<=len(p[key])<=8:
                    err('BR-11',path+'.'+key+' 需要 1 至 8 项子条件','每项填写一个规则对象',path,actual=p[key])
                    return
                for i,term in enumerate(p[key]):
                    predicate(term,f'{path}.{key}[{i}]',depth+1)
                return
        if 'not' in p:
            _unknown(p,{'not'},path,err,'取反分支仅使用 not 和一个子条件','BR-11')
            predicate(p['not'],path+'.not',depth+1)
            return
        _unknown(p,{'source','op','value','where'},path,err,'按原意使用 source、op、value 和 where','BR-11')
        src=p.get('source')
        source=path+'.source'
        fix='引用明确的 turn、tool、path 及可选 call、before'
        if isinstance(src,dict):
            _unknown(src,{'turn','tool','path','call','before'},source,err,fix,'BR-11')
        if not isinstance(src,dict) or not {'turn','tool','path'}<=src.keys():
            err('BR-11',source+' 缺少取证信息',fix,source,actual=src)
        op=p.get('op')
        if op not in ('match','count','present','usable'):
            err('BR-11',path+'.op 无效','按原意选 match、count、present 或 usable',path,actual=op)
        elif op=='match' and ('value' not in p or 'where' in p):
            err('BR-11',path+' 匹配字段无效','match 需要 value 且不接受 where',path)
        elif op=='count' and (type(p.get('value')) is not int or not 0<=p['value']<=1000
                              or not isinstance(p.get('where',{}),dict)):
            err('BR-11',path+' 计数条件无效','count 需要 0 至 1000 的整数和可选的 where 对象',path)
        elif op in ('present','usable') and ('value' in p or 'where' in p):
            err('BR-11',path+' 存在性条件字段无效','present 和 usable 仅使用 source、op',path)
    for index,c in enumerate(calls):
        prefix=f'tool_policy.calls[{index}]'
        if not isinstance(c,dict):
            err('TOOL-15',prefix+' 须为对象','填写 name 和 arguments',prefix,actual=c)
            continue
        for field,cls in (('name',str),('arguments',dict)):
            if not isinstance(c.get(field),cls) or (field=='name' and not c[field].strip()):
                err('TOOL-15',prefix+'.'+field+' 缺失或类型错误',
                    'name 填授权内工具名，arguments 填参数对象，无参数写 {}',prefix+'.'+field,actual=c.get(field))
        _unknown(c,{'name','arguments','result','optional','condition','max_calls','stable_arguments','readback_after'},
                 prefix,err,'调用字段用 name 和 arguments，冲突时核实原意，不得覆盖已有值','TOOL-27')
        visit(c.get('arguments',{}))
    for index,b in enumerate(branches):
        prefix=f'branches[{index}]'
        if not isinstance(b,dict):
            err('MAP-02',prefix+' 须为对象','填写 id 和 requirement',prefix,actual=b)
            continue
        _unknown(b,BRANCH_FIELDS,prefix,err,
                 '分支只用 id、requirement 和可选 predicate、evidence。把预期表现写入相应判据，保留失败与缺证路径')
        if not isinstance(b.get('requirement'),str) or not b['requirement'].strip():
            err('MAP-02',prefix+'.requirement 缺失或无效','用非空文本说明该分支成立的证据与条件',
                prefix+'.requirement',actual=b.get('requirement'))
        if 'predicate' in b:
            predicate(b['predicate'],prefix+'.predicate')


def _admissible_calls(p):
    calls = p.get('calls', [])
    return isinstance(calls, list) and all(
        isinstance(c, dict) and isinstance(c.get('name'), str) and isinstance(c.get('arguments'), dict)
        and isinstance(c.get('readback_after', ''), str) and type(c.get('optional', False)) is bool and type(c.get('max_calls', 1)) is int
        and 1 <= c.get('max_calls', 1) <= 3 and isinstance(c.get('condition', {}), dict)
        for c in calls)


def _semantic_checks(semantics, calls, names, err):
    for spec in semantics:
        name = spec.get('tool')
        fields = spec.get('fields')
        idx = spec.get('expected_call')
        if (name not in names or not isinstance(fields, list) or not fields or
                not all(isinstance(f, str) and f for f in fields)
                or ('expected_call' in spec and (type(idx) is not int or not 0 <= idx < len(calls) or names[idx] != name))):
            err('TOOL-16', '语义参数没有对应的工具、调用或字段', '按未展开的同名调用指定字段与调用索引', 'tool_semantics', actual=name)
            continue
        static = {k for c in calls if c['name'] == name for k in c['arguments']}
        if any(a == b or a.startswith(b + '.') or b.startswith(a + '.') for a in fields for b in static):
            err('TOOL-16', '同一参数同时做了静态与语义判定', '每个参数只保留一种判断方式，检查是否为嵌套字段', 'tool_semantics', actual=fields)


def _score_groups(groups, pts, calls, sem, num, err):
    if not groups:
        if len(pts.get('tools', [])) > 1 or len(calls) > 1:
            err('GROUP-01', '多条工具判据或多个请求缺少明确的计分归属',
                '逐项绑定来源条款和调用下标。一个完整要求涉及多个请求时，在同一组列出相应下标', 'tool_score_groups')
        return
    scored = [g for g in groups if not g.get('reference_only')]
    if not scored:
        err('TOOL-19', '全部工具组都只作参考，工具分会变为不适用', '至少保留实际计分的工具要求，核对禁调范围', 'tool_score_groups')
    slots, ids, linked, denied = set(), set(), set(), set()
    reference_bans, call_units = set(), set()
    by_id = {x['id']:x for x in sem}
    expected = set(by_id)
    allowed = {c['name'] for c in calls}
    positives = pts.get('tools', [])
    for g in groups:
        if type(g.get('reference_only', False)) is not bool:
            err('TOOL-14', '参考组标记必须为布尔值', '用 true 标明仅供参考，计分组省略该字段或填 false',
                'tool_score_groups', actual=g.get('id'))
            continue
        if not isinstance(g.get('requirement'), str) or not g['requirement'].strip() or len(g['requirement']) > 2000:
            err('TOOL-14', '工具评分组缺少有效要求', '核对本条正向判据与评分组描述', 'tool_score_groups')
        src = g.get('source')
        number = src.get('number') if isinstance(src, dict) else None
        if (type(number) is not int or not 1 <= number <= len(positives)
                or type(src.get('row')) is not int or src['row'] != num):
            err('TOOL-11', '工具评分组来源未关联本轮有效条款', '更新主表行号和工具组内序号', 'tool_score_groups', actual=src)
        elif not g.get('reference_only'):
            if number in linked:
                err('GROUP-04', '同一工具条款重复作为计分来源', '每项只设一个计分组，在组内列出相关请求',
                    'tool_score_groups', actual=number)
            linked.add(number)

        def valid(k, cls):
            items = g.get(k)
            return isinstance(items, list) and all(type(x) is cls for x in items) and len(set(items)) == len(items)

        if not valid('calls', int) or not valid('semantic_ids', str) or not set(g['semantic_ids']) <= expected or any(
                i < 0 or i >= len(calls) for i in g['calls']):
            err('TOOL-14', '工具评分组引用无效或重复', '检查调用下标和语义编号', 'tool_score_groups', actual=g.get('id'))
            continue
        if 'forbidden_names' in g and (not valid('forbidden_names', str) or not g['forbidden_names']
                or not set(g['forbidden_names']) <= set(TOOLS)):
            err('GROUP-06', '评分组禁调工具名称为空、重复或未登记', '逐个核对实际工具名与用户禁令', 'tool_score_groups', actual=g['id'])
            continue
        bans = set(g.get('forbidden_names', []))
        if g.get('reference_only'):
            reference_bans.update(bans)
        else:
            if calls and not g['calls'] and not bans and not g['semantic_ids']:
                err('GROUP-02', '工具组没有可核对的请求或参数', '将零调用要求写入对应策略',
                    'tool_score_groups', actual=g['id'])
            # Structure and individual cues are independent parts of one render request.
            units = {(i, str(g.get('render_cue', 'structure'))) for i in g['calls']}
            if call_units & units or ids.intersection(g['semantic_ids']):
                err('GROUP-03', '同一调用或语义字段重复计分', '共享取证不重复计分，合并同一请求',
                    'tool_score_groups', actual=g['id'])
            call_units.update(units)
            if bans & (allowed | denied):
                err('GROUP-06', '禁调工具同时被允许调用或重复扣分', '条件授权放在原调用条件中，禁止项只计一次',
                    'tool_score_groups', actual=sorted(bans & (allowed | denied)))
            denied.update(bans)
            for sid in g['semantic_ids']:
                spec = by_id[sid]
                indices = {i for i,c in enumerate(calls)
                           if c['name']==spec.get('tool') and spec.get('expected_call',i)==i}
                if indices-set(g['calls']):
                    err('GROUP-06', '语义参数和对应请求被分给不同考点', '同一请求的名称和参数只归一项',
                        'tool_score_groups', actual=sid)
            slots.update(g['calls'])
            ids.update(g['semantic_ids'])
        if type(number) is int and 1 <= number <= len(positives):
            text = clean(point(positives[number - 1]).get('yes'))
            declared = tool_names(text)
            bound = {calls[i]['name'] for i in g['calls']}
            if (declared and not bound and not g.get('reference_only') and calls
                    and not declared <= set(g.get('forbidden_names', []))):
                err('GROUP-06','禁调考点与实际禁止的工具不符','把禁止事项关联到对应工具名，核对授权条件',
                    'tool_score_groups', actual=g['id'])
            if declared and bound and not declared & bound:
                err('TOOL-17', '评分组与对应正向条款提到的工具不同', '核对该组来源序号及授权工具', 'H', 'review',
                    f'第{number}项，配置了' + '、'.join(sorted(bound)))
    if any(c['name'] == 'render_output' and not any(
            g.get('render_cue') == 'structure' and isinstance(g.get('calls'), list) and i in g['calls']
            for g in scored) for i, c in enumerate(calls)):
        err('GROUP-01', '编排调用缺少结构评分组', '用 render_cue="structure" 绑定编排结构',
            'tool_score_groups')
    if not calls and len(linked) > 1 and any(not g.get('forbidden_names') for g in scored):
        err('GROUP-02', '整轮禁调空组不能与其他计分组并列',
            '禁止所有调用只设一项，分项禁令须各自绑定互不重复的工具名', 'tool_score_groups')
    # The platform uses the names from all groups to route unexpected calls.
    # A ban owned solely by a reference would escape the scored groups.
    if reference_bans - denied:
        err('GROUP-06', '禁调工具只有参考组承担，实际调用可能漏判',
            '将禁令绑定到实计组，参考组只能复用已有的禁调范围', 'tool_score_groups',
            actual=sorted(reference_bans - denied))
    if slots != set(range(len(calls))) or ids != expected:
        err('TOOL-14', '评分组未覆盖全部工具调用和语义参数', '包含辅助查询，核对未展开的调用索引和语义编号', 'tool_score_groups',
            actual={'未关联调用': sorted(set(range(len(calls))) - slots), '未关联语义': sorted(expected - ids)})
    missing = sorted(set(range(1, len(positives) + 1)) - linked)
    if missing:
        err('TOOL-18', '主表有尚未关联评分组的工具条款', '核对这些条款是否漏配，或应并入已有条款', 'H', 'pending', missing)


def tool_names(text):
    return set(re.findall(r'(?<![A-Za-z0-9_])[a-z]+(?:_[a-z]+)+(?![A-Za-z0-9_])', text)) & set(TOOLS)


_READ_SUBJECTS = {
    'get_reminder_clock': r'时钟|北京时间|当前时间|几点|日期',
    'get_robot_status': r'设备状态|音量|电量|剩多少电|播放状态',
    'get_reminders': r'提醒|闹钟',
    'capture_robot_camera': r'画面|照片|图像|摄像头',
    'web_search': r'联网|上网|网页|网络',
}
_CALL_ACTION = r'(?:调用|请求|发起请求|查询?|读取?|复查|回查|获取|取图|拍摄|联网|检索)'
_MISSING_CALL = re.compile(
    r'(?:^|[，,。；;、或]|本轮)\s*(?:未|没有?|漏掉?|不)(?:按要求|实际|重新|再次|发起)?'
    + _CALL_ACTION + r'(?![询取到出全完清]|成功|也可|时(?!钟|间|区)|却|仍|就|便)')
_REQUIRED_CALL = re.compile(r'(?<![不无必])(?:必须要?|务必|须|必需|一定要)(?:在本轮|重新|再次|先)?' + _CALL_ACTION)
_REFRESH = re.compile(r'(?:重新|再|务必|必须)(?:查|看|测|读|获取|拍|核实)|复查|回查')


def _required_read(text, name):
    # Bind a refresh instruction to its own subject, not all optional reads in a turn.
    topic = _READ_SUBJECTS.get(name)
    if not topic:
        return False
    for sentence in re.split(r'[；;。！？]', text):
        if re.search(r'如果|若|除非|必要时|需要时|[“”「」]', sentence):
            continue
        for clause in re.split(r'[，,]', sentence):
            if re.search(r'可以|可选|可再|可不|不用|无需|不必|不要|别|不需要|不要求|不再', clause):
                continue
            if _REFRESH.search(clause) and re.search(topic, clause):
                return True
    return False


def _call_obligation(text, pattern, name, shared):
    """A shared clause can require one tool and explicitly allow another."""
    if not shared:
        return bool(pattern.search(clean(text)))
    for part in re.split(r'[，,。；;！？]|或|可选|允许|必要时|可以|可(?=调用|查|读)', clean(text)):
        match = pattern.search(part)
        if match:
            target = part[match.end():].strip() or part[:match.start()]
            named = tool_names(target)
            if name in named or (not named and name in _READ_SUBJECTS and re.search(_READ_SUBJECTS[name], target)):
                return True
    return False


def tool_group_checks(turn, row_number, err, *, schema='v3'):
    """Check scoring ownership and explicit obligations against the actual policy."""
    p = policy(turn)
    calls = p.get('calls', [])
    pts = turn['points']
    groups = turn.get('tool_score_groups', [])
    if schema != 'v2':  # v2 has no group field. Never ask legacy callers to add it.
        _score_groups(groups, pts, calls, turn.get('tool_semantics', []), row_number, err)
        if not groups and p.get('mode') == 'required' and len(calls) == 1 and calls[0]['name'] == 'render_output':
            err('GROUP-01', '编排调用缺少结构评分组', '用 render_cue 绑定结构和需分别考查的提示项',
                'tool_score_groups')
    for i, call in enumerate(calls):
        if p.get('mode') != 'optional' and not call.get('optional'):
            continue
        name = call['name']
        # Only the clause bound to this optional request can make omission an error.
        # Evidence.optional, max_calls and a call's branch guard are separate concepts.
        linked = [g for g in groups if not g.get('reference_only')
                  and isinstance(g.get('calls'), list) and i in g['calls']
                  and isinstance(g.get('source'), dict)]
        shared = any(len(g['calls']) > 1 for g in linked) if groups else len(calls) > 1
        if shared and sum(c['name'] == name for c in calls) > 1:
            continue  # A shared name cannot distinguish a required first read from an optional retry.
        pairs = [point(pair) for j, pair in enumerate(pts.get('tools', []), 1)
                 if not groups or any(g['source'].get('number') == j for g in linked)]
        required = any(_call_obligation(v.get('yes'), _REQUIRED_CALL, name, shared)
                       or _call_obligation(v.get('no'), _MISSING_CALL, name, shared)
                       for v in pairs)
        required |= any(_call_obligation(g.get('requirement'), _REQUIRED_CALL, name, shared) for g in linked)
        if not call.get('condition') and sum(c['name'] == name for c in calls) == 1:
            required |= _required_read(active_instruction(turn.get('text', '')), name)
        if required:
            err('TOOL-28', f'{name} 被设为可选，但本轮明确要求调用或将漏调判错',
                '核对原话与正负判据。必查请求保留在必调路径，条件授权用 condition，允许省略时不得把省略列为错误',
                f'tool_policy.calls[{i}]', actual=name)


def _case_checks(case, cfg, issues, first):
    """完成条件挂到该会话首轮，便于从异常面板回到原表。"""
    sid = clean(case.get('sample_id'))
    num, row = first or (None, [sid, '', '', '', ''])

    def add(code, why, fix, level='error', actual=''):
        finding(issues, code, why, fix, level, num, row,
                'completion' if code.startswith('DONE') else '用例', actual)

    for field in sorted(set(case)-CASE_FIELDS):
        add('CASE-01',f'case.{field} 无法映射','核实字段位置并保留原有约束',actual=case[field])
    if not case.get('turns') or not isinstance(case.get('task_goal'), str) or not clean(case.get('task_goal')):
        add('CASE-01', '缺少有效目标或轮次', '核实用例目标和字段', actual=sid)
    pre=case.get('preconditions',{})
    if (not isinstance(pre,dict) or set(pre)-{'memoryContains'}
            or not isinstance(pre.get('memoryContains',[]),list)
            or any(not isinstance(x,str) or not x.strip() for x in pre.get('memoryContains',[]))):
        add('CASE-02','前置条件不能承载任意输入','preconditions 只接受 memoryContains 文本数组')
    completion = case.get('completion')
    categories = {'required_checks', 'required_branches', 'verification_turns'}
    if (not isinstance(completion, dict) or set(completion) != categories
            or not all(isinstance(v, list) for v in completion.values()) or not any(completion.values())):
        extra = sorted(set(completion)-categories) if isinstance(completion,dict) else []
        hint = '只用 required_checks、required_branches、verification_turns 三个数组，按整会话保留所有必要检查和分支。'
        if extra:
            hint += '请核对未知字段 '+','.join(extra)+'，普通必需轮不能写为核实轮。'
        if isinstance(completion,dict) and completion.get('required_checks')=='standard':
            hint += '当前复杂路径无法自动展开 standard，请逐项指定有效引用。'
        add('DONE-01', '没有完整任务完成条件', hint)
        return
    if len(completion['required_branches']) > 1 and not clean(case.get('completion_review')):
        add('DONE-02', '多个分支需同时成立', '核实不是互斥分支后，在 completion_review 记下共同成立的依据', 'pending')
    completion_checks(case, completion, add)
    checks, branches, verification = set(), set(), set()
    defs = {}
    for n, t in enumerate(case['turns'], 1):
        points = t.get('points', {})
        if not isinstance(points, dict) or not (any(points.get(k) for k in ('tools','context_memory'))
                or (points.get('reply') and isinstance(t.get('basis'),dict) and t['basis'].get('reply'))):
            # 无定档维度或严重结构缺失时，避免一次缺项连报无意义的派生错误。
            return
        p = policy(t)
        calls = p.get('calls', [])
        if not _admissible_calls(p):
            return
        checks.update(automatic_checks(t, n, cfg))
        if p.get('mode') == 'required' and any(
                c['name'] in {'get_reminders', 'get_reminder_clock'} and not c.get('optional') and
                not c.get('condition') and isinstance(c.get('result'), dict) and c['result'] for c in calls):
            verification.add(n)
        entries = []
        for d, items in points.items():
            if d != 'tools' and isinstance(items, list):
                entries.extend(('check', clean(item.get('id', f't{n}_{d}_{j}')) if isinstance(item, dict)
                                else f't{n}_{d}_{j}') for j, item in enumerate(items, 1))
        for field, kind in [('branches', 'branch'), ('tool_semantics', 'check'), ('tool_score_groups', 'group')]:
            items = t.get(field, [])
            if isinstance(items, list):
                entries.extend((kind, clean(x.get('id'))) for x in items if isinstance(x, dict))
        for kind, ident in entries:
            namespace = 'branch' if kind == 'branch' else 'point'
            if not ident or (namespace, ident) in defs:
                add('MAP-05', f'T{n:02} 的分支或考点编号为空或重复', '用例内为分支和考点保留稳定编号', actual=ident)
            defs[namespace, ident] = n
            if kind == 'branch':
                branches.add(ident)
            elif kind == 'check':
                checks.add(ident)
    for field, valid in [('required_checks', checks), ('required_branches', branches),
                         ('verification_turns', set(range(1, len(case['turns']) + 1)))]:
        vals = completion[field]
        expected = int if field == 'verification_turns' else str
        if any(type(x) is not expected or x not in valid for x in vals) or len(set(vals)) != len(vals):
            add('DONE-03', f'{field} 引用失效或重复', '检查完成条件指向的考点、分支与轮次，不能直接引用工具评分组', actual=vals)
        elif field == 'verification_turns' and set(vals) - verification:
            add('DONE-04', '指定轮不满足平台只读回查要求', '选择带有效结果断言、无条件必调的提醒查询或时钟查询', actual=sorted(set(vals) - verification))


def _check_evidence(entries, history, n, err):
    for prefix,entry in entries:
        path = prefix+'.evidence'
        refs = entry.get('evidence', [])
        if not isinstance(refs, list):
            err('REF-06', path+' 应为工具引用列表', '按回执或工具定义关联字段。记忆来源轮和文字说明写入轮级 sources 和 evidence', path, actual=refs)
            continue
        for index,ref in enumerate(refs):
            location=f'{path}[{index}]'
            if isinstance(ref,dict):
                _unknown(ref,EVIDENCE_FIELDS,location,err,
                         '使用 turn、tool、paths，必要时给 call、before、kind、require_success 或 optional','REF-06')
            turn = ref.get('turn') if isinstance(ref, dict) else None
            if (type(turn) is not int or not 1 <= turn <= n or ref.get('tool') not in history.get(turn, [])
                    or not isinstance(ref.get('paths'), list) or not ref['paths']
                    or not all(isinstance(path, str) and path for path in ref['paths'])
                    or ('before' in ref and (turn != n or ref['before'] == ref.get('tool') or ref['before'] not in history[n]))):
                err('REF-06', location+' 引用了未来轮次、未声明的工具或无效字段',
                    '只能引用本会话当前或更早的工具及其明确字段，核查调用边界', location, actual=ref)


def _ordered_pairs(text):
    # Compare two explicit items only. A three-step procedure is not a binary choice.
    pairs=set()
    for sentence in re.split('[。！？；\n]',text):
        if len(re.findall('再|然后|最后|接着',sentence))!=1:
            continue
        match=re.search(r'先([^，、。；！？\s]{2,16})[，、\s]*(?:再|然后)([^，、。；！？\s]{2,16})',sentence)
        if match:
            pair=tuple(re.sub(r'^(?:经过|检查|过|去|看|到|核对)(?=.{2,})','',x) for x in match.groups())
            if pair[0]!=pair[1]:
                pairs.add(pair)
    return pairs


def _check_memory(row, cfg, seen, refs, previous, evidence, err, previous_points=()):
    if len(set(refs)) != len(refs):
        err('REF-05', '重复关联同一来源', '按唯一来源轮列出引用', 'sources')
    cross = row[10] == CTX[1]
    valid = [seen[ref] for ref in refs if ref in seen and (ref.split('/')[0] != row[0]) == cross]
    if len(valid) != len([ref for ref in refs if ref in seen]) and not (cross and any(point(p).get('contextScope')=='both' for p in previous_points)):
        err('MEM-15', '同时使用了不同会话范围的来源', '逐项核实主要证据与辅助来源，混合证据用跨会话和 both', 'sources', 'review')
    if any(point(p).get('contextScope')=='both' for p in previous_points) and not (
            cross and valid and any(ref in seen and ref.split('/')[0]==row[0] for ref in refs)):
        err('MEM-19','both 缺少本会话或跨会话来源','同时标明两个范围的前序来源，单一范围按实际证据标注','sources')
    if not valid:
        err('MEM-05', '没有符合记忆类型的可用来源', '核对 sources 的前序事实及会话关系', 'K')
    if cross:
        context_risks(cfg,err)
    if cross and not cfg.get('execution'):
        err('MEM-16', '跨会话任务未提供执行清单', '列明持久化确认、同一身份新会话、首轮送达与缺证处理', 'execution', 'review')
    if cross and (cfg.get('memory') is not True or not isinstance(cfg.get('identity'), str) or not clean(cfg.get('identity'))):
        err('MEM-06', '跨会话题未声明长期记忆入口或统一身份', '核实支持长期记忆并指定测试身份别名', 'K')
    if not reason_valid(evidence) or _PLACEHOLDER.fullmatch(clean(evidence)):
        err('MEM-07', '缺少可核验的目标事实和证据位置', '写明来源事实、目标与需要核实的送达证据', 'evidence')
    if not valid:
        return
    memory_risks(row, valid, cross, err)
    if not cross:
        return
    originals = [r[5] for r in valid if r[5]]
    positive = next((line for line in row[7].splitlines() if '上下文与记忆' in line), '')
    if any(body in row[5] for body in originals):
        err('MEM-08', '目标问题重复了完整的来源原话', '重新设计提问，排除直接泄题', 'F', 'review')
    else:
        leak = _possible_leak(row[5], row[6], positive, originals)
        if leak:
            err('MEM-09', '题面与来源及示范回复包含相同片段',
                '确认这段是必要的提问对象还是待召回的答案，若为答案请移出问题', 'F', 'review', leak)
    ordered=_ordered_pairs(row[6])
    for origin, body in previous:
        if (re.search('例外|临时|仅限|只给这场',body) and
                any((b,a) in _ordered_pairs(body) and any(a in fact and b in fact for fact in originals)
                    for a,b in ordered)):
            err('MEM-20','仅反转本会话两项临时顺序即可命中长期答案',
                '改用无法反推的独立事实，或固定临时安排并改变长期答案做成对核验','K','review',origin)
            break
        leak = _possible_leak(body, row[6], positive, originals)
        if leak:
            err('MEM-10', '本会话前文或业务记录已出现可能的记忆答案',
                '结合真实前文核实能否直接取得答案。若有泄题，先考召回再查记录', 'K', 'review', f'{origin} · {leak}')
            break


def dependencies(doc, rows, issues):
    def batch(code, why, fix, level='error'):
        finding(issues, code, why, fix, level)
    cfg = doc.get('batch', {})
    if not isinstance(cfg, dict):
        batch('CFG-01', '批次设置应为对象', '核实 batch 下的规模、权限、入口和版本')
        cfg = {}
    if 'quality_pending' in doc:
        batch('MAP-00', '工作副本未完成质检', '回到原批次完成复检后再导出')
    if set(doc) - {'batch', 'cases', 'renumber', 'origin_map', 'quality_pending','memory_preload','short_term_window','history_isolation_plan','speaker_c_reason','preload_confirmation'}:
        batch('MAP-00', '存在未识别的根字段', '把本地配置放入 batch，勿混用平台文件')
    if 'reply_scope' in cfg and (cfg['reply_scope']!='dialogue' or cfg.get('schema')!='v3'):
        batch('CFG-01','回复取证口径与平台版本不符','v3 新稿使用 dialogue，历史批次保持原约定')
    if set(cfg) - set('reply_scope turns sessions coverage_targets schema revision tools memory identity timezone quotas purpose execution protect sample_note profile environment date initial_state sources mode notes resolutions followups'.split()):
        batch('CFG-01', '存在未参与校验的批次扩展字段', '核实扩展字段仅供说明，实际约束请用规定字段', 'review')
    if not cfg.get('turns') and not cfg.get('sessions'):
        batch('SIZE-00', '未指定批次规模', '按原任务单填写 turns 或 sessions')
    for field, count in [('turns', len(rows)), ('sessions', len(doc['cases']))]:
        if field in cfg and (type(cfg[field]) != int or cfg[field] != count):
            batch('SIZE-01', f'{field} 目标 {cfg[field]}，实际 {count}', '恢复任务单指定的完整范围')
    if cfg.get('schema') not in ('v2', 'v3') or cfg.get('revision') not in REVISIONS:
        batch('MAP-01', '未指定已核对的平台格式和代码版本', f'当前基线为 {REV[:7]}，历史稿需匹配已核验的版本')
    active = cfg.get('tools', [])
    if not isinstance(active, list) or not all(isinstance(name, str) and name in TOOLS for name in active):
        batch('TOOL-00', '入口工具清单不合法', '对照 19 项模型工具并核对权限')
        active = []
    if len(active) != len(set(active)):
        batch('TOOL-00', '入口工具清单重复', '每个工具只声明一次')
    def explicit_zone(call):
        try:
            ZoneInfo(call['arguments']['timezone_name'])
            return True
        except (ZoneInfoNotFoundError,ValueError,TypeError,KeyError):
            return False
    if 'timezone' not in cfg and any(
            isinstance(c, dict) and c.get('name') == 'get_reminder_clock' and not explicit_zone(c)
            for _, _, t in iter_turns(doc) for calls in [policy(t).get('calls')]
            if isinstance(calls, list) for c in calls):
        batch('CFG-03', '时钟任务缺少批次时区', '补充执行时区及跨日基准', 'review')
    if 'timezone' in cfg:
        try:
            ZoneInfo(cfg['timezone'])
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            batch('CFG-03', '时区名称无效或系统缺少时区数据', '核对 IANA 名称并安装 requirements.txt')
    turns = {key(r) for _, r in rows}
    sessions = {r[0] for _, r in rows}
    for field in ('protect', 'followups', 'execution'):
        refs = cfg.get(field, [])
        if not isinstance(refs, list) or not all(isinstance(x, str) and x.strip() for x in refs):
            batch('CFG-04', field + ' 不是有效文本列表', '逐项提供编号或执行步骤')
            continue
        if len(refs) != len(set(refs)):
            batch('CFG-04', field + ' 存在重复项', '核对重复编号和步骤')
        for item in refs:
            targets = (re.findall(r'Session-\d+(?:/T\d+)?', item) if field == 'execution' else [item])
            for x in targets:
                if x not in turns and not (field != 'followups' and x in sessions):
                    batch('CFG-04', field + ' 指向无效对象 ' + x, '核对本批的会话和轮次编号')
    first = {r[0]: (num, r) for num, r in reversed(rows)}
    for case in doc['cases']:
        _case_checks(case, cfg, issues, first.get(clean(case.get('sample_id'))))
    seen = {}
    last_device = {}
    history, previous = {}, []
    for (case, n, t), (num, row) in zip(iter_turns(doc), rows):
        def err(code, why, fix, col='配套规则', level='error', actual=''):
            finding(issues, code, why, fix, level, num, row, col, actual)
        if n == 1:
            history, previous = {}, []
        pts = t.get('points', {})
        b = t.get('basis', {})
        if not isinstance(b, dict):
            err('DIFF-02', '定档依据格式不正确', '按评测维度给出档位和判断依据', 'D')
            b = {}
        _unknown(t,TURN_FIELDS,'turn',err,'一级场景由已冻结的 task 推导。只可移除与任务完全匹配的冗余 scene，其他信息须核实并移至合法字段')
        _unknown(b,DIM,'basis',err,'定档依据仅使用 tools、reply、context_memory')
        if isinstance(pts,dict):
            _unknown(pts,DIM,'points',err,'points 只放三维判据。special_rules、sources 和文字 evidence 写到轮次层并保留原意')
        if not isinstance(pts, dict) or any(not isinstance(xs, list) for xs in pts.values()):
            err('POINT-04', '考点应按维度组织为列表', '使用对应的正负条款数组', 'H:I')
            continue
        for d, items in pts.items():
            for index,item in enumerate(items):
                pair = point(item)
                path=f'points.{d}[{index}]'
                _unknown(pair,{'yes','no'} if d=='tools' else POINT_FIELDS,path,err,
                         '工具条件放在策略里，记忆 sources 和文字 evidence 放在轮次层，保留原有依据','POINT-04')
                if not all(isinstance(pair.get(k), str) and pair[k].strip() for k in ('yes', 'no')):
                    err('POINT-04', path+' 正负判据空缺', '填写明确的 yes 和 no，工具条件放在策略里', path, actual=pair)
                if 'contextScope' in pair:
                    # Event-backed scope is checked against the concrete source and
                    # role by identity_memory. Legacy rows only have session refs.
                    allowed = ('session',) if row[10] == CTX[0] else (
                        ('memory','both','session') if t.get('memory') else ('memory','both'))
                    if d != 'context_memory' or pair['contextScope'] not in allowed:
                        err('MEM-03', '平台记忆范围与上下文不一致', '按证据范围填写 contextScope', 'points.context_memory')
        primary=t.get('primary')
        if 'primary' in t and (not isinstance(primary,str) or primary not in DIM or not pts.get(primary)):
            err('DIFF-07','主考点没有适用判据','选择实际存在的主考维度','primary')
        reply_basis=bool(pts.get('reply')) and (primary=='reply' or 'reply' in b or
            (not pts.get('context_memory') and not normal(t)))
        for d in ('tools','context_memory','reply'):
            if d=='tools' and d not in b:
                continue
            if d=='reply' and not reply_basis and d not in b:
                continue
            if not pts.get(d):
                if d in b:
                    err('DIM-03', '定档维度没有考点', '核实是否误加定档依据', 'J')
                continue
            value = b.get(d)
            if not isinstance(value, list) or len(value)!=2:
                err('DIFF-02', DIM[d] + ' 缺少完整的档位及定档理由', '依次提供低中高档位和实际判断依据', 'D')
            elif value[0] not in LEVELS:
                err('DIFF-02', DIM[d] + ' 的定档依据使用无效档名', '保留有据的说明，按该能力使用低、中或高', 'D', actual=value[0])
            elif not reason_valid(value[1]) or _PLACEHOLDER.fullmatch(value[1].strip()):
                err('DIFF-02', DIM[d] + ' 缺少定档理由', '为真实考点注明档位和必需的判断', 'D')
            elif value[0] != row[3] and primary in (None,d) and not t.get('complexity'):
                err('DIFF-03', DIM[d] + ' 的依据与本轮档位冲突', '重审任务和各参与定档的维度', 'D', actual=value[0] + ' / ' + row[3])
        p = policy(t)
        mode = p.get('mode')
        calls = p.get('calls', [])
        if not isinstance(t.get('tool_policy', {}), dict) or not _admissible_calls(p) or set(p) != {'mode', 'calls'}:
            err('TOOL-15', '调用列表、名称、参数或次数上限格式无效', '逐项核对 tool_policy 和 calls 中的名称、参数对象与次数上限', 'tool_policy')
            continue
        if not isinstance(t.get('rules', {}), dict) or any(
                not isinstance(t.get(k, []), list) or any(not isinstance(v, dict) or not isinstance(v.get('id'), str)
                                                          for v in t.get(k, []))
                for k in ('branches', 'tool_semantics', 'tool_score_groups')):
            err('MAP-02', '配套规则结构无效或缺少编号', '核对 rules、分支、工具语义和评分组')
            continue
        names = [c['name'] for c in calls]
        history[n] = names
        if tool_mismatch(p, pts):
            err('TOOL-01', '工具模式、调用清单和考点不对应', '区分必调、可选、禁调和不适用', 'J')
        invalid = set(names) - set(TOOLS)
        if invalid:
            err('TOOL-02', '模型不可直接调用 ' + '、'.join(sorted(invalid)), '检查拼写，内部灯效通过 render_output 编排')
        if set(names) - set(active):
            err('TOOL-03', '入口未提供所需工具', '核实本批入口能力，缺项不可按模型漏调处理', actual=sorted(set(names) - set(active)))
        if 'web_search' in names and case.get('allow_web_search') is not True:
            err('TOOL-04', '此用例未开启联网', '核实来源并配置 allow_web_search')
        _language_checks(row, names, calls, mode, t.get('rules', {}).get(
            'orderedTools'), t.get('branches', []), last_device, err)
        semantics = t.get('tool_semantics', [])
        _semantic_checks(semantics, calls, names, err)
        from tool_contracts import check_calls
        check_calls(t,calls,err)
        if 'render_output' in names and (len(calls) != 1 or calls[0].get('max_calls', 1) != 1):
            err('TOOL-05', '输出编排与其他调用混用或重复调用', '仅用一次 render_output 编排正文与提示项')
        if cfg.get('schema','v3')=='v3':
            contract_fields(calls,t.get('branches',[]),err)
        known_branches = {br.get('id') for br in t.get('branches', [])}
        located = [(f'tool_semantics[{i}]',s) for i,s in enumerate(semantics)]
        located += [(f'points.{d}[{i}]',point(z)) for d,xs in pts.items() if d!='tools' for i,z in enumerate(xs)]
        entries = [entry for _,entry in located]
        _check_evidence(located + [(f'branches[{i}]',b) for i,b in enumerate(t.get('branches',[]))], history, n, err)
        bad_condition = False
        for spec in calls + entries:
            cond = spec.get('condition')
            if cond is not None and (not isinstance(cond, dict) or set(cond) != {'branch', 'when'} or
                                     not isinstance(cond['branch'], str) or cond['branch'] not in known_branches or
                                     cond['when'] not in ('met', 'conflict')):
                err('BR-04', '条件未指向本轮有效分支', '检查条件编号、触发方式和证据来源', 'condition', actual=cond)
                bad_condition = True
        if bad_condition:
            continue
        slots = normal(t)
        required = {i for i, x in enumerate(calls) if mode == 'required' and not x.get(
            'condition') and not x.get('optional')}
        if (not isinstance(slots, list) or any(type(i) != int or not 0 <= i < len(calls) for i in slots)
            or len(set(slots)) != len(slots) or not required <= set(slots)
            or any(calls[i].get('optional') or mode != 'required' for i in slots)
                or (mode == 'required' and not slots) or (any(c.get('condition') for c in calls) and 'normal' not in t)):
            err('TOOL-06', '基准路径未说明或包含无效、可选请求', '按未展开的预期调用从 0 写 normal，包含每项必要请求')
        elif slots:
            if primary in (None,'tools') and 'tools' not in b and not t.get('complexity') and LEVELS[min(len(slots),3) - 1] != row[3]:
                err('DIFF-03', f'正常路径需要 {len(slots)} 次工具请求，标为{row[3]}', '请提供认知与执行复杂度依据，核对必要操作和业务依赖', 'D')
            branches = {}
            for i in slots:
                c = calls[i].get('condition', {})
                if c and branches.setdefault(c.get('branch'), c.get('when')) != c.get('when'):
                    err('BR-01', '基准路径中同一分支条件相互矛盾', '区分正常路径和替代路径')
            omitted = [i for i, call in enumerate(calls) if i not in slots and call.get('condition')
                       and not call.get('optional') and branches.get(call['condition']['branch']) == call['condition']['when']]
            if omitted:
                err('BR-07', '正常路径漏掉了同一条件下的必调请求', '检查同分支的所有非可选调用', 'normal', actual=omitted)
        elif primary=='tools' or (pts.get('tools') and not pts.get('context_memory') and not pts.get('reply')):
            err('DIFF-02', '工具主考缺少必要调用', '禁调或可选调用需另有可独立定档的适用维度', 'D')
        if mode == 'required' and ZERO.search(row[7]) and not any(c.get('condition') for c in calls):
            err('TOOL-13', '正向要求零调用，策略却无条件必调', '核对禁调范围与实际分支', 'H', 'review')
        for i, c in enumerate(calls):
            if c.get('readback_after'):
                writes = [w for w in calls[:i] if w.get('name') == c['readback_after']]
                if c['name'] != 'get_reminders' or c['readback_after'] not in _WRITES or not writes:
                    err('TOOL-07', '写后复查未指向本轮前序提醒写入', '按实际依赖安排写入与回读', 'tool_policy')
                elif len(writes) == 1 and writes[0].get('condition'):
                    before, after = writes[0]['condition'], c.get('condition')
                    if not after and not c.get('optional') and mode == 'required':
                        err('BR-03', '仅特定分支写入，写后复查却无条件必调', '复核不写入分支，区分写后复查与其他读取')
                    elif after and before['branch'] == after['branch'] and before['when'] != after['when']:
                        err('BR-06', '写后复查与写入要求互斥', '确保触发写后复查时已触发对应写入', 'condition', actual=[before, after])
            if c.get('name') in ('modify_reminder', 'cancel_reminder'):
                bound = set(c.get('arguments', {})) | {f for s in t.get('tool_semantics', [])
                                                       if s.get('tool') == c['name'] and s.get('expected_call', i) == i
                                                       and isinstance(s.get('fields'), list) for f in s['fields'] if isinstance(f, str)}
                if not {'reminder_id', 'expected_revision'} <= bound:
                    err('TOOL-08', '修改或撤销未绑定原提醒及有效版本', '核对 reminder_id、expected_revision 和前序状态')
        if pts.get('tools'):
            tooltext = ' '.join(clean(point(x).get('yes')) for x in pts['tools'])
            declared = tool_names(tooltext)
            if mode == 'required' and declared and not set(names) & declared:
                only_bans = all(re.search(r'(?:不(?:得|可|能)?|禁止|切勿|无需)(?:再|直接|重复)?(?:调(?:用)?|使用)?\s*' + z, tooltext)
                                for z in declared)
                if not only_bans:
                    err('TOOL-12', '工具判据与实际配置完全不符', '核对预期调用与正向条款中的工具名', 'H')
            elif mode == 'required' and declared and set(names) != declared - {
                    name for g in t.get('tool_score_groups', []) if not g.get('reference_only')
                    and isinstance(g.get('forbidden_names'), list)
                    for name in g['forbidden_names'] if isinstance(name, str)}:
                err('TOOL-09', '条款提到的工具与声明有差异', '核对辅助查询、禁止项和替代分支', 'H', 'review')
            if mode == 'forbidden' and not ZERO.search(tooltext):
                err('TOOL-10', '禁调条款未明确禁止范围', '核对是否确实禁止任何调用', 'H', 'review')
        tool_group_checks(t, num, err, schema=cfg.get('schema'))
        turn_checks(case, t, n, row, calls, slots, err)
        from production import consistency
        consistency(case,t,n,row,calls,err)
        if cfg.get('schema') == 'v2' and (t.get('tool_semantics') or t.get('tool_score_groups') or any(c.get('condition') or c.get('readback_after') for c in calls)):
            err('MAP-03', '目标格式无法表示 v3 工具条件', '保留原规则，改用已确认可用的格式')
        refs = t.get('sources', [])
        if not isinstance(refs, list) or not all(isinstance(x, str) for x in refs):
            err('REF-02', '来源引用格式错误', '用 Session-001/T01 形式的数组')
            refs = []
        for ref in refs:
            if ref not in seen:
                err('REF-03', '来源缺失、指向当前轮或未来轮', '按原始编号核对依赖', actual=ref)
        used = {f'Session-{s}/T{v}' for col in row[5:9] for s, v in REF.findall(col)}
        if used - set(refs):
            err('REF-04', '题面或判据中的来源未建立关联', '补入 sources，避免抽样时丢失', actual=sorted(used - set(refs)))
        if pts.get('context_memory') and not t.get('memory'):
            _check_memory(row, cfg, seen, refs, previous, t.get('evidence'), err,pts['context_memory'])
        previous.append((key(row), row[5] + '。' + row[6]))
        for c in calls:
            if c['name'] in _WRITES:
                previous.append((key(row), clean(c['arguments'].get('text'))))
        if t.get('text', '') != row[5] or t.get('reply', '') != row[6]:
            err('SYNC-03', '原话或参考回复含首尾空白或不是文本', '统一工作稿和平台实际输入', 'F:G')
        if 'web_search' in names and (not isinstance(t.get('evidence'), str) or
                                      not reason_valid(t.get('evidence')) or _PLACEHOLDER.fullmatch(clean(t.get('evidence')))):
            err('SRC-01', '检索题未说明来源与适用范围', '记录核验对象、日期和可接受的真实来源或无结果分支', level='pending')
        if not isinstance(t.get('review'), str) or not clean(t.get('review')):
            err('REVIEW-01', '尚未完成语义复核', '核对另一种正确回答和一种容易误过的错答，记录结论', level='pending')
        elif not reason_valid(t['review']) or _PLACEHOLDER.fullmatch(clean(t['review'])):
            err('REVIEW-02', '复核记录只有状态或占位词', '记录可接受的另一种答法及容易漏判的错答', 'review', 'pending', t['review'])
        seen[key(row)] = row
