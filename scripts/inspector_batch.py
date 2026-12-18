"""Read-only batch projections for the inspector. No model calls or state changes."""
from collections import Counter, defaultdict

import batch_plan
import evidence
from dataset_io import PARENT, make_grid
from fast_checks import group_plan, group_progress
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


def _ruling_links(state):
    """Read-only navigation to human findings in the same dependency component."""
    if (state.get('status') not in ('reviewed', 'waiting', 'preview', 'isolated')
            or state.get('mode') == 'audit' or state.get('purpose') == 'holdout'):
        return {}
    issues = state.get('issues', [])
    direct = {i['key'] for i in issues if i.get('decision') == 'human'}
    if not direct:
        return {}
    pending = {i['key'] for i in issues if i.get('decision') == 'repair'} - direct
    pending -= set(state.get('candidates', {})) | set(state.get('isolated', []))
    if state['status'] == 'reviewed':
        pending -= set(state.get('eligible', []))
    if '' in direct:
        return {key: [''] for key in sorted(pending) if key}
    result = {}
    for group in _linked(state.get('doc'), direct | pending):
        related = [key for key in group if key in direct]
        if related:
            result.update({key: related for key in group if key in pending})
    return result


def batch_view(state):
    """Project completed groups without promoting a partial draft to a checked document."""
    doc = state.get('doc')
    groups = []
    parts = group_plan(state)
    saved = state.get('draft_groups', []) if not doc else []
    progress = group_progress(state)
    saved_ids = progress['draft_group_ids']
    partial_counts = {}
    if parts:
        present = set(saved_ids)
        blind = set(progress['blind_groups_done'])
        # 跨组请求会先保存部分轮次。只计与该组原稿匹配的回执，整组完成仍由调度器认定。
        for i, draft in zip(saved_ids, saved):
            if i in blind or str(i) in progress['failed_groups'] or not 1 <= i <= len(parts):
                continue
            proofs = state.get('blind_partial', {}).get(str(i), {})
            if proofs:
                partial_counts[i] = sum(1 for k in flatten(draft) if isinstance(proofs.get(k), dict)
                                        and proofs[k].get('group') == i)
        returned = Counter(r['group'] for r in state.get('author_returns', []))
        frozen = state.get('blueprints', [])
        pending = state.get('pending_designs', {})
        for i, part in enumerate(parts, 1):
            groups.append(dict(group=i, turns=part['turns'], request=part.get('request',''),
                               quotas=part.get('quotas', {}), saved=i in present, blind=i in blind,
                               blindTurns=part['turns'] if i in blind else partial_counts.get(i, 0),
                               failure=progress['failed_groups'].get(str(i), ''),
                               locked=i <= len(frozen) or str(i) in pending, returns=returned[i]))

    analysis = {}
    separate = []
    preview = {}
    origins = {}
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
            # A preview may contain groups 2 and 5 alone. The temporary merged
            # session number must never replace the real group and local key.
            origins = {k:dict(group=saved_ids[v['group']-1], local=v['local']) for k,v in mapping.items()}
            preview = rows
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        # A merge failure must not hide the return reasons or make fragments editable.
        partial_error = '无法生成完整的覆盖统计。' + str(exc)[:160]

    if saved and partial_error:
        # Old drafts can disagree on the shared tool environment. Keep their
        # original session namespaces, permissions and coverage fully separate.
        for number, part in zip(saved_ids, saved, strict=True):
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
    return dict(analytics=analysis, **progress,
                blindSavedTurns=progress['blind_group_turns'] + sum(partial_counts.values()),
                quotas=state.get('quotas') or (doc or {}).get('batch', {}).get('quotas', {}),
                numbering=state.get('numbering', {}), groups=groups, savedTurns=saved_turns,
                savedGroups=len(parts) if doc else len(saved), partial=bool(preview),
                partialRows=preview, partialNumbering=origins, partialError=partial_error, separateGroups=separate,
                partialScope={k:PARENT.get(v.get('task'),'未定场景') for k,v in preview.items()},
                revisions=revisions, rulingLinks=_ruling_links(state),
                revisionGroups=_linked(doc, state.get('eligible', []))
                if state['status']=='reviewed' else [])
