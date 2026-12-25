"""Compact open review material and carry only proven, unchanged per-turn results."""
from collections import defaultdict
from copy import deepcopy
import json

import contracts
import evidence
import qa_contract as qa
from native_session import Unavailable
from review_state import digest, flatten, runtime_changed

# Indices always refer to an earlier row of *this* open request and the same path.
# Never intern user speech, checks, result bindings or any part of a blind request.
_FIELDS = {
    '': ('brief',),
    'draft': ('environment','contract','case_outline','completion','effective_completion','goal','expected_behavior','preconditions'),
    'visible': ('tools','history'),
}
_SHARED = (' 部分重复字段以 {"$same":N} 表示。N 从 1 开始，引用本次输入数组第 N 项同名同路径的完整字段。'
           '只共享该字段，每题仍按自己的 ref、stamp、原话、约束和判据独立核验，不得沿用其他题的答案。')


def _fields(row):
    for parent, fields in _FIELDS.items():
        obj = row.get(parent) if parent else row
        if isinstance(obj, dict):
            for name in fields:
                if name in obj:
                    yield obj, (parent, name)


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',',':')))


def unpack(rows):
    result = deepcopy(rows)
    for i, row in enumerate(result):
        for obj, (parent, name) in _fields(row):
            value = obj[name]
            if not isinstance(value, dict) or set(value) != {'$same'}:
                continue
            n = value['$same']
            if type(n) != int or not 1 <= n <= i:
                raise ValueError('开卷共享字段未引用先前的题目')
            ref = rows[n-1].get(parent) if parent else rows[n-1]
            if (not isinstance(ref, dict) or name not in ref or
                    isinstance(ref[name],dict) and set(ref[name]) == {'$same'}):
                raise ValueError('开卷共享字段来源缺失或包含递归引用')
            obj[name] = deepcopy(ref[name])
    return result


def pack(rows):
    if len(rows) < 2:
        return rows, ''
    result = deepcopy(rows)
    first = {}
    for index, row in enumerate(result,1):
        for obj, path in _fields(row):
            name = path[-1]
            value = obj[name]
            if isinstance(value,dict) and set(value) == {'$same'}:
                return rows, ''
            if _size(value) < 80:
                continue
            prior = first.setdefault((path,digest(value)), index)
            if prior != index:
                obj[name] = {'$same':prior}
    if _size(result) + _size(_SHARED) >= _size(rows) or digest(unpack(result)) != digest(rows):
        return rows, ''
    return result, _SHARED


def affected_sessions(before, after, keys):
    """Close over both graphs, including removed edges and case-wide goals."""
    touched = {k.split('/')[0] for k in keys}
    edges = defaultdict(set)
    for doc in (before,after):
        for component in evidence.related_sessions(doc):
            if component:
                anchor = next(iter(component))
                for sid in component:
                    edges[sid].add(anchor)
                    edges[anchor].add(sid)
    pending = list(touched)
    while pending:
        added = edges[pending.pop()] - touched
        touched.update(added)
        pending.extend(added)
    return touched


def _scope(s):
    return digest([s['id'],s['mode'],s['purpose'],s['frozen'],s['request'],s.get('parts'),s.get('quotas')])


def record(s, role, keys, rows, answers, trace):
    """Only called after the provider receipt, row bindings and response were validated."""
    scope = _scope(s)
    records = s.setdefault('qa_proofs',{}).setdefault(role,{})
    for key,row,item in zip(keys,rows,answers,strict=True):
        proof = dict(trace, cycle=s['cycle'], scope=scope, input=digest(row), output=digest(item),
                     ref=item['ref'], stamp=item['stamp'])
        local = key
        if '_pipeline_group' in s:
            # The worker uses composite keys. Persist the original local ID and
            # the actual author group separately, even for identical text.
            group, local = key
            if role != 'blind' or group not in s['_pipeline_group'] or key in records:
                raise ValueError('盲审题号与送审组别不符')
            proof['group'] = group
        proof['binding'] = digest([role,local,proof])
        records[key] = proof


def verify_results(store, s, *, initial=False):
    """Match each active conclusion to its own receipt before report or release.

    A single mixed request may cover multiple groups with identical local IDs.
    A batch-wide set of outputs cannot detect swapped conclusions.
    """
    from reply_trials import evaluate
    evaluate(s, store)
    proofs = s.get('qa_proofs') or {}
    keys = set(flatten(s['doc']))
    scope = _scope(s)
    required = {}
    for role, results in (('blind', s['seals']), ('review', s['review'])):
        records = proofs.get(role, {})
        if not keys or set(records) != keys or set(results) != keys:
            raise ValueError('逐轮质检凭据未覆盖所有题号')
        for key, proof in records.items():
            if not isinstance(proof, dict):
                raise ValueError('逐轮质检凭据格式错误')
            value = results[key]
            if role == 'blind':
                if proof.get('input') != value.get('input'):
                    raise ValueError('盲审回执与封存输入不一致')
                value = value.get('value')
            call = proof.get('call')
            cycle = proof.get('cycle')
            body = {k:v for k,v in proof.items() if k != 'binding'}
            if (not isinstance(value, dict) or not call or proof.get('scope') != scope
                    or type(cycle) != int or not 0 <= cycle <= s['cycle']
                    or proof.get('binding') != digest([role,key,body])
                    or proof.get('output') != digest(value)
                    or proof.get('ref') != value.get('ref') or proof.get('stamp') != value.get('stamp')
                    or not proof.get('receipt') or proof['receipt'] != s['receipt_hashes'].get(call)):
                raise ValueError(key + ' 的质检结论与逐轮回执不匹配')
            if 'group' in proof:
                loc = s.get('numbering', {}).get(key, {})
                if (role != 'blind' or proof['group'] != loc.get('group')
                        or proof.get('local') != loc.get('local') or loc.get('global_key') != key):
                    raise ValueError('盲审回执与合并题号不一致')
            original_role, answers = required.setdefault(call, (role, {}))
            if original_role != role or not proof.get('ref') or proof['ref'] in answers:
                raise ValueError('逐轮回执角色错误或重复引用')
            answers[proof['ref']] = proof['output']
    designs = {}
    with store.connect() as db:
        for call, raw, meta in db.execute('SELECT key,result,receipt FROM calls WHERE job=?', (s['id'],)):
            receipt = json.loads(meta)
            if not isinstance(receipt, dict) or digest(receipt) != s['receipt_hashes'].get(call):
                raise ValueError('质检回执缺失或与原记录不一致')
            if initial:
                role = receipt.get('role')
                model = s['frozen']['author' if role == 'author' else 'reviewer']
                if role not in ('author', 'blind', 'review') or receipt.get('model') != model:
                    raise ValueError('首审回执角色或模型不匹配')
            if call not in required:
                if s['mode'] == 'create' and receipt.get('role') == 'author':
                    result = json.loads(raw)
                    if (isinstance(result, dict) and isinstance(result.get('blueprint'), list)
                            and receipt.get('model') == s['frozen']['author']):
                        designs[digest(result)] = result['blueprint']
                continue
            role, expected = required.pop(call)
            result = json.loads(raw)
            if (receipt.get('model') != s['frozen']['reviewer'] or receipt.get('role') != role
                    or receipt.get('status') != 'completed' or receipt.get('output') != digest(result)
                    or not isinstance(result, dict) or not isinstance(result.get('items'), list)):
                raise ValueError('独立质检回执角色、模型或输出与原始记录不符')
            actual = {item.get('ref'):digest(item) for item in result['items'] if isinstance(item, dict)}
            # An earlier response may contain additional rows that were later rechecked.
            if len(actual) != len(result['items']) or not expected.items() <= actual.items():
                raise ValueError('逐题结论未出现在对应的质检回执中')
    if required:
        raise ValueError('逐题质检回执缺失')
    if s['mode'] == 'create':
        _verify_designs(s, designs)
        expected = contracts.question_review.checks_by_key(s)
        for key, answer in s['review'].items():
            contracts.question_review.validate(expected.get(key,{}), answer)


def _verify_designs(s, designs):
    # Model output can be unordered. Recover the original slot order before
    # comparing to the frozen plan, so two legitimate designs cannot trade IDs.
    plan = s['frozen']['plan']
    if len(plan) != len(s['blueprints']):
        raise ValueError('考点与冻结计划的组数不一致')
    ordered_briefs = []
    for i, (part, group) in enumerate(zip(plan, s['blueprints'], strict=True), 1):
        brief = contracts.brief(s, part, i)
        rows = contracts.bind([dict(slot=n+1) for n in range(part['turns'])],
                              [s['id'], 0, digest(brief)], 'author')
        source = designs.get(group['receipt'])
        if not source or group['brief'] != brief or contracts.order(rows, source) != group['plan']:
            raise ValueError('考点与原交稿回执或题号顺序不一致')
        ordered_briefs.extend([brief] * len(rows))
    if s['briefs'] != dict(zip(flatten(s['doc']), ordered_briefs, strict=True)):
        raise ValueError('原始分组委托与题号顺序不一致')


def bind_groups(s, parts):
    """Rebind locally sealed answers only through the verified session/turn mapping."""
    groups = s.get('group_blind', {})
    if not groups:
        return
    index = {(item['group'], item['local']): key for key,item in s['numbering'].items()}
    mapped = {}
    scope = _scope(s)
    for i, doc in enumerate(parts, 1):
        saved = groups.get(str(i), {})
        proofs = saved.get('proofs', {})
        if saved.get('source') != digest(doc) or set(proofs) != set(flatten(doc)):
            raise Unavailable('分组盲审与保存的题稿不匹配')
        for local, proof in proofs.items():
            key = index.get((i,local))
            body = {k:v for k,v in proof.items() if k != 'binding'}
            if (not key or key in mapped or proof.get('group') != i or proof.get('scope') != scope
                    or proof.get('cycle') != 0 or proof.get('binding') != digest(['blind',local,body])):
                raise Unavailable('分组盲审凭据与题号或摘要不符')
            body['local'] = local
            mapped[key] = dict(body, binding=digest(['blind',key,body]))
    if set(mapped) != set(s['numbering']) or len({(p['call'],p['ref']) for p in mapped.values()}) != len(mapped):
        raise Unavailable('分组盲审结论重复或未完整映射')
    s['early_blind'] = mapped


def retain(s, edited, changed, *, ruling=None):
    """Discard live approvals on edit. Only keep candidates for the next cycle."""
    s.pop('qa_prior',None)
    proofs = s.pop('qa_proofs',{})
    if (not proofs or s['mode'] not in ('create','revise') or s['purpose'] == 'holdout'
            or s['frozen'].get('provider') != 'native' or not s['frozen'].get('incremental', True)
            or runtime_changed(s['doc'],edited) or s.get('design_history')
            or any(not i.get('key') for i in s['issues'])):
        return
    # Unchanged past rulings already participated in their own independent check.
    # Their exact text is also part of each open-review input.
    challenges = set(s.get('decisions',{})) if ruling is None else {ruling}
    questioned = set(s.get('flags',{})) | challenges | set(s.get('isolated',[]))
    if '' in questioned:
        return
    old,new = flatten(s['doc']),flatten(edited)
    if list(old) != list(new):
        return
    # A change to a source relationship invalidates even an apparently identical
    # blind view. A scoring-only change does not disclose any new facts to B.
    topology = {k for k in old if old[k].get('sources') != new[k].get('sources')}
    blind_block = affected_sessions(s['doc'], edited, topology | questioned)
    # Edits and explicit challenges invalidate their entire dependency component.
    # A prior finding on an unchanged row must itself be answered again. It does
    # not change other rows' evidence unless their expanded material also changes.
    open_block = affected_sessions(s['doc'], edited, set(changed) | questioned)
    outstanding = {q['key'] for q in s['issues']}
    keep = {'blind':{},'review':{}}
    for key in old:
        sid = key.split('/')[0]
        for role, blocked, item in [('blind',blind_block,s['seals'].get(key,{}).get('value')),
                                    ('review',open_block,s['review'].get(key))]:
            if role == 'review' and key in outstanding:
                continue
            proof = proofs.get(role,{}).get(key)
            if sid not in blocked and proof and item and proof.get('output') == digest(item):
                keep[role][key] = proof
    if ruling and s['mode']=='revise' and s.get('design_origin'):
        keep['design'] = s['design_origin']
    s['qa_prior'] = keep


def reusable(store, s, role, rows, *, opener=False):
    """Require the original ledger, role, model, row and exact expanded input."""
    if s.get('sample_probe') or s.get('purpose') == 'holdout':
        return {}
    if opener:
        if role!='blind' or s['cycle'] or s['mode']!='create' or s.get('revisions') or s.get('flags') or s.get('decisions'):
            return {}
        proofs=s.get('early_blind',{})
    else:
        if not s['cycle'] or not s.get('qa_prior'):
            return {}
        proofs=s['qa_prior'].get(role,{})
    if not proofs:
        return {}
    scope = _scope(s)
    results,calls = {},{}
    for key,p in proofs.items():
        if p.get('binding') != digest([role,key,{k:v for k,v in p.items() if k!='binding'}]):
            raise Unavailable('逐题复用凭据与题号或摘要不符')
        if opener:
            location = s.get('numbering',{}).get(key,{})
            if (location.get('group'),location.get('local'),location.get('global_key')) != (p['group'],p['local'],key):
                raise Unavailable('分组盲审与合并题号不符')
        if (key not in rows or p['scope'] != scope or p['input'] != digest(rows[key])
                or (p['cycle'] != 0 if opener else p['cycle'] >= s['cycle'])):
            continue
        call = p['call']
        if p['receipt'] != s.get('receipt_hashes',{}).get(call):
            raise Unavailable('原始质检回执未绑定到当前批次')
        if call not in calls:
            saved = store.recall(s['id'],call)
            if not saved:
                raise Unavailable('复用所需的质检回执缺失')
            raw,r = saved
            if (r.get('role')!=role or r.get('model')!=s['frozen']['reviewer'] or
                    r.get('status')!='completed' or r.get('output')!=digest(raw)):
                raise Unavailable('复用的模型、角色或交稿不一致')
            calls[call] = digest(r),{a['ref']:a for a in raw['items']}
        stamp,answers = calls[call]
        answer = answers.get(p['ref'])
        if not answer or stamp != p['receipt'] or answer.get('stamp')!=p['stamp'] or digest(answer)!=p['output']:
            raise Unavailable('复用逐轮答复与原始回执不符')
        if role=='blind':
            evidence.validate_items({'items':[answer]},1,['expect','alternative','unknown'])
            qa.targets(rows[key],answer)
        else:
            evidence.parse_review({'items':[answer]},1)
            contracts.alignment(rows[key],answer)
        results[key] = answer
    if results:
        s.setdefault('qa_proofs',{}).setdefault(role,{}).update({k:proofs[k] for k in results})
    return results

