"""Plan and join whole case groups. Internal probes never contribute to quotas."""
from copy import deepcopy
from collections import Counter
import re

from dataset_io import make_grid
from review_state import flatten

ID=re.compile(r'(?<![A-Za-z0-9])Session-\d+(?!\d)')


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
    if parts is None:
        return [dict(turns=n,request='') for n in volumes(total,maximum)]
    if (not isinstance(parts,list) or not parts or
        any(not isinstance(p,dict) or set(p)-{'request','turns','quotas'} or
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
        def translate(value):
            def replace(match):
                key=match.group(0)
                if key not in renumber:
                    raise ValueError('分组依赖不完整，请将来源与目标合并生成')
                return renumber[key]
            if isinstance(value,str):
                return ID.sub(replace,value)
            if isinstance(value,list):
                return [translate(v) for v in value]
            if isinstance(value,dict):
                return {k:translate(v) for k,v in value.items()}
            return value
        for c in translate(doc['cases']):
            for t in c['turns']:
                for g in t.get('tool_score_groups',[]):
                    if isinstance(g.get('source',{}).get('row'),int):
                        g['source']['row']+=rows
            cases.append(c)
        rows+=len(make_grid(doc))
        if config.get('execution'):
            batch.setdefault('execution',[]).extend(translate(config['execution']))
    batch.update(sessions=len(cases),turns=rows)
    if quotas:
        batch['quotas']=quotas
    return dict(batch=batch,cases=cases)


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
