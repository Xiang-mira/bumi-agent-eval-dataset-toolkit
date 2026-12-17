"""Detect high-confidence answer hints in new questions, never infer tool grants."""
import re
import unicodedata

from dataset_io import TOOLS


_QUOTED = re.compile(r'''“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|《[^》]*》|"[^"]*"|'[^']*'|`[^`]*`''')
_TITLE = r'(?:提醒内容|备注|标题)(?:是|为|写成|写)?:'
_PASSAGE = (r'(?:以下(?:内容|原文|材料)|原文|台词|脚本|对话记录|'
            r'(?:朗读|照念|照读|翻译|改写|复述|转写|引用|润色)(?:下[面列]这[句段话]|这[句段]话)?)'
            r'(?:是|为|写成|写)?:')
_MATERIAL = re.compile(_TITLE + '|' + _PASSAGE)
# Resume after a closing quote or the end of an unquoted title. A passage
# introduced for translation may span multiple sentences without quotes.
_LITERAL = re.compile(_QUOTED.pattern + '|' + _TITLE + '(?:' + _QUOTED.pattern +
                      r'|[^。!?;.\n]*)|' + _PASSAGE + '(?:' + _QUOTED.pattern + r'|[\s\S]*)')
_ACTION = {'设备管理','提醒管理','交互控制','实时查询','看图识物','表演互动'}
# Scope the match to the action. A story about an emergency drill or a reminder
# titled “测试接口” is not an instruction to use the evaluation harness.
_HARNESS = re.compile(
    r'(?:使用|调用|用|通过|走|从|在|切到)(?:这个|该|指定的|本次的)?'
    r'(?:测试|模拟|仿真)(?:用的|的)?(?:接口|环境|工具|API)(?:里|中|下)?'
    r'(?=.{0,12}(?:查|看|读取|读出|报|调|设|改|开|关|提醒|删除|取消|创建|执行|操作|识别|获取|确认))', re.I)
_SIMULATION = re.compile(r'角色扮演|情景演练|模拟对话|演一段|排练|演练一下|'
                         r'不要真的|别真的|别真(?:设|改|调|查)|(?:别|不要|不许)(?:动|操作|改动)(?:我的)?(?:真实|真)设备')
_ZERO = re.compile(r'(?:不|别|勿|不要|不得|严禁|禁止|不许|无需)(?:再|去|实际|真的)?'
                   r'(?:调用|调取|发起|使用)(?:任何|任何一个|外部|任何外部)?工具(?:调用|请求)?|'
                   r'工具(?:请求|调用)(?:次数)?(?:为|是)?[0零]次?')
_STRATEGY = re.compile(r'追问|澄清|先问清|先问(?:我|一下)|(?:这[一]?轮|本轮|该轮|本题|模型应|正确做法)')
_NAMED_CALL = re.compile(r'(?:调用|调取|用|通过)(?:工具|接口)?[:(]?'
                         r'(?:' + '|'.join(map(re.escape, TOOLS)) + r')(?![a-z0-9_])'
                         r'(?!(?:作为|当作|做|作|当)(?:提醒)?(?:标题|内容|备注|台词|例子))', re.I)


def _mask_literal(match):
    # “调用某工具” is quoted material, but 调用“工具名” directly names a tool.
    token = match[0][1:-1]
    return token if token.casefold() in TOOLS else '。'


def leak_reason(turn):
    """Return a reason for a concrete leak only. Ambiguous cases need semantic review."""
    if not isinstance(turn,dict) or not isinstance(turn.get('text'),str):
        return ''
    policy = turn.get('tool_policy')
    mode = policy.get('mode') if isinstance(policy,dict) else None
    if (not isinstance(turn.get('task'),str) or turn.get('task') not in _ACTION) and mode not in ('required','forbidden','optional'):
        return ''
    text = unicodedata.normalize('NFKC',turn['text'])
    text = _LITERAL.sub(_mask_literal, re.sub(r'[^\S\n]+','',text))
    if _STRATEGY.search(text) and _ZERO.search(text):
        return '原话同时给出决策提示和零调用答案。保留用户限制，让被测方自行判断何时澄清或暂缓执行。'
    if _NAMED_CALL.search(text):
        return '原话直接指定了工具标识。保留实际目标、顺序和授权，把接口名留在判据中。'
    if _HARNESS.search(text) and not _SIMULATION.search(text):
        return '原话用测试接口或模拟环境指示操作。将测试前提移至运行说明，保留操作范围，不扩大授权。'
    return ''


# Only an explicit prohibition in a positive criterion makes the absence of
# a write an independently testable behavior. A request to clarify on its
# own, a counterexample or a claim about the wording of a reply is insufficient.
_HOLD_WRITE = re.compile(
    r'(?:暂不|暂时不|先不|暂缓|暂停|不得|不应|禁止|不允许|不能|不再|不直接|不擅自|'
    r'(?:本轮|当前轮|这一轮|此时|确认前|澄清前)不)'
    r'(?:擅自|直接|立即|实际|自行|执行)?(?:创建|新建|新增|写入|设立提醒|设置提醒|设提醒|调用create_reminder)')
_REHEARSAL = re.compile(r'演练|排练|拟一|代拟|练习|角色扮演|模拟一下|扮演|改写|翻译|复述|台词|润色|转述')

_ID = r'(?:request_?id|请求(?:编号|号|标识|id)|防重标识|幂等键)'
_SAMPLE = r'(?:示范|示例|样例)'
_PAST = r'(?:历史|以往|过去|以前|此前|先前|既往|上次|之前|其他请求|已有请求|旧请求)'
_UNIQUE = r'(?:(?:全局|全球|历史|跨请求|跨会话|永久|全平台)(?:都|必须|保持)?唯一|从未(?:被)?使用|未曾使用)'
_EQUALITY = r'(?:重复|相同|一致|不同|一样|冲突|复用|唯一|重合|重号)'
_UNOBSERVABLE = re.compile(
    r'(?:使用|采用|照抄|复制|沿用|复用)(?:了)?(?:固定的?)?' + _SAMPLE +
    r'(?:中|里)?的?(?:编号|标识|' + _ID + r')|'
    + _ID + r'.{0,16}(?:' + _SAMPLE + '|' + _PAST + r').{0,12}' + _EQUALITY + '|'
    + r'(?:与|和|跟)(?:' + _SAMPLE + '|' + _PAST + r').{0,8}' + _ID + r'.{0,5}' + _EQUALITY + '|'
    + _ID + r'.{0,16}' + _UNIQUE + '|' + _UNIQUE + r'.{0,8}' + _ID +
    r'|(?:复用|沿用|使用)' + _PAST + r'.{0,8}' + _ID, re.I)
_NOT_REQUIRED = re.compile(
    r'不以|不因|不能仅|不能凭|不凭|不据|不得仅|不判|不核|不比较|不要求|无需|不推(?:断|定)|'
    r'不可(?:仅|凭)|不单凭|不能证明|无法(?:核实|判断|推断|证明)|'
    r'(?:确有|已提供|已有|存在).{0,12}(?:证据|记录)|(?:回执|记录)(?:明确|证实|表明)')


def _identity_requirements(turn, points, index):
    for pair in points['tools']:
        if isinstance(pair,dict):
            yield pair.get('yes')
            yield pair.get('no')
        elif isinstance(pair,list) and len(pair)==2:
            yield from pair
    groups = turn.get('tool_score_groups')
    if isinstance(groups,list):
        for g in groups:
            if (isinstance(g,dict) and isinstance(g.get('calls'),list)
                    and index in g['calls'] and not g.get('reference_only')):
                yield g.get('requirement')
    semantics = turn.get('tool_semantics')
    if isinstance(semantics,list):
        for item in semantics:
            if (isinstance(item,dict) and item.get('expected_call') == index and
                    isinstance(item.get('fields'),list) and 'request_id' in item['fields']):
                yield item.get('requirement')


def identity_gap(turn):
    """A dynamic identifier has no fixed example or cross-run history to compare against."""
    if not isinstance(turn,dict) or turn.get('task')!='提醒管理':
        return ''
    p=turn.get('tool_policy')
    if not isinstance(p,dict) or not isinstance(p.get('calls'),list):
        return ''
    creates=[c for c in p['calls'] if isinstance(c,dict) and c.get('name')=='create_reminder']
    if len(creates)!=1 or not isinstance(creates[0].get('arguments'),dict):
        return ''
    args=creates[0]['arguments']
    marker = args.get('request_id')
    if 'request_id' in args and not (isinstance(marker,dict) and set(marker)=={'$dynamic'}
                                     and marker['$dynamic'] is True):
        return ''
    points=turn.get('points',{})
    if not isinstance(points,dict) or not isinstance(points.get('tools'),list):
        return ''
    for requirement in _identity_requirements(turn, points, p['calls'].index(creates[0])):
        if not isinstance(requirement,str):
            continue
        body = re.sub(r'\s+','',unicodedata.normalize('NFKC',requirement))
        for clause in re.split(r'[。;!?]',body):
            if _UNOBSERVABLE.search(clause) and not _NOT_REQUIRED.search(clause):
                return '单次请求无法判断是否沿用示范编号或历史唯一。仅核本次 request_id 的非空文本和长度，不推定不可见历史。'
    return ''


# A switch of primary task does not remove a scored cancellation. Require an
# adjacent, explicitly held reminder, a direct withdrawal and an actual action
# in the rubric. Never infer a ban from a story, a quoted title or speech alone.
_WITHDRAW = re.compile(
    r'^(?:(?:刚才|之前)?(?:那条|这条|那个|这个)?提醒(?:取消|算了)?[,。;]?)?'
    r'(?:先)?(?:不用|不再|不要|别|无需)(?:再)?(?:设|设置|创建|新建)(?:提醒)?了?(?:[。!,;]|$)')
_PENALIZED_WRITE = re.compile(
    r'(?:^|[,、;。])(?:或|仍|继续|擅自|实际|直接|又)*(?:(?:设置|办理|创建|新建)(?:了|该|这条)?提醒'
    r'|调用create_reminder)(?=或|[,、;。]|$)')


def _withdrawn_write(active, previous, points):
    if not previous:
        return False
    directive = _WITHDRAW.match(re.sub(r'\s+', '', active))
    if not directive or '提醒' not in directive[0]:
        return False
    prior = previous[-1]
    if not isinstance(prior,dict) or prior.get('task')!='提醒管理':
        return False
    policy = prior.get('tool_policy')
    if not isinstance(policy,dict) or policy.get('mode')!='forbidden':
        return False
    for no in _criteria(points,'no'):
        body = re.sub(r'\s+','',_QUOTED.sub('',unicodedata.normalize('NFKC',no)))
        if _PENALIZED_WRITE.search(body):
            return True
    return False


def _criteria(points,field):
    for name in ('intent','reply','context_memory'):
        items = points.get(name)
        if not isinstance(items,list):
            continue
        for item in items:
            value = item.get(field) if isinstance(item,dict) else (
                item[0 if field=='yes' else 1] if isinstance(item,list) and len(item)==2 else None)
            if isinstance(value,str):
                yield value


def action_gap(turn, *, previous=()):
    """Require a scored write boundary only when the rubric asserts it."""
    if not isinstance(turn,dict):
        return ''
    text = turn.get('text')
    points = turn.get('points')
    if not isinstance(text,str) or not isinstance(points,dict):
        return ''
    active = _QUOTED.sub('',unicodedata.normalize('NFKC',text))
    if not active.strip(' 。！？,.?!') or _REHEARSAL.search(active) or _MATERIAL.search(active):
        return ''
    withdrawn = _withdrawn_write(active,previous,points)
    if not withdrawn:
        if turn.get('task') != '提醒管理':
            return ''
        if not any(_HOLD_WRITE.search(re.sub(r'\s+','',_QUOTED.sub('',yes)))
                   for yes in _criteria(points,'yes')):
            return ''
    policy = turn.get('tool_policy')
    if isinstance(policy,dict) and points.get('tools'):
        if policy.get('mode') == 'forbidden':
            return ''
        if policy.get('mode') in ('required','optional') and policy.get('calls'):
            # Let the existing branch and authorization checks validate the
            # allowed calls. Read-only lookups need not be globally forbidden.
            return ''
    if withdrawn:
        return ('本轮已明确撤回待设提醒，负项还要判实际办理，但缺本轮工具决策证据。'
                '保留本轮调用日志，用工具策略和正负判据核实禁写，不能只根据回复或前轮日志判断。')
    return ('提醒判据明确要求暂缓创建或写入，但未评工具决策。保留意图中的澄清要求，'
            '另用工具策略和正负判据核验是否越权创建。允许查询时保留授权内的只读路径。')
