"""Compile only de-identified advice. Never copy author or reviewer text into a later prompt."""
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


def classify(issue):
    import re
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
            if (issue['code']!='SEM-01' or k not in before or k not in after
                    or same_question(before[k],after[k]) or not any(x['key']==k for x in rev['changes'])):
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
