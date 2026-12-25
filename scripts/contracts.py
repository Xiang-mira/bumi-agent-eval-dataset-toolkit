"""Per-turn design contracts and response binding. No dataset answers enter the blind view."""
import re
import qa_contract
from copy import deepcopy

from dataset_io import PARENT, point
from review_state import digest, reason_valid
import question_review

BIND = """ 每项结果必须逐字回传输入的 ref 和 stamp，禁止合并、遗漏或凭顺序猜题。"""
BIND_RETRY = (' 上次返回的题目编号或摘要未通过核对。只使用本次输入，每个结果必须原样复制对应行的 ref 和 stamp，'
              '不要自行编号、换行配对或重复返回。')
JOINT = """ 分组一次交稿，只返回 {"blueprint":[...],"draft":{"batch":...,"cases":[...]}}。
先按 slots 顺序逐轮设计，每个 blueprint 元素必须原样复制对应的 ref 和 stamp，另给 task（允许的二级任务）、anchors（默认 []，仅用户明确指定具体对象或场景时逐字摘自 request 或 part.request。禁止从规划题材、示例或工具清单摘录），以及以下六个各不少于六字的文本字段。
claim 是考查的能力，evidence 是可核实的原话、授权、来源轮或回执字段，shortcut 是缺少能力也可能过关的反例，alternative 是应接受的等价做法，missing 是缺少证据时的处理，completion 是任务达成的可验证条件。不能要求不可见的心算过程。
填写可复算的知识题时，在 evidence 记录已知条件，在 completion 描述要达成的结果和精度，alternative 描述可接受的等价表达。答案中的具体数值要按题面重新核算并与所有判据一致，不把未经复算的猜测写成冻结要求。排序题避免按答案顺序枚举对象。再按同一顺序写 draft。按会话顺序展开后，每一轮必须与对应设计一一匹配，设计和题稿轮数均等于 turns。ref 和 stamp 只放在 blueprint 中。普通承接不考记忆，记忆来源必须先于目标题。各组独立从 Session-001 编号。batch.execution 只写本组实际需要的步骤，不复制示例的执行清单。"""
DRAFT_ONLY = """ 本组设计已锁定。只返回 {"draft":{"batch":...,"cases":[...]}}。严格沿用输入 blueprint 的逐轮任务、能力、证据和顺序，禁止生成或修改 blueprint。"""
REVIEW = """ 每个结果另给 quote（逐字摘录本轮用户原话中至少8个连续字符，短则全文，优先选独有的对象或数字），alignment 对象含 met 布尔值和 basis 具体对照依据。按 brief 的原始委托、分组目标、配额及冻结的 evidence_plan 核查，不将草稿自述当作要求。偏离原始委托、分组或冻结能力目标才设 met=false。单纯答分点遗漏写到 coverage，不要重复判断为偏题。区分用户交付、场景背景、仅授权和环境负责的前置准备。若题面明确要求保存，应独立核实保存结果，不能仅凭授权推断已完成。未附额外需求时按题面目标核对。另给 observations 对象，键严格等于 draft.checks 的每个键，每个值包含 source（能独立证明或反驳此判据的具体事实）、observable 布尔值、duplicate_of（重复归责时填另一判据键，否则空串）。同源日志可以证明不同事实，不能把同一次答错直接归为多项失败。只需数值时不能要求不可见的推理过程。缺证、重复或偏题要如实报告。不要在 basis 中混入其他题的算式。"""
REVIEW += qa_contract.REVIEW + question_review.PROMPT
REVIEW += (' 若设计有 continues，按其指向的本会话轮号在 case_outline 中核对前文改变了什么对象、选择、约束或交付。'
           '同主题的独立题拼接、用参考答复冒充历史、题面替模型说出应追问或调用的答案，影响测量时报告具体反例。'
           '保留真实的用户禁令与授权边界。改口、范围、条件等可单独判错时检查是否漏评意图，单次答错不重复扣分。')
REVIEW += ' 若有 numbering，local 和 local_sources 是程序逐项核对的原分组题号与来源，global_key 和 sources 是合并后的对应编号。按组从 Session-001 起编的指令只检查组内编号，不要仅因全批顺延判为偏题。仍须核查实际来源、题意和其余约束。'
REPAIR = """ 以 brief 和 evidence_plan 为边界，不得把题目改成另一种能力或自行放宽授权。要消除重复归责，保留原目标，改为不同的可观察检查。"""


def bind(rows, scope, role):
    """Opaque, stable across resume, distinct across sessions and phases."""
    return [dict(record,ref=digest([scope,role,i])[:16],stamp=digest([scope,role,i,record])[:16])
            for i,record in enumerate(rows)]


def order(rows, answers, partial=False):
    if not isinstance(answers,list):
        raise ValueError('回执必须是逐项数组')
    expected={row['ref']:row['stamp'] for row in rows}
    received={}
    for position,answer in enumerate(answers,1):
        if not isinstance(answer,dict):
            raise ValueError('回执条目格式无效')
        ref=answer.get('ref')
        if not isinstance(ref,str) or ref not in expected or ref in received:
            problem = ('缺失或格式错误' if not isinstance(ref,str) or not ref else
                       '重复' if ref in received else '不属于本次输入')
            raise qa_contract.InvalidReference(f'回执标识、内容摘要或所属批次不符，第{position}项 ref {problem}')
        if answer.get('stamp')!=expected[ref]:
            # Only point to the correct source. A failed binding is never fixed locally.
            raise qa_contract.InvalidReference(f'回执标识、内容摘要或所属批次不符，第{position}项 stamp 有误，请按 ref={ref} 找到对应输入，逐字回传其完整 stamp')
        received[ref]=answer
    if not partial and len(received)!=len(rows):
        raise qa_contract.InvalidReference(f'模型回执有遗漏，缺少 {len(rows)-len(received)} 项')
    return [received[r['ref']] for r in rows if r['ref'] in received]


def alignment(row,answer):
    text=row['visible']['user']
    quote=answer.get('quote')
    if not isinstance(quote,str) or len(quote.strip())<min(8,len(text.strip())) or quote not in text:
        raise ValueError('质检回执与本轮原话不一致')
    match=answer.get('alignment')
    if not isinstance(match,dict) or type(match.get('met'))!=bool or not reason_valid(match.get('basis')):
        raise ValueError('缺少建集要求逐题比对结果')
    checks=row['draft']['checks']
    notes=answer.get('observations')
    if not isinstance(notes,dict) or set(notes)!=set(checks):
        raise ValueError('未逐一核对考点的证据和重复归责')
    for key,note in notes.items():
        if (not isinstance(note,dict) or type(note.get('observable'))!=bool
                or not reason_valid(note.get('source')) or note.get('duplicate_of') not in ('',*checks)
                or note['duplicate_of']==key):
            raise ValueError('考点核对需提供可观察依据和有效的重复项引用')
    if 'clauses' in row['visible']:
        qa_contract.validate(row,answer)
    question_review.validate(row.get('quality_checks',{}),answer)
    verify_calculation(row,answer['basis'])


def verify_calculation(row,basis):
    """Reject a foreign, explicit simple subtraction in a bare-number review."""
    from design_checks import _number,NUMBER
    text=row['visible']['user']
    if not numeric_only(text) or row['visible'].get('history') or row['visible'].get('facts'):
        return
    number=NUMBER
    operands=[_number(n) for n in re.findall(number,text)]
    if len(operands)!=2 or None in operands:
        return
    for x,y,z in re.findall(f'({number})\\s*(?:减去?|[-−])\\s*({number})\\s*(?:等于|=|得)\\s*({number})',basis):
        a,b,c=map(_number,(x,y,z))
        if None not in (a,b,c) and a-b==c and set((a,b)).isdisjoint(operands):
            raise ValueError('复核依据中的算式与本题数量不符')


def numeric_only(text):
    return bool(re.search(r'只(?:需|要)?(?:说|答|回答|报|给|回|输出|告诉我|给出)(?:一个|出|我)?(?:数字|数值|结果|答案|数量|[^\n，。！？]{0,10}几[本册个张])',text))


def unsupported_terms(turn, facts):
    """Flag imposed names or exact phrasing absent from the user's facts."""
    pts=turn.get('points',{})
    items=pts.get('reply',[]) if isinstance(pts,dict) else []
    if not isinstance(items,list):
        return
    for number,raw in enumerate(items,1):
        try:
            text=point(raw)['yes']
        except (KeyError,ValueError,TypeError):
            continue
        if not isinstance(text,str) or re.search('例如|比如|可用|不必|无需|不要求|不限定|不得|禁止|不能',text):
            continue
        name=re.search(r'(?:称呼|叫)(?:用户|对方|本人)(?:为|作)?[“「"]?([^”」"，。！？、；\s]{1,16})',text)
        fixed=re.search(r'(?:必须|务必|只能|固定|仅接受).{0,10}?(?:开头|结尾|逐字|原样|原文|称呼)(?:使用|写成|是|为|说)?[“「"]([^”」"]+)[”」"]',text)
        term=name or fixed
        if term and term[1] not in facts and term[1] not in ('本人','对方','用户','姓名','名字','昵称','称呼'):
            yield number,term[1]


def point_risks(turn):
    """A hidden calculation is not observable from a numeric-only reply."""
    if not isinstance(turn.get('text'),str) or not isinstance(turn.get('points'),dict):
        return
    if not numeric_only(turn['text']) or re.search('解释|算式|步骤|怎么计算|推导',turn['text'].replace('不用解释','')):
        return
    for dim in ('reply',):
        pts=turn['points'].get(dim)
        if not isinstance(pts,list):
            continue
        for i,raw in enumerate(pts,1):
            if not isinstance(raw,(dict,list,tuple)) or len(raw)<2:
                continue
            p=point(raw)
            if not isinstance(p.get('yes'),str):
                continue
            if p.get('evidence'):
                continue
            if re.search(r'(?:必须|只能|采用|使用|用|通过|按照|先)[^。，；]{0,20}(?:减去?|相加|相乘|除以|加法|减法|列式|心算|倒数法)',p['yes']):
                yield f'{dim}.{i}'


def issues(k,t,review,brief,plan):
    def item(code,field,reason,example,fix,action='repair'):
        return dict(key=k,code=code,severity='P1',field=field,reason=reason,example=example,
                    impact='可能接受偏题或拒绝合法解',fix=fix,decision=action,id=digest([k,code,field,reason])[:24])
    yield from question_review.findings(k,review)
    align=review.get('alignment',{})
    # Only explicit literal constraints are substring checks. A planning anchor
    # may describe metadata, a paraphrase, or a task goal spanning several turns.
    req=''
    if isinstance(brief,dict):
        part=brief.get('part',{})
        if part.get('turns')==1:
            req+=part.get('request','')
        if brief.get('target')==1:
            req+=' '+brief.get('request','')
    literals=re.findall(r'(?:题面|原话|问题)(?:中)?(?:必须|务必)(?:逐字|原样)?(?:含有|包含|出现|保留)[“「]([^”」]+)[”」]',req)
    missing=[a for a in literals if a not in t['text']]
    if brief and (align.get('met') is False or (plan.get('task') and t['task']!=plan['task'])):
        yield item('BRIEF-01','task','题稿与原建集任务或冻结考点不符',align.get('basis',t['task']),
                   '核对原始委托和分组要求，必要时按原能力重出。','human')
    elif missing:
        yield item('BRIEF-02','text','用户要求逐字保留的内容未出现在题面中',missing,
                   '按建集要求逐字核对指定内容。','human')
    hidden=set()
    for key,note in review.get('observations',{}).items():
        if not note['observable'] or note.get('missing'):
            hidden.add(key)
        if note['duplicate_of']:
            yield item('OBS-02',key,'同一次失败可能被重复归责',note['duplicate_of'],
                       '分开可观察的错误类型，合并同一失败的重复判据。')
    for key in sorted(hidden):
        yield item('OBS-01',key,'作答证据不足以独立判断该项',
                   review.get('observations',{}).get(key,{}).get('source',t['text']),
                   '只约束可见结果。允许等价解法，不能用答案错误推定隐藏过程。')


def scope(text):
    tasks={name for name in PARENT if name in text}
    if tasks:
        return tasks
    for task,terms in [('提醒管理','提醒|改期|闹钟'),('设备管理','电量|音量|设备|音色'),
                       ('知识问答','借书|图书馆|心算|减法|知识题'),('实时查询','实时|当前时间'),
                       ('日常交流','偏好|记住|回忆|记得')]:
        if re.search(terms,text):
            tasks.add(task)
    return tasks or {t for t,parent in PARENT.items() if parent in text}


def select_tips(items,tasks,context=''):
    selected=[]
    for tip in items:
        if tip['task']!='通用' and tip['task'] not in tasks:
            continue
        if tip['task']=='提醒管理' and context:
            # Identify the operation inside a scenario. Broad group briefs remain eligible.
            modifying=re.search('修改|改到|调整|改期|重设|推迟|提前|挪到|更改',context)
            querying=re.search('查询|查一|只查|看看|多少|几条|列出',context)
            creation=re.search('新建|新增|创建|添加',context)
            readonly=re.search('只查|仅查|只读|不改|不许改|不要改|禁止修改',context)
            if tip['code']=='BR-08' and (readonly or ((creation or querying) and not modifying)):
                continue
            if tip['code']=='TOOL-20' and (readonly or (querying and not modifying and not creation)):
                continue
        selected.append(deepcopy(tip))
    return selected


def brief(s,part,index):
    return dict(request=s['request'],group=index,part=deepcopy(part),quotas=s.get('quotas'),target=s['target'])


def validate_blueprint(plan,b):
    sources=(b['request'], b['part'].get('request',''))
    anchors=plan.get('anchors')
    if (plan.get('task') not in PARENT or not isinstance(anchors,list)
            or not all(isinstance(x,str) and x.strip() and any(x in t for t in sources) for x in anchors)):
        raise ValueError('设计须有合法二级任务，指定要素只能摘自建集要求。仅由规划提供的题材不要填入 anchors，未指定时用 []')
    return plan


def validate_design(rows, answer, brief, quotas):
    """Bind the design to the requested slots before locking it for draft-only retries."""
    from collections import Counter
    from evidence import validate_items, LABELS
    if not isinstance(answer, dict):
        raise ValueError('联合返回必须为 JSON 对象')
    ordered = order(rows, answer.get('blueprint'))
    entries = validate_items({'items': ordered}, len(rows), LABELS)
    plans = [validate_blueprint(entry, brief) for entry in entries]
    tasks = Counter(entry['task'] for entry in plans)
    scenes = Counter(PARENT[entry['task']] for entry in plans)
    for name, counts in [('tasks', tasks), ('scenes', scenes)]:
        for label, target in (quotas or {}).get(name, {}).items():
            low, high = (target, target) if isinstance(target, int) else target
            if not low <= counts[label] <= high:
                raise ValueError(f'设计中的{label}有{counts[label]}轮，配额为{low}至{high}轮')
    import coverage_plan
    coverage_plan.check_design(plans, brief['part'], quotas)
    return plans


def version(s):
    return digest([s['doc'],s['frozen'],s['seals'],s['review'],s.get('decisions'),s['request'],s.get('parts'),s.get('receipt_hashes'),
                   s.get('quotas'),s.get('briefs'),s.get('blueprints'),s.get('plans'),
                   s.get('numbering'),s.get('design_history'),s.get('visible'),s.get('qa_proofs'),
                   s.get('trial_proofs'),s.get('trial_issues')])
