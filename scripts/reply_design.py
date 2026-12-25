"""Design checks shared by the source draft, compact sheets and dual review."""
import re
from claim_compare import comparison_text

from dataset_io import clean, point


GUIDE = """回复质量按金集写。yes 直接进入主表，一项只写一句可单独判定的短句，写清对象、预期和必要限制，如“报出北京时间的时、分。”；no 只写同一项的错法。能分别答错就拆开，同一遗漏只算一次。不要为凑字数丢掉限定、引文、单位或对象。
只给同会话用户前文、本轮原话、当前考点和最终回复，仍须可判。事实准确性写出可核对的真值；任务满足度核对用户要的结果，实时查询只写报什么，不写后台真值；表达适配度写明语境和可观察要求，体谅具体处境，不匹配情绪关键词。默认接受等义表达和不同正确解法，明确要求照念才引用原文逐字核对。不得强加建议、过程、来源或固定句式。仅对话可见条件能限定本项适用范围；上游出错不豁免漏答。查询依据和实际成败留在结构化证据、分支及完成条件，禁止混进 yes/no 或用缺日志判答错。"""
GUIDE += """ 答案内容与用户另行指定的表达限制分项核对。例如数量是否正确和是否只报结果可以分别答错。拆项时同步更新反向判据和完成条件。"""
REVIEW = """ 复核回复质量时逐项遮住参考答案、回执、出处、其他考点和设计说明，仅凭同会话用户原话及这一项判断最终文字能否独立验收。分别试答正确、漏答或错答、等义或条件边界。在同一适用条件下，试着只改一项事实或表达，若同一条款中两个要求可以各自单独违反，给出反例并要求拆分。不要拆分同一事实的等义表达、必要单位或互斥分支。独立检查实时真值的取证路径、工具许可和完成条件。不能用口头确认证明执行，不能用后台异常豁免未交付。冗长本身只是编辑建议，混入后台依赖、无依据加码、漏考或重复扣分须指出具体反例。"""

# Do not interpret a quoted term the user wants explained as an instruction.
QUOTE = re.compile(r'[“「‘"]([^”」’"]+)[”」’"]')
HIDDEN = re.compile(
    r'豁免|免评|跳过本项|不计分|(?:其他|另一个|上一?|下一?|第[一二三四五六七八九十\d]+)(?:个|项|条)?考点'
    r'|(?:按|依据|根据|对照|核对|凭|以|参照|符合|与).{0,14}(?:回执|日志|后台|实际(?:读数|值|结果|执行|查询)|(?:本轮|当前|真实|当轮)设备状态|数据库|工具返回|查询结果|有效证据|最近有效)'
    r'|(?:上游|接口|工具|后台|设备|检索|时钟|系统|调用|执行)(?:查询|操作)?(?:返回值|回执|日志|异常|失败|超时)'
    r'|(?:查询|读取|设置|检索|调整|修改|执行|写入|接口|操作)(?:成功|失败|超时|异常|无结果)(?:时|后|才|则|[，,])'
    r'|(?:未命中|查不到|没查到|未查到|缺日志|读数缺失|结果不全|有回执|已查到|查空)(?:时|后|才|则|[，,])'
    r'|(?:依据|根据|对照|参照|核对|只依|基于|结合|凭)[^，。；]{0,12}(?:画面|图像|照片|摄像头|可见内容)(?!(?:的)?(?:文字)?描述)'
    r'|与[^，。；]{0,8}(?:画面|图像|照片)(?:相符|一致|吻合)'
    r'|tool_calls|result_evidence|checkpoint_id', re.I)
LIVE = re.compile(r'(?:当前|现在|最新|此刻|当地|今天|明天|实时|剩余|实际|本地).{0,12}(?:几点|时间|时分|日期|天气|气温|温度|降雨|电量|音量|汇率|股价)|还剩多少电')
VALUE = re.compile(r'时[间分刻]|日期|几点|月.{0,2}日|天气|温度|气温|降雨|电量|音量|股价|汇率|百分之|[0-9][%度点]')
ACCURATE = re.compile(r'(?:读数|数值|时间|结果|电量|音量|气温|温度)(?:准确|真实|正确)|与实际一致'
                      r'|(?:准确|正确|如实)(?:地)?(?:报告|报出|答出|给出|说出)[^，。；]{0,10}(?:时间|电量|音量|气温|温度|读数|日期)')
# A supplied starting value and an explicit calculation need no live lookup.
SUPPLIED = re.compile(r'(电量|音量|气温|温度|时间|现在)(?:是|为|还有|有|剩下|还剩)?\s*[0-9一二三四五六七八九十]+(?:%|％|度|点|时)')
SUBJECT = re.compile(r'电量|音量|气温|温度|时间|天气|汇率|股价|日期')
CALC = re.compile(r'消耗|再过|增加|减少|过去|过了|下降|升高|降低|推迟|提前')
EXACT = re.compile(r'逐字|照念|原样|一字不[差漏改]|一字不落|字不[差改]|照着读|按原[话文]|原封不动|精确复述')
FORCE = re.compile(r'关键词(?:命中|匹配)|(?:必须|只能|务必)(?:包含|说出|出现|用|使用)[“「‘"]|原话匹配|(?:出现|含有).{1,16}才通过')
EMPTY = re.compile(r'(?:准确|正确|明确)?(?:回答|答对|报出|回应|说明|说出|给出|满足|符合|完成|确认|提供|复述)(?:用户的?|对应的?|相关的?|正确的?|主要的?|指定的?)?(?:问题|要求|需求|答案|偏好|内容|时间和内容|结果|信息|结论|原因|任务)[。！]?')
EXTRA = (
    (r'(?:提供|给出|另附).{0,6}(?:建议|方案)', r'建议|办法|怎么|方案|推荐|主意|如何|帮我想'),
    (r'(?:给出|解释|写出|展示|说明)(?:计算)?(?:过程|步骤|理由|原因|算式)', r'怎么|解释|步骤|为什么|原因|理由|过程|教|讲|算式|说说|如何|推导'),
    (r'(?:标明|给出|列出|引用)(?:资料|信息)?(?:来源|出处)',r'来源|出处|引用|哪[里儿]看到'),
)

# A correct answer with extra working and an incorrect bare answer fail different requirements.
ANSWER = re.compile(
    r'^(?:必须|应当|应|需|须)?(?:正确|准确|明确)?(?:答出|回答|报出|给出|指出|说出|写出|明确)'
    r'(?!(?:仅|只|计算过程|解释|步骤)|(?:结果|答案|数字)$).+')
FORMAT = re.compile(
    r'(?:(?:不得|不能|不许|禁止|不要|不)(?:再|额外)?(?:附加|附带|附上|补充|给出|列出|展示|解释|说明|写出|提供|加上|附)?'
    r'(?:任何|额外|无关|多余)?(?:计算过程|计算步骤|推导过程|算式|步骤|解释|说明|过程)'
    r'|(?:只|仅)(?:报|给|写|说|答)(?:出)?(?:结果|答案|数字)'
    r'|(?:必须|需要|需|须)?(?:给出|列出|展示|解释|说明|写出|提供)(?:计算过程|计算步骤|推导过程|算式))'
    r'(?:$|或)')


def _compound_answer(yes):
    # Only adjacent, independently recognizable demands. Leave branch logic to semantic review.
    clauses = [s.strip() for s in re.split(r'[，,。；;]|同时|并且|并|且|还要', QUOTE.sub('…', yes)) if s.strip()]
    return any((ANSWER.match(a) and FORMAT.match(b)) or (FORMAT.match(a) and ANSWER.match(b))
               for a,b in zip(clauses,clauses[1:]))


def signals(user, items, prior=()):
    """Yield (index, code, issue, fix, severity). A style hint never truncates a point."""
    seen = set()
    request = '。'.join([*prior,user]) if re.search('刚才|前面|之前|照旧|按原|上面|继续|接着|照着|刚说', user) else user
    given = {s.replace('现在','时间') for s in SUPPLIED.findall(user)}
    calculation = bool(given and CALC.search(user) and not re.search('查询|查一下|读取|实测|重新查',user))
    for i, raw in enumerate(items, 1):
        p = point(raw)
        yes, no = (clean(p.get(side)) for side in ('yes','no'))
        if not yes:
            continue
        def visible(text):
            return QUOTE.sub(lambda m: '' if m[1] in request else m[0], text)
        body, negative = visible(yes), visible(no)
        norm = comparison_text(yes) or yes
        if norm in seen:
            yield i,'POINT-21','重复检查同一项回复','保留一项并核对完成条件引用','error'
        seen.add(norm)
        if _compound_answer(yes):
            yield (i,'POINT-29','合并了答案内容和独立的表达要求',
                   '分开核对答案和用户要求的表达方式，分别补齐反向判据并同步完成条件','error')
        hidden = next((label for label,x in (('正项',body),('负项',negative)) if HIDDEN.search(x)),None)
        if hidden:
            yield i,'POINT-22',hidden+'依赖后台或其他考点','只写对话中可核对的交付，另存取证及失败分支','review'
        live = LIVE.search(body) or (LIVE.search(user) and VALUE.search(body))
        supplied = calculation and set(SUBJECT.findall(body) or SUBJECT.findall(user)) <= given
        if live and not supplied and (p.get('category')=='事实准确性' or ACCURATE.search(body)):
            yield i,'POINT-23','动态读数可能被当作已知真值','实时报数归任务满足度，题面已知值与可复算事实除外','review'
        if EMPTY.fullmatch(body.strip()) and not QUOTE.search(yes):
            yield i,'POINT-24','未说明具体对象或预期','写明应答出的事实、数量、单位或交付物','review'
        if (not EXACT.search(request) and any(EXACT.search(s) or FORCE.search(s) for s in (body,negative))
                or any(word not in request for word in re.findall(r'(?:只能|必须)(?:用|使用)(.{1,10}?法)',body))):
            yield i,'POINT-25','可能误拒等义表达或其他解法','核对用户是否真的指定了原话或方法','review'
        if any(re.search(need,body) and not re.search(ask,request) for need,ask in EXTRA):
            yield i,'POINT-26','可能额外要求过程、建议或来源','逐项对应原话，删去额外交付要求','review'
        multiple = re.search(r'[。！？；;].{3,}',body)
        if len(body)>55 or len(negative)>55 or multiple:
            yield (i,'POINT-27','文字偏长或含多句说明',
                   '只留对象、预期和必要限制，独立要求拆开，保留必要引文与条件',
                   'info')
