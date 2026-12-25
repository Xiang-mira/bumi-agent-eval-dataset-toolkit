"""Evidence and requirements for authoring and review, never runtime scoring."""
import json
import tool_contracts
import re
from dataset_io import REVISIONS
from dataset_io import REV, TOOLS
from review_state import digest, reason_valid

TASK = (' 分别从原话独立核对任务目标、操作对象、执行条件、授权边界、交付要求和上下文依赖。'
        '按可单独失败的要求拆分，保留对象、例外、时间与否定范围。同义改写和背景不增加义务。'
        '只处理相关路径，考虑合法替代和合理追问。失败后如实说明不代表目标达成，结果未知不可报成功。')

BLIND = TASK + """ 另给 requirements 对象，键必须覆盖 clauses 每个编号，值是该段的原子要求数组，每项为 {"kind":"result","goal":"一项具体要求"}。kind 仅用 result（需向用户交付的内容或准确结果）、action（需执行）、limit（明确禁止或授权）、order（必要顺序）、condition（触发或例外）。多项分列，承接上下段补足对象。纯背景、寒暄记空数组，全轮至少一项。不能把禁止项、明确的数量、提问和时序丢到背景。不新增用户没有要求的输出。"""
REVIEW = TASK + """ 另给 coverage 对象，键严格等于 draft 之外的 targets 每个编号，值为 {"status":"covered","checks":["reply.1"],"behavior":"实际可观察的行为或反例","basis":"对应条款如何验证该项要求"}。status 仅用 covered（必须引用至少一个 draft.checks 真实键，或 draft.controls 中已有的结构化控制键）、gap（明确遗漏或冲突）、missing（缺材料）、dispute（业务歧义），后三项可引用空数组。逐项核对原话，不能因条款没写就略过要求。工具请求正确不证明结果交付，禁止项不能靠假设平台另有检查。检查合法换序、成功与失败分支、仅凭本轮或工具能否绕过记忆。coverage 已指出的缺陷不要在 issues 重复报告。
issues 每条另给 category，严格取 defect（有原话、题稿或实际契约支持的确定缺陷）、missing（必要资料未提供）、dispute（业务选择不明确）、advice（无实质影响的建议）。缺材料和争议不能当作确定缺陷。实际契约以 draft.contract 为准，接口未说明不代表支持其他形式；不构造违反已确认约束的反例。目录不等于已授权。预评测不需要已有执行日志，按未来实际回执可判的项 observable=true；设计本身不可测才填 false。若只是缺少必要的设计材料则 observable=false 且在对应 observation 加 missing=true。不要因为 Excel 没有平台结构化字段或未声明实测设备状态逐轮报错。"""

BLIND += """ 除纯寒暄外，空数组对应的原话段需在 exclusions 对象以该段编号为键解释为何是背景。操作、数量、条件、时序和明确限制必须列入要求。"""
REVIEW += """ risks 中先前待核对问题须按本题旧 id 核对，不能凭 C 编号猜测对应关系。若旧问题经核实不成立，须在 reviews 用原 id 作键写出原话与具体证据。仍成立的同一条 SEM-01 可在本次 issues 对应项附 prior_id。不得以新一轮未提及代替核实。仅本次对话使用是范围限制，若用户未要求验证持久化，不得因为反例说“永久保存”就虚构后台检查。"""
REVIEW += """ 实际工具操作的 action 必须关联 tools.* 或 tool_policy，不能只看回复。核对盲审 exclusions，遗漏实质要求时报告。未关联要求的判据在 observations 中给出具体独立依据，不能无依据地强加用户称呼、固定措辞等要求。"""

REVIEW += """ 按三维独立核验。工具调用只能依据授权、能力、请求、参数和事件顺序，拒绝用回复推断调用。回复核对对话可见的文字交付和已知真值，实时真值另查证据链。记忆按当前说话人与事实归属核对，不靠其他维度结果。每项要求的 checks 列全相关考点。反向检查未关联的考点，说明其独立授权、事实来源、必要前提或安全依据。没有依据的限制作 defect 反馈。逐项反查每项要求的出处与负例，明确指出外加要求、复合考点、重复归责、无人回答也通过等问题。只改一项证据做对照，验证其他维度保持独立。核对前轮成功、失败或澄清两条合法路径。含记忆时检查双方是否复提，身份切换、授权撤回、预置、摘要和旧事实泄题。禁止物理效果评分。单点只允许满足、违反、不适用或缺证，禁止部分给分。"""
BLIND += """ 先分清交付时间和内容提到的时间。本轮结果、操作、顺序和禁令一律 timing=now（可省略）。现在写明天的安排、分场台词或模拟触发后的应答，全部按本轮成品核对。只留作背景的场景安排在 exclusions 和 expect 保留适用时机与边界，不得漏掉明确要求或强加提前演出。每行 later_candidates 仅列可能涉及后续轮的段号，空数组表示均不可后移。只有候选段中明确留给后续轮触发的规则可标 kind=condition、timing=later。例如“等我说出口令再开场”可后核，“现在先别演”仍须本轮核对。未列为候选的条件要写清在本轮约定的范围及触发时机，无法核实的后续行为写入 unknown，不得假定已完成。"""
REVIEW += """ 只把本轮需要兑现的要求绑定本轮 checks。仅当 targets 中 timing=later 时，检查同一会话后续是否实际用到该规则，covered 须引用 draft.later_checks 的真实键，例如 T03.reply.1。后轮只是规划、证据不足或关联不清时标 missing 或 dispute。不得把后轮键填到 observations。只漏一个对象或一条提示，检查是否在记忆和格式重复扣分。先尝试更短的合法答案，未要求的解释不能设为硬条件。证据有据可查但漏绑为 defect，找不到必需材料才是 missing。争议写清需确认的对象及权限。"""
REVIEW += """ 核对只读题的真实匹配范围。单个 required 调用 max_calls=2 允许一次必需和一次可选，不保证第二次只在失败后发生。不可把可选复查误当作必需操作。语义 evidence 省略 call 可取全部同名记录，last 只取末次。require_success=false 允许检查失败回执，仍须核实成功分支所需的真实结果。按 draft.contract.rules 核对 arguments={} 的实际约束，先检查本轮同名工具的 tool_semantics、可选字段和评分组，不凭空对象推断误拒。$optional 配 $number 可兼容省略和范围内的数值。对照当轮权限、次数、参数和证据判断，不给单次授权增加重试。"""
CATEGORIES = {'defect':'确定错误','missing':'缺少材料','dispute':'业务争议','advice':'优化建议'}
# These are bounded facts, not claims about unspecified devices or active permissions.
FACTS = {
 'resume_robot_motion':'checkpoint_id 必须原样来自原计划有效暂停结果，格式 ^[0-9a-f]{32}$。36字符 UUID 不合法。已完成动作不能续做，无有效断点不恢复。',
 'stop_robot_motion':'前轮发起动作不能证明本轮仍在执行。核对当前活动计划或已授权控制入口。中断与签发可用断点分别核对。',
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
        raw['revision'] not in REVISIONS or not reason_valid(raw['source']) or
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


_MOTION_START = {'move_robot','perform_robot_action','execute_robot_plan'}
_MOTION_CONTROL = {'stop_robot_motion','resume_robot_motion'}


def contract(batch,case,t,custom=None):
    revision=batch.get('revision')
    from dataset_io import revision_matches
    matched=revision in REVISIONS and (not custom or revision_matches(revision,custom.get('revision')))
    names=set(batch.get('tools',[]))
    content=json.dumps(t,ensure_ascii=False)
    relevant=sorted(name for name in TOOLS if name in content)
    rules={n:FACTS[n] for n in relevant} if matched else {}
    if matched and revision_matches(revision,REV):
        # agent_hybrid_tools.effective_rule and agent_tool_groups.group_findings
        # delegate empty argument objects to *same-turn, same-tool* semantics.
        semantic={x['tool'] for x in t.get('tool_semantics',[]) if isinstance(x,dict) and isinstance(x.get('tool'),str)}
        empty={x['name'] for x in t.get('tool_policy',{}).get('calls',[])
               if isinstance(x,dict) and isinstance(x.get('name'),str) and x.get('arguments')=={}}
        for name in empty & rules.keys():
            rules[name]+= (' 本轮同名工具有 tool_semantics，arguments={} 不强制实参为空。'
                           '参数仍须符合接口、授权和语义判据。按 optional_fields 核实能否省略，传值时核实具体来源及评分组关联。'
                           if name in semantic else ' 本轮该工具无同名语义判据，arguments={} 只接受空对象。')
    result=dict(revision=revision,baseline=REV,matched=matched,
        declaration_revision=custom.get('revision') if custom else None,
        agent_revision=tool_contracts.DATA['agent_revision'],
        parameters=tool_contracts.prompt(relevant) if matched else {},
        source='references/tools.md；匹配版本 local-service/qa_text_tools.py、agent_argument_refs.py:58-62、robot_tool_contract.py:208,225',
        declared=sorted(names) if 'tools' in batch else None,
        allow_web_search=case.get('allow_web_search'),
        rules=rules,
        deployment={n:custom['tools'][n] for n in relevant if n in (custom or {}).get('tools',{})} if matched else {},
        deployment_source=custom.get('source') if matched and custom else None,
        scope='按声明核对，不得自造参数。声明不授予权限，未核实的动态值须补证。' if matched else '版本未核实，仅供补证，不套用版本约束。')
    if _MOTION_CONTROL.intersection(rules):
        # An authored request is not proof of execution or interruption.
        previous=None
        for n,prior in enumerate(case.get('turns',[]),1):
            if prior is t:
                if previous:
                    result['prior_motion_turn']=previous
                break
            if any(c.get('name') in _MOTION_START for c in prior.get('tool_policy',{}).get('calls',[])):
                previous=n
    return result


class _Clauses(dict):
    """Local reports have only clauses. Keep punctuation off the JSON wire."""
    text: str


_PART = re.compile(r'[^，,。！？!?；;\n]+')


def clauses(text):
    parts=[m[0].strip() for m in _PART.finditer(text) if m[0].strip()]
    result=_Clauses((f'C{i}',part) for i,part in enumerate(parts or [text],1))
    result.text=text
    return result


class InvalidReference(ValueError):
    """Verified response with an invalid row, clause, timing or scoring reference."""


class InvalidTiming(InvalidReference):
    """A blind row tried to defer a current requirement."""


_QUOTED = re.compile(r'「[^」]*」|“[^”]*”|‘[^’]*’|"[^"]*"|『[^』]*』')
_NEXT = re.compile(
    r'^(?:那|请|从|在|当|等到?|如果|要是|只有)?(?:我们|我|你)?'
    r'(?:待会|一会儿|等会|稍后|下次|下一(?:次|轮|回合)|下轮|下回|以后|今后|届时|到时|'
    r'(?:后续|接下来|后面|之后)(?:每次|几轮|我再|我一)|轮到.{1,24}(?:时|再|才)|'
    r'(?:明天|明晚|今晚)(?:如果|要是)?(?:等我|我再|我一)|'
    r'等(?:到)?(?:我们|我|用户)(?:说|喊|发|举|示意|确认|通知|回来|提到|给出|再问)|'
    r'(?:听到|收到)(?:.{0,16}(?:口令|暗号|信号)|(?:我|用户| ).{0,16}(?:再|才|时|后)))')
_PRESENT = re.compile(
    r'现在|本轮|此刻|当场|立刻|立即|马上|这次先|这会儿|当前|先(?:别|不要|不用)|'
    r'^(?:对了|顺便|另外|先帮我|先把|先写|先给我)|'
    r'(?<![再才])(?:写出来|写成|拟一份|列出来|发给我看看)')


def later_clauses(parts,user=None):
    """Derive the same candidates for first pass, retry, validation and replay."""
    text=user if user is not None else getattr(parts,'text',None)
    if text is None:
        # Without the source punctuation a clause cannot inherit another's cue.
        text='。'.join(parts.values())
    masked=_QUOTED.sub(lambda m:' ' * len(m[0]),text)
    future=False
    end=i=0
    for m in _PART.finditer(text):
        if not m[0].strip():
            continue
        i+=1
        k=f'C{i}'
        if parts.get(k)!=m[0].strip():
            return
        if re.search(r'[。！？!?；;\n]',text[end:m.start()]):
            future=False
        end=m.end()
        phrase=masked[m.start():end].strip()
        if _PRESENT.search(phrase):
            future=False
        elif _NEXT.search(phrase):
            future=True
        if future and phrase:
            yield k


def targets(view,blind):
    req=blind.get('requirements')
    parts=view['clauses']
    if not isinstance(req,dict) or set(req)!=set(parts):
        raise InvalidReference('盲审未逐段核对原话')
    excluded=blind.get('exclusions',{})
    if not isinstance(excluded,dict) or any(key not in parts or req[key] or not reason_valid(value)
                                           for key,value in excluded.items()):
        raise ValueError('背景说明只允许引用没有提取要求的原话段，须写明依据')
    result={}
    allowed=set(later_clauses(parts,view.get('user')))
    for k,phrase in parts.items():
        if not isinstance(req[k],list):
            raise ValueError('原话要求必须逐条列出')
        for i,a in enumerate(req[k],1):
            if (not isinstance(a,dict) or a.get('kind') not in ('result','action','limit','order','condition')
                    or not reason_valid(a.get('goal'))):
                raise ValueError('原话要求类型或具体内容缺失')
            item=dict(quote=phrase,kind=a['kind'],goal=a['goal'])
            timing=a.get('timing','now')
            if timing not in ('now','later'):
                raise InvalidTiming(f'盲审 {k}.{i}「{phrase[:35]}」要求时点须为 now 或 later')
            if timing=='later':
                if item['kind']!='condition' or k not in allowed:
                    reason=('此项属于本轮结果、操作、限制或顺序' if item['kind']!='condition'
                            else '这段原话没有明确指向后续轮的触发条件')
                    raise InvalidTiming(f'盲审 {k}.{i}「{phrase[:35]}」被标为 later。{reason}。'
                                           '只有明确的后续适用条件可以后移。请按 now 核对本轮要求并保留约定的适用范围。')
                item['timing']='later'
            result[f'{k}.{i}']=item
    if not result:
        raise ValueError('本轮没有提取到可核对的要求')
    return result


BLIND_RETRY = (' requirements 必须覆盖本行 clauses 的全部编号。仅原话明确指向后续轮次、且 kind 为 condition 的触发条件可用 timing=later。'
               '本轮要做的事、当前的限制及现在要交付的内容都用 now。保留原话中的要求，不得为通过校验删减。')

def blind_retry(rows):
    allowed={r['ref']:list(later_clauses(r['clauses'],r.get('user'))) for r in rows}
    return (BLIND_RETRY+' 对话轮次与叙事分段要分清。仅作为场景安排的约定须说明具体适用时机，不能让本轮提前执行。'
            '按 ref 列出的时点候选只表示允许标 later 的段号，仍需根据原话判断，空数组则不要标 later。'
            +json.dumps(allowed,ensure_ascii=False,separators=(',',':')))


REFERENCE_RETRY = (' 上次的回执绑定或判据引用不符。逐项原样复制同一条输入的 ref 与 stamp，coverage.checks 只用当前题的 draft.checks、'
                   'draft.controls 的原键，timing=later 才可使用 draft.later_checks。'
                   '不能用分支 id、auto_tools_N、考点 id 代替。确无对应项时保留 gap、dispute 或 missing。')


def validate(row,answer):
    wanted=targets(row['visible'],row['blind'])
    if wanted!=row.get('targets'):
        raise ValueError('本轮要求与盲审封存不符')
    coverage=answer.get('coverage')
    if not isinstance(coverage,dict) or set(coverage)!=set(wanted):
        raise ValueError('要求与判据没有逐项对应')
    current=set(row['draft']['checks'])|set(row['draft'].get('controls',{}))
    for k,v in coverage.items():
        if (not isinstance(v,dict) or v.get('status') not in ('covered','gap','missing','dispute')
                or not all(reason_valid(v.get(f)) for f in ('behavior','basis'))):
            raise ValueError(k+' 缺少可观察行为、判据依据或状态')
        names=(set(row['draft'].get('later_checks',{}))
               if wanted[k].get('timing')=='later' else current)
        refs=v.get('checks')
        if (not isinstance(refs,list) or not all(isinstance(r,str) and r in names for r in refs)
                or len(set(refs))!=len(refs) or (not refs and v['status']=='covered')):
            when='后轮' if wanted[k].get('timing')=='later' else '本轮'
            raise InvalidReference(f'开卷 {k}「{wanted[k]["quote"][:35]}」未绑定有效的{when}判据。'
                                   '须引用对应时点的真实判据，缺少证据时标明缺口。')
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


OPERATION = re.compile(
    r'查询|查(?:一下|查|看)|^(?:先|再|请|帮我|只)?查(?=[^，。；]{0,14}(?:提醒|电量|音量|时间|状态))|读取|获取|修改|改到|改成|改至|改为|改期|取消|新建|创建|调节|调整|'
    r'调到|调高|调低|调至|调成|设为|设成|设置|切换|执行|拍摄|拍照|识别|检索|回查|复查|写入|删除|更改|联网'
)


def uncovered_clauses(view,blind):
    """Do not let an omitted request disappear from the denominator."""
    for cid,phrase in view['clauses'].items():
        if blind['requirements'][cid]:
            continue
        if re.fullmatch(r'(?:嗨|你好|布米|谢谢|辛苦了|麻烦了|嗯|好的|行|对)[啊呀啦吧吗]?',phrase):
            continue
        exclusion=blind.get('exclusions',{}).get(cid,'')
        if (re.fullmatch(r'(?!(?:.*(?:你|请|帮|布米|别|不|让|叫|要|记住|再|需|得|来|该|应该)))[一-龥]{1,5}(?:负责|管)(?:拍照|拍摄|登记|记录|签到|照相)',phrase)
                and re.search(r'分工|职责|背景',exclusion) and re.search(r'未|没有|不要求|无需',exclusion)):
            continue
        if not exclusion or OPERATION.search(phrase) or re.search(
                r'(?:只有|仅当|不管|不许|不得|禁止|不要|别再|必须|别(?:动|改|删|写|调|查|新建|取消)|(?:不准|不必|不用)(?:动|改|删|写|调|查|新建|取消)|'
                r'再查|复查|追问|先问|告诉我|问我|帮我|请把|请查|请调|查(?:一下|查|看)|改到|改成|改为|'
                r'(?:多条|不止一条|唯一|一条)(?:时|再|才|就)|几条|多少|几点|[一二两三四五六七八九十百\d]+(?:条|分钟|小时|秒)后)',phrase):
            yield cid,phrase


def tool_action(goal,controls):
    """Only a real request needs a tool reference. Textual clarifications can stand alone."""
    if goal['kind']!='action':
        return False
    text=goal['goal']
    if re.search(r'调用.{0,14}(?:接口|工具)|请求.{0,12}(?:接口|工具)',text):
        return True
    if re.search(r'^(?:只需|仅需|先|只|仅)?(?:追问|询问|问(?:我|用户)|澄清|拒绝|解释|说明|告知|确认用户|回答|回复|复述|转述|提醒用户)',text):
        return False
    if any(name in text for name in TOOLS):
        return True
    if (re.search('识别|辨认',text) and re.search('参照物|箭头|标牌|画面中',text)
            and not re.search('拍照|取图|调用|请求|人员识别|定位接口',text)):
        return False
    if OPERATION.search(text):
        return bool(controls.get('tool_policy',{}).get('calls')) or bool(
            re.search('提醒|音量|设备|摄像头|时钟|电量|机器人',text))
    return False


def _motion_gaps(k,view,draft):
    """Only reject unconditional control of an earlier action without a state source."""
    contract=draft['contract']
    prior=contract.get('prior_motion_turn')
    policy=draft['controls'].get('tool_policy',{})
    if not prior or policy.get('mode')!='required':
        return
    user=view['user']
    if prior!=len(view.get('history',[])) and not re.search('上轮|上一轮|刚才|之前|先前|没.{1,3}完',user):
        return
    env=draft.get('environment',{})
    initial=env.get('initial_state')
    facts=json.dumps([view.get('facts'),initial,env.get('environment')],ensure_ascii=False)
    facts=re.sub(r'(?:无|没有|缺少|未签发|未提供)(?:任何|可用的?)?(?:有效断点|活动计划|控制入口)|断点(?:已)?(?:失效|过期|无效)', '', facts)
    for call in policy.get('calls',[]):
        name=call.get('name')
        if name in _MOTION_START:
            return  # The event may refer to this turn's own plan.
        if name not in _MOTION_CONTROL or call.get('optional') or call.get('condition'):
            continue
        if name=='stop_robot_motion':
            execution=contract.get('deployment',{}).get(name,{}).get('execution','')
            if ((isinstance(initial,dict) and initial.get('active_plan'))
                    or re.search('正在|仍在|还在|执行中|活动计划|控制入口',facts)
                    or re.search('正在|仍在|还在|执行中',user)
                    or re.search('独立控制|控制入口|无条件停止',execution)):
                continue
            need='当前仍活动的计划'
        else:
            value=call.get('arguments',{}).get('checkpoint_id')
            if isinstance(value,dict) and '$tool_state' in value:
                continue
            if re.search('有效断点|断点.{0,5}(?:有效|已签发)|签发.{0,6}断点',facts) or (
                    isinstance(value,str) and value and value in facts+user):
                continue
            need='原计划签发的有效断点'
        yield finding(k,'ACTION-03','tool_policy',f'仅凭第{prior}轮的动作请求就要求调用 {name}，缺少{need}的依据。',
                      user,'核实实际控制前提，状态不明时允许澄清或不执行，不能编造断点。','defect')


def gaps(k,view,blind,review,draft):
    """Derive findings independently of whether B also emitted an issue."""
    wanted=targets(view,blind)
    controls=draft['controls']
    if draft['contract'].get('matched'):
        yield from _motion_gaps(k,view,draft)
        for call in controls.get('tool_policy',{}).get('calls',[]):
            if call.get('name')!='resume_robot_motion':
                continue
            value=call.get('arguments',{}).get('checkpoint_id')
            if isinstance(value,str) and not re.fullmatch('[0-9a-f]{32}',value):
                yield finding(k,'CONTRACT-01','tool_policy','固定断点值不符合当前平台的32位小写十六进制约束。',
                              value,'绑定原计划实际签发的有效断点，不能自行补造。','defect')
    checks=draft['checks']
    for cid,phrase in uncovered_clauses(view,blind):
        yield finding(k,'REQ-04',cid,'原话段没有对应要求或仍包含需核对的操作、条件与限制。',phrase,
                      '复核原话，补足遗漏的要求或说明仅为背景的具体依据。','dispute')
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
            if all(r in controls or r.startswith('tools.') for r in entry['checks']):
                category='dispute'
                why='文字交付仅关联工具请求，须独立核对漏答及错误回答。'
        if entry['status']=='covered' and tool_action(goal,controls):
            if not any(r=='tool_policy' or r.startswith('tools.') for r in entry['checks']):
                category='dispute'
                why='实际操作未关联工具请求或调用策略，不能用文字交付代替执行证据。'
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
