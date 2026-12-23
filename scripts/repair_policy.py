"""Propose narrowly provable changes to A. Ambiguous intent, authority and quotas stay for C2."""
from copy import deepcopy
import re
from check_dependencies import normal, policy, TURN_FIELDS, MODES, tool_mismatch
from design_checks import count_tests, _delays
from dataset_io import LEVELS, point
from review_state import reason_valid


def format_hint(data):
    """Show A the editable surface once per request, not once per turn."""
    text=(' changes 仅允许以下轮次字段：'+','.join(sorted(TURN_FIELDS))+
          '。顶层输入的 brief、contract、evidence_plan、context 只读，不能把它们复制到轮次。'
          '不能修改考点设计来规避缺陷，不能加入只读字段。')
    if any(x.get('context',{}).get('tools') or 'tool_policy' in x['turn'] for x in data):
        text+=(' tool_policy.mode 只用 '+','.join(MODES)+
               '。每项调用必须显式写 arguments 对象，不猜参数。仅明确禁止全部工具时用 forbidden，'
               '不得把禁止查读数、改设置等局部限制扩成全禁。按原话核实允许的操作和各项限制，'
               '无法用现有契约表达时不要发明权限或宣称已验证。修改策略须同步 points.tools、calls 和会话完成条件。'
               'required 和 optional 都要列调用和工具正负判据。forbidden 必须 calls=[] 且 points.tools='
               '[["本轮禁止任何工具调用。","调用了任一工具。"]]。not_applicable 为空清单、无工具判据。'
               'required_checks 不可引用工具评分组或虚构的 t1_tools_1。'
               'auto_tools_N 仅在对应轮有 required、forbidden 或 v3 optional 策略时存在。'
               '不改变完成条件时省略 case_changes。')
    return text


# Only direct unconditional instructions. A policy proposed by A or wording
# introduced in its rewrite cannot establish a new all-tools prohibition.
_ALL_TOOLS = re.compile(
    r'(?:请|麻烦)?(?:你)?(?:本轮|这轮|这次|现在)?(?:请)?'
    r'(?:(?:禁止|别|不要|不许|不得|不准|不|不用)(?:再)?(?:使用|调用|动)(?:任何|一切)?工具'
    r'|禁止任何工具调用|任何工具都(?:不要|别|不许)(?:用|调用))')


def explicit_ban(text):
    # Reject partial verbs, reported speech, reversals and conditional permissions.
    if not isinstance(text, str) or re.search(
            r'除|例外|但|不过|改口|改主意|允许|可以|可查|可用|只准|只许|若|如果|要是|只要|先别|仅当|'
            r'只限|只禁|转述|台词|复述|改写|翻译|示例|假设|改成|改为|刚才|之前|说过|[“”「」『』"‘’？?]', text):
        return False
    clauses = re.split(r'[，,。！!；;]', text.strip(' 。！!；;'))
    return any(_ALL_TOOLS.fullmatch(c.strip()) for c in (clauses[0], clauses[-1]))


def tool_edit(old, edit):
    """Check the merged row. Only fill deterministic fields on a private copy."""
    delta = edit['changes']
    if not {'points','tool_policy'} & delta.keys():
        return ''
    new = dict(old, **delta)
    p = policy(new)
    points = new.get('points')
    if not isinstance(points, dict):
        return 'points 必须包含完整评分维度'
    if p.get('mode') == 'forbidden':
        entering = policy(old).get('mode') != 'forbidden'
        if entering and (old.get('text') != new.get('text') or not explicit_ban(old.get('text',''))):
            return ('原题未确认禁止全部工具。不得将局部限制扩为 forbidden，'
                    '按原话分别核对限制，保留合法路径。无法表达时留待人工核实')
        if 'calls' not in p and 'tool_policy' in delta:
            p['calls'] = []
        if p.get('calls') == [] and 'tools' not in points:
            if (entering and policy(old).get('mode') == 'not_applicable'
                    and not old.get('points',{}).get('tools')):
                delta['points'] = points = dict(points, tools=[['本轮禁止任何工具调用。','当轮调用了任一工具。']])
            elif not entering and old.get('points',{}).get('tools'):
                delta['points'] = points = dict(points, tools=deepcopy(old['points']['tools']))
    if not isinstance(p.get('calls'),list):
        return 'tool_policy.calls 必须是数组'
    return tool_mismatch(p, points)


def align_completion(before, after, batch):
    """Extend a pre-existing all-checks list only by new mandatory tool checks."""
    from author_structure import standard_checks
    original = before.get('completion')
    if not isinstance(original, dict) or after.get('completion') != original:
        return
    checks = original.get('required_checks')
    v3 = batch.get('schema') == 'v3'
    if not isinstance(checks, list) or not checks:
        return
    added = {f'auto_tools_{n}' for n,(old,new) in enumerate(zip(before['turns'],after['turns']),1)
             if policy(old).get('mode') == 'not_applicable'
             and policy(new).get('mode') in ('forbidden','required')}
    if not added:
        return
    try:
        if checks != standard_checks(before,v3=v3):
            return
        updated = standard_checks(after,v3=v3)
    except (TypeError, KeyError, IndexError, AttributeError, ValueError):
        return  # Leave malformed proposals to the normal validation path.
    if updated and [c for c in updated if c not in added] == checks and added.issubset(updated):
        after['completion'] = dict(original, required_checks=updated)


def validate_structure(key,old,new):
    extra=set(new)-TURN_FIELDS
    missing=set(old)-set(new)
    if extra or missing:
        detail='新增或只读字段' if extra else '缺少字段'
        raise ValueError(f'{key} 请保留完整轮次，不能添加未定义字段或删除原有字段。{detail} '
                         +', '.join(sorted(extra or missing))[:120])
    if old.get('tool_policy')==new.get('tool_policy'):
        return
    policy_value=new.get('tool_policy')
    if not isinstance(policy_value,dict) or policy_value.get('mode') not in MODES:
        raise ValueError(f'{key} tool_policy.mode 必须是 '+', '.join(MODES))
    calls=policy_value.get('calls',[])
    if not isinstance(calls,list):
        raise ValueError(f'{key} tool_policy.calls 必须是数组')
    for n,call in enumerate(calls,1):
        if not isinstance(call,dict) or not isinstance(call.get('arguments'),dict):
            raise ValueError(f'{key} 第 {n} 个工具调用缺少有效的 arguments 对象')


def context(doc,key,turns,case,facts=None):
    """Repair needs the original question and dependencies, not only the affected sentence."""
    turn=turns[key]
    sid,number=key.rsplit('/T',1)
    earlier={f'{sid}/T{i:02}':row['text'] for i,row in enumerate(case['turns'][:int(number)-1],1)}
    earlier.update({ref:turns[ref]['text'] for ref in turn.get('sources',[]) if ref in turns and ref!=key})
    return dict(preceding=earlier,preceding_speakers={ref:turns[ref].get('speaker','A') for ref in earlier},
                preceding_security={ref:turns[ref]['security'] for ref in earlier if turns[ref].get('security')},
                speaker=turn.get('speaker','A'),goal=case.get('task_goal'),facts=(facts or {}).get(key,[]),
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
                if (field in ('tools','context_memory','reply') and t['points'].get(field) and
                    isinstance(value,list) and len(value)==2 and value[0] not in LEVELS and reason_valid(value[1])):
                    value[0]=t['difficulty']
                    proposed['basis']=basis
    if {'DIFF-01','DIFF-03'} & codes:
        tiers=set()
        for key in ('tools','context_memory','reply'):
            if t.get('primary') not in (None,key):continue
            value=t.get('basis',{}).get(key)
            if (t['points'].get(key) and isinstance(value,list) and len(value)==2 and
                    value[0] in LEVELS and reason_valid(value[1])):
                tiers.add(value[0])
        slots=normal(t)
        if not t.get('complexity') and not t.get('basis',{}).get('tools') and isinstance(slots,list) and len(slots) in (1,2,3) and t['points'].get('tools') and t.get('primary') in (None,'tools'):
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
        active=[f for f in ('context_memory','reply') if old['points'].get(f)]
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
