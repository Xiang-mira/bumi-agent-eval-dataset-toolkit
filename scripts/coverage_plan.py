"""Plan dialogue structure separately from scheduling and from memory scoring."""
from collections import Counter
import ability_mix
import session_plan
from dataset_io import CTX, DIM, SCENES, PARENT, TOOLS

ACTION = PARENT['设备管理']


def task_quotas(total, quotas, tasks):
    """Compile only explicitly selected task families. No capabilities are added."""
    if tasks is None:
        return quotas
    if not isinstance(quotas, (dict,type(None))) or quotas and 'tasks' in quotas:
        raise ValueError('任务清单与显式 tasks 配额请二选一')
    if not tasks or len(tasks)!=len(set(tasks)) or not set(tasks)<=set(PARENT):
        raise ValueError('二级任务清单必须非空、已知且无重复')
    active = {s:[t for t in tasks if PARENT[t]==s] for s in SCENES if any(PARENT[t]==s for t in tasks)}
    q = dict(quotas or {})
    if 'scenes' not in q:
        if len(tasks)>total:
            raise ValueError('总轮数不足以覆盖所选二级任务')
        # Balance scene counts, keeping every requested task represented.
        sizes = {s:len(items) for s,items in active.items()}
        for _ in range(total-len(tasks)):
            sizes[min(sizes,key=sizes.get)]+=1
        q['scenes']=sizes
    sizes = q['scenes']
    if isinstance(sizes,dict):
        sizes = {k:(v[0] if isinstance(v,list) and len(v)==2 and type(v[0]) is int
                    and type(v[1]) is int and v[0]==v[1] else v) for k,v in sizes.items()}
        q['scenes'] = sizes
    if (not isinstance(sizes,dict) or any(type(v) is not int or v<0 for v in sizes.values())
            or sum(sizes.values())!=total or {s for s,v in sizes.items() if v}!=set(active)):
        raise ValueError('任务清单需与覆盖本批总轮数的非零精确场景配额一致')
    counts = {}
    for scene,items in active.items():
        n, left = divmod(sizes[scene],len(items))
        if not n:
            raise ValueError(f'{scene} 轮数不足，不能覆盖指定二级任务')
        counts.update({t:n+int(i<left) for i,t in enumerate(items)})
    q['tasks']=counts
    return q


def validate_parts(parts):
    for i,p in enumerate(parts,1):
        sizes = p.get('session_lengths')
        if 'session_lengths' in p and (not isinstance(sizes,list) or not sizes or
                any(type(n) is not int or n<1 for n in sizes) or sum(sizes)!=p['turns']):
            raise ValueError(f'第{i}组 session_lengths 须为按会话顺序的正整数列表，合计等于本组轮数')
        if 'quality' in p and (p['quality']!='integrated' or not sizes):
            raise ValueError(f'第{i}组 quality 仅支持 integrated 且须指定 session_lengths')
        if ('features' in p and (not isinstance(p['features'],list)
                or any(not isinstance(k,str) or not k.strip() for k in p['features'])
                or len(set(p['features']))!=len(p['features']))):
            raise ValueError('功能提示须为不重复的标识数组')
        if 'unavailable' in p and (i!=1 or not isinstance(p['unavailable'],list) or
                not all(isinstance(k,str) for k in p['unavailable']) or
                len(set(p['unavailable']))!=len(p['unavailable'])):
            raise ValueError('不可用功能只随首组保存一份清单')
        if 'challenge_hint' in p and (type(p['challenge_hint']) is not int or not 0<=p['challenge_hint']<=p['turns']):
            raise ValueError('高难建议须为组内轮数范围内的整数')
        session_plan.validate(p)
        ability_mix.validate(p)
        if 'coverage' not in p:
            continue
        cov = p['coverage']
        if not sizes or not isinstance(cov,dict) or set(cov)!={'memory_min','multi_min'}:
            raise ValueError(f'第{i}组 coverage 需有 session_lengths、记忆分场景下限和多维轮数下限')
        memory, multi = cov['memory_min'],cov['multi_min']
        if (not isinstance(memory,dict) or set(memory)-set(SCENES) or
                any(type(v) is not int or v<0 for v in memory.values()) or
                sum(memory.values())>p['turns'] or type(multi) is not int or not 0<=multi<=p['turns']):
            raise ValueError(f'第{i}组 coverage 的场景或轮数下限无效')
    return parts


def check_design(plans, part, quotas):
    """Do not lock a layout that can only be repaired by changing the design."""
    if 'session_lengths' not in part:
        return
    session_plan.align(part,plans)
    offset = 0
    for size in part['session_lengths']:
        rows = plans[offset:offset+size]
        outline = part.get('outline',[])[offset:offset+size]
        memory = [bool(outline and outline[i]['link']=='memory') for i,_ in enumerate(rows)]
        strict = part.get('quality')=='integrated'
        if size>1 and (strict or 'coverage' in part):
            linked = False
            for slot,entry in enumerate(rows,offset+1):
                if strict and slot>offset+1 and 'continues' not in entry and not memory[slot-offset-1]:
                    raise ValueError(f'第{slot}轮需用 continues 标明真实承接，不能拼接独立题')
                if 'continues' in entry:
                    origin=entry['continues']
                    if type(origin) is not int or not 1 <= origin < slot-offset:
                        raise ValueError(f'第{slot}轮 continues 须指向本会话内更早的轮号（从 1 起）')
                    if (part.get('outline') and part['outline'][slot-1]['link']=='distant'
                            and slot-offset-origin<3):
                        raise ValueError(f'第{slot}轮需要依赖至少三轮前的条件，近两轮不能重新给齐')
                    linked = True
            if not linked and not any(memory):
                raise ValueError(f'第{offset+1}至{offset+size}轮普通会话需要真实推进，至少一轮用 continues 标出承接来源')
        elif any('continues' in r for r in rows):
            raise ValueError('continues 只用于有覆盖要求的普通多轮会话，记忆来源用 sources')
        offset += size


def issues(part, cases, index):
    """Check actual scored dimensions, never the author's declared coverage."""
    errors = session_plan.submitted(part,cases,index)
    errors.extend(ability_mix.issues(part,cases,index))
    if 'session_lengths' in part:
        sizes = [len(c['turns']) for c in cases]
        if sizes != part['session_lengths']:
            errors.append(f"第{index}组会话长度应为 {part['session_lengths']}，实际 {sizes}")
    if part.get('quality')=='integrated':
        from question_signals import leak_reason, action_gap, identity_gap
        from delivery_signals import delivery_gap
        for case in cases:
            for n,t in enumerate(case['turns'],1):
                reason = leak_reason(t) or action_gap(t, previous=case['turns'][:n-1]) or delivery_gap(t) or identity_gap(t)
                if reason:
                    errors.append(f"第{index}组 {case.get('sample_id','?')}/T{n:02d} {reason}")
        # A group with >=2 ordinary scenes can easily split into unrelated
        # single-domain sessions. At least one real transition must survive.
        scene_counts = part.get('quotas',{}).get('scenes',{})
        scenes = {s for s,v in scene_counts.items() if type(v) is int and v>0}
        possible = not part.get('outline') or bool(session_plan.preview([part])['mixed_dialogues'])
        if (possible and len(scenes)>=2 and sum(scene_counts[s] for s in scenes)==part['turns']
                and max(part['session_lengths'])>=2 and not any(
                    len({PARENT[t['task']] for t in c['turns']})>=2 for c in cases)):
            errors.append(f'第{index}组至少一个普通会话要围绕同一事件跨场景推进')
    if 'coverage' in part:
        memory = Counter()
        multi = 0
        for case in cases:
            for t in case['turns']:
                scene = PARENT[t['task']]
                active = {d for d in DIM if t['points'].get(d)}
                memory[scene] += int('context_memory' in active)
                multi += int(len(active)>=2)
        cov = part['coverage']
        for scene, floor in cov['memory_min'].items():
            if memory[scene]<floor:
                errors.append(f'第{index}组{scene}记忆考点实际 {memory[scene]} 轮，至少 {floor} 轮')
        if multi<cov['multi_min']:
            errors.append(f"第{index}组多维轮实际 {multi} 轮，至少 {cov['multi_min']} 轮")
    return errors


def _feature_budget(parts, features, environment):
    """Offer a non-binding estimate; composite tasks may share a turn."""
    if not features:
        return {}
    from dataset_insights import DECLARED, MANDATORY
    requested = set(features)
    groups = {}
    for name in sorted(requested):
        base, sep, _ = name.partition('.')
        if sep and base in TOOLS:
            groups.setdefault(base,[]).append(name)
    # A valid subfeature already exercises its tool. Never budget its parent
    # twice. Multiple subfeatures may or may not fit a real user instruction.
    main = len(requested-set(groups))
    extra = 0
    if environment.get('coverage_targets',{}).get('full'):
        tools = requested.intersection(TOOLS)
        obligatory = tools.intersection(MANDATORY)
        categories = {DECLARED[k]['category'] for k in tools}
        covered = {DECLARED[k]['category'] for k in obligatory}
        extra = len(obligatory)+len(categories-covered)
    pending = ['web_search'] if 'web_search' in requested and 'web_search' not in environment.get('tools',[]) else []
    turns = sum(p['turns'] for p in parts)
    suggestion = max(0,main+extra-turns)
    return dict(main_targets=main, comparison_targets=extra, available_turns=turns,
                suggested_extra_turns=suggestion, same_tool=groups,
                declared_tools=environment.get('tools'), permission_pending=pending,
                note=(f'按一轮一个主目标估计，含 {main} 个正向目标和 {extra} 个对照目标，'
                      f'建议补充 {suggestion} 轮。子功能已计其工具，同一轮可按业务需要组合或拆分。'
                      '仅供规划，工具权限以已确认的声明和当轮授权为准。'
                      + ('建批前需确认 web_search 联网权限并明确声明工具范围。' if pending else '')))


def preview(parts, quotas=None, *, environment=None):
    """Report only verifiable minima. Do not infer unspecified session counts."""
    sizes = [n for p in parts for n in p.get('session_lengths', [])]
    memory = Counter()
    for part in parts:
        memory.update(part.get('coverage',{}).get('memory_min',{}))
    fixed = sum(sizes)
    high_min = 0
    for p in parts:
        q=p.get('quotas') or {}
        d=q.get('difficulty') if isinstance(q,dict) else None
        if isinstance(d,dict):
            v=d.get('高')
            lower=v[0] if isinstance(v,list) and v else v
            if type(lower) is int:
                high_min+=lower
    if isinstance(quotas,dict) and isinstance(quotas.get('difficulty'),dict):
        v=quotas['difficulty'].get('高',0)
        high_min=max(high_min, v if type(v) is int else v[0])
    features = [k for p in parts for k in p.get('features',[])]
    return dict(**session_plan.preview(parts), **ability_mix.preview(parts),
                high_min=high_min, integrated_groups=sum(p.get('quality')=='integrated' for p in parts),
                planned_turns=fixed, flexible_turns=sum(p['turns'] for p in parts)-fixed,
                sessions=len(sizes), session_lengths={str(k):v for k,v in sorted(Counter(sizes).items())},
                followups=fixed-len(sizes), memory_min=dict(memory),
                features=features, unavailable=(environment or {}).get('coverage_targets',{}).get('unavailable',[]),
                feature_budget=_feature_budget(parts,features,environment or {}),
                multi_min=sum(p.get('coverage',{}).get('multi_min',0) for p in parts))


def check_submission(part, draft, design, index, request=''):
    """A missing ability or disconnected layout needs a new design, not more labels."""
    cases = draft.get('cases') if isinstance(draft,dict) else None
    if (not isinstance(cases,list) or any(not isinstance(c,dict) or
            not isinstance(c.get('turns'),list) for c in cases)):
        raise ValueError('需要逐会话的题稿以核对考点分布')
    turns = [t for c in cases for t in c['turns']]
    if (len(turns)!=len(design) or any(not isinstance(t,dict) or
            t.get('task')!=entry['task'] or not isinstance(t.get('points'), dict)
            for t,entry in zip(turns,design))):
        raise ValueError('按 slot 顺序逐轮对齐设计任务与题稿并给出真实答分点')
    errors = issues(part, cases, index)
    if part.get('quality')=='integrated':
        from fast_checks import derived_tier
        import language_checks
        try:
            language_checks.verify(cases,design,request+' '+part.get('request',''))
        except ValueError as exc:
            errors.append(str(exc))
        tiers = Counter(derived_tier(t) or t.get('difficulty') for t in turns)
        for label,target in part.get('quotas',{}).get('difficulty',{}).items():
            a,b=(target,target) if type(target) is int else target
            if not a<=tiers[label]<=b:
                errors.append(f'{label}难度实际 {tiers[label]} 轮，需要 {a} 至 {b} 轮。先设计真实判断，再核对主考依据')
    if errors:
        raise ValueError('。'.join(error.rstrip('。') for error in errors) + '。重设实际决策和独立交付，禁止只补标签。')


_FOCUS = ('纠正误解、区分相似对象或信息来源', '切换角色或受众、改变表达目的',
          '比较方案、区分目标与手段', '澄清范围、识别授权撤回',
          '识别改口后的最终需求、先听后建议', '区分长期规则与临时安排',
          '将复合请求拆成条件与独立事项', '核对新旧事实与例外的生效时间')


def planning_aid(part):
    """Enumerate valid *local* references before A writes. Never infer history from output."""
    rows=[]
    for i,n in enumerate(part['session_lengths'],1):
        for turn in range(1,n+1):
            kind=part['outline'][len(rows)]['link'] if part.get('outline') else None
            end=1 if kind=='memory' else turn-2 if kind=='distant' else turn
            rows.append(dict(slot=len(rows)+1,session=i,turn=turn,allowed_continues=list(range(1,end))))
    goals=[]
    for scene, floor in part.get('coverage',{}).get('memory_min',{}).items():
        count=part.get('quotas',{}).get('scenes',{}).get(scene)
        if type(count) is int:
            goals.append(f'{scene}共{count}轮，其中至少{floor}轮必须有独立的上下文与记忆考点。')
    for row,slot in zip(rows,part.get('outline',[])):
        for key in ('context','speaker','memory_source'):
            if key in slot:
                row[key]=slot[key]
    session_plan.guide_layout(part, rows)
    return dict(layout=rows,decisions=goals)


def guidance(data):
    part = data.get('part', {})
    prompt = (' 不让用户说出测试接口、模拟环境或判题步骤。保留真实限制，但不替被测方指定应追问、'
              '走哪个接口等解法。按可观察的交付、记忆取用和工具请求分别立项，允许单维。')
    prompt += (' 按实际交付选任务。复述已给通知不算实时查询，朗读模拟台词不等于控制会话。'
               '回答可省略不影响目标的背景。分别核对能独立答错的人物分工或条件，'
               '漏掉内容只在其负责维度归责一次。声明范围内优先满足委托的正常和异常操作分布。'
               '短期事实尽量直接保留原话。若需概括，用 aliases 留下同一事实的完整原句。')
    if part.get('features'):
        prompt += (' 本组 part.features 作为功能覆盖目标。每项须有实际判据，正常与禁调、异常或权限边界分开。'
                   '未获授权或缺少能力声明时明确缺口，不能仅在题面提及或把产品标识当作工具枚举。'
                   '按用户主要目的选场景。家居和动作标签须对应具体对象与可区分的行为。禁报某状态不能抵扣该状态的正向目标。')
    if data.get('environment',{}).get('coverage_targets',{}).get('unavailable'):
        prompt += ' coverage_targets.unavailable 是程序按部署声明冻结的未开放取值，不得自行修改或作为必做动作。'
    if 'session_lengths' not in part:
        return prompt
    prompt += (' 严格按 part.session_lengths 顺序组织 cases，每项是一个完整会话的轮数。'
               '普通会话沿同一事件推进，用追问、纠正、变更限制或切换角度改变后续任务。'
               '不得拼接无关题，不依赖参考答复、不把普通追问算成记忆。记忆按真实业务自然穿插。')
    if part.get('quality')=='integrated':
        if part.get('outline'):
            prompt += session_plan.GUIDE
        prompt += ability_mix.guidance(part, data.get("quotas"))
        prompt += (' 按 planning_aid.layout 的 slot、会话号和轮号设计。continues 只能从对应的 allowed_continues 选，'
                   '绝不能填组内总序号。动笔前检查 decisions 和记忆间隔。'
                   '每个普通任务的 T02 及以后各轮都要在 blueprint 写 continues=本会话内更早的轮号'
                   '（整数，每个会话从1起），evidence 写出承接了什么以及改变了何种判断。T01 和 link=memory 可以省略 continues。'
                   '当排定的场景顺序允许时，至少一个多轮会话沿同一事件切换场景。'
                   '按 part.quotas.difficulty 逐档满足配额，显式配额优先。'
                   '高难先选能区分正确推理和捷径的输入。分别代入原规则与例外，若两者结论相同就换边界值。'
                   'basis 写清冲突取舍，不能把明确列出的撤回事项原样确认就算高难。'
                   '不能靠字数或多调工具升档。不要将用户未指定的表达顺序或示例本身作为必要条件。'
                   '各轮用户话语可由已知前文独立确定，不猜前轮的示例数值。改口时明确被撤销的目标。'
                   '除自然转场外逐轮做删除前文测试。若去掉引用轮，仍能同样完成本轮，则在前轮自然给出本轮需要的对象、'
                   '门槛或规则，本轮不重复给全。只说“开场有了”“对了”不算承接。'
                   '从拟写的正负判据反查题面：可用、举例、建议都不是必选。指定每项都要时在用户原话中明示。'
                   '只引入真正要考的限制。对每项必答、对象、受众、篇幅、执行时点各试一个违反条件的答案，'
                   '只能漏掉这一项的答案也必须被判出；“只写”还要排除多写。自然简短要求不机械数标点。'
                   '逐条覆盖只给、禁用、材料范围、数量、先后与撤回。先后确有依赖才验顺序，反例检查倒序是否会误过。'
                   '只陪伴或只告知时，负向排除长篇转题、继续被撤回的任务或声称额外代办。'
                   '完成题稿后反查 blueprint 与题面中每项次序和数量。多个候选需联合筛选时，单一限制不能直接排除全部干扰项。'
                   '多维先构造两种能分别判错的行为。只改变回复时工具判断保持不变，'
                   '不能用同一次漏答在两维扣分。范围终点与恢复时间描述同一失误时合成一项。'
                   '跨任务时不要顺带发出新指令；确需撤回写入时按真实授权核对当轮工具记录，不能只查口头回应。')
        q=part.get('quotas') or data.get('quotas') or {}
        def permitted(axis, name):
            v=q.get(axis,{}).get(name,1)
            return (v[-1] if isinstance(v,list) else v)>0
        if permitted('scenes','玩乐与互动') and permitted('tasks','语言娱乐'):
            from language_checks import guidance as chain_guide
            prompt+=chain_guide(data.get('group',1))
        if permitted('scenes',ACTION):
            prompt+=(' 办事轮可承接前文明确的达标门槛、待办对象或目标设置。答案只能按本轮真实回执，不能借前文示范值。'
                     '当前清单不能证明全部历史。只考现存记录时问当前是否有，避免“有没有设过”。'
                     '确需确认零调用时要配套检查当轮工具日志；未要求排斥相关辅助读取时，不能一概禁止其他工具。'
                     '提醒先澄清且不可写入时，同时用工具策略和 points.tools 评越权写入，不得仅看追问回复。有合法只读路径时保留。')
            if any('operation_option' in a for a in data.get('planning_aid',{}).get('layout',[])):
                prompt+=(' operation_option 是备选方向，遵守原委托、权限和场景约束。若适合考操作，优先覆盖不同读写路径。'
                         '仅在委托允许且用户原话明确授权、条件充分时才设计写入，核对真实回执，保留失败与缺证分支。'
                         '只读、条件不足或与任务冲突时舍弃该建议。')
            tools=data.get('environment',{}).get('tools',[])
            if 'create_reminder' in tools and permitted('tasks','提醒管理'):
                prompt+=(' 创建提醒时在 create_reminder.arguments 使用 "request_id":{"$dynamic":true}，'
                         '工具正项只核本次 request_id 是 1 至 128 字符的非空文本。负项只判缺失、空或格式非法。'
                         '不核与示范号相同、跨历史唯一或复用，单次记录无从证明。另填 text（实际事项）、'
                         'timezone_name（整批时区）和 delay_seconds 或 due_at。相对时长换算为秒。'
                         '若澄清不需要且未获准调用任何工具，在设计里说明原因，策略用 forbidden 和空 calls，'
                         '不能在题面提示先追问或禁用工具。显式可选查询也必须在正项写获准的工具英文名与限制。'
                         '给出相对时长时让数值和基准可唯一确定，不凭空另选时长。')
        if permitted('dimensions',DIM['context_memory']):
            prompt+=(' 回查需要独立证据，不能只写在 blueprint。不同事实分别绑定 owner、fact 和最新 source。'
                     '普通任务随时可引入记忆，题面只点出属性，避免泄露答案。both 仅指同时使用跨会话记忆和可见前文。')
    elif 'coverage' in part:
        prompt += (' 普通多轮会话至少一个后续轮在 blueprint 写 continues=本会话更早轮号（从1起），'
                   'evidence 写明处理变化。记忆回查另标来源。')
    if 'coverage' in part:
        focus = _FOCUS[(data.get('group',1)-1)%len(_FOCUS)]
        prompt += (' part.coverage.memory_min 是各场景的记忆考察最低轮数，multi_min 是全组'
                   '同时评至少两维的最低轮数。先设计能独立判错的决策和交付，再为其写相应 points。'
                   '可只评记忆或工具，另有独立交付才评回复。允许范围内轮换二级任务及难度，不强行加工具。'
                   + ('' if 'outline' in part else f'与委托相容时本组可侧重{focus}，避免换物复用同一解法。'))
    return prompt
