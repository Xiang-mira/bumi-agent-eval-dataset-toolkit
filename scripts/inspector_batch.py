"""Read-only batch projections for the inspector. No model calls or state changes."""
from collections import Counter, defaultdict

import batch_plan
import evidence
from dataset_io import PARENT, make_grid
from review_report import coverage
from review_state import flatten


def _linked(doc, eligible):
    if not doc or len(eligible) < 2:
        return []
    keys = defaultdict(list)
    for key in eligible:
        keys[key.split('/')[0]].append(key)
    result = []
    for component in evidence.related_sessions(doc):
        group = sorted(key for session in component for key in keys.get(session, ()))
        if len(group) > 1:
            result.append(group)
    return result


def batch_view(state):
    """Project completed groups without promoting a partial draft to a checked document."""
    doc = state.get('doc')
    groups = []
    parts = []
    saved = state.get('draft_groups', []) if not doc else []
    if state['mode'] == 'create':
        # Calculate the exact same plan as the author, including default group sizes.
        parts = batch_plan.plan(state['target'], state['limit'], state.get('parts'))
        returned = Counter(r['group'] for r in state.get('author_returns', []))
        frozen = state.get('blueprints', [])
        pending = state.get('pending_designs', {})
        for i, part in enumerate(parts, 1):
            groups.append(dict(group=i, turns=part['turns'], request=part.get('request',''),
                               quotas=part.get('quotas', {}), saved=bool(doc) or i <= len(saved),
                               locked=i <= len(frozen) or str(i) in pending, returns=returned[i]))

    analysis = {}
    separate = []
    preview = {}
    partial_error = ''
    try:
        if doc:
            # An imported workbook alone does not prove any tool call policy.
            structured = state['frozen'].get('sheet_issues') is None
            analysis = coverage(make_grid(doc), doc if structured else None)
        elif saved:
            draft = batch_plan.merge(saved)
            mapping = batch_plan.numbering(saved, draft)
            rows = flatten(draft)
            if list(rows) != list(mapping):
                raise ValueError('分组题号与来源未能对齐')
            analysis = coverage(make_grid(draft), draft)
            preview = rows
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        # A merge failure must not hide the return reasons or make fragments editable.
        partial_error = '无法生成完整的覆盖统计。' + str(exc)[:160]

    if saved and partial_error:
        # Old drafts can disagree on the shared tool environment. Keep their
        # original session namespaces, permissions and coverage fully separate.
        for number, part in enumerate(saved, 1):
            try:
                fragment = flatten(part)
                grid = make_grid(part)
                if len(fragment) != len(grid):
                    raise ValueError('组内题号不能唯一对应')
                separate.append(dict(group=number, rows=fragment, analytics=coverage(grid, part),
                                     scope={k:PARENT.get(v.get('task'),'未定场景') for k,v in fragment.items()},
                                     quotas=parts[number-1].get('quotas', {})))
            except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                partial_error += f' 第 {number} 组无法单独展示。'
    revisions = [dict(changes=rev.get('changes', []), linked=rev.get('linked', []),
                      reasons=rev.get('reasons', [])) for rev in state.get('revisions', [])]
    saved_turns = len(flatten(doc)) if doc else sum(len(flatten(part)) for part in saved)
    return dict(analytics=analysis,
                quotas=state.get('quotas') or (doc or {}).get('batch', {}).get('quotas', {}),
                numbering=state.get('numbering', {}), groups=groups, savedTurns=saved_turns,
                savedGroups=len(parts) if doc else len(saved), partial=bool(preview),
                partialRows=preview, partialError=partial_error, separateGroups=separate,
                partialScope={k:PARENT.get(v.get('task'),'未定场景') for k,v in preview.items()},
                revisions=revisions, revisionGroups=_linked(doc, state.get('eligible', []))
                if state['status']=='reviewed' else [])
