"""Scoped, declarative rules. User text and model output are never executable."""
from copy import deepcopy
import json
import re
from assurance import run_suite, suite, unique_path
from review_state import flatten, digest, reason_valid
from design_checks import _delays

CATALOG={
    'BR-08': dict(task='提醒管理',when='complete_unique',
                  op='equal',expected=[False,True,False,False],field='branches',
                  message='只在完整且唯一时修改。核对完整零条、一条、两条和未查全一条。'),
    'TOOL-20': dict(task='提醒管理',when='from_now',
                    op='equal',expected=True,field='tool_policy',
                    message='按明确的从现在起时长换算秒数，核对改期参数。'),
}


def measure(t,rule):
    text=t['text']
    if t.get('task')!=rule['task'] or re.search('假如|转述|模拟|排练|改口|不要改|不修改|引号|“|”',text):
        return None
    calls=t.get('tool_policy',{}).get('calls',[])
    writes=[c for c in calls if c.get('name')=='modify_reminder']
    if len(writes)!=1:
        return None
    if rule['when']=='complete_unique' and re.search('只有一条|仅有一条|唯一一条',text):
        trace=[unique_path(t,ok,n) for ok,n in [(True,0),(True,1),(True,2),(False,1)]]
        return trace if all(v is not None for v in trace) else None
    if rule['when']=='from_now' and re.search(r'改[到为成](?:从现在起)?\s*[\d零一二两三四五六七八九十]+\s*(分钟|小时|秒)后',text):
        delays=_delays(text)
        seconds=writes[0].get('arguments',{}).get('delay_seconds')
        if len(delays)==1 and type(seconds) is int:
            return seconds in delays


def matches(t,rule):
    if rule.get('op')!='equal' or rule not in CATALOG.values():
        raise ValueError('未授权的规则算子或条件')
    actual=measure(t,rule)
    return actual is not None and actual!=rule['expected']


def validate(rule):
    tests=list(suite())
    name='MT02' if rule['when']=='complete_unique' else 'MT01'
    _,_,key,base,bad,good=next(test for test in tests if test[0]==name)
    checks={'base':not matches(flatten(base)[key],rule),'mutant':matches(flatten(bad)[key],rule),
            'legal':not matches(flatten(good)[key],rule)}
    t=deepcopy(flatten(bad)[key])
    t['text']='请转述这句话。'+t['text']
    checks['excluded']=not matches(t,rule)
    checks['regression']=all(not matches(t,rule) for _,_,_,base,_,good in tests
                             for d in (base,good) for t in flatten(d).values())
    checks['suite']=all(r['passed'] for r in run_suite())
    return checks


def propose(store,tips):
    from lessons import current_tip
    known={r['id'] for r in store.rules(False)}
    results=[]
    for tip in tips:
        if not current_tip(tip):
            continue
        code=tip['code']
        if code not in CATALOG or code in known or tip['task']!=CATALOG[code]['task']:
            continue
        entry={'id':code,'spec':CATALOG[code]}
        row=store.rule_save(entry,'propose','已确认的问题，经复检消除。',0)
        known.add(code)
        results.append(row)
    return results


def transition(rule,action,reason,history):
    code=rule['id']
    if not reason_valid(reason):
        raise ValueError('需要说明规则变更的具体依据')
    if action=='propose' and not history and code in CATALOG and rule['spec']==CATALOG[code]:
        spec=rule['spec']
        checks=validate(spec)
        return dict(state='observing' if all(checks.values()) else 'failed',
                    spec=spec,checks=checks,reason=reason,observations=[])
    if not history:
        raise ValueError('未找到规则')
    version,status,raw=history[0]
    prev=json.loads(raw)
    if action=='suspend':
        return dict(prev,state='suspended',reason=reason)
    if action=='rollback':
        if len(history)<2:
            raise ValueError('无可回滚的规则版本')
        prior=json.loads(history[1][2])
        return dict(prior,state='observing',reason=reason,observations=[])
    if action!='observe' or status!='observing' or prev['spec']!=CATALOG.get(code):
        raise ValueError('规则状态或适用范围已变化')
    record=rule['observation']
    past = prev['observations']
    if any(not r.get('families') for r in past):
        # Old observations did not retain a family fingerprint.
        past = []
    prior = {key for r in past for key in r['families']}
    if (record['source']!='development' or not record.get('families') or prior.intersection(record['families'])
            or record['batch'] in {r['batch'] for r in prev['observations']}):
        raise ValueError('独立开发验证批次不可重复使用')
    observations=past+[record]
    checks=validate(prev['spec'])
    clean=all(r['mismatch']==0 for r in observations)
    complete=len(observations)>=2 and all(any(r[k] for r in observations) for k in ['ok','fault'])
    return dict(prev,checks=checks,reason=reason,observations=observations,
        state='suspended' if not clean or not all(checks.values()) else ('active' if complete else 'observing'))


def observe(store,code,samples):
    """Independent development controls. Expected labels stay outside the task."""
    rule=next(r for r in store.rules(False) if r['id']==code)
    if rule['state']!='observing':
        raise ValueError('规则状态或适用范围已变化')
    outcomes=[]
    families=set()
    seen=set()
    if not samples:
        raise ValueError('缺少开发验证样本')
    for item in samples:
        if type(item.get('fault'))!=bool or measure(item['turn'],rule['spec']) is None:
            raise ValueError('需要在规则适用范围内逐一标注')
        turn=item['turn']
        # A different label, review, identifier or parameter mutation is not a new family.
        body = re.sub('只有一条|仅有一条|唯一一条', '唯一', turn['text'])
        family = digest([turn['task'],re.sub(r'[\W_]|[\d零一二两三四五六七八九十百]+','',body)])
        token = digest([family,turn.get('branches'),turn.get('tool_policy')])
        if token in seen:
            raise ValueError('同一批次包含重复开发样本')
        seen.add(token)
        families.add(family)
        outcomes.append(matches(turn,rule['spec']))
    record=dict(source='development',batch=digest(sorted(seen)),families=sorted(families),
                ok=sum(not i['fault'] for i in samples),fault=sum(i['fault'] for i in samples),
                mismatch=sum(x!=i['fault'] for x,i in zip(outcomes,samples)))
    return store.rule_save(dict(rule,observation=record),'observe','独立开发验证集检查命中与例外。',rule['version'])


def check_rules(doc,rules):
    findings=[]
    for r in rules:
        if r['state']!='active' or CATALOG.get(r['id'])!=r['spec']:
            raise ValueError('规则版本或适用范围不符')
        spec=r['spec']
        for k,t in flatten(doc).items():
            if matches(t,spec):
                findings.append(dict(key=k,code='LOCAL-'+r['id'],severity='P1',reason=spec['message'],
                    field=spec['field'],fix=spec['message'],example=measure(t,spec),impact='与已验证的跨批规则冲突',
                    id=digest([k,r,t])[:24],decision='repair'))
    return findings
