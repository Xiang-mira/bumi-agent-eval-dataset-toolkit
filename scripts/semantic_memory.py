"""Compile only de-identified advice. Never copy author or reviewer text into a later prompt."""
import re
from review_state import flatten
from lessons import same_question

SAFE = {
    'intent': ('混淆用户条件和目标。','逐一核实对象、否定、授权条件及本轮目标。','不明确时保留必要追问。'),
    'time': ('时间或单位的起算点错位。','核对秒数、时区、日期和相对基准。','相对原时间与从现在起的含义可以不同。'),
    'memory': ('临时信息或无授权事实影响了记忆判据。','回看来源、有效性、最后一次改口及泄题捷径。','临时例外不自动覆盖长期偏好。'),
    'evidence': ('考点缺少独立取证依据。','按轮次、对象、调用位置和字段验证单项证据。','明确失败不同于证据缺失。'),
    'result': ('把尝试操作误当成目标达成。','区分操作合规、实际目标达成和终态未知。','合理澄清可以合规而尚未完成。'),
    'fair': ('条款限制了等价正确解。','分别试等义说法、合法换序及必要短路径。','存在授权或先后依赖时必须保留约束。'),
    'difficulty': ('定档与必要判断或请求不一致。','从正常路径和独立能力重新核算难度。','合法异常短路径不降低基准档位。'),
    'answer': ('参考答复与可核实事实不符。','独立核实事实，再检查正负答分点和示范是否一致。','开放答法可以使用不同表达。')
}


def root_code(issue):
    field=str(issue.get('field','')).lower()
    reason=str(issue.get('reason',''))
    if re.search('checks|points|判据|意图',field) and re.search('不可见|独立证据|独立证明|无法观察|无法验证|隐含过程|计算方法',reason):
        return 'OBS-01'
    if re.search('checks|points|判据|意图',field) and re.search('重复归责|重复扣分|同一.{0,16}归责',reason):
        return 'OBS-02'
    if re.search('原始委托|建集要求|指定场景|偏离委托',reason):
        return 'BRIEF-01'
    if re.search('branch|condition|predicate|分支|条件',field) and re.search('唯一|恰好一条|数量阈值|匹配数',reason):
        return 'BR-08'
    if re.search('delay_seconds|tool_policy|参数',field) and re.search('秒|分钟|时长',reason):
        return 'TOOL-20'
    if re.search('difficulty|难度|^d$',field) and re.search('档|难度',reason):
        return 'DIFF-03'
    if re.search('evidence|证据',field) and re.search('错绑|取错|引用错误|交叉绑定',reason):
        return 'SRC-04'
    if re.search('tools?|policy|授权',field) and re.search('只查|禁止修改|不允许写入|未授权',reason):
        return 'AUTH-02'


def merge_findings(issues):
    # Never collapse unrelated branches, subjects, or different types of failure.
    static={}
    for q in issues:
        if q['code']!='SEM-01':
            static.setdefault((q['key'],q['code']),[]).append(q)
    result=[]
    for q in issues:
        code=root_code(q) if q['code']=='SEM-01' else None
        matches=static.get((q['key'],code),[])
        if code in ('OBS-01','OBS-02'):
            matches=[x for x in matches if re.search(r'(?<![a-zA-Z0-9_])'+re.escape(x['field'])+r'(?![a-zA-Z0-9_])',q['field'])]
        matches=[m for m in matches if m.get('category')==q.get('category')]
        if len(matches)!=1:
            result.append(q)
            continue
        primary=matches[0]
        primary.setdefault('corroboration',[]).append(q)
        if q['severity']=='P0':
            primary['severity']='P0'
        if q['decision']=='human':
            primary['decision']='human'
    return result


def classify(issue):
    if root_code(issue)=='BR-08':
        return 'intent'
    if root_code(issue)=='TOOL-20':
        return 'time'
    text=' '.join(str(issue.get(k,'')) for k in ('field','reason','fix'))
    for kind,pattern in [
        ('memory','记忆|召回|泄题|持久化|sources'),
        ('difficulty','难度|定档|difficulty|basis'),
        ('time','秒数|时间单位|时区|起算|分钟|delay_seconds'),
        ('result','终态|任务完成|完成条件|completion'),
        ('evidence','证据|取证|回执|evidence'),
        ('fair','换序|合理替代|等义|多解|合理追问'),
        ('intent','授权|意图|分支|条件|工具|tool_policy|branches'),
        ('answer','答复|回复|答案|判据|points|reply')]:
        if re.search(pattern,text,re.I):
            return kind


def distill(state,existing):
    before=flatten(state['source'])
    after=flatten(state['doc'])
    used={(x['task'],x['code']) for x in existing}
    rows=[]
    deferred=[]
    for rev in state['revisions']:
        for issue in rev['reasons']:
            k=issue['key']
            if (issue.get('category','defect')!='defect' or issue['code']!='SEM-01' or k not in before or k not in after
                    or same_question(before[k],after[k]) or not any(x['key']==k for x in rev['changes'])):
                continue
            if (after[k]['task'],root_code(issue)) in used:
                continue
            kind=classify(issue)
            if not kind:
                deferred.append(k)
                continue
            task=after[k]['task']
            code='SEM-'+kind.upper()
            if (task,code) in used:
                continue
            cause,prevent,allowed=SAFE[kind]
            rows.append(dict(task=task,code=code,cause=cause,prevent=prevent,allowed=allowed))
            used.add((task,code))
    return rows,sorted(set(deferred))
