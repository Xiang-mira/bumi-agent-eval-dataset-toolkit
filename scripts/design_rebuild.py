"""Review a single frozen description without editing the task or its blind seal."""
from collections import Counter
from copy import deepcopy
import re

import contracts
import evidence
import lessons
import review_reuse
import qa_contract as qa
from claim_compare import comparison_text
from review_state import blockers, digest, flatten, reason_valid

AUTHOR = """你是建集角色 A。仅当原考点说明 claim 与用户委托、题面和证据冲突，且其余材料一致时，
按原目标重写这一句说明。保留原难度、任务、证据、授权和完成条件。不得改题、改变测量目标或修订其他字段。
只返回 {"key":"原题号","ref":"原标识","stamp":"原摘要","claim":"新的能力说明"}。无法确定时 claim 填空字符串。"""
REVIEW = """ 这是独立的考点说明复核。对照 claim_rebuild 中的原说明和新说明，核实原说明确有冲突，
题面、原始委托、盲审预期与原证据一致，新说明没有改变考查目标、难度、授权、证据要求或完成条件。
逐题核对依赖关系。每项另给 claim_check 对象，accepted 仅在相关核对通过时为 true，basis 说明依据。
如只是组内与整批编号不同、改错对象、材料不足或发现新问题，拒绝通过并说明依据。"""


NUMERIC_AUTHOR = """你是出题角色 A。独立依据题面计算，再比对参考答案和生效判据。仅允许将
evidence_plan.completion 中唯一错误的数值改为相同单位的阿拉伯数字，其他字词、标点和单位原样保留。
不得修改实际完成条件。任何其他字段冲突、授权不清或不能确定，completion 返回空字符串。
只返回 {"key":"原题号","ref":"原标识","stamp":"原摘要","completion":"更正后的说明"}。"""
NUMERIC_REVIEW = """ 独立复算题面，检查 claim_rebuild 中的 completion 数值更正。原说明确有计算错误且
新值与复算、盲审、参考答案、全部判据一致，其他文字、单位、授权及实际完成规则完全不变时才允许。
检查 alternative 等其余字段，任一冲突不得通过。另给 claim_check 对象，accepted 为布尔值，basis 写出复算依据。"""


def _replacement(s, key, plan):
    """One exact quantity independently present in the sealed result, answer and criterion."""
    from design_checks import NUMBER, _number
    case = next(c for c in s['doc']['cases'] if c['sample_id']==key.split('/')[0])
    t = case['turns'][0]
    pts = t['points']
    finish = case.get('completion', {})
    if (plan.get('task')!='知识问答' or t['task']!='知识问答' or len(case['turns'])!=1
            or case.get('allow_web_search') or case.get('preconditions') or plan.get('anchors')
            or any(t.get(f) for f in ('memory','security','sources','branches','rules','tool_semantics','tool_score_groups'))
            or t.get('tool_policy',{}).get('mode','not_applicable')!='not_applicable'
            or t.get('tool_policy',{}).get('calls') or t.get('context') or t.get('evidence')
            or t.get('special_rules','N/A')!='N/A' or pts.get('tools') or pts.get('context_memory')
            or len(pts.get('reply',[]))!=1 or finish.get('required_branches') or finish.get('verification_turns')):
        return
    point = pts['reply'][0]
    if (not isinstance(point,dict) or point.get('category')!='事实准确性' or point.get('condition')
            or point.get('evidence') or finish.get('required_checks')!=[point.get('id','t1_reply_1')]):
        return
    blind = s['seals'][key]['value']
    results = [r['goal'] for items in blind['requirements'].values() for r in items if r['kind']=='result']
    if len(results)!=1 or any(r['kind'] in ('action','limit','order') for items in blind['requirements'].values() for r in items):
        return
    before = plan['completion']
    # Never convert units, round a result or replace a threshold, duration or quantity of steps.
    unit = r'(千瓦时|瓦时|度电|元|千米|米|千克|克|毫升|升|件|本|个)'
    pattern = r'(?<![\d.．负－−＋+\-两一二三四五六七八九十百千万点])(' + NUMBER + r'(?:\.\d+)?)\s*' + unit
    qualifier = re.compile(r'(?:[负－−＋+\-±≠≤≥≈~～/]|[<>＜＞][=＝]?|\d[,，.．:：])\s*$')
    tokens = list(re.finditer(pattern,before))
    if len(tokens)!=1 or re.search('至少|至多|超过|不足|低于|高于|不满|不少|不得|如果|仅当|上限|下限|约|阈值|每',before):
        return
    token=tokens[0]
    if qualifier.search(before[:token.start()]) or not re.search('合计|共计|总计|总量|总价|结果|总共|答案|应付|应摊|总数|总额',before[:token.start()]):
        return
    def numbers(text):
        return {m[1] for m in re.finditer(pattern,text) if m[2]==token[2] and not qualifier.search(text[:m.start()])}
    values = [numbers(x) for x in (results[0],t['reply'],point['yes'])]
    if len(values[0])!=1 or not values[0]==values[1]==values[2] or not values[0]<=numbers(blind['expect']):
        return
    new = next(iter(values[0]))
    if not re.fullmatch(r'\d+(?:\.\d+)?',new) or numbers(plan.get('alternative',''))-values[0]:
        return
    old = token[1]
    if '.' in old and not old[0].isdigit():
        return
    from decimal import Decimal
    if Decimal(new)==(Decimal(old) if old[0].isdigit() else _number(old)):
        return
    return before[:token.start(1)]+new+before[token.end(1):]


def effective(s, plans):
    """Replay approved single-field deltas on a fresh copy of the original designs."""
    result = dict(plans)
    seen = set()
    for event in s.get('design_history', []):
        k = event['key']
        field = event.get('field','claim')
        if (field not in ('claim','completion') or k in seen or k not in plans or digest(plans[k]) != event['original']
                or event['before'] != plans[k][field] or event['brief'] != digest(s['briefs'][k])
                or event['status'] not in ('approved', 'human')
                or any(s['receipt_hashes'].get(r['call']) != r['receipt'] for r in event['receipts'])):
            raise ValueError('考点说明的题号、原设计或回执无法对应')
        seen.add(k)
        if event['status'] == 'approved':
            if (len(event['receipts']) < 2 or not reason_valid(event['after'])
                    or set(event['review']) != set(event['affected']) or k not in event['review']
                    or event['after'] == event['before']
                    or any(not _approved(v) for v in event['review'].values())):
                raise ValueError('考点说明缺少独立复核依据')
            if field=='completion' and event['after']!=_replacement(s,k,plans[k]):
                raise ValueError('完成说明不能更改原任务、判据或独立复算值')
            result[k] = dict(plans[k], **{field:event['after']})
    return result


def verify(s, store=None):
    """Check the effective plans and, before release, the exact persisted model outputs."""
    if s['mode'] != 'create':
        return
    original = [p for group in s['blueprints'] for p in group['plan']]
    if effective(s, dict(zip(flatten(s['doc']), original, strict=True))) != s['plans']:
        raise ValueError('当前考点与核准说明不一致')
    if store is None:
        return
    for event in s.get('design_history', []):
        if event['status'] != 'approved':
            continue
        actual = Counter()
        for index, proof in enumerate(event['receipts']):
            pair = store.recall(s['id'], proof['call'])
            role = 'review' if index else 'author'
            model = s['frozen']['reviewer' if index else 'author']
            if (not pair or digest(pair[1]) != proof['receipt'] or pair[1]['model'] != model
                    or proof['role'] != role or pair[1]['role'] != role):
                raise ValueError('考点重建缺少有效的独立模型回执')
            raw, _ = pair
            if index:
                actual.update(map(digest, raw['items']))
            elif raw['key'] != event['key'] or raw.get(event.get('field','claim'),'').strip() != event['after']:
                raise ValueError('新说明与出题角色的原始回执不一致')
        if actual != Counter(map(digest, event['review'].values())):
            raise ValueError('考点重建复核结果与独立回执不一致')


def _affected(doc, key):
    """Same-session context plus actual inter-session sources, not adjacent unrelated cases."""
    sid = key.split('/')[0]
    affected = next(group for group in evidence.related_sessions(doc) if sid in group)
    return [k for k in flatten(doc) if k.split('/')[0] in affected]


def _conflicts(s, key):
    # Require an actual open-book defect in this field, not a keyword match
    # against the proposed fix, the display row number or a stale report.
    original = s['review'][key]
    if original['alignment']['met'] is not True:
        return []
    pending = [i for i in s['issues'] if i['key']==key]
    fields = {'evidence_plan.claim'}
    if any('evidence_plan.completion' in str(i['field']) for i in pending):
        if (len(pending)!=1 or pending[0]['field']!='evidence_plan.completion'
                or len([q for q in original['issues'] if q['category']!='advice'])!=1):
            return []
        fields = {'evidence_plan.completion'}
    ids = {digest([key, q])[:24] for q in original['issues']
           if q['field'] in fields and q['category'] == 'defect'
           and q['decision'] == 'repair' and not re.search(
               r'Session-\d+|会话号|题号|(?:会话|来源|组内|分组|重)编号|合并改号|行号', q['reason'] + q['fix'], re.I)}
    return [i for i in s['issues'] if i['key'] == key and i['code'] == 'SEM-01'
            and i['decision'] == 'repair' and i['id'] in ids and i['field'] in fields]


def _approved(item):
    check = item.get('claim_check')
    return (isinstance(check, dict) and check.get('accepted') is True and reason_valid(check.get('basis'))
            and item['alignment']['met'] is True
            and not any(q['category'] != 'advice' or q['severity'] == 'P0' for q in item['issues']))


def _ask(engine, s, event, role, prompt, data):
    # Store even a rejected model response as a verified receipt. Semantic
    # rejection goes to a human; a transport/receipt error still pauses the job.
    trace = {}
    raw = engine.invoke(s, role, prompt, data, lambda obj: obj, trace=trace)
    event['receipts'].append(dict(trace, role=role))
    return raw


def _proposal(engine, s, event, row):
    key = event['key']
    field = event.get('field','claim')
    prompt = NUMERIC_AUTHOR if field=='completion' else AUTHOR
    data = dict(purpose=field+'_rebuild', key=key, brief=row['brief'], draft=row['draft'],
                sources=row['sources'], evidence_plan=row['evidence_plan'], issues=event['issues'])
    if 'numbering' in row:
        data['numbering'] = row['numbering']
    data, = contracts.bind([data], [s['id'], s['cycle'], key], 'author')
    request = dict(role='author', instructions=prompt, data=data)
    call = engine.request_key(s, request)
    if 'design_pending' in s:
        if s['design_pending'] != dict(key=key, call=call):
            raise ValueError('考点重建请求与暂停前不一致')
        if not engine.store.recall(s['id'], call):
            return None
    else:
        # A crash before publishing the model receipt must not grant a second attempt.
        s['design_pending'] = dict(key=key, call=call)
        engine.store.save(s, '登记单题考点说明重建', s['design_pending'])
    answer = _ask(engine, s, event, 'author', prompt, data)
    if (not isinstance(answer, dict) or set(answer) != {'key', 'ref', 'stamp', field}
            or any(answer[k] != data[k] for k in ('key', 'ref', 'stamp'))
            or not reason_valid(answer[field]) or len(answer[field].strip()) < 6
            or comparison_text(answer[field]) == comparison_text(event['before'])
            or field=='completion' and answer[field].strip()!=_replacement(s,key,s['plans'][key])):
        return None
    return answer[field].strip()


def _check(engine, s, event, views):
    key = event['key']
    candidate = deepcopy(s)
    candidate['qa_proofs'] = {}
    field = event.get('field','claim')
    candidate['plans'][key][field] = event['after']
    _, _, make_input = engine.review_materials(candidate, candidate['static'])
    delta = {k: event[k] for k in ('key', 'before', 'after')}
    if field=='completion':
        delta['field']='completion'
    delta['evidence_plan'] = candidate['plans'][key]
    delta['question'] = views[key]['user']
    keys = event['affected']
    for start in range(0, len(keys), s['limit']):
        group = keys[start:start+s['limit']]
        items = [dict(make_input(k), claim_rebuild=delta) for k in group]
        rows = contracts.bind(items, [s['id'], s['cycle'], digest(items)], 'review')
        prompt = NUMERIC_REVIEW if field=='completion' else REVIEW
        raw = _ask(engine, s, event, 'review', evidence.REVIEW + contracts.REVIEW + prompt + contracts.BIND, rows)
        try:
            answers = contracts.order(rows, raw['items'])
            evidence.parse_review(dict(items=answers), len(group))
            for k, row, answer in zip(group, rows, answers, strict=True):
                contracts.alignment(row, answer)
                event['review'][k] = answer
                if (not _approved(answer)
                        or any(qa.gaps(k, views[k], row['blind'], answer, row['draft']))
                        or any(contracts.issues(k, row['draft']['turn'], answer, row['brief'], row['evidence_plan']))):
                    return False
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            return False
        trace = {name:event['receipts'][-1][name] for name in ('call', 'receipt')}
        review_reuse.record(candidate, 'review', group, items, answers, trace)
    # Keep original proofs on failure. Publish replacements only after all
    # dependent rows have passed the independent check.
    s['qa_proofs']['review'].update(candidate['qa_proofs']['review'])
    return True


def _queue(s):
    human = {i['key'] for i in s['issues'] if i['decision'] == 'human'}
    active = {i['key'] for i in s['issues']} - human
    for ids in evidence.related_sessions(s['doc']):
        if any(k.split('/')[0] in ids for k in human):
            active = {k for k in active if k.split('/')[0] not in ids}
    if '' in human:
        active.clear()
    s['eligible'] = [k for k in s['eligible'] if k in active]
    s['revision_available'] = [k for k in s.get('revision_available', []) if k in active]
    if not s['eligible']:
        s['eligible'] = list(s['revision_available'])
        if not s['issues'] and blockers(lessons.diagnose(s['doc'])):
            raise ValueError('考点复核后仍有结构问题')
        s['status'] = 'reviewed' if s['issues'] else 'passed'
        if s.pop('auto_running',False):
            s.pop('revision_requested',None)
            s.pop('revision_available',None)


def process(engine, s):
    """Return True if all selected work is done, False to continue normal repair."""
    if (s['mode'] != 'create' or s['status'] != 'repair' or not s['frozen'].get('report_first')
            or not s.get('revision_requested') or s.get('sample_probe') or s['purpose'] == 'holdout'):
        return False
    for key in list(s['eligible']):
        if key not in s['eligible'] or key not in s['revision_requested']:
            continue
        issues = _conflicts(s, key)
        if not issues:
            # A normal turn patch cannot resolve a frozen, multi-field discrepancy.
            disputed = [q for q in s['issues'] if q['key']==key and q['code']=='SEM-01'
                        and 'evidence_plan.completion' in str(q['field'])]
            if not disputed:
                continue
            for q in disputed:
                q.update(decision='human', impact='完成说明与多个字段冲突或缺少独立依据，保留原稿核对。')
            _queue(s)
            engine.store.save(s,'完成说明须人工核对',dict(key=key))
            if s['status']!='repair':
                return True
            continue
        if s.get('checkedVersion') != contracts.version(s):
            raise ValueError('考点重建前的题稿或核验结果已变化')
        verify(s, engine.store)
        plan = s['plans'][key]
        views, _, make_input = engine.review_materials(s, s['static'])
        affected = _affected(s['doc'], key)
        # Only the affected component needs a new open review, but every
        # retained result must still correspond to its original blind input.
        evidence.verify_seals(s, views)
        if 'design_pending' not in s:
            engine.store.audit_calls(s['id'], s['receipt_hashes'])
        field = issues[0]['field'].split('.')[-1]
        event = dict(key=key, field=field, cycle=s['cycle'], before=plan[field], after=None,
                     original=digest(plan), brief=digest(s['briefs'][key]), affected=affected,
                     issues=deepcopy(issues), receipts=[], review={}, status='human',
                     document=digest(s['doc']), seals=digest(s['seals']))
        automatic = bool(s.get('auto_running'))
        if (not any(old['key'] == key for old in s.get('design_history', []))
                and (not automatic or s.get('auto_rounds',{}).get(key,0)<2)
                and (field=='claim' or _replacement(s,key,plan))):
            event['after'] = _proposal(engine, s, event, deepcopy(make_input(key)))
            if event['after'] and _check(engine, s, event, views):
                event.update(status='approved', reason=event['review'][key]['claim_check']['basis'])
            if (event['document'] != digest(s['doc']) or event['seals'] != digest(s['seals'])
                    or event['original'] != digest(s['plans'][key])):
                raise ValueError('考点说明重建改变了题稿、盲审或原设计')
            engine.store.audit_calls(s['id'], s['receipt_hashes'])
            s.pop('design_pending', None)
            s.setdefault('design_history', []).append(event)
        if event['status'] == 'approved':
            if automatic:
                counts = s.setdefault('auto_rounds',{})
                counts[key] = counts.get(key,0)+1
            s['plans'][key] = dict(plan, **{field:event['after']})
            s['review'].update(deepcopy(event['review']))
            resolved = {i['id'] for i in issues}
            s['issues'] = [q for q in s['issues'] if q['key'] != key or q['id'] not in resolved]
        else:
            event['reason'] = '考点说明重建未获核准或已尝试过，保留原说明并转人工核对。'
            for q in issues:
                q.update(decision='human', impact=event['reason'])
            if automatic:
                s['auto_failed'] = sorted(set(s.get('auto_failed',[])) | {key})
        _queue(s)
        verify(s, engine.store)
        s['checkedVersion'] = contracts.version(s)
        engine.store.save(s, '考点说明单独复核', dict(key=key, status=event['status'], reason=event['reason']))
        if s['status'] != 'repair':
            return True
    return False
