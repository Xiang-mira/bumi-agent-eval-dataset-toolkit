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
               '不改变完成条件时省略 case_changes。'
               '自动修订不可凭空增加新调用、次数或权限。必要时指出原策略无法容纳的合法情形。'
               '单项只读调用的 max_calls 是同目标总上限。condition 只用已有分支的 branch、when 对象，禁止填自然语言。')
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


def _delay_fix(turn):
    """One explicit duration, one write, and no uncertainty about the clock origin."""
    from design_checks import _DELAY_PREFIX, _DURATION, _JOIN
    text=re.sub(r'\s+', '', turn.get('text',''))
    if re.search(r'推迟|推后|提前|延后|往后|原定|原来|原时间|原提醒时间|基础上|大约|左右|或者|改回|不要改|不改到|别改|禁止|不是|并非|假如说',text):
        return
    if re.search(r'不要|别把|不准|不许|先不|暂不|不用改|不需要|不执行|不对|不必|改口|说错|算了|只(?:要|用)?查|只读|假设|假如|举例|比如|例如|能否|会怎样|[？?]|(?:之后|结束|完成|下班|出发|到达)(?:之?后)?[，,]?再过|[“”‘’「」『』"\x27]|[0-9一二三四五六七八九十]点|\d[:：]\d',text):
        return
    text=re.sub(r'(?<!改到)(?<!改成)(?<!改为)(?<!设在)(?<!设为)(?<!定在)(?<!调整为)(?:从现在起|从现在开始|从此刻起)', '再过',text)
    starts=[m for m in _DELAY_PREFIX.finditer(text) if _DURATION.match(text,m.end())]
    if len(starts)!=1 or _DURATION.search(text[:starts[0].start()]):
        return
    end=starts[0].end()
    while token:=_DURATION.match(text,end):
        end=token.end()
        if join:=_JOIN.match(text,end):
            end=join.end()
    if not text[end:].startswith('后') or _DURATION.search(text[end:]) or re.match(r'后(?:再|或|改到|左右)',text[end:]):
        return
    seconds=_delays(text)
    if len(seconds)!=1 or min(seconds)<=0:
        return
    policy=turn.get('tool_policy',{})
    if policy.get('mode')!='required':
        return
    writes=[(n,c) for n,c in enumerate(policy.get('calls',[]))
            if c.get('name') in ('create_reminder','modify_reminder','cancel_reminder')]
    if len(writes)!=1 or writes[0][1]['name']=='cancel_reminder':
        return
    n,write=writes[0]
    args=write.get('arguments',{})
    current=args.get('delay_seconds')
    if type(current)!=int or current in seconds or set(args)&{'due_at','trigger_at','relative_to','offset_seconds'}:
        return
    return n,seconds.pop()


def normalize_authored(doc,plan):
    """Canonicalize signed author output on a copy, retaining the old value and reason."""
    import production
    from author_retry import _redundant_scene
    from review_state import flatten
    changes=[]
    try:
        rows=flatten(doc)
        if len(plan)!=len(rows):
            return []
        for (key,turn),design in zip(rows.items(),plan):
            if _redundant_scene(turn,design):
                changes.append(dict(key=key,field='scene',before=turn.pop('scene'),after=None,
                                    reason='一级场景由冻结的二级任务唯一确定'))
            fix=_delay_fix(turn)
            if fix:
                index,value=fix
                args=turn['tool_policy']['calls'][index]['arguments']
                changes.append(dict(key=key,field=f'tool_policy.calls[{index}].arguments.delay_seconds',
                                    before=args['delay_seconds'],after=value,reason='按题面唯一的起算时间换算为秒'))
                args['delay_seconds']=value
        changes.extend(production.bind_existing(doc))
    except (KeyError,TypeError,ValueError,AttributeError,IndexError):
        pass  # The full structural gate immediately below still checks malformed drafts.
    return changes


def deterministic(turn,risks):
    if risks and all(q['code']=='TOOL-20' and q['decision']=='repair' for q in risks):
        fix=_delay_fix(turn)
        if fix:
            index,value=fix
            policy=deepcopy(turn['tool_policy'])
            policy['calls'][index]['arguments']['delay_seconds']=value
            return {'tool_policy':policy}


def _unordered_list(turn):
    """Only self-contained, single-row spatial puzzles whose clues prove the answer."""
    from itertools import permutations
    text=turn.get('text','')
    match=re.fullmatch(r'([\u4e00-\u9fff]{0,18}有一排[\u4e00-\u9fff]{1,8}，(?:种|摆|放|装|摆放)的是)'
                       r'((?:[\u4e00-\u9fff]{1,8}、){1,4}[\u4e00-\u9fff]{1,8}和[\u4e00-\u9fff]{1,8})'
                       r'，每(?:样|种|个)占一(?:个|格|位)。([^。]{1,180})。从左到右(?:分别)?是什么？',text)
    if not match or re.search('前|后|左|右|顺序|依次|分别|按|第|编号|排列|记住|权限|工具',match[1]):
        return
    names=re.split('[、和]',match[2])
    if (len(set(names))!=len(names) or any(x in y for x in names for y in names if x!=y)
            or any(re.search('第|左右|前者|后者|依次|顺序|分别|紧挨|最[左右]|在|它|和',x) for x in names)
            or not re.fullmatch('从左到右(?:依次)?是'+ '、'.join(names)+'。',turn.get('reply',''))):
        return
    # Accept named spatial constraints only. Never move an ordered premise or an ordinal reference.
    obj='('+'|'.join(names)+')'
    options=list(permutations(names))
    for clause in re.split('，(?!在它)',match[3]):
        edge=re.fullmatch(obj+r'在最([左右])边',clause)
        relative=re.fullmatch(obj+'在'+obj+r'([左右])边',clause)
        adjacent=re.fullmatch(obj+'紧挨着'+obj+r'，在它([左右])边',clause)
        if edge:
            options=[o for o in options if o[0 if edge[2]=='左' else -1]==edge[1]]
        elif relative or adjacent:
            a,b,direction=(relative or adjacent).groups()
            if direction=='右':
                a,b=b,a
            options=[o for o in options if o.index(a)<o.index(b) and (not adjacent or o.index(a)+1==o.index(b))]
        else:
            return
    if options==[tuple(names)]:
        return match.span(2),names


def can_permute(turn,risks):
    """A textual leak must be diagnosed by B, never inferred from A's rewrite."""
    if (turn.get('task')!='知识问答' or turn.get('primary','reply')!='reply'
            or policy(turn)!={'mode':'not_applicable','calls':[]}
            or any(turn.get(f) for f in ('sources','memory','security','context','rules','branches',
                                         'normal','tool_score_groups','tool_semantics','coverage'))
            or turn.get('special_rules') not in (None,'','N/A')
            or {k for k,v in turn.get('points',{}).items() if v}!={'reply'}
            or any(isinstance(p,dict) and any(p.get(f) for f in ('evidence','condition','contextScope'))
                   for p in turn['points']['reply']) or len(risks)!=1):
        return False
    issue=risks[0]
    reason=issue.get('reason','')
    return bool(issue.get('code')=='SEM-01' and issue.get('category')=='defect'
                and issue.get('decision')=='repair' and issue.get('field') in ('draft.turn.text','turn.text','text','用户指令')
                and re.search(r'(列举|枚举|列出|罗列).{0,10}(顺序|次序).{0,12}(正确排列|答案|结果).{0,8}(一致|相同|相符)',reason)
                and not re.search(r'不一致|不相同|不相符|并非|没有泄',reason)
                and _unordered_list(turn))


def _safe_permutation(state,key,old,new,doc,issues):
    from review_state import digest
    from evidence import related_sessions
    brief=state.get('briefs',{}).get(key,{})
    request=state.get('request','')+' '+str(brief.get('part',{}).get('request','') if isinstance(brief,dict) else '')
    if (re.search(r'逐字|原样|不得改写|不可改写|保留原话|(?:保持|保留|不改|不变|禁止调整).{0,8}(?:题面|顺序|原文)|(?:题面|原话|原文|顺序).{0,5}(?:不变|不得|禁止)',request)
            or any(a in old['text'] and a not in new.get('text','') for a in state.get('plans',{}).get(key,{}).get('anchors',[]))):
        return False
    if (state.get('mode')!='create' or state.get('cycle')!=0 or not state.get('initial_report')
            or not can_permute(old,issues) or not reason_valid(new.get('review'))):
        return False
    sid=key.split('/')[0]
    case=next(c for c in state['doc']['cases'] if c['sample_id']==sid)
    if (len(case['turns'])!=1 or case.get('preconditions') or case.get('allow_web_search')
            or {sid} not in related_sessions(state['doc'])
            or digest(case)!=digest(next(c for c in state['source']['cases'] if c['sample_id']==sid))):
        return False
    (start,end),names=_unordered_list(old)
    text=new['text']
    if not isinstance(text,str) or len(text)!=len(old['text']):
        return False
    items=re.split('[、和]',text[start:end])
    if items==names or sorted(items)!=sorted(names):
        return False
    expected=old['text'][:start]+'、'.join(items[:-1])+'和'+items[-1]+old['text'][end:]
    revised=next(c for c in doc['cases'] if c['sample_id']==sid)
    return digest(revised)==digest(dict(case,turns=[dict(old,text=expected,review=new['review'])]))


def without_qa_map(changes):
    """Discard only the reviewer's Cn.m mapping if echoed as a coverage tag by A."""
    tags=changes.get('coverage')
    if isinstance(tags,dict) and tags and all(
            re.fullmatch(r'C\d+\.\d+',k) and isinstance(v,dict)
            and set(v)=={'status','checks','behavior','basis'} for k,v in tags.items()):
        return {k:v for k,v in changes.items() if k!='coverage'}
    return changes


def _missing_reply(key,old,new,issues,before,after,blind):
    """An additive, one-to-one link to an uncovered requirement cannot replace a prior check."""
    missing={i['field'] for i in issues if i.get('code')=='REQ-01' and i.get('decision')=='repair'
             and i.get('category')=='defect' and i.get('requirement',{}).get('kind') in ('result','limit')
             and i['requirement'].get('quote') and i['requirement']['quote'] in old['text']}
    prior=old['points'].get('reply',[])
    revised=new['points'].get('reply',[])
    if not prior or len(revised)<=len(prior):
        return False
    if missing:
        if revised[:len(prior)]!=prior or len(revised)-len(prior)!=len(missing):
            return False
    else:
        # A split adds exactly one reply test. Each obligation must also exist
        # in B's prior blind decomposition. No branch, tool or identity changes.
        demands=[v for group in blind.get('requirements',{}).values() for v in group
                 if v['kind'] in ('result','limit') and v.get('timing')!='later']
        if (len(issues)!=1 or issues[0]['code']!='SEM-01' or issues[0].get('category')!='defect'
                or not re.fullmatch(r'(?:draft\.)?(?:checks|points)\.reply\.\d+',issues[0]['field'])
                or not re.search(r'独立违反|分别判|拆分|独立判|单点合并',issues[0]['reason'])
                or len(revised)!=len(prior)+1 or len(demands)<len(revised)
                or old.get('task')!='知识问答' or old.get('text')!=new.get('text') or old['reply']!=new['reply']
                or any(old.get(f) for f in ('tool_policy','security','memory','sources','branches','context'))
                or not all(isinstance(p,dict) and p.get('critical') and not p.get('condition')
                           and not p.get('evidence') for p in prior+revised)):
            return False
        for a,b in zip(prior,revised):
            amounts=lambda obj:re.findall(r'\d+(?:\.\d+)?',obj.get('yes',''))
            if a.get('id')!=b.get('id') or a.get('category')!=b.get('category') or amounts(a)!=amounts(b):
                return False
    if any(old['points'].get(k)!=new['points'].get(k) for k in (old['points'].keys()|new['points'].keys())-{'reply'}):
        return False
    additions=[]
    n=int(key.rsplit('/T',1)[1])
    for j,item in enumerate(revised[len(prior):],len(prior)+1):
        if not isinstance(item,dict) or not item.get('critical') or item.get('condition') or item.get('evidence'):
            return False
        additions.append(item.get('id',f't{n}_reply_{j}'))
    return after==dict(before,required_checks=before.get('required_checks',[])+additions)


def protect(state,key,old,new,doc):
    """Rules and identity may not be traded for a cleaner report."""
    from review_state import digest
    if state.get('auto_rounds',{}).get(key,0)>=2 or key in state.get('auto_hold',[]):
        raise ValueError(key+' 已达自动修正上限或用户已撤销')
    if any(i['key'] in ('',key) and i['decision']=='human' for i in state['issues']):
        raise ValueError(key+' 人工待办尚未裁决')
    issues=[i for i in state.get('issues',[]) if i['key']==key]
    if old.get('text')!=new.get('text') and not _safe_permutation(state,key,old,new,doc,issues):
        raise ValueError(key+' 禁止自动改动原始要求、授权或身份 text')
    for field in ('task','speaker','primary','difficulty','context','sources','security',
                  'rules','normal','complexity','capabilities','memory'):
        if old.get(field)!=new.get(field):
            raise ValueError(key+' 禁止自动改动原始要求、授权或身份 '+field)
    if old.get('tool_policy')!=new.get('tool_policy'):
        safe=deterministic(old,[dict(code='TOOL-20',decision='repair')])
        if not safe or safe['tool_policy']!=new.get('tool_policy'):
            raise ValueError(key+' 不得自行替换调用对象、操作、条件或参数')
    def branches(turn):
        return {b['id']:b for b in turn.get('branches',[])}
    if issues and all(re.fullmatch(r'(?:draft\.)?(?:turn\.)?(?:reply|(?:points|checks)\.reply|参考回[复答]|答复|回复质量|回复)(?:[.\[].*)?',
                                    str(i.get('field',''))) for i in issues):
        for field in set(old)|set(new):
            if field not in ('reply','points','review') and old.get(field)!=new.get(field):
                raise ValueError(key+' 回复修正不得顺带改动 '+field)
        for dim in set(old['points'])|set(new['points']):
            if dim!='reply' and old['points'].get(dim)!=new['points'].get(dim):
                raise ValueError(key+' 回复修正不得改写其他维度的考点')
    prior,updated=branches(old),branches(new)
    if not prior.keys()<=updated.keys():
        raise ValueError(key+' 不能删除原有分支')
    design_issue=any(i['code'].startswith(('BR-','DONE-','GROUP-')) or
                     re.search(r'分支|完成条件|branches|completion',str(i.get('field',''))) for i in issues)
    if not design_issue and (prior!=updated or new.get('tool_score_groups')!=old.get('tool_score_groups')):
        raise ValueError(key+' 未报告分支或分组缺陷，不得更改原有判定范围')
    for ident,b in prior.items():
        if not b.get('predicate') or b==updated[ident]:
            continue
        expected=suggestions(old,[dict(code='BR-08')]).get('branches',[])
        if updated[ident] not in expected:
            raise ValueError(key+' 缺少可独立验证的条件修正依据')
    if any(points and not new['points'].get(dim) for dim,points in old['points'].items()):
        raise ValueError(key+' 不得删减原有评测维度')
    sid=key.split('/')[0]
    def completion(d):
        return next(c for c in d['cases'] if c['sample_id']==sid).get('completion',{})
    a,b=completion(state['doc']),completion(doc)
    if a!=b and not design_issue and not _missing_reply(
            key,old,new,issues,a,b,state.get('seals',{}).get(key,{}).get('value',{})):
        raise ValueError(key+' 没有完成条件缺陷，禁止改变任务达成标准')
    for field in ('required_checks','verification_turns'):
        if not set(a.get(field,[]))<=set(b.get(field,[])):
            raise ValueError(key+' 不得削弱完成条件或复查要求')
    if not set(a.get('required_branches',[]))<=set(b.get('required_branches',[])):
        if not any(i['key']==key and (i['code'].startswith(('BR-','DONE-')) or
                re.search(r'互斥|不能同时|不可能同时',i.get('reason',''))) for i in state['issues']):
            raise ValueError(key+' 不得移除必要完成分支')
    def stamp(turn,completion):
        return digest([{k:v for k,v in turn.items() if k!='review'},completion])
    for entry in state['revisions']:
        if key not in entry.get('keys',[]):
            continue
        for change in entry['changes']:
            if change['key']==key and stamp(change['before'],completion(entry['prior']))==stamp(new,b):
                raise ValueError(key+' 修订回到了旧稿，停止重复修正')
