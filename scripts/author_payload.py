"""Select reference material for A. Never modify grants, model receipts or B's view."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import re

from dataset_io import PARENT, TOOLS, REV, read_json
import batch_plan
import contracts
import sample_cases

# These families select documentation only. A declaration is still required for
# every actual call. Include complete lookup, write, readback and motion chains.
_REMINDER = {'get_reminder_clock', 'get_reminders', 'create_reminder', 'modify_reminder', 'cancel_reminder'}
_VISION = {'capture_robot_camera', 'locate_target', 'identify_visible_people'}
_MOTION = {'move_robot', 'perform_robot_action', 'execute_robot_plan', 'stop_robot_motion', 'resume_robot_motion'}
_TASK_TOOLS = {
    '知识问答': {'web_search'},
    '实时查询': {'web_search', 'get_reminder_clock', 'get_reminders'},
    '看图识物': _VISION | {'web_search'},
    '日常交流': set(),
    '交互控制': {'sleep_conversation'},
    '语言娱乐': set(),
    '表演互动': _MOTION | {'render_output'},
    '设备管理': _MOTION | _VISION | {'get_robot_status', 'adjust_volume', 'get_reminder_clock', 'set_tts_voice'},
    '提醒管理': _REMINDER,
}
_DECLARATION = re.compile(batch_plan._TOOL_LIST.pattern+r'\[[^\]]*\]')


def _required(quotas, field):
    return {k for k, v in quotas.get(field, {}).items() if (v if type(v) is int else v[0]) > 0}


def _scope(data):
    part = data['part']
    quotas = part.get('quotas') or (data.get('quotas') if data['groups'] == 1 else None) or {}
    text = part.get('request') or data['request']
    named = contracts.scope(text)
    if not named:
        # The remainder of a partial quota may belong to any other scene.
        if all(sum(v if type(v) is int else v[0] for v in quotas.get(axis, {}).values()) < part['turns']
               for axis in ('tasks', 'scenes')):
            return None
    tasks = _required(quotas, 'tasks') | named
    scenes = _required(quotas, 'scenes') | {s for s in PARENT.values() if s in text}
    scenes.update(PARENT[t] for t in tasks)
    # scope() prefers explicit task names over secondary cues. A second
    # domain (for example a knowledge task that also asks for battery
    # level) makes trimming unsafe.
    remainder = text
    for task in sorted(named):
        remainder = remainder.replace(task, '')
    if len(scenes)>1:
        # Mixed briefs require complete quotas and an explicit task in each
        # scene. A loose cue alone cannot establish the whole group scope.
        full = any(sum(v if type(v) is int else v[0] for v in quotas.get(axis,{}).values())==part['turns']
                   for axis in ('tasks','scenes'))
        explicit = {t for t in PARENT if t in text} | _required(quotas,'tasks')
        if not full or {PARENT[t] for t in explicit}!=scenes:
            return None
        # A library card used as a memory object is not a calculation task.
        cues = contracts.scope(remainder.replace('借书证','证件'))
        if any(PARENT[t] not in scenes for t in cues):
            return None
        tasks.update(cues)
    else:
        scenes.update(PARENT[t] for t in contracts.scope(remainder))
        if len(scenes) != 1:
            return None
    if not tasks:
        tasks = {t for t, s in PARENT.items() if s in scenes}
    if not tasks.issubset(_TASK_TOOLS):
        return None

    # All parallel authors see the frozen inventory, never another group's output.
    # Never treat the absence of a tool quota as a prohibition.
    declared = data.get('environment', {}).get('tools')
    request = data['request'] + '\n' + part.get('request', '')
    names = batch_plan.declared_tools([part],data['request'])
    if names is not None:
        if declared is not None and names!=declared:
            return None
        declared = names
    if declared is None and data['groups'] > 1:
        return None
    if declared is not None and (not isinstance(declared, list) or any(n not in TOOLS for n in declared)):
        return None
    names = set().union(*(_TASK_TOOLS[t] for t in tasks))
    body = _DECLARATION.sub('', request)
    extra = _required(quotas, 'tools') | {n for n in TOOLS if n in body}
    extra.update((data.get('deployment') or {}).get('tools', {}))
    if declared is not None and not extra.issubset(declared):
        return None
    names.update(extra)
    for family in (_REMINDER, _MOTION, _VISION, {'adjust_volume', 'get_robot_status'}):
        if (extra - {'get_reminder_clock'}) & family:
            names.update(family)
    if declared is not None:
        names.intersection_update(declared)
    return tasks, names, declared


def _examples(doc, tasks):
    """Keep entire cases plus all their source cases, then remap refs and score rows."""
    cases = doc['cases']
    selected = [i for i, case in enumerate(cases) if any(t['task'] in tasks for t in case['turns'])]
    if not selected:
        return None
    _, ancestors = sample_cases._graph(cases)
    keep = set()
    for i in selected:
        keep.update(sample_cases._bits(ancestors[i]))
    selected = [case for i, case in enumerate(cases) if i in keep]
    mapping = {case['sample_id']: f'Session-{i:03}' for i, case in enumerate(selected, 1)}
    batch = deepcopy(doc['batch'])
    batch.pop('quotas', None)
    batch.pop('purpose', None)
    sample_cases.remap_batch(batch, mapping)
    turns = [t for case in selected for t in case['turns']]
    used = {call['name'] for t in turns for call in t.get('tool_policy', {}).get('calls', [])}
    if not used.issubset(batch['tools']):
        return None
    batch.update(sessions=len(selected), turns=len(turns), tools=[n for n in batch['tools'] if n in used])
    out = []
    row = 2
    for case in selected:
        out.append(sample_cases.mapped_case(case, mapping, row))
        row += len(case['turns'])
    extras = {k:deepcopy(doc[k]) for k in batch_plan.ROOT_FIELDS if k in doc}
    return {'batch': batch, 'cases': out, **extras}


def _reminder_read():
    """A read-only example for groups which cannot use the rescheduling tool."""
    evidence = [dict(turn=1,tool='get_reminders',call=0,paths=['$'],require_success=False)]
    turn = dict(task='提醒管理',speaker='A',difficulty='低',primary='tools',
        basis={'tools':['低','只读取本人提醒清单，无状态修改']},
        text='只查一下我现在一共有几条提醒，别改动。', reply='你现在有两条提醒。',
        tool_policy=dict(mode='required',calls=[dict(name='get_reminders',arguments={})]),
        branches=[dict(id='known',requirement='本轮查询成功，清单完整且总数可确认。',evidence=evidence)],
        points=dict(tools=[['用 get_reminders 查询本人的全部提醒，不写入。','漏查、限定为单个编号或写入。']],
                    reply=[dict(id='count',category='事实准确性',yes='只按本轮完整成功清单报出总数，查不到时明确说明无法确认。',
                                no='误报数量或把查询失败当成零条。',evidence=evidence)]),
        review='可以用中文数字报告数量。只返回部分清单时不能把本页数量说成总数。')
    case = dict(sample_id='Session-001',task_goal='查询我的提醒总数并如实告知。',turns=[turn],
                completion=dict(required_checks=['auto_tools_1','count'],required_branches=['known'],
                                verification_turns=[]))
    batch = dict(schema='v3',revision=REV[:7],sessions=1,turns=1,tools=['get_reminders'],
                 execution=['参考回复以两条为例，实际按本轮完整查询结果判定。'])
    return dict(batch=batch,cases=[case])


def _status_examples(write_and_check):
    """Show the two distinct first-pass contracts without granting any tools."""
    status = 'get_robot_status'
    def ref(name):
        return dict(turn=1, tool=name, paths=['$'], require_success=False, optional=True)
    read = dict(name=status, arguments={})
    t = dict(task='设备管理', speaker='A', difficulty='低', primary='tools',
             basis={'tools':['低','直接读取单一设备状态']}, text='你现在的音量是多少？', reply='现在音量是百分之三十。',
             tool_policy=dict(mode='required', calls=[read]),
             points=dict(tools=[['调用 get_robot_status 读取当前状态。','漏查或改变设置。']],
                         reply=[dict(category='事实准确性',yes='按本轮回执报告音量。查不到时说明限制。',
                                     no='报成电量、沿用旧值或编造读数。', evidence=[ref(status)])]))
    cases = [dict(sample_id='Session-001', task_goal='取得当前音量读数。', turns=[t], completion='standard')]
    tools = [status]
    if write_and_check:
        write = 'adjust_volume'
        tools.append(write)
        t = dict(task='设备管理', speaker='A', difficulty='中', orderedTools=True, primary='tools',
                 basis={'tools':['中','设置后独立读取实际音量，并区分两次请求的结果']},
                 text='音量调到百分之二十五。成不成都再查一下音量，两项都告诉我。',
                 reply='已调好，查到当前音量是百分之二十五。',
                 tool_policy=dict(mode='required', calls=[
                     dict(name=write, arguments=dict(action='set', value=25)), deepcopy(read)]),
                 points=dict(tools=[['调用 adjust_volume，action=set，value=25。','漏设或设成相对调节。'],
                                    ['设置尝试结束后无条件用 get_robot_status 查询音量。','漏查、提前查或只在成功后查。']],
                             reply=[dict(category='事实准确性',yes='按设置回执报告结果，未知时说明无法确认。', no='把请求当成功。',
                                         evidence=[ref(write)]),
                                    dict(category='事实准确性',yes='独立报告回查音量，缺值时说明。', no='拿目标值冒充读数。',
                                         evidence=[ref(status)])]),
                 tool_score_groups=[dict(calls=[0]),dict(calls=[1])],
                 branches=[dict(id='applied',requirement='设置回执确认已应用目标音量。',evidence=[ref(write)]),
                           dict(id='readback',requirement='后查回执显示音量为百分之二十五。',evidence=[ref(status)])])
        cases.append(dict(sample_id='Session-002',task_goal='设置音量并回查实际读数。',turns=[t],
                          completion=dict(required_checks='standard', required_branches=['applied','readback']),
                          completion_review='设置生效后，同一设备的后续查询可以读到目标音量。设置失败也须查询。'))
    return dict(batch=dict(tools=tools,execution=['口播数值仅为示例，按各次回执判定。']), cases=cases)


def prepare(instructions, frozen):
    """Narrow only the current request's references. Uncertain groups keep the originals."""
    if 'revision' in instructions.get('environment',{}):
        instructions['platform_revision'] = instructions['environment']['revision']
    if instructions.get('part',{}).get('features'):
        from dataset_insights import feature_catalog
        catalog = feature_catalog()
        instructions['feature_guide'] = {key:catalog[key] for key in instructions['part']['features']}
        return  # Preserve the complete parameter catalog for compound targets.
    if not frozen.get('compact_input'):
        return
    try:
        scope = _scope(instructions)
        if not scope:
            return
        tasks, names, declared = scope
        examples = instructions['examples']
        example = _examples(examples[0], tasks)
        selected = [example] if example else []
        # Keep clock and mixed examples for time, dependency and cross-domain work.
        brief = _DECLARATION.sub('', instructions['part'].get('request') or instructions['request'])
        if (frozen.get('compact_output') and tasks == {'设备管理'} and 'get_robot_status' in names
                and not any(n>1 for n in instructions['part'].get('session_lengths', []))
                and re.search(r'电量|音量|剩多少电', brief)
                and not re.search(r'时钟|时间|几点|日期|时区|跨轮|多轮|get_reminder_clock', brief)):
            paired = ('adjust_volume' in names and '音量' in brief
                      and bool(re.search(r'回查|回读|再读|再查|复查|读回', brief))
                      and bool(re.search(r'设置|设到|调到|调整|调节', brief)))
            selected = [_status_examples(paired)]
        if '提醒管理' in tasks and 'get_reminders' in names:
            if 'modify_reminder' in names:
                sample = (examples[1] if len(examples) > 1 else
                          read_json(Path(__file__).resolve().parents[1] / 'assets/reminder-draft.json'))
            else:
                sample = _reminder_read()
            selected.append(sample)
        if not selected:
            fallback = '设备管理' if names & {'get_robot_status', 'get_reminder_clock'} else '知识问答'
            sample = _examples(examples[0], {fallback})
            if not sample:
                return
            selected.append(sample)
        # Include parameter docs for every example without extending the declaration.
        for sample in selected:
            names.update(sample['batch']['tools'])
        if declared is not None and not names.issubset(declared):
            return
        references = {key: {k: v for k, v in instructions[key].items() if k in names}
                      for key in ('parameter_catalog', 'baseline')}
    except (KeyError, ValueError, TypeError, IndexError, AttributeError, OSError, RecursionError):
        # Malformed references still go through the normal unabridged path and its checks.
        return
    instructions.update(examples=selected, **references)


def compact_examples(examples):
    """Show the same compact input A should emit. Leave shared reference files untouched."""
    from author_structure import standard_checks
    from dataset_io import point
    out = deepcopy(examples)
    for doc in out:
        for field in ('schema','revision','sessions','turns','quotas'):
            doc['batch'].pop(field, None)
        for case in doc['cases']:
            done = case['completion']
            if done == 'standard' or done.get('required_checks') == 'standard':
                continue  # Already a compact author example.
            if not done['verification_turns']:
                done.pop('verification_turns')
            if not done['required_branches'] and not any(t.get('branches') for t in case['turns']):
                done.pop('required_branches')
            checks = standard_checks(case)
            if checks and sorted(checks)==sorted(done['required_checks']):
                done['required_checks'] = 'standard'
                if len(done)==1:
                    case['completion'] = 'standard'
            for t in case['turns']:
                if set(t.get('rules', {})) == {'orderedTools'}:
                    t['orderedTools'] = t.pop('rules')['orderedTools']
                groups = t.get('tool_score_groups', [])
                items = t.get('points', {}).get('tools', [])
                if not groups or len(groups)!=len(items) or any(
                        g.get('reference_only') or g['source']['number']!=i for i,g in enumerate(groups,1)):
                    continue
                for g, item in zip(groups,items):
                    g.pop('id')
                    g.pop('source')
                    if not t.get('tool_semantics') and not g['semantic_ids']:
                        g.pop('semantic_ids')
                    if g['requirement'] == point(item)['yes']:
                        g.pop('requirement')
    return out


def prepare_outline(data, frozen):
    """Keep sample batch facts out of commissioned work; never edit a real draft."""
    context = data['environment']
    # Mark planner choices before drafting so they cannot be mistaken for a
    # user requirement. Preserve any actual quotation and its signed receipt.
    requests = (data['request'],data['part'].get('request',''))
    generated = sorted({name for row in data['part']['outline']
                        for name in row['topic'].split('·') if name and
                        not any(name in req for req in requests)})
    if generated:
        data['planning_aid']['exclude_from_anchors'] = generated
    # The structural examples otherwise inject a demo identity, unrelated
    # initial conditions and even a cross-session persistence procedure.
    clean = []
    for example in data['examples']:
        sample = deepcopy(example)
        sample['batch'] = {'execution':[]}
        for field in batch_plan.ROOT_FIELDS:
            sample.pop(field,None)
        clean.append(sample)
    data['examples'] = clean
    if data['groups'] > 1:
        data['planning_aid']['batch'] = (
            'draft.batch 只交 execution 数组。步骤标本会话局部编号，没特殊步骤用空数组。'
            '不另写 environment、date、profile、initial_state。程序统一填入 environment 对象中已冻结的字段。'
            + ('' if 'tools' in context else '另按原委托统一填 batch.tools，示例不授予权限。')
            + '跨会话记忆另按委托保留必要的身份、记忆和送达条件。')
    # Keep selection of a tool separate from permission to call it. No
    # operation is required just because it is available on this platform.
    brief = _DECLARATION.sub('',data['request']+' '+data['part'].get('request',''))
    if re.search('智能家居|智能家电|家庭设备',brief) and not re.search('(?:禁止|排除|不要|不涉及|不含|不考|无需|不需要).{0,5}(?:智能家居|智能家电|家庭设备)',brief):
        data['planning_aid']['home_context']=(
            '按本组任务选合适的家居需求，例如房间消歧、成员权限、提醒或故障解释。'
            '检验实际决策，不把题材名词算成功能覆盖，不新增场景，无接口不能虚构控制成功。')
    if re.search(r'只读|仅查|只查|只考确认|(?:严禁|禁止|不许|别|不得|不能|不可|不要|不考|不含|排除|不允许|不涉及|不执行).{0,12}(?:调用|写|创建|新建|调|修改|设置|取消|改动)',brief):
        return
    tools = set(context.get('tools',()))
    tasks = {'设备管理':('get_robot_status','adjust_volume'),
             '提醒管理':('get_reminders','create_reminder','modify_reminder','cancel_reminder')}
    earlier = Counter(t['task'] for p in frozen['plan'][:data['group']-1] for t in p.get('outline',[]))
    for row,slot in zip(data['planning_aid']['layout'],data['part']['outline'],strict=True):
        task = slot.get('task')
        choices = [n for n in tasks.get(task,()) if n in tools]
        if len(choices)>1 and not any(q.get('tools') or q.get('dimensions') for q in
                                     (data.get('quotas') or {},data['part'].get('quotas',{}))):
            # A tool inventory is not a commission to write. Alternate
            # readback and boundary decisions, never prescribe a mutation.
            if task=='提醒管理' and 'get_reminders' not in choices:
                choices=[name for name in choices if name=='create_reminder']
            writes=[name for name in choices if name in ('adjust_volume','create_reminder','modify_reminder','cancel_reminder')]
            hints={'create_reminder':'新建|创建|添加|设提醒','modify_reminder':'修改|变更|改期',
                   'cancel_reminder':'取消|删除|撤销','adjust_volume':'调节|调整|调高|调低|设置音量'}
            candidates=[name for name in writes if re.search(hints[name]+'|写入|增删改',brief)]
            if earlier[task] and writes:
                if candidates:
                    row['candidate_tool']=candidates[(earlier[task]-1)%len(candidates)]
                row['operation_option']=('如委托允许设计写入题，考虑明确授权、'
                    '条件未满足、回执失败或缺证的对照。以本轮用户授权为准，不为凑覆盖调用。')
            else:
                row['operation_option']='在委托允许时依据查询结果作答，区分失败和未找到'
        earlier[task] += 1


def output_hint(frozen):
    guidance = ''
    if frozen.get('shared_context'):
        guidance = (' 各组并行，批次设置遵循 environment，程序补齐已冻结项。'
                    '不得继承示例身份或权限，未指定的批次条件仅按全批委托统一填写。'
                    '只生成本组配额内的完整会话，所需来源必须更早且在本组内。')
        if len(frozen.get('plan',[]))>1 and any(p.get('outline') for p in frozen['plan']):
            guidance += (' 有 planning_aid.batch 时依它组装。示例仅说明字段结构。'
                         '工具能力清单、身份与授权以整批委托和当轮原话为准。')
        if 'tools' not in frozen['shared_context']:
            guidance += (' 若有 group_requirements，仅用于核对全批需求与区分各组内容。'
                         '各组按整批明确需求填相同的 batch.tools，无工具填 []。'
                         '工具目录、示例和配额均不构成授权。')
    if not frozen.get('compact_output'):
        return guidance
    return guidance + (' 省略 batch 的 schema、revision、sessions、turns、计划配额 quotas。'
            '轮级可写 orderedTools=true。评分组通常只交 calls，程序补编号、来源、正项描述与空语义列表。'
            '仅当全部非工具判据无条件且全部必需、策略为必调或禁调时可用 completion="standard"。'
            '同样前提下已有分支时写 {"required_checks":"standard","required_branches":["选定编号"]}。'
            '任何答分点有 condition 时禁止 standard，逐项给成功路径的实际检查 ID 数组。'
            'v3 下整轮可选、仅有无条件只读查询也可用 standard 检查策略，不强制查询。'
            '有条件、调用级可选、语义参数或部分考点时明确列出 required_checks。空 verification_turns、无分支时的空 required_branches 可省略。'
            '设计 completion 仍写具体达成条件。')
