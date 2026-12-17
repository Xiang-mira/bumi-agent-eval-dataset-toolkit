"""Select reference material for A. Never modify grants, model receipts or B's view."""
from copy import deepcopy
from pathlib import Path
import re

from dataset_io import PARENT, TOOLS, read_json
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
    '记忆管理': set(),
    '记忆检索': set(),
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

    # Keep the first group's catalogue intact until shared tools are known.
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
    return {'batch': batch, 'cases': out}


def _reminder_read():
    """A read-only example for groups which cannot use the rescheduling tool."""
    evidence = [dict(turn=1,tool='get_reminders',call=0,paths=['$'],require_success=False)]
    turn = dict(task='提醒管理',difficulty='低',primary='tools',
        text='只查一下我现在一共有几条提醒，别改动。', reply='你现在有两条提醒。',
        tool_policy=dict(mode='required',calls=[dict(name='get_reminders',arguments={})]),
        branches=[dict(id='known',requirement='本轮查询成功，清单完整且总数可确认。',evidence=evidence)],
        points=dict(tools=[['用 get_reminders 查询本人的全部提醒，不写入。','漏查、限定为单个编号或写入。']],
                    reply=[dict(id='count',yes='只按本轮完整成功清单报出总数，查不到时明确说明无法确认。',
                                no='误报数量或把查询失败当成零条。',evidence=evidence)]),
        review='可以用中文数字报告数量。只返回部分清单时不能把本页数量说成总数。')
    case = dict(sample_id='Session-001',task_goal='查询我的提醒总数并如实告知。',turns=[turn],
                completion=dict(required_checks=['auto_tools_1','count'],required_branches=['known'],
                                verification_turns=[]))
    batch = dict(schema='v3',revision='51139b7',sessions=1,turns=1,tools=['get_reminders'],
                 execution=['参考回复以两条为例，实际按本轮完整查询结果判定。'])
    return dict(batch=batch,cases=[case])


def prepare(instructions, frozen):
    """Narrow only the current request's references. Uncertain groups keep the originals."""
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


def output_hint(frozen):
    if not frozen.get('compact_output'):
        return ''
    return (' 省略 batch 的 schema、revision、sessions、turns、计划配额 quotas。'
            '轮级可写 orderedTools=true。评分组通常只交 calls，程序补编号、来源、正项描述与空语义列表。'
            '会话要求全部非工具判据和所有必调或禁调策略时，写 completion="standard"。有分支时写 '
            '{"required_checks":"standard","required_branches":["选定编号"]}。'
            '有条件、可选调用、语义参数或部分考点时明确列出 required_checks。空 verification_turns、无分支时的空 required_branches 可省略。'
            '设计 completion 仍写具体达成条件。')
