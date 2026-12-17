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
    'draft': ('environment','contract','case_outline','completion','goal','expected_behavior','preconditions'),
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
        proof['binding'] = digest([role,key,proof])
        records[key] = proof


def retain(s, edited, changed):
    """Discard live approvals on edit. Only keep candidates for the next cycle."""
    s.pop('qa_prior',None)
    proofs = s.pop('qa_proofs',{})
    if (not proofs or s['mode'] not in ('create','revise') or s['purpose'] == 'holdout'
            or s['frozen'].get('provider') != 'native' or not s['frozen'].get('incremental', True)
            or runtime_changed(s['doc'],edited) or s.get('design_history')
            or any(not i.get('key') for i in s['issues'])):
        return
    questioned = set(s.get('flags',{})) | set(s.get('decisions',{})) | set(s.get('isolated',[]))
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
    s['qa_prior'] = keep


def reusable(store, s, role, rows, *, opener=False):
    """Require the original ledger, role, model, row and exact expanded input."""
    if s.get('sample_probe') or s.get('purpose') == 'holdout':
        return {}
    if opener:
        if role!='blind' or s['cycle'] or s['mode']!='create' or s.get('revisions') or s.get('flags') or s.get('decisions'):
            return {}
        proofs=s.get('probe_proofs',{}).get(role,{})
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

