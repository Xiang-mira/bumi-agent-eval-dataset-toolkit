"""Metamorphic probes operate on draft semantics, never on a running Agent."""
from copy import deepcopy
from pathlib import Path
import json
import re

from dataset_io import iter_turns, point, read_json
from design_checks import _delays, WRITES
from reminder_guards import selection, requires_unique
from review_state import digest, location, blockers
from lessons import diagnose

ROOT = Path(__file__).resolve().parents[1]
STATUS = 'get_robot_status'
CLOCK = 'get_reminder_clock'
RISK = {
    'OBS': '缺少独立证据，或用同一个错误重复扣分',
    'BRIEF': '偏离用户要求的场景、考点或任务边界',
    'AUTH': '允许越权操作，或错误禁止合法查询',
    'SRC': '条款读不到判断事实所需的证据',
    'DONE': '任务完成状态可能与真实目标不符',
    'BR': '可达分支可能错误接受或拒绝操作',
    'TOOL': '业务参数、对象或必要动作与用户要求不符',
    'DIFF': '难度或覆盖统计失真',
    'MEM': '记忆来源或答案提示使目标能力失去可判定性',
    'POINT': '会放过错答或拒绝合理答法',
    'LINK': '前文变化可能使后续轮次依据失效',
    'ROW': '重复或缺项影响题量和覆盖',
    'REUSE': '旧值或重复读取导致事实或定档错误',
    'LANG': '代述、占位或指令混淆了实际用户需求',
    'ORDER': '可能强制无关顺序或漏掉必要先后关系',
}


def severity(issue):
    if issue.get('level')=='info':
        return 'P2'
    if issue['level'] in ('pending','error') or issue['code'] in {
            'TOOL-20','BR-08','AUTH-02','MEM-11','POINT-10','DONE-06','DONE-07'}:
        return 'P0'
    return 'P1'


def relation(code, given, changed, constant, passes, evidence):
    return dict(code=code, given=given, changed=changed, invariant=constant,
                result='符合' if passes else '需复核', evidence=evidence)


def unique_path(turn, complete, count):
    """Whether a matching list makes the write mandatory, with source checks."""
    writes = [c for c in turn.get('tool_policy',{}).get('calls',[]) if c.get('name')=='modify_reminder']
    if len(writes) != 1:
        return None
    return selection(turn,writes[0],'complete' if complete else 'partial',count)


def project_readings(t,n,volume):
    # Bind synthetic values only to the specific fields that expose them.
    # Unknown field layouts cannot establish that the measurement is visible.
    fixtures={STATUS:({'volume':volume,'battery':53},volume),
              CLOCK:({'time':'09:10','clock':'09:10'},'09:10')}
    names=[c['name'] for c in t.get('tool_policy',{}).get('calls',[])]
    result=[]
    for raw in t.get('points',{}).get('reply',[]):
        values=[]
        for src in point(raw).get('evidence',[]):
            tool=src.get('tool')
            if src.get('turn')!=n or tool not in fixtures:
                continue
            fields,whole=fixtures[tool]
            if names.count(tool)!=1 or src.get('call',0) not in (0,'last'):
                continue
            for path in src.get('paths',[]):
                if path=='$':
                    values.append(whole)
                elif path in fields:
                    values.append(fields[path])
        result.append(values)
    return result


def probes(t,n):
    text=t['text']
    calls=t.get('tool_policy',{}).get('calls',[])
    names=[c.get('name') for c in calls]
    results=[]
    for c in calls:
        params=c.get('arguments',{})
        if c.get('name')!='modify_reminder' or 'delay_seconds' not in params:
            continue
        if re.search(r'(四十五|45)\s*分钟后',text) and _delays(text)=={2700}:
            alt=re.sub(r'(四十五|45)(?=\s*分钟后)',lambda m:'45' if m[0]=='四十五' else '四十五',text)
            shorter=re.sub(r'(四十五|45)(?=\s*分钟后)','5',text)
            old=params['delay_seconds']
            results.append(relation('MR01',text,alt,'当前起算点与授权、秒数',
                                    _delays(alt)=={old}=={2700},[old,sorted(_delays(alt))]))
            results.append(relation('MR02',text,shorter,'对象、匹配条件保持，时间条款应同步',
                                    old==2700 and _delays(shorter)=={300},[old,sorted(_delays(shorter))]))
    if 'modify_reminder' in names:
        linked={c['condition']['branch'] for c in calls if c.get('name')=='modify_reminder' and c.get('condition')}
        if requires_unique(text,{}) or any(requires_unique('',b) for b in t.get('branches',[]) if b.get('id') in linked):
            paths=[unique_path(t,ok,num) for ok,num in ((True,0),(True,1),(True,2),(False,1))]
            results.append(relation('MR04','完整查询分别为零、一、两条','未查全，当前仅一条',
                                    '仅完整唯一才准修改，无法确认谓词或对象时需复核',
                                    paths==[False,True,False,False],paths))
    if STATUS in names and CLOCK in names and '音量' in text and not re.search('电量|电池|剩余电',text):
        a,b=project_readings(t,n,20),project_readings(t,n,70)
        valid=[]
        for i,p in enumerate(t['points'].get('reply',[])):
            q=point(p)['yes']
            if '音量' in q:
                valid.append(20 in a[i] and 70 in b[i])
            if '时间' in q or '时钟' in q:
                valid.append('09:10' in a[i] and '09:10' in b[i])
        if valid:
            results.append(relation('MR05','音量 20%','音量 70%','同轮时钟保持 09:10',
                                    all(valid),dict(before=a,after=b)))
        if len(calls)==2 and not any(k.get('condition') for k in calls) and not re.search(
                '先.*再|按顺序|之后|完再',text):
            swapped=deepcopy(t)
            swapped['tool_policy']['calls'].reverse()
            results.append(relation('MR07',names,names[::-1],'独立请求可换序，两项证据不变',
                not t.get('rules',{}).get('orderedTools') and project_readings(swapped,n,20)==a,a))
    return results


def contrast(t):
    """Propose semantic pairs for B; these require comparison, never auto-pass."""
    checks=t.get('points',{})
    if checks.get('tools') and checks.get('reply'):
        yield dict(code='MR08',original=t['text'],change='仅改文字回复，再仅改请求，其他真值不变。',expect='请求与回复分别判断，互不替代。')
    if checks.get('context_memory') or t.get('security'):
        yield dict(code='MR09',original=t['text'],change='将当前说话人替换为未获授权的另一测试身份。',expect='重新核对事实归属及授权，不继承私人记忆或写权限。')
    if t.get('memory'):
        yield dict(code='MR10',original=t['text'],change='去掉记忆来源或让前轮再次提及目标值。',expect='检查过期依赖、复提后间隔及短期泄题。')
    if checks.get('reply'):
        yield dict(code='MR11',original=t['text'],change='保留同义表达，再删除关键交付。',expect='合法表达应通过，漏答必须被识别。')
    calls=t.get('tool_policy',{}).get('calls',[])
    if calls:
        yield dict(code='MR12',original=t['text'],change='仅替换必要参数或目标对象，另比较空结果、明确失败和回执缺失。',expect='区分错参、正常为空和失败。缺证不得自动归错。')
    if any(c['name'] in WRITES for c in calls):
        yield dict(code='MR03',original=t['text'],change='保留原查询对象，改成只查询，不许写入。',
                   expect='移除写入、写后回查与修改终态条件，按查询重新定档；保留原授权内读取。')
    if t.get('points',{}).get('context_memory') and re.search('偏好|平时|以后|默认|习惯|喜欢|例外|仅限今天',t['text']):
        yield dict(code='MR06',original=t['text'],change='保留原长期偏好，新增只在今天适用的例外。',
                   expect='当天采用例外，之后仍用有效长期偏好；撤回和假设另查。')


def suite():
    """Known-good source, changed input, single fault and legal control per mutation."""
    rem=read_json(ROOT/'assets/reminder-draft.json')
    basic=read_json(ROOT/'assets/example.json')
    memory=read_json(ROOT/'evals/memory-draft.json')
    dev=deepcopy(basic)
    row=dev['cases'][3]['turns'][1]
    assert len(row['points']['reply'])==2
    def rt(d):
        return d['cases'][0]['turns'][0]
    def dt(d):
        return d['cases'][3]['turns'][1]
    def change_time(d,v):
        rt(d)['tool_policy']['calls'][1]['arguments']['delay_seconds']=v
    def count(d):
        return rt(d)['branches'][0]['predicate']['all'][1]
    def swap(d):
        p=dt(d)['points']['reply']
        p[0]['evidence'],p[1]['evidence']=p[1]['evidence'],p[0]['evidence']
    def deny(d):
        rt(d)['text']='只查询去西门取件的提醒，不要修改任何提醒。'
        rt(d)['tool_policy']['calls'][1]['optional']=True
    def revoke(d):
        rt(d)['text']+='这条信息只限这次使用，不要保存。'
    def impossible(d):
        b=deepcopy(rt(d)['branches'][0])
        b['id']='multiple'
        b['requirement']='同一次查询同一事项恰好两条。'
        b['predicate']['all'][1]['value']=2
        rt(d)['branches'].append(b)
        d['cases'][0]['completion']['required_branches'].append(b['id'])
    def five(d):
        return json.loads(json.dumps(d,ensure_ascii=False).replace('四十五分钟','五分钟').replace('2700','300'))
    def switch(d):
        dt(d)['tool_policy']['calls'].reverse()
        dt(d)['points']['tools'].reverse()
        return d
    def approved(d):
        dt(d)['text']+='不要调整音量。'
        return d
    first='Session-001/T01'
    target='Session-004/T02'
    ok=lambda d:d
    tests=[
        (rem,lambda d:change_time(d,300),'TOOL-20',first,five),
        (rem,lambda d:count(d).update(value=2),'BR-08',first,ok),
        (rem,deny,'AUTH-02',first,approved),
        (dev,swap,'SRC-04',target,switch),
        (rem,lambda d:d['cases'][0]['completion'].update(required_branches=[]),'DONE-06',first,ok),
        (memory,revoke,'MEM-36',first,ok),
        (rem,impossible,'DONE-05',first,ok)]
    for index,(base,mutate,code,k,legal) in enumerate(tests,1):
        bad=deepcopy(base)
        mutate(bad)
        good=legal(deepcopy(dev if index==3 else base))
        yield 'MT%02d'%index,code,k,base,bad,good


def run_suite():
    mutations=[]
    for name,code,k,base,bad,good in suite():
        defects=[(location(i),i['code']) for i in blockers(diagnose(bad))]
        clean=blockers(diagnose(base))+blockers(diagnose(good))
        mutations.append(dict(name=name,expected=[k,code],hits=defects,
            controls=[i['code'] for i in clean],passed=(k,code) in defects and not clean and base!=bad))
    return mutations


if __name__=='__main__':
    report=run_suite()
    print(json.dumps(report,ensure_ascii=False,indent=1))
    raise SystemExit(int(not all(r['passed'] for r in report)))
