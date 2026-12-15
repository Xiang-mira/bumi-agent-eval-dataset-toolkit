"""Propose narrowly provable changes to A. Ambiguous intent, authority and quotas stay for C2."""
from copy import deepcopy
import re
from check_dependencies import normal, policy
from design_checks import count_tests, _delays
from dataset_io import LEVELS, point
from review_state import reason_valid


def context(doc,key,turns,case,facts=None):
    """Repair needs the original question and dependencies, not only the affected sentence."""
    turn=turns[key]
    sid,number=key.rsplit('/T',1)
    earlier={f'{sid}/T{i:02}':row['text'] for i,row in enumerate(case['turns'][:int(number)-1],1)}
    earlier.update({ref:turns[ref]['text'] for ref in turn.get('sources',[]) if ref in turns and ref!=key})
    return dict(preceding=earlier,goal=case.get('task_goal'),facts=(facts or {}).get(key,[]),
                tools=doc['batch'].get('tools',[]),memory=doc['batch'].get('memory') is True,
                local_id=key,preconditions=case.get('preconditions'))


def suggestions(t,issues):
    codes={i['code'] for i in issues}
    proposed={}
    p=policy(t)
    calls=p.get('calls',[])
    if not isinstance(calls,list) or not all(isinstance(c,dict) for c in calls):
        return {}
    if 'DIFF-02' in codes and t.get('difficulty') in LEVELS and 'DIFF-03' not in codes:
        basis=deepcopy(t.get('basis',{}))
        if isinstance(basis,dict):
            for field,value in basis.items():
                if (field in ('intent','context_memory','reply') and t['points'].get(field) and
                    isinstance(value,list) and len(value)==2 and value[0] not in LEVELS and reason_valid(value[1])):
                    value[0]=t['difficulty']
                    proposed['basis']=basis
    if {'DIFF-01','DIFF-03'} & codes:
        tiers=set()
        for key in ('intent','context_memory','reply'):
            if t.get('primary') not in (None,key):continue
            value=t.get('basis',{}).get(key)
            if (t['points'].get(key) and isinstance(value,list) and len(value)==2 and
                    value[0] in LEVELS and reason_valid(value[1])):
                tiers.add(value[0])
        slots=normal(t)
        if isinstance(slots,list) and len(slots) in (1,2,3) and t['points'].get('tools') and t.get('primary') in (None,'tools'):
            tiers.add(LEVELS[len(slots)-1])
        if len(tiers)==1:
            proposed['difficulty']=tiers.pop()
    if 'MEM-01' in codes and not t['points'].get('context_memory') and not t.get('sources'):
        proposed['context']=''
    if 'TOOL-01' in codes and p.get('mode')=='forbidden' and calls:
        criteria=' '.join(point(i)['yes'] for i in t['points'].get('tools',[]))
        if re.search('不调用|零调用|不发起|不用工具|无需工具|禁止调用',criteria):
            proposed['tool_policy']=dict(p,calls=[])
    if 'TOOL-20' in codes and re.search('从现在起|改到|改为|改成',t['text']) and '推迟' not in t['text']:
        delays=_delays(t['text'])
        indices=[i for i,c in enumerate(calls) if c.get('name')=='modify_reminder'
                 and type(c.get('arguments',{}).get('delay_seconds'))==int]
        if len(indices)==len(delays)==1:
            proposed['tool_policy']=deepcopy(p)
            proposed['tool_policy']['calls'][indices[0]]['arguments']['delay_seconds']=delays.pop()
    if 'BR-08' in codes and re.search('只有一条|唯一一条|仅有一条',t['text']):
        branches=deepcopy(t.get('branches',[]))
        ids={c.get('condition',{}).get('branch') for c in calls if c.get('name')=='modify_reminder'
             and c.get('condition',{}).get('when')=='met'}
        tests=[p for b in branches if b['id'] in ids and re.search('唯一|只有一条|恰好一条',b.get('requirement',''))
               for p in count_tests(b.get('predicate')) if p['source'].get('tool')=='get_reminders']
        if len(tests)==1 and tests[0]['value']!=1:
            tests[0]['value']=1
            proposed['branches']=branches
    return proposed


def bounded_change(old,new,risks):
    """Do not accept an unrelated rewrite for a simple, closed repair."""
    minimal=suggestions(old,risks)
    if not minimal:
        return new
    # A mislabeled tier can be restored without changing the problem or its evidence.
    if (set(minimal)=={'difficulty'} and old.get('difficulty')!=minimal['difficulty']
            and any(r['code']=='DIFF-03' for r in risks)
            and all(r['code']=='DIFF-03' or
                    (r['code']=='SEM-01' and re.fullmatch(r'(?:(?:draft\.)?turn\.)?difficulty|D|难度',str(r.get('field',''))))
                    for r in risks)
            and all(r.get('decision','repair')=='repair' for r in risks)
            and all(old.get(k)==v for k,v in new.items() if k!='review')
            and not old.get('tool_policy',{}).get('calls')):
        active=[f for f in ('intent','context_memory') if old['points'].get(f)]
        basis=old.get('basis',{})
        if active and all(isinstance(basis.get(f),list) and len(basis[f])==2
                          and basis[f][0]==minimal['difficulty'] and reason_valid(basis[f][1]) for f in active):
            return dict(old,difficulty=minimal['difficulty'])
    relevant=set(minimal)
    if 'difficulty' in minimal:
        relevant.add('basis')
    if relevant&{'branches','tool_policy'}:
        relevant.update({'branches','tool_policy','normal','tool_score_groups','points','reply','evidence','rules'})
    relevant.add('review')
    # The model remains responsible for open semantic issues. Narrow only when it agreed on all facts.
    if (all(new.get(k)==value for k,value in minimal.items()) and
        not any(i['code']=='SEM-01' and not any(f in str(i['field']) for f in relevant) for i in risks)):
        return dict(old,**{k:v for k,v in new.items() if k in relevant})
    return new
