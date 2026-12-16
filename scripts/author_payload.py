"""Select reference material for A. Never modify grants, model receipts or B's view."""
from copy import deepcopy
import json
from pathlib import Path
import re

from dataset_io import PARENT, TOOLS, read_json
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
_DECLARATION = re.compile(r'(?<![A-Za-z_])(?:batch\.)?tools\s*(?:=|为|必须同序为)\s*(\[[^\]]*\])')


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
    for value in _DECLARATION.findall(request):
        names = json.loads(value)
        if (not isinstance(names, list) or any(n not in TOOLS for n in names)
                or (declared is not None and names != declared)):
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
        if '提醒管理' in tasks and {'get_reminders', 'modify_reminder'} <= names:
            # A group can request rescheduling even when the global request does not mention it.
            reminder = (examples[1] if len(examples) > 1 else
                        read_json(Path(__file__).resolve().parents[1] / 'assets/reminder-draft.json'))
            if example:
                # Both device and reminder operations are possible. Keep both formats.
                if len(examples) == 1:
                    instructions['examples'] = [examples[0], reminder]
                return
            example = reminder
        if example is None:
            # When there is no exact case, use a matching format, preserving tool evidence.
            fallback = '设备管理' if names & {'get_robot_status', 'get_reminder_clock'} else '知识问答'
            example = _examples(examples[0], {fallback})
        if not example:
            return
        # A read-only tool example can illustrate evidence handling for a new
        # task. Keep its parameter docs too, never extend a frozen declaration.
        names.update(example['batch']['tools'])
        if declared is not None and not names.issubset(declared):
            return
        references = {key: {k: v for k, v in instructions[key].items() if k in names}
                      for key in ('parameter_catalog', 'baseline')}
    except (KeyError, ValueError, TypeError, IndexError, AttributeError, OSError, RecursionError):
        # Malformed references still go through the normal unabridged path and its checks.
        return
    instructions.update(examples=[example], **references)


def output_hint(frozen):
    if not frozen.get('compact_output'):
        return ''
    return (' 省略 batch 的 schema、revision、sessions、turns、计划配额 quotas 及 '
            'tool_score_groups 的 source.row，由程序补齐。保留 source.number 和其余字段。')
