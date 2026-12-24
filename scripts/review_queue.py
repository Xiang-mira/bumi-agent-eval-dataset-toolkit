"""Version-bound proposals and deliberate human actions on one complete batch."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED

from review_state import affected, digest, flatten, reason_valid

READY = ('reviewed', 'preview', 'waiting', 'passed', 'isolated')
CASE_FIELDS = ('completion', 'completion_review')


def editable(state):
    return bool(state.get('doc') and state['mode'] != 'audit' and state['purpose'] != 'holdout'
                and state['status'] in READY and not state.get('sample_probe'))


def clear(state):
    for field in ('candidates', 'candidate_base', 'checkedVersion', 'error', 'eligible', 'revision_requested', 'revision_available', 'auto_running'):
        state.pop(field, None)


def _cases(doc):
    return {case['sample_id']: case for case in doc['cases']}


def _meta(case):
    return {f: case[f] for f in CASE_FIELDS if f in case}


def fail_auto(state, keys):
    if state.get('auto_running'):
        state['auto_failed'] = sorted(set(state.get('auto_failed', [])) | set(keys))


def schedule(state, keys):
    """Freeze a work list within the checked version. Never split a disputed component."""
    from evidence import related_sessions
    blocked = set(state.get('auto_hold', [])) | set(state.get('auto_failed', []))
    blocked.update(k for k,n in state.get('auto_rounds', {}).items() if n >= 2)
    blocked.intersection_update(keys)
    blocked.update(i['key'] for i in state['issues'] if i['decision'] == 'human')
    blocked.update(state.get('isolated', []))
    for group in related_sessions(state['doc']):
        if any(key.split('/')[0] in group for key in blocked):
            blocked.update(key for key in keys if key.split('/')[0] in group)
    work = [k for k in keys if k and k not in blocked and '' not in blocked]
    if not work:
        return False
    state.update(status='repair', revision_requested=work, eligible=work,
                 revision_available=[], auto_running=True)
    return True


def finish_without_preview(state):
    """An opt-in attempt must not consume unselected, independent findings."""
    state['status'] = 'waiting'
    if state.pop('auto_running', False):
        state.pop('revision_requested', None)
        state.pop('revision_available', None)
        state['eligible'] = []
        return
    if not state.get('revision_requested'):
        return
    import contracts
    state.pop('revision_requested')
    state['eligible'] = state.pop('revision_available', [])
    state['status'] = 'reviewed'
    state['checkedVersion'] = contracts.version(state)


def _validated_components(engine, state, edited, keys, invalid):
    """Keep valid independent previews if a different component cannot be applied."""
    from evidence import related_sessions
    if not invalid:
        try:
            engine.validate_patch(state, edited, keys)
            return edited, {}
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            # Only split on an explicit request for multiple independent previews.
            if not state.get('revision_requested') or len(keys) == 1:
                raise
    original = state['doc']
    groups = [(sessions, [k for k in keys if k.split('/')[0] in sessions])
              for sessions in related_sessions(original)]
    groups = [(sessions, part) for sessions, part in groups if part]
    if invalid and not state.get('revision_requested'):
        raise ValueError(next(iter(invalid.values())))
    valid, rejected = [], {}
    merged = deepcopy(original)
    proposed = _cases(edited)
    def copy_group(target, sessions):
        for n, case in enumerate(target['cases']):
            sid = case['sample_id']
            if sid in sessions:
                target['cases'][n] = deepcopy(proposed[sid])
    for sessions, part in groups:
        problem = next((invalid[k] for k in part if k in invalid), None)
        if problem is None:
            try:
                patch = deepcopy(original)
                copy_group(patch, sessions)
                engine.validate_patch(state, patch, part)
            except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                problem = str(exc)[:220]
        if problem is not None:
            rejected.update(dict.fromkeys(part, problem))
        else:
            copy_group(merged, sessions)
            valid.extend(part)
    if not valid:
        raise ValueError(next(iter(rejected.values()), '没有可应用的独立修订'))
    # Cross-component changes still have to satisfy the complete batch contract.
    engine.validate_patch(state, merged, valid)
    return merged, rejected


def _separate_tool_errors(state, edited, keys, invalid, errors):
    """Split only scoring edits with unchanged context and shared conditions."""
    from evidence import related_sessions
    original, proposed = _cases(state['doc']), _cases(edited)
    old, new = flatten(state['doc']), flatten(edited)
    rejected = {}
    for sessions in related_sessions(state['doc']):
        part = [k for k in keys if k.split('/')[0] in sessions]
        bad = [k for k in part if k in errors]
        if not bad:
            continue
        safe = (state.get('revision_requested') and len(sessions) == 1
                and all(_meta(original[sid]) == _meta(proposed[sid]) for sid in sessions)
                and all(old[k] == new[k] for k in bad)
                and all(not any(old[k].get(f) != new[k].get(f)
                                for f in (old[k].keys() | new[k].keys()) - {'points','review'})
                        for k in part))
        for k in bad:
            reason = f'{k} TOOL-01 {errors[k]}'
            if safe:
                rejected[k] = reason
            else:
                invalid[k] = reason
    return rejected


def prepare(engine, state, edited, keys, *, shared_basis=None, invalid=None, tool_errors=None):
    """Apply validated automatic work atomically or publish an explicit preview."""
    invalid = dict(invalid or {})
    isolated = _separate_tool_errors(state, edited, keys, invalid, tool_errors) if tool_errors else {}
    remaining = [k for k in keys if k not in isolated]
    if not remaining:
        raise ValueError(next(iter(isolated.values())))
    edited, rejected = _validated_components(engine, state, edited, remaining, invalid)
    rejected.update(isolated)
    before = state['doc']
    old, new = flatten(before), flatten(edited)
    original, revised = _cases(before), _cases(edited)
    changed, linked = affected(before, edited)
    # Only attribute a downstream impact to its own connected questions.
    from evidence import related_sessions
    component = {sid: n for n, group in enumerate(related_sessions(edited)) for sid in group}
    groups = {}
    for dependent in linked:
        groups.setdefault(component[dependent.split('/')[0]], []).append(dependent)
    candidates = {}
    stalled = set(state.get('stalled', []))
    for k in keys:
        sid = k.split('/')[0]
        a, b = _meta(original[sid]), _meta(revised[sid])
        fields = {f for f in set(old[k]) | set(new[k]) if old[k].get(f) != new[k].get(f)}
        # A shared completion changes every turn's dependency hash. Only count
        # the row when it has its own edit or a specific reason for that change.
        basis = (shared_basis or {}).get(k)
        shared = (a.get('completion') != b.get('completion') and reason_valid(basis))
        meaningful = fields - {'review'} or shared or (fields and any(
            x['key'] == k and x['code'].startswith(('REVIEW-', 'DONE-', 'LINK-')) for x in state['issues']))
        if k not in changed or not meaningful:
            stalled.add(k)
            fail_auto(state, [k])
            state['rounds'][k] = state['rounds'].get(k, 0) + 1
            for issue in state['issues']:
                if issue['key'] == k:
                    reason = '修订未应用。'+rejected[k] if k in rejected else '出题角色未提出有效改动，保留原题，请人工处理。'
                    issue.update(decision='human', impact=reason)
            continue
        major = ('text' in fields or len(fields - {'review'}) > 1 or
                 state['decisions'].get(k, {}).get('action') == 'regenerate')
        candidate = dict(before=old[k], after=new[k], kind='rewrite' if major else 'edit',
                         linked=sorted(groups.get(component[sid], [])))
        if a != b:
            if shared:
                candidate['case_basis'] = basis
            candidate.update(case_before=a, case_after=b,
                             linked=sorted(set(candidate['linked']) | {j for j in changed if j.startswith(sid + '/') and j != k}))
        candidates[k] = candidate
    state.update(candidates=candidates, candidate_base=digest(before), stalled=sorted(stalled),
                 status='preview' if candidates else 'waiting')
    if candidates and state.get('auto_running'):
        return _apply(engine, state, list(candidates))
    if not candidates:
        finish_without_preview(state)
    engine.store.save(state, '修订稿待确认' if candidates else '无实质进展，转人工',
                      dict(keys=list(candidates), proposal=digest(candidates)))


def hold_unresolved(state, updated, *, ruled=()):
    """A changed answer never settles an outstanding human decision by itself."""
    updated = set(updated)
    ruled = set(ruled)
    state['unresolved'] = [deepcopy(i) for i in state['issues'] if i['key'] not in updated or
                           (i.get('decision') == 'human' and i['id'] not in ruled)]


def reconcile(issues, outstanding, reviews):
    """A changed clause index or another row's review must never close a finding."""
    if not outstanding:
        return issues
    confirmed = {}
    for item in issues:
        # A corroborating semantic issue may now be represented by a static one.
        for q in [item, *item.get('corroboration', [])]:
            key = q['key'], q['code']
            confirmed[key + (q['id'],)] = item
            prior = q.get('prior_id')
            if q['code'] == 'SEM-01' and isinstance(prior, str):
                confirmed[key + (prior,)] = item

    result = list(issues)
    for old in outstanding:
        key, code, ident = old['key'], old['code'], old['id']
        current = confirmed.get((key, code, ident))
        if current is not None:
            # Do not let a new choice of wording relax an unresolved human hold.
            if old['severity'] == 'P0':
                current['severity'] = 'P0'
            if old['decision'] == 'human':
                current['decision'] = 'human'
                if current.get('category') == 'defect':
                    current['category'] = old.get('category', 'defect')
            continue
        reason = reviews.get(key, {}).get('reviews', {}).get(ident)
        if not old.get('reported') and old['decision'] != 'human' and reason_valid(reason):
            continue
        pending = dict(old, origin='先前待核对问题')
        if code == 'REQ-01' and old['decision'] != 'human':
            # Silence or 'covered' without an answer to the actual old claim is
            # conflicting evidence, not a new verified defect or a dismissal.
            pending.update(decision='human', category='dispute',
                           contract_note='复核未明确回应此项旧要求，请核对原话、旧依据和当前判据。')
        result.append(pending)
    return result


def _load(store, k, revision):
    from dual import protocol
    store.history(k)
    s = store.get(k)
    if type(revision) is not int or s['version'] != revision:
        raise ValueError('任务已更新，请刷新后重新确认')
    if s['frozen']['protocol'] != protocol():
        raise ValueError('实现已变化，请在新批次重新核验')
    return s


def _apply(engine, state, keys):
    candidates = state.get('candidates', {})
    if (state['status'] != 'preview' or digest(state['doc']) != state.get('candidate_base')
            or not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys)
            or len(set(keys)) != len(keys) or not set(keys) <= candidates.keys()):
        raise ValueError('请选择当前版本中尚未应用的有效修订稿')
    doc = deepcopy(state['doc'])
    rows, cases = flatten(doc), _cases(doc)
    for key in keys:
        item = candidates[key]
        if item['before'] != rows[key]:
            raise ValueError('原题有更新，请重新审阅')
        rows[key].clear()
        rows[key].update(deepcopy(item['after']))
        if 'case_after' in item:
            sid = key.split('/')[0]
            if any(j.startswith(sid + '/') and j not in keys for j in candidates):
                raise ValueError('改动涉及会话完成条件，请一起选中本会话的修订稿')
            cases[sid].update(deepcopy(item['case_after']))
    return engine.apply(state, doc, keys)


def mutate(store, k, revision, op, *, keys=None, key=None, turn=None, reason=None, sample=None):
    from dual import Engine
    with store.executing(k):
        state = _load(store, k, revision)
        if not editable(state):
            raise ValueError('当前任务在运行或为只读，不能改动')
        engine = Engine(store, None)
        if op == 'apply':
            return _apply(engine, state, keys)
        if op not in ('edit', 'flag') or key not in flatten(state['doc']):
            raise ValueError('请选择当前批次的一道题')
        if op == 'flag' and sample is not None:
            store.check_sample(k, revision, sample, key)
        protect = state['doc']['batch'].get('protect', [])
        if key in protect or key.split('/')[0] in protect or key in state.get('isolated', []):
            raise ValueError('当前题目受保护或已隔离，无法修改')
        if not reason_valid(reason) or len(reason) > 1500:
            raise ValueError('请写明发现的问题或修改依据')
        issue = dict(key=key, code='MANUAL-01', id=digest([k, revision, key, reason])[:24],
                     severity='P1', decision='repair', category='defect', field='人工抽检',
                     reason=reason, impact='人工反馈待复检', example='', fix='依据反馈修正题目及相应判据')
        state['issues'].append(issue)
        state['decisions'].pop(key, None)
        state['stalled'] = [j for j in state.get('stalled', []) if j != key]
        if op == 'edit':
            doc = deepcopy(state['doc'])
            row = flatten(doc)[key]
            if not isinstance(turn, dict) or row == turn:
                raise ValueError('请提供已修改的完整题目')
            if turn.get('review') == row.get('review') or not turn.get('review'):
                turn = dict(turn, review=reason)
            row.clear()
            row.update(deepcopy(turn))
            return engine.apply(state, doc, [key], manual=True)
        hold_unresolved(state, [])
        clear(state)
        issue['reported'] = True
        state.setdefault('flags', {})[key] = issue
        retract = bool(state.get('learned'))
        state.update(learned=None, status='repair', eligible=[key], cycle=state['cycle'] + 1)
        if state['frozen'].get('auto_apply') and not schedule(state, [key]):
            issue.update(decision='human', impact='请先处理关联争议、已撤销的修订或已达上限的反馈')
            state.update(status='waiting', eligible=[])
        return store.save(state, '抽检反馈已退回出题角色', issue, retract=retract)


def download(store, k, revision, kind, repo):
    """Only a checked production version can leave the live batch workspace."""
    from dual import deliver
    from inspector_work import as_zip
    if kind not in ('work', 'formal'):
        raise ValueError('未知交付格式')
    if kind == 'formal' and not repo:
        raise ValueError('正式平台包需要评测平台副本，无法进行离线导入和对账')
    with store.executing(k), TemporaryDirectory() as tmp:
        state = _load(store, k, revision)
        folder = Path(tmp) / 'export'
        deliver(store, k, folder, repo if kind == 'formal' else None, verified=True)
        if kind == 'formal':
            release = folder / '正式交付'
            if not (release / 'manifest.json').is_file():
                raise ValueError('平台包未完成离线导入和对账，无法下载')
            content = as_zip(release)
        else:
            from delivery_bundle import companion, published_reviews
            companion(folder,state['doc'],[],[],review=published_reviews(state),
                      revisions=[public_revision(r) for r in state.get('revisions',[])],plan=state['frozen'].get('plan'))
            data = BytesIO()
            with ZipFile(data, 'w', ZIP_DEFLATED) as archive:
                for path in sorted(folder.rglob('*')):
                    relative = path.relative_to(folder)
                    if path.is_file() and (path.parent==folder or relative.parts[0]=='交付'):
                        archive.write(path,relative.as_posix())
            content = data.getvalue()
        if store.rules() != state['frozen']['rules'] or store.get(k)['version'] != revision:
            raise ValueError('审核版本变化，请刷新后复核')
        return f'bumi-{kind}-v{revision}.zip', content


def public_revision(entry):
    return {k:entry[k] for k in ('changes','reasons','linked','automatic','cycle','keys','verified','verified_keys')
            if k in entry}


def reviewed(state,issues):
    """Only the next complete, independent pass can mark a revision verified."""
    failures=set(state.get('auto_failed',[]))
    frozen=set(state.get('auto_hold',[]))
    for issue in issues:
        key=issue['key']
        if key in frozen:
            issue.update(decision='human',impact='用户已撤销该题修改，请核对后手动处理。')
        elif (key in failures or (issue['decision']=='repair' and
                                  state.get('auto_rounds',{}).get(key,0)>=2)):
            failures.add(key)
            issue.update(decision='human',impact='自动修正未通过，保留最近版本及各轮差异。')
    state['auto_failed']=sorted(failures.intersection(i['key'] for i in issues))
    if not state.get('revisions'):
        return
    entry=state['revisions'][-1]
    if entry.get('cycle')!=state['cycle']:
        return
    from evidence import related_sessions
    groups=list(related_sessions(state['doc']))
    outstanding={i['key'].split('/')[0] for i in issues}
    verified=[]
    for key in entry['keys']:
        sessions=next(g for g in groups if key.split('/')[0] in g)
        if '' not in outstanding and not outstanding.intersection(sessions):
            verified.append(key)
    entry.update(verified_keys=verified,verified=len(verified)==len(entry['keys']))
