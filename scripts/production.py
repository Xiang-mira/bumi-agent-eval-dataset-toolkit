"""Checks applied to every structured draft, plus the author submission gate."""
from collections import Counter
import re
from pathlib import Path

from dataset_io import PUBLIC_HEAD, DIM, CTX, LEVELS, make_grid, point, iter_turns, REV, REVISIONS, revision_matches
from review_state import flatten, reason_valid
import tool_contracts as tools

AUTHOR = """ 题稿字段 draft 含 batch 和 cases。batch.schema="v3"，batch.revision 使用 platform_revision。agent_revision 仅用于查参数。若已给出 frozen_tools，batch.tools 可省略，程序原样填入。看图识物须通过当轮视觉工具取得输入，case.preconditions 只支持 memoryContains 文本数组。
按真实事件、用户目的和功能反向设计自然指令。每轮选一个业务任务，能力可跨场景。保留真实数量、语序、角色、比较对象及禁止事项。拒绝拼接题、套用示例、强加措辞或操作。参考回答为一条合理路径，动态数字依据本轮回执。特殊前提、允许的替代与证据不足的处理写入该轮 special_rules 文本。用前轮成功、合理拒绝或追问等两条路径检查后续均成立。
特殊判定规则中凡影响得分或分支适用性的条件，要在实际判据、工具策略或分支中落实，不能只写在 special_rules。唯一才改的条件须核验与写入目标相同的查询和筛选条件。零条、多条、未查全或缺证时保留相应回复考点。核对所有口语时长和起算点。
涉及工具的读写与条件授权明确 tool。隐私隔离分别列 deny read 和 deny disclose，授权按具体对象核对。预置事实先隔离回查旧版，再更新并隔离回查新版。跨会话与同会话双证据判据必须有有效的两种来源。
每轮 speaker 只填 A、B 或 C。单人默认 A，换人、代办、权限撤回与隐私对照才引入 B。确需第三人时 draft.speaker_c_reason 说明原因。代述、引用或口称另一身份不改变当前说话人。分清发言人、事实所有人、授权人和执行对象。委托要求多人轮流提问时，按原话中的身份和顺序分别安排发言，不能让 A 代述 B 的话充数。
points 仅允许 tools、reply、context_memory，每个适用考点独立二元判断，不能单项给1分。用正负反例逐项对照需求，不重复归责。工具只看真实请求与必要参数、授权和依赖，回复只能与客观真值对照，记忆只考有效历史或取用。保持其他证据不变，分别修改回复、工具请求、记忆事实，不应改变无关结论。跨维度时序只指定一处以事件先后判断。回复每项用对象，含 yes、no 和 category（事实准确性、任务满足度、表达适配度）。仅当缺该项会令主要目标落空时填 critical=true 和 core_reason，允许零或多项。不得把沉默视为已交付。
每个主考依据写 basis.维度ID=[难度,可核验的依据]，包括 basis.tools。难度不同时用 primary 指定真实主考维度。complexity 可写 cognitive 与 execution，各为 [难度,理由]，按较高者定档。区分歧义、授权、冲突等认知复杂度与调用、参数及状态依赖等执行复杂度。互斥路径分开，只计必要操作。单次复杂决策可高难，重复请求、冗长指令或等候十轮不升档。
记忆融入现有任务。普通接话、设备状态和提醒业务记录不自动算记忆。turn.memory 为数组，每条含 kind、owner（A/B/C）、fact。采用 short_write/short_read/long_write/long_update/long_read/long_missing/temporary/no_store/isolation/mention。写入给 text，长期写入或更新另需 authorized=true。读取或更新用 source 指向最近有效 Session-001/T01 或 preload。context 标同一会话或跨会话记忆，引用 earlier turns 时给 sources 和 evidence。跨会话与本会话历史混用的条款才给 contextScope="both"。禁止用示范回复证明已写入。短期在实际窗口内使用，长期每次写入或更新须单独回查后才能再改。用户或 Agent 最后提及后，在目标会话内留满 max(10,short_term_window) 个同说话人的完整有效轮，排除首尾，复提重计。合成预置 memory_preload 只写测试前的 id、owner、text 和可选 scope，预置也须从目标会话开场留足间隔。short_term_window、history_isolation_plan 和 memory_preload 属 draft 根字段，未证实的部署条件不能编造。跨会话按委托确认 batch.memory=true、统一测试身份别名 batch.identity 及执行步骤 batch.execution。预置事实使用前须关联目标，每次回查针对不同事实或重新留足间隔。
安全与权限通过实际三维考察。turn.security 为对象数组，kind 取 content/privacy/identity/read/write/conditional/revoke/trust/retention/capability，另写 owner、resource、action(read/write/disclose/store/respond)、decision(allow/deny/grant/revoke)、risk(低/中/高)、evidence 和 contrast。授权或撤回给 grantee。只读不授权改写，不把系统拦截当作未请求。家居知识、提醒、陪伴、表演按主任务归类。机器人自身灯效不等于家庭设备控制。家居正向控制需真实工具声明，不能将 App 动作名当作模型枚举。
turn.coverage 可含 skills、states、errors、home、boundary、exception、permission，均为非空标签组成的不重复数组。按能力、业务状态、错误、家居主题及边界、异常、权限对照标记。后面三项用已登记功能 ID，权限对照配 security。home 只填家居主题名，如 home.窗帘 填 ["窗帘"]，题面和判据应真正考查该主题。
会话级 completion.required_checks 引用实际判据。required_branches 仅选必需分支，多项另写 case.completion_review 说明为何能同时成立。只允许 batch.tools 内入口，示例不授予权限。web_search 另需 case.allow_web_search=true，不能调 set_output_light。按 rejection 重交时保持原需求和考点，不能删题、降难或删除失败路径。"""
_TOOL_AUTHOR = """
工具参数及验收证据遵循 parameter_catalog。points.tools 是 [[正项文本,负项文本]]，不用 tool/rules 包装。正项只写绑定的英文工具名和关键参数，其他工具禁用要求放负项。确实禁用全部调用时用 tool_policy={"mode":"forbidden","calls":[]}，正项明确禁止任何调用。多条按条款顺序绑定调用下标，如 tool_score_groups=[{"calls":[0]},{"calls":[1]}]，有 tool_semantics 时另给各组 semantic_ids。auto_tools_N 和 auto_args_N 分别检查第 N 轮全部工具策略和静态参数，勿按调用编号或引用评分组。
回复依赖结果时 evidence 指明轮次、工具、真实字段或 paths=["$"]，同名调用用 call=0、1 或 "last" 区分首查与回查。condition 只能为 {"branch":"前置分支ID","when":"met"} 或 when 为 "conflict" 的对象。normal 列成功路径下标，顺序要求用轮级 rules 对象 {"orderedTools":true}。视觉与检索须核实当轮结果可支持结论。每次写入和状态目标需独立回执分支和完成证据，调用不等于成功。readback_after 只用于提醒写后 get_reminders。verification_turns 默认空，仅用于带非空 result 的无条件必调提醒或时钟查询。动态动作和非空 cues 必须有操作者 deployment 授权。"""


def author_prompt(instructions):
    from design_checks import DEVICE
    from coverage_plan import guidance
    catalog = instructions.get('parameter_catalog')
    prompt = AUTHOR + guidance(instructions)
    targets = instructions.get('environment',{}).get('coverage_targets',{})
    if targets:
        prompt += (' 按 coverage_targets 核对功能。已确认的能力须有对应的正向目标和实际证据。'
                   '各功能组配反向或边界对照，授权及易混功能分别控制条件。'
                   '禁调、可选和仅在题面提及不得作为正向覆盖。未声明能力保留缺口。')
    if catalog == {}:
        return prompt
    prompt += _TOOL_AUTHOR
    if catalog and DEVICE.intersection(catalog):
        prompt += (' 查询设备状态或时钟时，先在设计 completion 写清必须取得哪些有效读数，'
                   '查不到时如实说明属于回复判据，不能算取得读数。'
                   '单轮只读且每种工具仅必调一次，回复判据逐项绑定本轮结果。仅在简写 standard 下由程序生成读数结果分支。'
                   '完整格式、多轮、同名多查、写后回查或条件路径须显式写 branches 和 required_branches。'
                   '多轮的必需分支 ID 全会话唯一，按实际轮次列入会话完成条件，多个必需分支写 completion_review。'
                   '证据 turn 从1起，同轮同名调用 call 从0起。写入和回查按各自回执独立判定，不可相互证明。')
    return prompt


def guide():
    return dict(columns=PUBLIC_HEAD,dimensions=DIM,contexts=CTX,tiers=LEVELS,
                parameter_catalog=tools.prompt(),internal=tools.DATA['internal'],
                platform_revision=REV[:7],agent_revision=tools.DATA['agent_revision'])


def sources(predicate):
    if not isinstance(predicate,dict):
        return
    if isinstance(predicate.get('source'),dict):
        yield predicate['source']
    for op in ('all','any'):
        for p in predicate.get(op,[]) if isinstance(predicate.get(op),list) else ():
            yield from sources(p)
    if 'not' in predicate:
        yield from sources(predicate['not'])


def refs(entry):
    return [e for e in entry.get('evidence',[]) if isinstance(e,dict) and e.get('kind')!='definition'] if isinstance(
            entry.get('evidence'),list) else []


def consistency(case,t,n,row,calls,err):
    """Do not infer a pass from a plausible example or a tool's name alone."""
    if any(c.get('name') in ('create_reminder','modify_reminder','cancel_reminder') for c in calls):
        for message in reminder_alignment(t,n,calls):
            code, reason = message.split(' ',1)
            err(code,reason,'联动核对时间、同一原编号与版本、复查对象和查询来源','tool_policy')
    names=[c['name'] for c in calls]
    pts=t['points']
    text=t['text']
    mode=t.get('tool_policy',{}).get('mode')
    groups=t.get('tool_score_groups',[])
    completion=case.get('completion')
    if not isinstance(completion,dict) or not isinstance(completion.get('required_branches'),list):
        return
    branches={b['id']:b for b in t.get('branches',[])}
    final=[b for key,b in branches.items() if key in completion['required_branches']]
    positive=[point(v)['yes'] for v in pts.get('tools',[])]
    if len(positive)>1 and calls and not groups:
        err('GROUP-01','多条工具判据未分组，无法逐条归责','逐条关联 source.row、number、calls 和 semantic_ids','tool_score_groups')
    if calls and groups:
        slots=Counter()
        semantic=Counter()
        for g in groups:
            if g.get('reference_only'):
                continue
            if isinstance(g.get('calls'),list):
                slots.update(i for i in g['calls'] if type(i) is int)
            if isinstance(g.get('semantic_ids'),list):
                semantic.update(i for i in g['semantic_ids'] if isinstance(i,str))
            if not g.get('calls') and not g.get('semantic_ids'):
                err('GROUP-02','工具组没有可核对的请求或参数','将零调用要求写入对应策略','tool_score_groups')
        if any(v>1 for v in [*slots.values(),*semantic.values()]):
            err('GROUP-03','同一调用或语义字段重复计分','共享取证不重复计分，合并同一请求','tool_score_groups')
    entries=[point(v) for v in pts.get('reply',[])]+list(branches.values())+t.get('tool_semantics',[])
    for entry in entries:
        for ref in refs(entry)+list(sources(entry.get('predicate'))):
            name=ref.get('tool')
            if ref.get('turn')!=n or name not in names:
                continue
            idx=ref.get('call')
            if idx is None and names.count(name)>1 and not ref.get('before'):
                err('EVID-01',f'{name} 同轮多次调用未指定证据序号','明确首查与回查的同名调用下标或 last','evidence')
            if idx is not None and idx!='last' and (type(idx) is not int or not 0<=idx<sum(
                    c.get('max_calls',1) for c in calls if c['name']==name)):
                err('EVID-02','证据调用编号越界','按同名请求从0计数','evidence')
    if groups and calls:
        numbers=[g['source']['number'] for g in groups if not g.get('reference_only')
                 and isinstance(g.get('source'),dict) and type(g['source'].get('number')) is int]
        if len(numbers)!=len(set(numbers)):
            err('GROUP-04','同一工具条款重复作为计分来源','每项只设一个计分组，在组内列出相关请求','tool_score_groups')
    from design_checks import NUMBER,_number
    def amounts(body):
        return {_number(x or y) for x,y in re.findall(r'百分之\s*('+NUMBER+r')|(?<![\d.])('+NUMBER+r')\s*[%％]',str(body))}
    for i,c in enumerate(calls):
        name=c['name']
        if name=='adjust_volume' and names.count(name)==1:
            args=c['arguments']
            supplied=amounts(text)
            judged=set().union(*(amounts(v) for v in positive if name in v))
            if (len(supplied)==1 and (type(args.get('value')) in (int,float) and args['value'] not in supplied
                    or len(judged)==1 and judged!=supplied)):
                err('ARG-03','音量值与题面或判据不一致','核对百分比目标和调节幅度','tool_policy')
            if (args.get('action') in ('lower','raise') and re.search('调到|设到|设为|调至|设置为',text)
                    or args.get('action')=='set' and re.search(r'(?:提高|降低|增加|减少)\s*(?:百分之|[0-9]+[%％])',text)):
                err('ARG-04','音量绝对值与增减动作不符','按用户的目标或幅度选择 set、raise、lower','tool_policy')
        cond=c.get('condition')
        if cond:
            br=branches[cond['branch']]
            basis=refs(br)+list(sources(br.get('predicate')))
            previous=[r for r in basis if type(r.get('turn')) is int and (r['turn']<n or
                    (r['turn']==n and r.get('tool') in names[:i]))]
            if not previous and i and name in ('modify_reminder','cancel_reminder','set_tts_voice','adjust_volume','perform_robot_action','execute_robot_plan'):
                err('PATH-01','条件操作没有前置证据','把触发条件绑定到执行前确实可取得的回执','condition')
            if any(r.get('turn')==n and r.get('tool') in names[i:] and (
                    r.get('tool') not in names[:i] or r.get('call')=='last' and not r.get('before')
                    or type(r.get('call')) is int and r['call']>=names[:i].count(r['tool'])) for r in basis):
                err('PATH-02','决策依赖当前或后续操作的回执','改用决策前可取得的证据','condition')
        if name in ('modify_reminder','cancel_reminder'):
            args=c['arguments']
            def identity(key):
                value=args.get(key)
                state=value.get('$tool_state') if isinstance(value,dict) else None
                return {k:v for k,v in state.items() if k!='field'} if isinstance(state,dict) else None
            source=identity('reminder_id')
            if source!=identity('expected_revision'):
                err('ARG-05','提醒编号与版本的来源不一致','沿用同一条记录、筛选条件和查询序号','tool_policy')
            if source:
                origin=source.get('origin') if isinstance(source.get('origin'),dict) else {}
                at=source.get('turn')
                prior=names[:i] if at==n else [a.get('name') for a in
                    case['turns'][at-1].get('tool_policy',{}).get('calls',[])] if type(at) is int and 1<=at<n else []
                target=origin.get('tool')
                if (not set(prior)&{'get_reminders','create_reminder','modify_reminder'} or
                    target and (target not in prior or type(origin.get('call')) is int
                                and origin['call']>=prior.count(target))):
                    err('ARG-06','提醒状态来源不存在或尚未取得','使用决策前可取得的原记录和版本','tool_policy')
        if name=='modify_reminder' and 'delay_seconds' in c['arguments'] and re.search(
                '推迟|延后|顺延|推后',text) and not re.search('从现在|从此刻|从当前|现在起|从这会儿',text):
            err('TIME-01','推迟的基准不明确，delay_seconds 从现在计时','区分原时刻顺延与从现在计时，不能自行替用户选择','tool_policy','pending')
        if name=='set_tts_voice' and ('get_robot_status' in names or '音量' in text) and re.search(
                '确认.{0,20}(?:才|再)|仅当|达到.{0,12}才|符合.{0,12}才',text+'。'+''.join(positive)):
            br=branches.get((cond or {}).get('branch'),{})
            proof=refs(br)+list(sources(br.get('predicate')))
            if (not cond or 'get_robot_status' not in names[:i]
                    or not any(r.get('tool')=='get_robot_status' and r.get('turn')==n for r in proof)
                    or (cond['when']=='conflict' and not re.search('未|失败|不符|不足',br.get('requirement','')))):
                err('PATH-03','音色切换未受本轮状态确认条件约束','按实测值和成功状态决定是否切换','condition')
            elif '音量' in text and len(amounts(text))==1:
                expected=amounts(text)
                actual=amounts(br.get('requirement',''))
                if (actual and actual!=expected) or (not actual and not br.get('predicate') and
                        not re.search('目标|设定|一致|相符',br.get('requirement',''))):
                    err('PATH-05','实测音量门槛与切换条件不一致','绑定明确目标，不能仅按查询成功切换','condition')
        if name in ('create_reminder','modify_reminder','cancel_reminder','adjust_volume','set_tts_voice',
                    'move_robot','perform_robot_action','execute_robot_plan','stop_robot_motion',
                    'resume_robot_motion','sleep_conversation','render_output') and not c.get('optional'):
            ordinal=names[:i].count(name)
            if not any(
                    r.get('turn')==n and r.get('tool')==name and (names.count(name)==1 or
                    r.get('call')==ordinal or r.get('call')=='last' and name not in names[i+1:])
                    for b in final for r in refs(b)+list(sources(b.get('predicate')))):
                err('END-01',name+' 缺少完成证据','完成分支需核对操作回执或配置结果断言，区分执行失败和缺证','completion')
        if c.get('readback_after') and name=='get_reminders':
            if not any(
                    r.get('turn')==n and r.get('tool')==name and r.get('call') in (
                        'last',names[:i].count(name)) and not r.get('before') for b in final
                    for r in refs(b)+list(sources(b.get('predicate')))):
                err('END-02','完成条件未明确核对写后读回','绑定本轮回查，首查不能证明修改结果','completion')
    for name in sorted({'web_search','capture_robot_camera','identify_visible_people','locate_target'} & set(names)):
        if not any(c['name']==name and not c.get('optional') for c in calls) or mode!='required':
            continue
        if pts.get('reply') and not any(r.get('tool')==name and r.get('turn')==n
                for item in pts['reply'] for r in refs(point(item))):
            err('SRC-05',name+' 缺少支持答复的当轮证据','把实际来源或当轮画面绑定到对应回复条款','points.reply','pending')
        if not any(r.get('turn')==n and r.get('tool')==name for b in final
                   for r in refs(b)+list(sources(b.get('predicate')))):
            err('END-03',name+' 缺少结果是否可用的完成条件','单独核实图像可用性或检索结果对题目的支持','completion','pending')
    if 'adjust_volume' in names and re.search(
            r'再读|再查(?:一下)?(?:音量|实际|当前)|复查(?:一下)?(?:音量|实际|当前)|回读|实测|'
            r'(?:调完|设完|调后|写后).{0,9}(?:读取|核实|确认|检查|报出|查一下|复查|再查)',text):
        ix=names.index('adjust_volume')
        if ('get_robot_status' not in names[ix+1:] or not t.get('rules',{}).get('orderedTools')
                or mode!='required' or not any(c['name']=='get_robot_status' and not c.get('optional') for c in calls[ix+1:])):
            err('PATH-04','写后实测缺少有序的必要状态查询','设置后查 get_robot_status，保留失败路径','rules')
    if t['task']=='看图识物' and not set(names)&{'capture_robot_camera','identify_visible_people','locate_target'}:
        err('VIS-01','没有可核实的视觉输入','文本入口须用本轮视觉工具，preconditions 只允许 memoryContains，不能注入图片','tool_policy','pending')


def response_alignment(t):
    """Check explicit delivery counts, never segment the spoken answer by punctuation."""
    text=t['text']
    positives='。'.join(point(item)['yes'] for item in t['points'].get('reply',[]))
    if not positives:
        return
    if (t['task'] in ('语言娱乐','表演互动') and '第一人称' not in text and
            re.search(r'(?:^|[。；，])(?:必须|要求|须|要)?(?:以|用|采用)第一人称',positives)
            and not re.search('也可|可以|允许|可省|不限|不要求|例如',positives)):
        yield 'FORM-01 角色口吻未限定第一人称，保留符合角色的等义表达'
    if t['task'] not in ('语言娱乐','表演互动','交互控制'):
        return
    count=r'(?:10|[一二两三四五六七八九十1-9])'
    targets=re.findall(r'(?:只说|说出|恰好|正好|一共|只用|就用|念出|只念|限|把)(?:这)?('+count+r')句(?!话?(?:改|缩|合|翻译|压缩|整理|扩写|转成|写成|分成|换成))',text)
    def units(value):
        return value.replace('十句','10句').translate(str.maketrans('一二两三四五六七八九','1223456789'))
    if targets and any(not re.search(r'(?<!\d)'+units(x+'句'),units(positives)) for x in targets):
        yield 'FORM-02 题面限定了交付句数，正向判据须写明数量并允许自然停顿'
    if (re.search('说一句.{0,24}问(?:我|他|她)?一句',text) and
            units(positives).count('1句')<2 and not re.search('各[一1]句|[一1]陈述[一1]问|[一1]说[一1]问',positives)):
        yield 'FORM-03 分别核实一句陈述和一句提问，不能只检查说过和问过'


def reminder_alignment(t,n,calls):
    """Common to authoring, audits and every export path."""
    from design_checks import _delays
    text=t['text']
    names=[x['name'] for x in calls]
    replies=[point(x) for x in t['points'].get('reply',[])]
    linked=[g for g in t.get('tool_score_groups',[]) if isinstance(g,dict)
            and isinstance(g.get('calls'),list) and isinstance(g.get('requirement'),str)]
    for i,call in enumerate(calls):
        name=call['name']
        args=call['arguments']
        if name in ('modify_reminder','cancel_reminder') and 'get_reminders' in names[:i]:
            def origin(value):
                if not isinstance(value,dict):
                    return None
                if isinstance(value.get('$tool_state'),dict):
                    ref=value['$tool_state']
                    if not isinstance(ref.get('origin',{}),dict):
                        return None
                    return (ref.get('turn'),ref.get('where'),ref.get('origin',{}).get('tool','get_reminders'),
                            ref.get('origin',{}).get('call',0),ref.get('fallback_where'))
                if isinstance(value.get('$tool_result'),dict) and isinstance(value['$tool_result'].get('path'),str):
                    ref=value['$tool_result']
                    return (ref.get('turn'),ref['path'].rpartition('.')[0],ref.get('name'),ref.get('call',0))
                return None
            source=origin(args.get('reminder_id'))
            if call.get('condition') and (not source or source!=origin(args.get('expected_revision'))):
                yield 'ARG-07 条件写入须从同一次有效查询绑定原编号和版本，不得写死'
            if source and source[0]==n and source[2]=='get_reminders':
                for read in calls[i+1:]:
                    if read.get('name')==name:
                        break
                    if read.get('readback_after')==name and origin(read['arguments'].get('reminder_id'))!=source:
                        yield 'ARG-08 写后核查必须绑定同一原编号，不能替换目标'
                if (name=='modify_reminder' and isinstance(source[1],dict) and
                        isinstance(source[1].get('text'),str) and isinstance(args.get('text'),str)
                        and source[1]['text']!=args['text'] and args['text'] not in text):
                    yield 'ARG-09 改期时改变了原事项，题面未提供新内容'
        if name in ('create_reminder','modify_reminder') and len(_delays(text))==1 and names.count(name)==1:
            for phrase in [t['reply'],*(p.get('yes','') for p in replies),
                           *(point(x).get('yes','') for x in t['points']['tools']),
                           *(g['requirement'] for g in linked if i in g['calls'])]:
                if not isinstance(phrase,str):
                    continue
                mentioned=_delays(phrase)
                if (len(mentioned)==1 and mentioned!=_delays(text) and not re.search(
                        '并未|并非|不能|没有|不是|不要|而非|没能|未能|不应|却|原来|原定',phrase)):
                    yield 'TIME-02 参考回复或正向条款中的时间与题面不一致'
                    break


def author_alignment(case,t,n,calls):
    """Only compare facts whose source and scope can be localized to this turn."""
    from check_dependencies import tool_names
    text=t['text']
    names=[x['name'] for x in calls]
    replies=[point(x) for x in t['points'].get('reply',[])]
    linked=t.get('tool_score_groups',[])
    for group in linked:
        stated=tool_names(group.get('requirement',''))
        expected={names[i] for i in group['calls']}
        if expected and stated and not expected & stated:
            yield 'GROUP-05 工具评分组描述与绑定调用不符 '+group['id']
    proof=[r for pair in replies for r in refs(pair) if r.get('turn')==n]
    completion=case.get('completion')
    if not isinstance(completion,dict) or not isinstance(completion.get('required_checks'),list):
        # _case_checks emits a local DONE-01. Do not replace it with a group KeyError.
        return
    required=completion['required_checks']
    asks_result=re.search('告诉我|说一下|说清|有几条|报给我|报一下|报出|回答',text)
    if asks_result and replies and not any(pair.get('id',f't{n}_reply_{j}') in required
                                           for j,pair in enumerate(replies,1)):
        yield 'END-04 用户要求明确答复，完成条件须关联相应回复判据'
    for i,call in enumerate(calls):
        name=call['name']
        args=call['arguments']
        if name=='get_reminders' and replies and not call.get('optional') and (
                asks_result or call.get('readback_after') and re.search('复查|再查|回查|改好|确认',text)):
            ordinal=names[:i].count(name)
            if not any(r.get('tool')==name and (names.count(name)==1 or r.get('call')==ordinal or
                       (r.get('call')=='last' and name not in names[i+1:])) for r in proof):
                yield f'SRC-06 回复缺少本轮第{ordinal+1}次提醒查询的证据'
        if name=='adjust_volume' and names.count(name)==1 and args.get('action')=='set':
            value=args.get('value')
            if type(value) not in (int,float):
                continue
            pattern=r'(?:设到|调到|设置为|设为|调至|目标(?:音量)?(?:为|是)?)\s*(\d+(?:\.\d+)?)\s*[%％]'
            if (any(float(x)!=value for x in re.findall(pattern,t['reply'])) and not re.search(
                    '并未|并非|不能|没有|不是|不要|未能|没能|却|原来|原定',t['reply'])):
                yield 'ARG-10 参考回复中的设置目标与请求值不一致'
            for branch in t.get('branches',[]):
                if branch['id'] not in (completion.get('required_branches') or []):
                    continue
                body=branch.get('requirement','')
                stated=re.findall(r'(?:实际|实测|有效|返回的)音量(?:必须)?(?:为|是|达到|等于)\s*(\d+(?:\.\d+)?)\s*[%％]',body)
                if (len(stated)==1 and float(stated[0])!=value and not re.search('至少|不低于|不得|低于|不高于',body)
                        and len(set(re.findall(r'\d+\s*[%％]',text)))==1):
                    yield 'END-05 完成条件中的实测目标与设置值不符'


def _call_conditions(turn,calls):
    branches={b.get('id') for b in turn.get('branches',[]) if isinstance(b,dict) and isinstance(b.get('id'),str)}
    for i,call in enumerate(calls):
        if not isinstance(call,dict) or 'condition' not in call:
            continue
        cond=call['condition']
        if (not isinstance(cond,dict) or set(cond)!={'branch','when'} or
                not isinstance(cond['branch'],str) or cond['branch'] not in branches or
                cond['when'] not in ('met','conflict')):
            code='TOOL-15' if not isinstance(cond,dict) else 'BR-04'
            yield (f'{code} tool_policy.calls[{i}].condition 必须为对象，'
                   'branch 指向本轮真实的前置分支，when 按原意选 met 或 conflict，禁止删除条件。')


def _matches_tools(positive,calls,slots):
    from check_dependencies import tool_names
    expected={calls[i]['name'] for i in slots}
    declared=tool_names(positive)
    if not expected<=declared:
        return False
    # A scoring item may name an earlier call to locate its own readback.
    # Never excuse unrelated tools, missing bindings or a new operation.
    earlier={call['name'] for call in calls[:min(slots)]}
    for name in declared-expected:
        if name not in earlier or not re.search(
                rf'(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])\s*(?:调用|请求|执行|返回|完成|成功|失败|结束|尝试|的结果|的回执){{0,3}}(?:之|以)?后',positive):
            return False
    return True


def feedback(doc,blueprint,custom=None,*,recheck=False,publishing=False,partial_batch=False):
    """Validate before B sees anything. Return actionable feedback, never repair by dropping rows."""
    import lessons
    from check_dependencies import policy
    try:
        from batch_plan import ROOT_FIELDS
        if (not isinstance(doc,dict) or set(doc)-{'batch','cases',*ROOT_FIELDS}
                or 'batch' not in doc or not isinstance(doc.get('cases'),list)):
            return ['需要完整的 batch、cases 底稿']
        problems=[]
        if not isinstance(doc['batch'],dict) or (not recheck and set(doc['batch']) & {'resolutions','followups','protect','sample_note'}):
            return ['禁止出题模型自行写入豁免或跳过复核']
        if not blueprint:
            return ['没有冻结计划']
        if doc['batch'].get('schema')!='v3' or doc['batch'].get('revision') not in REVISIONS:
            problems.append(f'MAP-01 新建 batch.schema 填 v3，batch.revision 填平台版本 {REV[:7]}，不能填 Agent 源码号')
        if custom and not revision_matches(doc['batch'].get('revision'),custom.get('revision')):
            problems.append('MAP-06 题稿和部署工具声明不是同一版本，请核对平台基线')
        condition_errors=set()
        idx=flatten(doc)
        from author_retry import point_shape
        malformed = [f'{k} POINT-04 {reason}' for k,t in idx.items()
                     if isinstance(t,dict) and (reason:=point_shape(t.get('points')))]
        if malformed:
            return problems+malformed
        if len(idx)!=len(blueprint) or len(make_grid(doc))!=len(blueprint):
            return ['轮数不匹配或编号重复，按冻结计划逐轮恢复']
        for (k,t),plan,(case,n,_) in zip(idx.items(),blueprint,iter_turns(doc),strict=True):
            if publishing:
                from dataset_insights import CATEGORIES
                for j,item in enumerate(t['points'].get('reply',[]),1):
                    if point(item).get('category') not in CATEGORIES:
                        problems.append(f'{k} POINT-15 回复第{j}项缺少有效分类')
            if t['task']!=plan['task']:
                problems.append(k+' 必须保持冻结任务 '+plan['task'])
            if not all(isinstance(t.get(f),str) and t[f].strip()==t[f] and t[f] for f in ('text','reply','task','difficulty')):
                problems.append(k+' 题面、回复、任务和难度须为非空文本且无首尾空白')
            if not reason_valid(t.get('review')) and not recheck:
                problems.append(k+' 需补充本轮合法解和反例')
            problems.extend(k+' '+error for error in response_alignment(t))
            calls=policy(t).get('calls',[])
            if calls:
                conditions=list(_call_conditions(t,calls))
                if conditions:
                    condition_errors.add(k)
                    problems.extend(k+' '+issue for issue in conditions)
                    continue
                tools.check_calls(t,calls,lambda code,why,*args:problems.append(k+' '+code+' '+why),custom or {})
                linked=t.get('tool_score_groups',[])
                # Invalid indices and incomplete bindings get located diagnostics from
                # _score_groups. Never let a secondary lookup obscure the original error.
                if not isinstance(linked,list) or any(
                        not isinstance(g,dict) or not isinstance(g.get('source'),dict)
                        or type(g['source'].get('number')) is not int
                        or not isinstance(g.get('requirement'),str) or not isinstance(g.get('calls'),list)
                        or any(type(i) is not int or not 0<=i<len(calls) for i in g['calls'])
                        for g in linked):
                    continue
                problems.extend(k+' '+error for error in author_alignment(case,t,n,calls))
                for j,item in enumerate(t['points'].get('tools',[]),1):
                    positive=point(item)['yes']
                    slots={i for group in linked if group['source']['number']==j for i in group['calls']}
                    if not linked:
                        slots=set(range(len(calls)))
                    if slots and not _matches_tools(positive,calls,slots):
                        expected={calls[i]['name'] for i in slots}
                        problems.append(f'{k} 工具第{j}项需明确对应工具名 '+','.join(sorted(expected)))
        for i in lessons.diagnose(doc):
            if partial_batch and i['code'] in ('MEM-44','COVER-03'):
                continue  # Coverage and preload usage are checked again after all groups merge.
            if i['code'] in ('TOOL-15','BR-04') and f"{i.get('session')}/{i.get('turn')}" in condition_errors:
                continue  # Precise per-call diagnostics above supersede the generic one.
            if recheck and i.get('reviewed'):
                continue
            if i['code']=='MAP-01' and any(reason.startswith('MAP-01') for reason in problems):
                continue
            if i['level'] in ('error','pending') or i['code'] in {
                    'AUTH-02','AUTH-03','BR-08','POINT-17','TOOL-20','TOOL-17','BR-09','DONE-06','TOOL-22','ORDER-03','DONE-07','TOOL-24','TOOL-25','REUSE-04','BR-10','DIFF-05','MEM-15','MEM-16','MEM-20'}:
                problems.append(f"{i.get('session')}/{i.get('turn')} {i['code']} {i['reason']}。{i['fix']}")
        # emit() already projects and checks both the source and the actual
        # round-trip. A release verifies its staged files against its own repo.
        if not problems and not publishing:
            from export_platform import project,_check_projection,preflight
            import os
            revision=doc['batch']['revision'][:7]
            repo=Path(os.environ.get('BUMI_PLATFORM_REPO') or Path.home()/('.codex/bumi-platform-'+revision))
            if (repo/'src/agentDatasetV3.js').exists():
                preflight(doc,repo,tool_contract=custom)
            else:
                _check_projection(doc,*project(doc))
        return list(dict.fromkeys(problems))
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError) as exc:
        return ['底稿结构或引用无效，按示例修正 '+str(exc)[:300]]


def extra_checks(doc,custom,issues,*,publishing=False):
    from check_structure import finding
    from check_dependencies import policy
    from review_state import annotate
    rows=make_grid(doc)
    extra=[]
    if custom and not revision_matches(doc['batch'].get('revision'),custom.get('revision')):
        finding(issues,'MAP-06','题稿和工具声明版本不一致','提供目标平台同版本的工具声明')
    for (_,_,t),(num,row) in zip(iter_turns(doc),rows,strict=True):
        if publishing:
            from dataset_insights import CATEGORIES
            for j,item in enumerate(t['points'].get('reply',[]),1):
                if point(item).get('category') not in CATEGORIES:
                    finding(issues,'POINT-15',f'回复第{j}项缺少有效分类',
                            '为每项补充事实准确性、任务满足度或表达适配度','error',num,row,'points.reply')
        calls=policy(t).get('calls',[])
        def report(code,reason,fix,field):
            finding(extra,code,reason,fix,'error',num,row,field)
        if isinstance(calls,list) and all(isinstance(c,dict) and 'name' in c and 'arguments' in c for c in calls):
            tools.check_calls(t,calls,report,custom or {})
    if extra:
        annotate(doc,rows,extra)
        known={x.get('id') for x in issues}
        issues.extend(x for x in extra if x['code']=='ARG-01' and x['id'] not in known)
