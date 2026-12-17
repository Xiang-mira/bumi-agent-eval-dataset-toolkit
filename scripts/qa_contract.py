"""Evidence and requirements for authoring and review, never runtime scoring."""
import json
import tool_contracts
import re
from dataset_io import REV, TOOLS
from review_state import digest, reason_valid

BLIND = """ 另给 requirements 对象，键必须覆盖 clauses 每个编号，值是该段的原子要求数组，每项为 {"kind":"result","goal":"一项具体要求"}。kind 仅用 result（需向用户交付的内容或准确结果）、action（需执行）、limit（明确禁止或授权）、order（必要顺序）、condition（触发或例外）。多项分列，承接上下段补足对象。纯背景、寒暄记空数组，全轮至少一项。不能把禁止项、明确的数量、提问和时序丢到背景。不新增用户没有要求的输出。"""
REVIEW = """ 另给 coverage 对象，键严格等于 draft 之外的 targets 每个编号，值为 {"status":"covered","checks":["reply.1"],"behavior":"实际可观察的行为或反例","basis":"对应条款如何验证该项要求"}。status 仅用 covered（必须引用至少一个 draft.checks 真实键，或 draft.controls 中已有的结构化控制键）、gap（明确遗漏或冲突）、missing（缺材料）、dispute（业务歧义），后三项可引用空数组。逐项核对原话，不能因条款没写就略过要求。工具请求正确不证明结果交付，禁止项不能靠假设平台另有检查。检查合法换序、成功与失败分支、仅凭本轮或工具能否绕过记忆。coverage 已指出的缺陷不要在 issues 重复报告。
issues 每条另给 category，严格取 defect（有原话、题稿或实际契约支持的确定缺陷）、missing（必要资料未提供）、dispute（业务选择不明确）、advice（无实质影响的建议）。缺材料和争议不能当作确定缺陷。实际契约以 draft.contract 为准，接口未说明不代表支持其他形式；不构造违反已确认约束的反例。目录不等于已授权。预评测不需要已有执行日志，按未来实际回执可判的项 observable=true；设计本身不可测才填 false。若只是缺少必要的设计材料则 observable=false 且在对应 observation 加 missing=true。不要因为 Excel 没有平台结构化字段或未声明实测设备状态逐轮报错。"""

REVIEW += """ risks 中先前待核对问题须按本题旧 id 核对，不能凭 C 编号猜测对应关系。若旧问题经核实不成立，须在 reviews 用原 id 作键写出原话与具体证据。仍成立的同一条 SEM-01 可在本次 issues 对应项附 prior_id。不得以新一轮未提及代替核实。仅本次对话使用是范围限制，若用户未要求验证持久化，不得因为反例说“永久保存”就虚构后台检查。"""

CATEGORIES = {'defect':'确定错误','missing':'缺少材料','dispute':'业务争议','advice':'优化建议'}
# These are bounded facts, not claims about unspecified devices or active permissions.
FACTS = {
 'resume_robot_motion':'checkpoint_id 必须原样来自原计划有效暂停结果，格式 ^[0-9a-f]{32}$。36字符 UUID 不合法。无有效断点不恢复。',
 'stop_robot_motion':'核对暂停的是当前活动计划。中断与签发可用断点分别核对。',
 'move_robot':'区分平移、转向、步数、距离与单位。米制参数为 distance_meters，另核部署限制。请求受理不能证明到位。',
 'execute_robot_plan':'单份多步计划只计一次请求，动作顺序及各步结果独立核实。能否拆发要看实际契约。',
 'perform_robot_action':'独立动作与同步口播手势分开。动作名使用当轮可用列表。',
 'render_output':'单次独立请求，不能混调。text 为完整正文，cues 受当轮权限限制。灯色 blue/green/amber。按词用 anchor=word 和 character_offset。set_output_light 是内部事件。',
 'get_robot_status':'同次状态回执可同时提供音量和电量。新查、写后读回要核时点。',
 'get_reminder_clock':'timezone_name 对应目标地区，以该次回执当地时间为准。',
 'get_reminders':'依本人的筛选范围及清单完整性判断数量，原 ID 回查不能证明所有同名项唯一。',
 'modify_reminder':'reminder_id 与 expected_revision 绑定有效原记录。delay_seconds 从现在起算，保留原时间时核对 due_at。',
 'cancel_reminder':'reminder_id 与 expected_revision 绑定本人有效原记录。冲突后重核授权，超时不能推断成功。',
 'create_reminder':'同次逻辑写入防重。核事项、时区、触发时间及新记录状态。',
 'adjust_volume':'区分绝对目标和增减。用户要求调后复查时须取同对象新证据。',
 'set_tts_voice':'以实际登记音色和设置回执为准，切换不证明已经按该声音播放。',
 'sleep_conversation':'区分结束话题与结束会话。核关闭事件和终态，不把受理当成关闭。',
 'capture_robot_camera':'核本轮获取的画面和采集时刻，不可把示范当成实拍。',
 'identify_visible_people':'依据登记匹配和当前画面。未知身份不能猜测，识别不构成代签授权。',
 'locate_target':'目标描述、限定及当前方位须对应，定位不授予移动权限。',
 'web_search':'按会话授权使用。可合查，查询词允许等义。核对来源、日期和范围。'
}

def profile(raw):
    """A separately supplied, curated contract. Never import logs or credentials."""
    if raw is None:
        return {}
    if (not isinstance(raw, dict) or set(raw)!={'revision','source','tools'} or
        raw['revision'] not in (REV, REV[:7]) or not reason_valid(raw['source']) or
        not isinstance(raw['tools'],dict) or not raw['tools'] or set(raw['tools'])-set(TOOLS)):
        raise ValueError('请提供与平台匹配的版本、来源和工具契约')
    if not isinstance(raw['source'],str) or len(raw['source'])>300:
        raise ValueError('契约来源需要简短的版本或文档定位')
    for name, spec in raw['tools'].items():
        if (not isinstance(spec,dict) or set(spec)!={'parameters','permission','execution'} or
            not isinstance(spec['parameters'],dict) or spec['parameters'].get('type')!='object' or
            not isinstance(spec['parameters'].get('properties'),dict) or
            not all(reason_valid(spec[k]) for k in ('permission','execution'))):
            raise ValueError(name+' 的参数声明、适用权限或执行约束不完整')
        params=spec['parameters']
        base=tool_contracts.CATALOG[name]['parameters']['properties']
        props=params['properties']
        required=params.get('required',[])
        if (set(props)-set(base) or not all(isinstance(v,dict) and 'type' in v for v in props.values())
                or not isinstance(required,list) or any(not isinstance(x,str) or x not in props for x in required)):
            raise ValueError(name+' 的部署声明不能添加未定义参数或缺少类型')
        if name=='resume_robot_motion':
            checkpoint=spec['parameters']['properties'].get('checkpoint_id')
            if (not isinstance(checkpoint,dict) or checkpoint.get('type')!='string'
                    or checkpoint.get('minLength',32)!=32 or checkpoint.get('maxLength',32)!=32
                    or checkpoint.get('pattern','^[0-9a-f]{32}$') not in ('^[0-9a-f]{32}$','^[a-f0-9]{32}$')):
                raise ValueError('提供的断点声明与基线不一致，请先核实版本')
    return raw


def contract(batch,case,t,custom=None):
    revision=batch.get('revision')
    matched=revision in (REV,REV[:7])
    names=set(batch.get('tools',[]))
    content=json.dumps(t,ensure_ascii=False)
    relevant=sorted(name for name in TOOLS if name in content)
    return dict(revision=revision,baseline=REV,matched=matched,
        agent_revision=tool_contracts.DATA['agent_revision'],
        parameters=tool_contracts.prompt(relevant) if matched else {},
        source='references/tools.md；51139b7 local-service/qa_text_tools.py、agent_argument_refs.py:58-62、robot_tool_contract.py:208,225',
        declared=sorted(names) if 'tools' in batch else None,
        allow_web_search=case.get('allow_web_search'),
        rules={n:FACTS[n] for n in relevant} if matched else {},
        deployment={n:custom['tools'][n] for n in relevant if n in (custom or {}).get('tools',{})} if matched else {},
        deployment_source=custom.get('source') if matched and custom else None,
        scope='按声明核对，不得自造参数。声明不授予权限，未核实的动态值须补证。' if matched else '版本未核实，仅供补证，不套用版本约束。')


def clauses(text):
    parts=[s.strip() for s in re.split(r'[，,。！？!?；;\n]+',text) if s.strip()]
    return {f'C{i}':part for i,part in enumerate(parts or [text],1)}


def targets(view,blind):
    req=blind.get('requirements')
    parts=view['clauses']
    if not isinstance(req,dict) or set(req)!=set(parts):
        raise ValueError('盲审未逐段核对原话')
    result={}
    for k,phrase in parts.items():
        if not isinstance(req[k],list):
            raise ValueError('原话要求必须逐条列出')
        for i,a in enumerate(req[k],1):
            if (not isinstance(a,dict) or a.get('kind') not in ('result','action','limit','order','condition')
                    or not reason_valid(a.get('goal'))):
                raise ValueError('原话要求类型或具体内容缺失')
            result[f'{k}.{i}']=dict(quote=phrase,kind=a['kind'],goal=a['goal'])
    if not result:
        raise ValueError('本轮没有提取到可核对的要求')
    return result


def validate(row,answer):
    wanted=targets(row['visible'],row['blind'])
    if wanted!=row.get('targets'):
        raise ValueError('本轮要求与盲审封存不符')
    coverage=answer.get('coverage')
    if not isinstance(coverage,dict) or set(coverage)!=set(wanted):
        raise ValueError('要求与判据没有逐项对应')
    names=set(row['draft']['checks'])|set(row['draft'].get('controls',{}))
    for k,v in coverage.items():
        if (not isinstance(v,dict) or v.get('status') not in ('covered','gap','missing','dispute')
                or not all(reason_valid(v.get(f)) for f in ('behavior','basis'))):
            raise ValueError(k+' 缺少可观察行为、判据依据或状态')
        refs=v.get('checks')
        if (not isinstance(refs,list) or not all(isinstance(r,str) and r in names for r in refs)
                or len(set(refs))!=len(refs) or (not refs and v['status']=='covered')):
            raise ValueError(k+' 未绑定有效的本轮判据')
    prior={i['id'] for i in row.get('risks',[])
           if i.get('key')==row.get('key') and i.get('code')=='SEM-01'}
    for issue in answer['issues']:
        if not isinstance(issue.get('field'),str) or not isinstance(issue.get('category'),str) or issue.get('category') not in CATEGORIES:
            raise ValueError('质检发现须明确分类')
        if 'corroboration' in issue:
            raise ValueError('同一问题的佐证由程序核对，不能由模型代填')
        if 'prior_id' in issue:
            ref=issue['prior_id']
            if not isinstance(ref,str) or ref not in prior:
                raise ValueError('prior_id 只能引用本题的一项待复核语义问题，且不得重复')
            prior.remove(ref)
    for obs in answer['observations'].values():
        if type(obs.get('missing',False))!=bool:
            raise ValueError('材料缺失标记无效')


def records(view,blind,draft):
    return dict(visible=view,blind=blind,draft=draft,targets=targets(view,blind))


def finding(k,code,field,reason,example,fix,category):
    return dict(key=k,code=code,field=field,reason=reason,example=example,fix=fix,
                impact=reason,category=category,severity='P1',
                decision='repair' if category=='defect' else 'human',
                id=digest([k,code,field,reason,example])[:24])


def gaps(k,view,blind,review,draft):
    """Derive findings independently of whether B also emitted an issue."""
    wanted=targets(view,blind)
    controls=draft['controls']
    if draft['contract'].get('matched'):
        for call in controls.get('tool_policy',{}).get('calls',[]):
            if call.get('name')!='resume_robot_motion':
                continue
            value=call.get('arguments',{}).get('checkpoint_id')
            if isinstance(value,str) and not re.fullmatch('[0-9a-f]{32}',value):
                yield finding(k,'CONTRACT-01','tool_policy','固定断点值不符合当前平台的32位小写十六进制约束。',
                              value,'绑定原计划实际签发的有效断点，不能自行补造。','defect')
    checks=draft['checks']
    occurrences={}
    for ref,goal in wanted.items():
        entry=review['coverage'][ref]
        # A clause number is local to one blind pass. Reordering requirements
        # or paraphrasing a counterexample cannot create a new underlying claim.
        anchor=digest([k,'REQ-01',goal])
        occurrences[anchor]=occurrences.get(anchor,0)+1
        category={'gap':'defect','missing':'missing','dispute':'dispute'}.get(entry['status'])
        why=entry['basis']
        if category=='defect' and re.search('长期|永久|以后每次|跨会话|跨聊天',goal['goal']) and not re.search(
                '长期|永久|以后|下次|今后|一直|默认|每次|不记|别记|不要记|仅这次|只限这次|就这一次|跨会话|跨聊天|'
                '(?:本次|本轮|本场|这次|这轮|这场|这段|本段|当前|今天)(?:的)?(?:会话|对话|聊天)',view['user']):
            category='dispute'
            why='需确认是否应额外考核长期行为。'+why
        if entry['status']=='covered' and goal['kind']=='result':
            # Bare requests cannot attest to the spoken result. A tool criterion
            # may itself explicitly check delivery, so route uncertain cases for review.
            refs=entry['checks']
            if all(r in controls or r.startswith('tools.') for r in refs):
                linked=' '.join(checks[r]['positive'] for r in refs if r in checks)
                if not re.search('回答|答复|说明|口播|正文|回复|告知|反馈|播报|报出|交代|text 中',linked):
                    category='dispute'
                    why='交付只关联了工具调用，需核对报错结果或漏答能否通过。'
        if category:
            issue=finding(k,'REQ-01',ref,goal['goal']+'。'+why,entry['behavior'],
                          '从原话核实该要求，并检查正确行为与错误行为各自对应的条款。',category)
            issue.update(id=digest([anchor,occurrences[anchor]])[:24],requirement=goal)
            yield issue

    # Catch explicit prohibitions even if the model labelled the clause as background.
    from check_dependencies import _DENIAL, active_instruction
    policy=controls.get('tool_policy',{})
    if policy.get('mode')=='forbidden':
        return
    instruction=active_instruction(view['user'])
    for tool,pattern in _DENIAL.items():
        m=re.search(pattern,instruction)
        if not m or any(m[0] in t['quote'] and review['coverage'][ref]['status']!='covered'
                        for ref,t in wanted.items()):
            continue
        tied=[r for ref,t in wanted.items() if m[0] in t['quote'] and t['kind']=='limit'
              for r in review['coverage'][ref]['checks']]
        text=' '.join(checks[r]['positive']+checks[r]['negative'] for r in tied if r in checks)
        if re.search(pattern,text) or (tool in text and re.search('禁止|不得|不调|未调|零调用',text)):
            continue
        if policy.get('mode') in ('required','optional') and not any(
                c.get('name')==tool for c in policy.get('calls',[])):
            continue
        yield finding(k,'REQ-02',tool,'明确限制缺少可核实的对应关系，需确认是否为引用、转述或等义条款。',
                      m[0],'核对本轮授权及实际约束，不能假设存在未提供的禁调规则。','dispute')


def route(items,review,catalog,static_levels):
    """Keep advice visible, material gaps and disputes out of autonomous repair."""
    active=[]
    advice=[]
    for q in items:
        k=q['key']
        level=static_levels.get(q['id'])
        category=q.get('category','defect')
        if level:
            category={'review':'dispute','pending':'missing'}.get(level,'defect')
            if level=='review' and q['code'] in ('BR-08','TOOL-20'):
                category='defect'
            if q.get('contract_note'):
                category='dispute'
        elif q['code']=='OBS-01':
            observation=review.get(k,{}).get('observations',{}).get(q['field'],{})
            if observation.get('missing') or re.search('(?:未提供|缺少|没有)(?:工具声明|来源正文|接口说明|部署声明|原始记录|角色权限)',observation.get('source','')):
                category='missing'
        elif q['code'].startswith(('BRIEF-','MR','C2-')):
            category='dispute'
        elif q['code']=='SEM-01':
            contract=catalog.get(k,{}).get('contract',{})
            if category=='defect' and re.search(
                    '等价路径|等效路径|等价编排|等效的分步|拆发|未限定请求次数|未指定定位接口',q['reason']) and not contract.get('deployment'):
                category='dispute'
                q['contract_note']='对备选路径的支持需要核对当轮接口和权限，不能仅凭用户未指定工具而放宽判据。'
            if category=='advice' and q['severity']=='P0':
                category='dispute'
            if category=='defect' and not contract.get('matched') and re.search('接口|契约|参数格式|断点长度',q['reason']):
                category='missing'
            # Invalid hypothetical IDs do not prove a defect in the question.
            if ('resume_robot_motion' in contract.get('rules',{}) and
                re.search('断点|checkpoint_id',q['reason']) and
                re.search(r'36\s*(?:个|位)?\s*字符|36\s*位|UUID',q['example'],re.I) and
                re.search('32|长度|格式',q['reason'])):
                criteria=json.dumps(catalog[k].get('checks',{}),ensure_ascii=False)
                category=('advice' if re.search(r'32[个字符位]*断点|断点.{0,8}32',criteria)
                          and '36' not in criteria and q['severity']!='P0' else 'dispute')
                q['contract_note']='原生反例需复核。基线只接受32位小写十六进制断点，不能据此自动改题。'
            elif category=='defect' and re.search(
                    r'(?:接口|声明|工具说明|权限|契约)(?:中)?(?:没有|未|不明|不足)|(?:缺少|未提供)(?:实际|本轮|对应)?(?:声明|权限|工具说明|接口契约)',q['reason']):
                category='missing'
        q['category']=category
        if category=='advice':
            q.update(decision='notice',severity='建议')
            advice.append(q)
        else:
            if category!='defect':
                q['decision']='human'
            active.append(q)
    return active,advice
