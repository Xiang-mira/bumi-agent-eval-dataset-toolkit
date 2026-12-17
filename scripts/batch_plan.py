"""Plan and join whole case groups. Internal probes never contribute to quotas."""
from copy import deepcopy
from collections import Counter
import json
import re

from dataset_io import make_grid, point, TOOLS
from review_state import flatten
from sample_cases import mapped_case, remap_batch, _REF

_TOOL_LIST=re.compile(r'(?<![A-Za-z0-9_.])(?:batch\.)?tools\s*(?:=|为|必须同序为|同序为|[:：])\s*(?=\[)')


def declared_tools(parts, request=''):
    """Resolve explicit list declarations only. Quotas and examples cannot grant capabilities."""
    scope=None
    def bind(names,label):
        nonlocal scope
        if not isinstance(names,list) or any(not isinstance(t,str) or t not in TOOLS for t in names):
            raise ValueError(f'{label} batch.tools 应为不含未知工具的数组')
        if len(names)!=len(set(names)):
            raise ValueError(f'{label} batch.tools 有重复工具')
        if scope is not None and scope!=names:
            raise ValueError(f'{label} batch.tools 与其他声明不一致，请统一整批工具清单与顺序')
        scope=list(names)
    def parse(text,label):
        for match in _TOOL_LIST.finditer(text):
            try:
                names,_=json.JSONDecoder().raw_decode(text,match.end())
            except ValueError as exc:
                raise ValueError(f'{label} batch.tools 必须是合法的 JSON 数组') from exc
            bind(names,label)
    parse(request,'整批')
    for i,part in enumerate(parts or [],1):
        label=f'第{i}组'
        if 'tools' in part:
            bind(part['tools'],label)
        parse(part.get('request',''),label)
    return scope


def tool_failures(doc,scope):
    """Exact frozen inventory is checked even if no tool happens to be called."""
    if scope is None:
        return []
    batch=doc.get('batch') if isinstance(doc,dict) else None
    if not isinstance(batch,dict) or batch.get('tools')!=scope:
        return ['batch.tools 与冻结声明不符，必须同序为 '+json.dumps(scope,ensure_ascii=False)]
    return []


def volumes(total,maximum):
    if type(total)!=int or total<1 or maximum<1:
        raise ValueError('轮数应为正整数')
    first=min(total,maximum,5)
    yield first
    rest=total-first
    while rest:
        size=min(rest,maximum)
        yield size
        rest-=size


def plan(total,maximum,parts):
    if type(total)!=int or total<1 or type(maximum)!=int or maximum<1:
        raise ValueError('轮数和分组大小应为正整数')
    if parts is None:
        return [dict(turns=n,request='') for n in volumes(total,maximum)]
    if (not isinstance(parts,list) or not parts or
        any(not isinstance(p,dict) or set(p)-{'request','turns','quotas','tools'} or
            type(p.get('turns'))!=int or not 1<=p['turns']<=32 or
            not isinstance(p.get('request',''),str) for p in parts)
        or sum(p['turns'] for p in parts)!=total):
        raise ValueError('计划的各组需要完整依赖且轮数之和须等于目标')
    return parts


def merge(parts,quotas=None):
    if not parts:
        raise ValueError('没有完整会话')
    batch={}
    cases=[]
    reference={}
    rows=0
    for doc in parts:
        config=doc['batch']
        # Never merge unrelated identities, tool grants, clocks or execution contexts.
        for k,v in config.items():
            if k in ('sessions','turns','execution','quotas','purpose','notes'):
                continue
            if k in ('resolutions','followups','protect','mode','sample_note'):
                raise ValueError('新建分组不得自带豁免、保护、复核或抽样记录')
            if k in batch and batch[k]!=v:
                raise ValueError('分组间批次前提不一致 '+k)
            batch[k]=deepcopy(v)
        if reference:
            for k in ('identity','profile','timezone','memory','initial_state','date','environment','tools','schema','revision'):
                if reference.get(k)!=config.get(k):
                    raise ValueError('合并不能替其他分组增加授权或更改前提 '+k)
        reference=config
        renumber={c['sample_id']:f'Session-{len(cases)+i:03d}' for i,c in enumerate(doc['cases'],1)}
        if len(renumber)!=len(doc['cases']):
            raise ValueError('分组内出现重复题号')
        for case in doc['cases']:
            cases.append(mapped_case(case,renumber,rows+2))
            rows+=len(case['turns'])
        if config.get('execution'):
            local={'execution':config['execution']}
            remap_batch(local,renumber,group=True)
            batch.setdefault('execution',[]).extend(local['execution'])
    batch.update(sessions=len(cases),turns=rows)
    if quotas:
        batch['quotas']=quotas
    return dict(batch=batch,cases=cases)


def _verified_turn(before, after, mapping):
    """Compare dialogue and score text against original tokens, independent of mapped_case."""
    def matches(original, current, dialogue):
        if not isinstance(original,str) or not isinstance(current,str):
            return False
        start=0
        chunks=[]
        for token in _REF.finditer(original):
            if dialogue and not re.match(r'\s*/?\s*T\d{2,}(?!\d)',original[token.end():],re.I):
                continue  # Bare IDs in speech may be product or parcel numbers.
            target=mapping.get('Session-'+token[2])
            if not target:
                return False
            chunks.extend((original[start:token.start(2)],target.removeprefix('Session-')))
            start=token.end(2)
        chunks.append(original[start:])
        return ''.join(chunks)==current
    if any(not matches(before.get(k,''),after.get(k,''),True) for k in ('text','reply')):
        return False
    left,right=before.get('points',{}),after.get('points',{})
    if left.keys()!=right.keys():
        return False
    for dim, pairs in left.items():
        if len(pairs)!=len(right[dim]):
            return False
        for old,new in zip(pairs,right[dim]):
            a,b=point(old),point(new)
            if any(not matches(a.get(k),b.get(k),False) for k in ('yes','no')):
                return False
    return True


def numbering(parts, merged):
    """Verify the actual rewrite, including the target of each backward reference."""
    offset = 0
    result = {}
    for index, part in enumerate(parts, 1):
        mapping = {}
        seen = {}
        for n, case in enumerate(part['cases'], 1):
            local = f'Session-{n:03d}'
            if case['sample_id'] != local:
                raise ValueError('分组会话编号须从 Session-001 连续递增')
            mapping[local] = f'Session-{offset+n:03d}'
        for case in part['cases']:
            sid = case['sample_id']
            current = merged['cases'][offset]
            if current['sample_id'] != mapping[sid] or len(current['turns']) != len(case['turns']):
                raise ValueError('合并会话编号或轮次不匹配')
            for n, (before, after) in enumerate(zip(case['turns'], current['turns'], strict=True), 1):
                local = f'{sid}/T{n:02d}'
                key = f'{mapping[sid]}/T{n:02d}'
                refs = before.get('sources', [])
                if (any(r not in seen for r in refs) or [seen[r] for r in refs] != after.get('sources', [])
                        or not _verified_turn(before,after,mapping)):
                    raise ValueError('合并前后的题面、判据或来源引用不一致 '+key)
                result[key] = dict(group=index, local=local, global_key=key,
                                   local_sources=list(refs), sources=list(after.get('sources', [])))
                seen[local] = key
            offset += 1
    if offset != len(merged['cases']):
        raise ValueError('合并会话数量不匹配')
    return result


def group_failures(doc, parts, tool_scope=None):
    """Recheck the original per-group limits after joining or revising complete cases."""
    failures=tool_failures(doc,tool_scope if tool_scope is not None else declared_tools(parts))
    if failures:
        return failures
    if not parts or not any(part.get('quotas') for part in parts):
        return []
    from bumi import check_targets
    rows = make_grid(doc)
    cases = iter(doc['cases'])
    offset = 0
    for index, part in enumerate(parts, 1):
        group, count = [], 0
        while count < part['turns']:
            case = next(cases, None)
            if case is None or not case['turns']:
                return [f'第{index}组缺少完整会话']
            group.append(case)
            count += len(case['turns'])
        if count != part['turns']:
            return [f'第{index}组与已冻结的会话边界不一致']
        if part.get('quotas'):
            findings = []
            local = dict(batch=dict(doc['batch'], quotas=part['quotas']), cases=group)
            check_targets(local, rows[offset:offset+count], findings)
            failures.extend(f"第{index}组 {issue['code']} {issue['reason']}" for issue in findings)
        offset += count
    if next(cases, None) is not None or offset != len(rows):
        return ['合并后的题稿与已冻结的分组数量不匹配']
    return failures


def classify(old,updated,problems,approved=False):
    """Prohibit weakening an objective as a way of 'fixing' a rubric."""
    if approved:
        return
    if old.get('text')!=updated.get('text') or old.get('task')!=updated.get('task'):
        raise ValueError('改动用户原话或考查任务需要明确授权')
    if set(old.get('points',{}))-set(updated.get('points',{})):
        raise ValueError('不得删除原有考查维度')
    if old.get('difficulty')!=updated.get('difficulty') and not any(
            p['code'].startswith('DIFF-') or p['field'] in ('difficulty','D') or p['code']=='DIFF-01' for p in problems):
        raise ValueError('未经定档纠错授权，不得改变难度')
    for dimension,ps in old.get('points',{}).items():
        if len(updated.get('points',{}).get(dimension,[]))<len(ps) and not any(
            p['code'] in ('POINT-05','TOOL-23') for p in problems):
            raise ValueError('不能通过删除条款消除告警')


def summary(doc,issues,changed):
    rows=make_grid(doc)
    keys=set(flatten(doc))
    by_key={p['key'] for p in issues if p.get('key')}
    if any(not p.get('key') for p in issues):
        by_key=keys
    return dict(sessions=len(doc['cases']),turns=len(rows),affected=len(keys&by_key),
                changed=len(set(changed)&keys),difficulty=dict(Counter(r[3] for _,r in rows)),
                scenes=dict(Counter(r[1] for _,r in rows)),
                tasks=dict(Counter(r[2] for _,r in rows)),
                quotas=doc['batch'].get('quotas',{}))
