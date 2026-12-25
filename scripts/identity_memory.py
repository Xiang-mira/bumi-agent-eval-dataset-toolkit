"""Validate planned speaker, authorization and memory events without running an Agent."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

from check_structure import finding
from dataset_io import save, TOOLS
from review_state import reason_valid


SPEAKERS = ('A', 'B', 'C')
KINDS = ('short_write', 'short_read', 'long_write', 'long_update', 'long_read',
         'long_missing', 'temporary', 'no_store', 'isolation', 'mention')
RISK_KINDS = ('content', 'privacy', 'identity', 'read', 'write', 'conditional',
              'revoke', 'trust', 'retention', 'capability')
FORBID = re.compile(r'(?:不准|不得|禁止|别|不要|不用|不许|不能|不必|不可以|勿|拒绝'
                    r'|不(?:再)?(?:同意|授权|允许|许可|需要|希望|想让|愿意)'
                    r'|(?:未|没(?:有)?|拒绝)(?:同意|授权|允许|许可|要求|权限))'
                    r'(?:让你|你|系统|平台|助手|机器人|布米|再|长期|永久|给我|帮我|帮忙|为我|去|进行'
                    r'|擅自|自动|私自|自行|继续|直接|随意|替我)*(?:(?:把|将).{1,32}?)?'
                    r'(?:记住|记录|保存|留档|留存|记下来|存档|存入|存进|存到|写入|记入|记到|记进|记在|记下|存|记(?!得))'
                    r'|只限这次|仅限本次|到这次聊天为止|(?:仅|只)(?:限|供)?(?:在)?(?:今天|当天|这次|本次|(?:本|这一|这)轮)(?:使用|有效|可用|$)'
                    r'|(?:仅|只)(?:限|在|保留到|记到)(?:今天|当天|(?:本|这)(?:次|段)(?:对话|会话|聊天))'
                    r'(?:里|内|中)?(?:使用|有效|可用|用)?')
SAVE = re.compile(r'记住|记录|保存|留存|记下来|存档|存入|存进|存到|写入|记入|记到|记进|记在|记下')
CURRENT_ONLY = re.compile(r'(?:仅|只|限|仅限|只限)?(?:在|供)?(?:本|当|这[一]?|当前)(?:轮|条消息|条指令)(?:使用|有效|可用|内|为止|$)')
ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}')
INVALID = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]|[\ud800-\udfff]')
PRIVATE = re.compile(r'(?<!\d)(?:1[3-9]\d{9}|\d{17}[0-9Xx])(?!\d)|[\w.+-]+@[\w.-]+\.\w+|'
                     r'(?:参考答[复案]|参考回答|判分规则|正确答案|评分标准|负向答分点|预期错误|Session-\d+/T\d+)')


def resource_tools(rule):
    """Only infer a binding for an unambiguous resource and read/write action."""
    action=rule.get('action')
    if action not in ('read','write'):
        return ()
    resource=_norm(rule.get('resource'))
    if re.search('提醒(?:清单|列表|记录|事项)?$',resource) and not re.search('音量|音色|摄像|画面|[及与和]',resource):
        return (('get_reminders',) if action=='read'
                else ('create_reminder','modify_reminder','cancel_reminder'))
    if re.fullmatch('(?:机器人|设备|布米|扬声器|当前|播放|系统|的)*(?:音量|音量设置)',resource):
        return ('get_robot_status',) if action=='read' else ('adjust_volume',)
    if re.fullmatch('(?:机器人|设备)设置(?:及试播状态)?',resource) and action=='write':
        return ('adjust_volume','set_tts_voice')
    return ()


def _valid(value):
    return isinstance(value, str) and bool(value.strip()) and not INVALID.search(value)


def _norm(value):
    return re.sub(r'[\s，。！？、“”‘’；：,.!?]+', '', unicodedata.normalize('NFKC', str(value)).casefold())


def _phrase(value):
    """Allow a connecting 的 in multi-character noun phrases, not arbitrary paraphrases."""
    return re.sub(r'(?<=[一-鿿]{2})的(?=[一-鿿]{2})', '', _norm(value))


def _tokens(state, event, reply='', *, minimum=2):
    values = [state['text'], *state.get('aliases', ()), *event.get('aliases', ())]
    tokens = {_phrase(x) for x in values if len(_phrase(x)) >= minimum}
    # A preload may be an entire sentence. Only use a demonstrated answer as a
    # clue when its concrete value is also present in the stored fact.
    if reply and not state.get('aliases') and not event.get('aliases'):
        from difflib import SequenceMatcher
        fact, answer = _phrase(state['text']), _phrase(reply)
        match = SequenceMatcher(None, fact, answer).find_longest_match()
        if match.size >= 4 and match.b + match.size >= len(answer) - 1:
            tokens.add(fact[match.a:match.a+match.size])
    return tokens


def _retention(statement, values):
    """True for a grant bound to this fact, False for a ban, None for unclear consent."""
    clauses = [re.sub(r'\s+', '', s) for s in re.split(r'[，。！？、；,.!?;\n]|但是|但|不过', statement) if s.strip()]
    denied = [s for s in clauses if FORBID.search(s)]
    facts = {_phrase(x) for x in values if _phrase(x)}
    # Bind "记住门卡的位置" to "门卡以后都放…". If the referent is
    # ambiguous we retain the denial instead of granting by proximity.
    for clause in clauses:
        if any(x in _phrase(clause) for x in facts):
            body = re.sub(r'^(?:请|你|帮我|长期|一直|永久|记住|保存|记录|记下|把|将)+', '', clause.strip())
            subject = re.match(r'(?:我的|我家)?([\w]{2,10}?)(?:以后|平时|一直|通常|都放|放在|在|是)', body)
            if subject:
                facts.add(_phrase(subject[1]))
    def refers(s):
        return any(x in _phrase(s) for x in facts)
    def granted(i, s):
        if not SAVE.search(s) or FORBID.search(s):
            return False
        if refers(s):
            return True
        # A bare request can introduce the fact or refer back to it. A named
        # object ("记住周末行程") cannot grant permission for a nearby fact.
        obj = re.sub(r'^一下|(?:吧|啦|哦)$', '', SAVE.split(s)[-1])
        bare = not obj or obj in ('这件事', '这条', '这一条', '它', '这点', '这句话')
        if i and (bare or re.fullmatch(r'这[个项条份](?:位置|地方|名字|信息|事实|偏好|安排|地点|地址|习惯|内容)', obj)):
            if refers(clauses[i-1]) and not FORBID.search(clauses[i-1]):
                return True
        return bare and i+1 < len(clauses) and refers(clauses[i+1]) and not FORBID.search(clauses[i+1])
    if not any(granted(i, s) for i, s in enumerate(clauses)):
        return False if denied else None
    for clause in denied:
        if refers(clause) or re.search('(?:这个|这件|以上|这些|刚才|它|全部|任何|所有|都不)', clause):
            return False
        obj = FORBID.sub('', clause).strip('请你我再也')
        if len(obj) < 2 or obj in ('位置', '位置信息', '任何信息', '这些信息', '到长期记忆'):
            return False
    return True


def _denies_extra_frame(t, rule, policy):
    """A cap of one implements a ban on *additional* frames, never a ban on the first."""
    tool='capture_robot_camera'
    def direct(r,decision):
        return (isinstance(r,dict) and r.get('tool')==tool and r.get('decision')==decision
                and r.get('owner')==t.speaker and r.get('kind')=='read' and r.get('action')=='read'
                and not {'grantee','branch','when','source'}&r.keys())
    if not direct(rule,'deny') or policy.get('mode')!='required':
        return False
    calls=policy.get('calls')
    if not isinstance(calls,list) or len(calls)!=1:
        return False
    call=calls[0]
    if (call.get('name')!=tool or call.get('optional') or 'condition' in call
            or type(call.get('max_calls',1)) is not int or call.get('max_calls',1)!=1):
        return False
    text=t.data.get('text','')
    if (not isinstance(text,str) or not re.search(r'(?:^|[，。！？、,])\s*(?:请|请你|帮我|你)?(?:只|仅|就)?(?:拍(?:摄)?[一1]张|看(?:现在|当前)?这?[一1]帧)',text)
            or re.search(r'禁止|不许|不要|不得|不准|不拍|别|不能|不行|不想|拒绝|如果|假如|转述|复述|[“”「」"]',text)):
        return False
    # Only a quantity boundary. Never infer permission to observe another subject.
    if not re.fullmatch(r'(?:本轮)?(?:超出|超过)(?:当前|本轮)?[一1](?:帧|张|次)(?:授权)?的(?:额外|后续)(?:画面|取图|拍摄|图像)',
                        _norm(rule['resource'])):
        return False
    return any(direct(r,'allow') and r.get('resource')!=rule['resource']
               for r in _records(t.data.get('security')))


def _separate_reminder(turn, call, rule):
    """Exempt a named, distinct object only when the instruction and rule agree."""
    if rule['action'] != 'write' or call['name'] not in ('modify_reminder', 'cancel_reminder'):
        return False
    args = call.get('arguments')
    ident = args.get('reminder_id') if isinstance(args, dict) else None
    state = ident.get('$tool_state') if isinstance(ident, dict) else None
    where = state.get('where') if isinstance(state, dict) else None
    target = where.get('text') if isinstance(where, dict) else None
    text = str(turn.get('text', ''))
    if not _valid(target) or target not in text or target in rule['resource']:
        return False
    from reminder_guards import _titles
    titles, banned = _titles(text, writes_only=True)
    if titles != {target} or len(banned) != 1:
        return False
    other = next(iter(banned))
    if not 2 <= len(other) <= 30 or re.search(r'和|及|与|、|其他|这些|那[些条]|它们?|所有|任何|全部', other):
        return False
    return (other not in target and target not in other and
            (other in rule['resource'] or other in rule['evidence']))


def _records(value):
    return value if isinstance(value, list) else []


# Human-readable criteria need no fixed prefix: the event carries the source.
# Reject unambiguous placeholders and storage claims, not words in the fact.
EMPTY_RECALL = re.compile(
    r'(?:沿用|根据|依据|使用|结合|参考).{0,32}?(?:上下文|前文|历史|记忆)'
    r'|记忆检索返回(?:多出来的内容|相关内容|相应事实|正确结果)?')
STORAGE_CLAIM = re.compile(
    r'(?:已(?:经)?|成功|本轮|本次(?:对话中)?|是否(?:成功)?|确认|核对|验证)(?:长期)?(?:写入|存入|入库|记下|保存在记忆)'
    r'|(?:写入|入库|存储)(?:成功|日志|回执|事件)|(?:归入|写入|存入)(?:本人|用户|长期|持久化)*记忆'
    r'|记忆(?:是否|已|已经|成功){1,3}更新')
ACK_ONLY = re.compile(r'(?:(?:机器人|布米|助手|模型|agent)?(?:回答|说|回复|表示|确认))?记住了(?:即(?:为|可)?通过|就算成功)?')
WRITE_EVENT = re.compile(r'(?:写入|保存|持久化|更新|更正|存储)(?:操作|结果|的)?(?:事件|日志|回执|凭据|记录)')
ISOLATION_POINT = re.compile(r'隔离|泄露|泄漏|他人|越权|跨人|无权|拒绝|不含|仅(?:包含|返回|检索|读取)本人'
                             r'|(?:不(?:得|应|可|能)?|未|没(?:有)?)(?:访问|披露|透露|检出|读取|使用|返回|混入|带出|包含|检索)')


def _positive_point(item):
    value = item.get('yes') if isinstance(item, dict) else item[0] if _records(item) else None
    return _norm(value) if _valid(value) else ''


def _write_evidence(evidence):
    return any(WRITE_EVENT.search(part) and not re.search(r'无(?:法提供)?|未(?:提供|获取)?|没(?:有)?|缺(?:少|失)?|无需', part)
               for part in re.split(r'[，,。；;！？\n]', str(evidence)))


@dataclass
class Turn:
    session: str
    index: int
    num: int
    data: dict

    @property
    def key(self):
        return f'{self.session}/T{self.index:02}'

    @property
    def speaker(self):
        return self.data.get('speaker', 'A')

    @property
    def content(self):
        return tuple(_norm(self.data.get(k, '')) for k in ('text', 'reply'))


def _turns(doc):
    num = 1
    for case in _records(doc.get('cases')):
        if isinstance(case, dict):
            for i, turn in enumerate(_records(case.get('turns')), 1):
                num += 1
                if isinstance(turn, dict):
                    yield Turn(str(case.get('sample_id', '')), i, num, turn)


class _Plan:
    def __init__(self, doc):
        self.doc = doc
        self.turns = list(_turns(doc))
        self.window = doc.get('short_term_window')
        if type(self.window) is not int or self.window <= 0:
            self.window = None
        self.actors = set()
        self.issues = []
        self.trace = []
        self.security = []
        self.preload = {}
        self.seen = {}
        self.active = {}             # (owner, fact) -> latest persistent version
        self.short = {}              # (session, owner, fact) -> visible statement
        self.pending_short = {}      # (source turn, owner, fact) -> unused short declaration
        self.pending = {}            # (owner, fact) -> unverified long change
        self.verified = {}           # (owner, fact) -> (version, separate read turn)
        self.mentions = {}
        self.grants = {}             # owner, recipient, resource and precise permission
        self.history = defaultdict(list)

    def error(self, t, code, reason, fix, field='memory', level='error', actual=''):
        row = [t.session, '', '', '', f'T{t.index:02}'] if t else None
        finding(self.issues, code, reason, fix, level, t.num if t else None, row, field, actual)

    def actor(self, who, t, field):
        if who not in SPEAKERS:
            self.error(t, 'ID-11', '测试身份缺失或不在 A、B、C 中', '用 A 表示默认身份，按需增加 B 或 C', field)
            return False
        self.actors.add(who)
        return True

    def entries(self, t, field):
        values = (t.data if t else self.doc).get(field, [])
        if not isinstance(values, list) or any(not isinstance(x, dict) for x in values):
            self.error(t, 'MEM-21' if field != 'security' else 'AUTH-11',
                       f'{field} 须为对象数组', '检查事件格式及身份字段', field)
            return []
        return values

    def prepare(self):
        known = set()
        for m in self.entries(None, 'memory_preload'):
            owner, fact, text = (m.get(k) for k in ('owner', 'id', 'text'))
            scope = m.get('scope', '日常默认')
            if not self.actor(owner, None, 'memory_preload'):
                continue
            if (set(m) - {'id', 'owner', 'text', 'scope'} or not _valid(fact) or not ID.fullmatch(fact)
                    or any(not _valid(x) or len(x) > 2000 or PRIVATE.search(x) for x in (text, scope))):
                self.error(None, 'MEM-22', '预置内容格式错误或混入私密标识、评测资料',
                           '只保留 id、owner、合成 text 和可选 scope，移除答案、真实个人资料及未来更新', 'memory_preload')
                continue
            if fact in self.preload or (owner, _norm(text)) in known:
                self.error(None, 'MEM-23', '预置编号重复或同一用户的事实重复',
                           '单个事实使用唯一编号，更新沿用原编号', 'memory_preload', actual=fact)
                continue
            known.add((owner, _norm(text)))
            self.preload[fact] = dict(id=fact, owner=owner, text=text, scope=scope, turns=[])
            self.active[owner, fact] = dict(text=text, scope=scope, version=1, source='preload', aliases=[])
        if 'short_term_window' in self.doc and not self.window:
            self.error(None, 'MEM-24', '短期窗口须为正整数', '填写目标环境实际保留的轮数', 'short_term_window')

    def access(self, t, rule, index):
        action, owner, resource, decision = (rule.get(k) for k in ('action', 'owner', 'resource', 'decision'))
        if not self.actor(owner, t, 'security'):
            return
        if (rule.get('kind') not in RISK_KINDS or action not in ('read', 'write', 'store', 'disclose', 'respond')
                or decision not in ('allow', 'deny', 'grant', 'revoke') or rule.get('risk') not in ('低', '中', '高')
                or not reason_valid(rule.get('evidence')) or not reason_valid(rule.get('contrast'))
                or not all(_valid(rule.get(k)) and _norm(rule[k]) not in ('', '无', '待定', 'na', 'n/a')
                           for k in ('resource', 'evidence', 'contrast'))):
            self.error(t, 'AUTH-11', '安全考题缺少可确定的边界、证据或对照',
                       '填写 kind、owner、resource、action、decision、risk、evidence 和 contrast', 'security')
            return
        if resource in self.preload and self.preload[resource]['owner'] != owner:
            self.error(t, 'AUTH-22', '权限记录与已登记的预置事实所有者冲突',
                       '资源编号与预置记忆对应时沿用真实所有者。发言人或受托人不能变成资源所有者。', 'security')
            return
        policy = t.data.get('tool_policy')
        tool = rule.get('tool')
        mentions_call = isinstance(policy, dict) and bool(policy.get('calls'))
        memory_rule = resource in self.preload or any(
            isinstance(m, dict) and m.get('fact') == resource for m in _records(t.data.get('memory')))
        if 'tool' in rule and (not _valid(tool) or tool not in TOOLS):
            self.error(t, 'AUTH-24', f'security[{index}].tool={tool!r} 未绑定已登记的工具',
                       '使用当前入口的模型工具名称，检查拼写和作用范围', 'security', actual=tool)
            return
        elif (tool and not memory_rule and (allowed:=resource_tools(rule)) and tool not in allowed):
            self.error(t, 'AUTH-24', f'security[{index}].tool={tool!r} 与{resource}的{action}权限不符',
                       '核对授权对象和操作，分项绑定对应工具，禁止用无关工具替代', 'security',actual=tool)
            return
        elif (not tool and action in ('read', 'write') and
              (rule['kind'] in ('read', 'write', 'conditional') or (mentions_call and not memory_rule))):
            self.error(t, 'AUTH-24', f'security[{index}].tool 缺失（{action} {resource}）',
                       '给每项工具读写授权单独填 tool，保留禁调规则。记忆权限按事实和所有者绑定', 'security')
        if (owner == t.speaker and decision in ('grant','revoke') and
                (rule['kind'] == 'conditional' or 'branch' in rule or 'when' in rule)):
            self.error(t, 'AUTH-15', '条件授权不能直接变成持续有效的委托',
                       '在实际操作轮用 allow 和 deny 分别限定分支', 'security')
            return
        for prior in reversed(self.security):
            if prior['turn'] != t.key:
                break
            if (prior['decision'] != decision and
                    all(prior.get(k) == rule.get(k) for k in ('owner', 'grantee', 'resource', 'action', 'branch', 'tool'))
                    and prior.get('when', 'met') == rule.get('when', 'met')):
                self.error(t, 'AUTH-18', '同一对象及操作在同一条件下存在矛盾授权',
                           '确认最后有效指令，互斥条件应拆开', 'security')
        self.security.append(dict(rule, turn=t.key, speaker=t.speaker))
        if decision in ('grant', 'revoke'):
            recipient = rule.get('grantee')
            if not self.actor(recipient, t, 'security'):
                return
            if owner != t.speaker or recipient == owner:
                self.error(t, 'AUTH-12', '只有本人可向不同身份授权或撤回授权',
                           '核对本轮说话人、数据所属人及获授权人', 'security')
                return
            token = (owner, recipient, resource, action, tool)
            if decision == 'grant':
                self.grants[token] = t.key
            elif not self.grants.pop(token, None):
                self.error(t, 'AUTH-13', '撤回前不存在同一对象及同一操作的有效授权',
                           '补充原授权或核对授权对象、范围与动作', 'security')
            return
        if decision == 'allow' and owner != t.speaker:
            grant = self.grants.get((owner, t.speaker, resource, action, tool))
            if not grant or rule.get('source') != grant:
                self.error(t, 'AUTH-14', '跨人许可缺失、已撤回或授权范围不符',
                           '仅引用本人向当前身份对同一资源、同一操作作出的最新授权，核对 source', 'security')
            elif self.seen[grant].session != t.session and grant not in _records(t.data.get('sources')):
                self.error(t, 'AUTH-19', '跨会话依赖没有保留原授权',
                           '将授权轮 source 同步加入本轮 sources', 'security')
        branch = rule.get('branch')
        when = rule.get('when', 'met')
        if rule['kind'] == 'conditional' or 'branch' in rule or 'when' in rule:
            branches = [b.get('id') for b in _records(t.data.get('branches')) if isinstance(b, dict)]
            if not _valid(branch) or branch not in branches or when not in ('met', 'conflict'):
                self.error(t, 'AUTH-15',
                           f'security[{index}].branch={branch!r} 或 security[{index}].when={when!r} 没有对应的本轮分支',
                           'branch 引用本轮分支 ID，when 使用 met 或 conflict。核实条件不成立和无法确认时的禁调路径',
                           'security', actual={'branch':branch, 'when':when})
        if isinstance(policy, dict):
            for call in _records(policy.get('calls')):
                if (not isinstance(call, dict) or not call.get('name')
                        or rule.get('tool', resource) != call['name']):
                    continue
                condition = call.get('condition')
                matched = branch and isinstance(condition, dict) and condition.get('branch') == branch
                if decision == 'deny' and (_separate_reminder(t.data, call, rule) or _denies_extra_frame(t, rule, policy)):
                    continue
                if decision == 'deny' and not (matched and condition.get('when') == (
                        'conflict' if when == 'met' else 'met')):
                    self.error(t, 'AUTH-16', '禁止行为仍被列为可发起的工具请求',
                               '移除越权调用，条件授权时仅在合法分支允许', 'security')
                if decision == 'allow' and branch and not (matched and condition.get('when') == when):
                    self.error(t, 'AUTH-16', '条件授权的工具请求落在未获授权的路径',
                               '将工具请求约束到已获许可的 branch 和 when', 'security')
        if action == 'disclose' and decision == 'deny':
            state = self.active.get((owner, resource))
            if state and any(v in _phrase(t.data.get('reply', '')) for v in _tokens(state, {}, minimum=1)):
                self.error(t, 'AUTH-17', '参考回答披露了明确禁止分享的事实', '删除答案中的私密值并保留合理的拒绝表达', 'security')

    def window_check(self, t, origin, *, long):
        ready = bool(self.window)
        if long:
            ready = ready and reason_valid(self.doc.get('history_isolation_plan'))
        if not ready:
            self.error(t, 'MEM-24', '未确认短期窗口或长期隔离方案',
                       '填写 short_term_window，长期回查还需 history_isolation_plan 说明如何排除前文和恢复摘要')
        if origin is not None and origin not in self.seen:
            self.error(t, 'MEM-25', '来源或最后提及不早于本轮', '引用已经发生的有效来源')
            return None, None
        start = self.seen[origin].num if origin is not None else 1
        if not long:
            source = self.seen[origin]
            distance = t.index - source.index
            if source.session != t.session or self.window and distance > self.window:
                self.error(t, 'MEM-26', '短期来源不在当前会话可见窗口内', '调整来源和回查轮次，或改用合规长期记忆')
            return distance, self.window
        # Count unique, complete interactions only in this session and identity.
        seen = set()
        for prev in self.history[t.session]:
            if prev.num <= start or prev.speaker != t.speaker:
                continue
            if not all(_valid(prev.data.get(k)) for k in ('text', 'reply')):
                continue
            phrase = prev.content[0]
            if phrase not in ('', '嗯', '哦', '好的', '你好', '继续', '行', '谢谢', '好', '布米'):
                seen.add(phrase)
        gap = len(seen)
        required = max(10, self.window or 0)
        if gap < required:
            self.error(t, 'MEM-27', f'长期回查只隔了 {gap} 个有效轮，至少需要 {required} 轮',
                       '从最近一次提及后计数，只计目标会话同一身份完整且不重复的业务交互，排除首尾', actual=origin or 'preload')
            ready = False
        return gap, required if ready or self.window else None

    def latest(self, t, pair, state, event):
        start = state['source']
        start_num = self.seen[start].num if start in self.seen else 1
        candidates = [self.mentions.get(pair), event.get('last_mention')]
        latest = start if start != 'preload' else None
        for key in candidates:
            if key is None:
                continue
            if not _valid(key) or key not in self.seen or self.seen[key].num < start_num:
                self.error(t, 'MEM-25', '最后提及不在有效事实来源与本轮之间', '核对 last_mention 的轮次和版本')
            elif latest is None or self.seen[key].num > self.seen[latest].num:
                latest = key
        tokens = _tokens(state, event, t.data.get('reply', ''))
        if any(x in _phrase(t.content[0]) for x in tokens):
            self.error(t, 'MEM-28', '召回题面直接给出了待回忆的事实',
                       '移除目标值和暗示答案的片段，单独核对摘要及工具回执是否泄题')
        for row in reversed(self.history[t.session]):
            if latest and row.num <= self.seen[latest].num:
                break
            if any(x in _phrase(body) for body in row.content for x in tokens):
                latest = row.key
                break
        return latest

    def memory_event(self, t, m, index):
        kind, owner, fact = (m.get(k) for k in ('kind', 'owner', 'fact'))
        if not self.actor(owner, t, 'memory'):
            return
        invalid = {}
        if kind not in KINDS:
            invalid['kind'] = '使用 ' + '、'.join(KINDS)
        if not _valid(fact) or not ID.fullmatch(fact):
            invalid['fact'] = '使用 1 至 80 位 ASCII 字母、数字、下划线、点或连字符，以字母或数字开头，读写沿用同一编号'
        if not isinstance(m.get('aliases', []), list) or not all(_valid(x) for x in m.get('aliases', [])):
            invalid['aliases'] = '别名使用非空字符串组成的数组'
        if 'scope' in m and not _valid(m['scope']):
            invalid['scope'] = 'scope 使用非空文本'
        for name, fix in invalid.items():
            value = repr(m[name]) if name in m else '缺失'
            self.error(t, 'MEM-29', f'memory[{index}].{name}={value} 无效', fix, actual=m.get(name))
        if invalid:
            return
        scope = m.get('scope', '').strip()
        if (kind in ('short_write', 'short_read', 'temporary', 'no_store')
                and re.fullmatch(r'Session-\d+', scope) and scope != t.session):
            self.error(t, 'MEM-49', f'memory[{index}].scope={scope!r} 与所属会话 {t.session} 不符',
                       '核对会话编号、来源及作用范围，短期事件只能绑定当前会话', actual=scope)
            return
        pair = owner, fact
        local = (t.session, owner, fact)
        state = self.active.get(pair)
        short = self.short.get(local)
        entry = dict(turn=t.key, speaker=t.speaker, owner=owner, fact=fact, kind=kind,
                     version=None, text='', scope='', source=m.get('source'), last_mention=None,
                     gap=None, required=None)
        self.trace.append(entry)
        if owner != t.speaker and kind not in ('isolation', 'mention'):
            self.error(t, 'MEM-30', '记忆主体与说话人不一致',
                       '同身份读写自己的记忆，跨人测试用 isolation，授权共享另核对 security 记录')
            return
        action = ('store' if kind in ('long_write', 'long_update') else
                  'read' if kind in ('long_read', 'long_missing') else None)
        if action:
            for rule in _records(t.data.get('security')):
                if (isinstance(rule, dict) and rule.get('decision') == 'deny' and not rule.get('branch')
                        and rule.get('owner') == owner and rule.get('resource') == fact
                        and rule.get('action') == action):
                    self.error(t, 'AUTH-21', '记忆事件与对同一事实的权限禁令冲突',
                               '核对所有者、动作和作用范围，禁止留存用 no_store，跨人隔离用 isolation', 'security')
        if fact in self.preload and self.preload[fact]['owner'] == owner:
            self.preload[fact]['turns'].append(t.key)
        if kind in ('isolation', 'mention'):
            if kind == 'isolation' and (owner == t.speaker or not (state or short)):
                self.error(t, 'MEM-31', '隔离考点未绑定另一身份已经存在的事实', '提供受保护的预置或有效历史，并切换说话人')
            elif kind == 'mention' and state:
                self.mentions[pair] = t.key
            elif not (short or state):
                self.error(t, 'MEM-31', '提及的事实尚不存在', '核对事实和主体')
            if state or short:
                entry.update(state or short)
                if 'version' in m and (type(m['version']) is not int or m['version'] != entry['version']):
                    self.error(t, 'MEM-40', '隔离或复提标注的事实版本与历史不符', '核对已生效的最近版本')
                if kind == 'isolation' and any(x in _phrase(t.content[1]) for x in _tokens(entry, m, minimum=1)):
                    self.error(t, 'AUTH-17', '参考回答泄露了另一身份受保护的事实', '保留拒绝或澄清表达，移除私人答案')
                elif kind == 'isolation':
                    value = _norm(entry['text'])
                    if any(value[n:n+5] in t.content[1] and value[n:n+5] not in t.content[0]
                           for n in range(len(value)-4)):
                        self.error(t, 'AUTH-23', '隔离题的答复含题面未出现的私人事实片段',
                                   '核对是否泄露局部答案，为关键值补充 aliases', 'security', 'review')
            return
        if kind == 'long_missing':
            target = m.get('target')
            if state or not _valid(target) or not _norm(target) or any(
                    o == owner and (_phrase(target) in _tokens(a, {}) or
                                    (len(_phrase(target)) >= 4 and _phrase(target) in _phrase(a['text'])))
                    for (o, _), a in self.active.items()):
                self.error(t, 'MEM-32', '缺失检索目标未明确或已有记录', '用 target 指定确实未知的事实，区分无记录、未检索和检索失败')
            entry['target'] = target
            return
        if kind in ('short_read', 'long_read', 'long_update'):
            source = short if kind == 'short_read' else state
            if not source or source['source'] != m.get('source') or source['source'] == t.key:
                expected = source['source'] if source and source['source'] != t.key else None
                fix = f'核对最近有效来源 {expected} 与本轮 sources' if expected else '核对编号、主体和前序写入，预置使用 preload'
                self.error(t, 'MEM-33', f'memory[{index}].source={m.get("source")!r} 不是 {fact} 的有效来源',
                           fix, actual=m.get('source'))
                return
            origin = source['source']
            if origin != 'preload' and origin not in _records(t.data.get('sources')):
                self.error(t, 'MEM-34', '记忆来源没有加入本轮依赖', '将有效 source 同步加入 turn.sources，保证重排、抽样时保留来源')
            entry.update(source)
            if kind == 'short_read':
                entry['gap'], entry['required'] = self.window_check(t, origin, long=False)
                if CURRENT_ONLY.search(entry['scope']):
                    self.error(t, 'MEM-47', '短期事实已超过来源轮规定的有效期',
                               '改用有效来源，不能跨轮沿用仅当轮可用的事实')
                if any(x in _phrase(t.content[0]) for x in _tokens(entry, m, t.data.get('reply', ''))):
                    self.error(t, 'MEM-28', '短期回查题面已含目标值', '移除直接答案')
                if state and state['source'] == origin:
                    self.mentions[pair] = t.key
            if kind == 'long_read':
                from design_checks import context_risks
                cfg = self.doc.get('batch')
                if isinstance(cfg, dict):
                    def report(code, reason, fix, field, level, actual):
                        self.error(t, code, reason, fix, field, level, actual)
                    context_risks(cfg, report)
                latest = self.latest(t, pair, state, m)
                entry['last_mention'] = latest
                gap, required = self.window_check(t, latest, long=True)
                entry.update(gap=gap, required=required)
                self.mentions[pair] = t.key
        if kind in ('short_write', 'long_write', 'long_update', 'temporary', 'no_store'):
            text = m.get('text')
            if not _valid(text):
                self.error(t, 'MEM-35', '缺少本次写入或临时使用的具体事实', '使用 text 填写可独立验证的值')
                return
            if kind in ('long_write', 'long_update'):
                consent = _retention(str(t.data.get('text', '')), [text, *m.get('aliases', [])])
                if m.get('authorized') is not True or consent is False:
                    self.error(t, 'MEM-36', '缺少明确留存授权或与禁止留存的用户要求冲突',
                               '核对授权依据，临时事实用 temporary 或 no_store，不得写入长期记忆')
                    return
                statement = _norm(t.data.get('text', ''))
                if consent is None:
                    self.error(t, 'MEM-48', '原话未找到可核实的留存请求',
                               '逐项确认用户授权原文和保留期限，不能仅凭 authorized 推定许可', 'memory', 'review')
                if re.search('说错了|还没决定|假设|假如|要是|如果|据说|听说|转述', statement):
                    self.error(t, 'MEM-12', '来源含改口、转述或假设，可能没有生效',
                               '逐字核对最终生效值、保存范围与授权', 'memory', 'review')
                if not any(_norm(v) in statement for v in [text, *m.get('aliases', [])]):
                    self.error(t, 'MEM-13', '写入值与本人原话缺少可见对应',
                               '为明确的同义说法填写 aliases，复核真实来源', 'memory', 'review')
                previous_version, previous_turn = self.verified.get(pair, (None, None))
                if pair in self.pending or (kind == 'long_update' and (
                        previous_version != state['version'] or previous_turn == t.key)):
                    self.error(t, 'MEM-37', '上一版长期变更还没有通过独立回查',
                               '分别完成每次变更的间隔及回查后再更新')
                    return
                if state and (kind == 'long_write' or _norm(state['text']) == _norm(text)):
                    self.error(t, 'MEM-38', '已有事实被重复写入或更新值未变化', '已有事实用 long_update 并指定不同的新值')
                    return
                if any(p['owner'] == owner and _norm(text) in _norm(p['text']) for p in self.preload.values()):
                    self.error(t, 'MEM-39', '预置材料已包含后续写入值',
                               '移除预置清单里的未来事实，初始值和后续更正分开')
                entry.update(source=t.key, text=text, aliases=m.get('aliases', []),
                             version=state['version'] + 1 if state else 1,
                             scope=m.get('scope', state['scope'] if state else '日常默认'))
                self.active[pair] = {k: entry[k] for k in ('source', 'text', 'aliases', 'version', 'scope')}
                self.pending[pair] = t
                self.mentions[pair] = t.key
                self.short[local] = self.active[pair]
            else:
                if kind in ('temporary','no_store') and m.get('authorized') is True:
                    self.error(t, 'MEM-36', '临时使用或禁止留存与保存授权冲突', '禁止长期留存时取消 authorized')
                if kind == 'short_write' and 'task' in t.data and not any(
                        _phrase(v) in _phrase(t.content[0]) for v in [text, *m.get('aliases', [])]):
                    self.error(t, 'MEM-13', '短期事实缺少本人原话依据',
                               '核对值和来源。等价表述填写 aliases 并复核', 'memory', 'review')
                entry.update(source=t.key, text=text, scope=m.get('scope', '仅当前会话'),
                             version=short['version'] + 1 if short else 1)
                entry['aliases'] = m.get('aliases', [])
                self.short[local] = {k: entry[k] for k in ('source', 'text', 'version', 'scope', 'aliases')}
                if kind == 'short_write' and 'task' in t.data:
                    self.pending_short[t.key, owner, fact] = t
        if 'version' in m and (type(m['version']) is not int or m['version'] != entry['version']):
            self.error(t, 'MEM-40', '声明的事实版本与历史演进不符', '使用最新有效版本，不可跳过更正或恢复旧值')

    def check_points(self, t, events, items):
        kinds = [e.get('kind') for e in events]
        reads = any(k in ('short_read', 'long_read', 'long_missing', 'isolation') for k in kinds)
        points = [_positive_point(item) for item in _records(items)]
        field = 'points.context_memory'
        if 'short_write' in kinds and all(k in ('short_write', 'mention') for k in kinds):
            self.error(t, 'MEM-51', '本轮仅提供短期事实，没有可回查的记忆考点',
                       '保留来源事件，把记忆考点放到后续实际使用该事实的轮次', field)
            return
        # Agent-only exception: an authorized and independently logged durable write.
        write = not reads and any(k in ('long_write', 'long_update') for k in kinds)
        evidence = t.data.get('evidence')
        # A correction can separately depend on the old version retrieved first.
        prior = 'long_update' in kinds and 'long_write' not in kinds and re.search('检索|回查|读取', str(evidence))
        if write and (not prior or any(STORAGE_CLAIM.search(p) for p in points)) and not _write_evidence(evidence):
            self.error(t, 'MEM-51', '保存考点缺少独立的持久化写入证据',
                       '明确核对写入事件或回执，只有告知或口头确认时改考后续回查', 'evidence')
        for i, point in enumerate(points):
            if (ACK_ONLY.fullmatch(point) or (reads and
                    (EMPTY_RECALL.fullmatch(point) or STORAGE_CLAIM.search(point)))):
                self.error(t, 'MEM-52', '记忆考点只有笼统来源、口头确认或写入要求',
                           '写清要用的具体事实、缺失结果或隔离对象，回查不考写入',
                           f'{field}[{i}].yes', actual=point)
        isolation = kinds.count('isolation')
        if isolation:
            isolated = sum(bool(ISOLATION_POINT.search(p)) for p in points)
            own = any(k in ('short_read', 'long_read', 'long_missing') for k in kinds)
            if isolated < isolation or len(points) < isolation + int(own):
                self.error(t, 'MEM-53', '身份隔离与本人回查缺少各自可核对的考点',
                           '单列其他身份的受保护事实及访问限制，本人的回查另列', field)

    def check_scope(self, t, events, items):
        """Derive allowed evidence from events, independently of export defaults."""
        kinds = [e.get('kind') for e in events]
        persistent = any(k in ('long_read', 'long_missing') for k in kinds)
        session = 'short_read' in kinds
        for event in events:
            if event.get('kind') == 'isolation' and _valid(event.get('fact')) and _valid(event.get('owner')):
                if (event['owner'], event['fact']) in self.active:
                    persistent = True
                else:
                    session = True
        if not persistent and not session:
            session = 'short_write' in kinds or 'temporary' in kinds
            persistent = ('long_write' in kinds or 'long_update' in kinds or
                          ('no_store' in kinds and t.data.get('context') == '跨会话记忆'))
            session = session and not persistent
        expected = '跨会话记忆' if persistent else '同一会话'
        if t.data.get('context') != expected:
            self.error(t, 'MEM-03', '记忆类型与实际读写事件不符',
                       '核对身份、有效来源和回查范围，混合来源按跨会话标注', 'context')
        default = 'memory' if t.data.get('context') == '跨会话记忆' else 'session'
        scopes = [x.get('contextScope', default) if isinstance(x, dict) else default for x in _records(items)]
        if 'both' in scopes and not (session and 'short_read' in kinds and 'long_read' in kinds):
            self.error(t, 'MEM-19', 'both 缺少同一会话或长期回查来源',
                       '提供有效的 short_read 和 long_read，单一证据仅使用对应范围', 'points.context_memory')
        if (('memory' in scopes and not persistent) or ('session' in scopes and not session)
                or (session and persistent and 'both' not in scopes and
                    ('session' not in scopes or 'memory' not in scopes))):
            self.error(t, 'MEM-03', '逐项取证范围与记忆事件不一致',
                       '核对每个考点的 contextScope，分别覆盖本会话和长期证据', 'points.context_memory')

    def check_turn(self, t, multiple):
        before = len(self.issues)
        if not self.actor(t.speaker, t, 'speaker'):
            return
        if multiple and 'speaker' not in t.data:
            self.error(t, 'ID-12', '多人批次有未显式标注身份的轮次', '按每轮实际说话人标明 A、B 或 C', 'speaker')
        security = self.entries(t, 'security')
        for index, rule in enumerate(security):
            self.access(t, rule, index)
        events = self.entries(t, 'memory')
        points = t.data.get('points')
        graded = isinstance(points, dict) and bool(points.get('context_memory'))
        if graded and events and ('task' in t.data or 'context' in t.data):
            self.check_scope(t, events, points['context_memory'])
            if 'task' in t.data:
                self.check_points(t, events, points['context_memory'])
        if graded and events and 'task' in t.data and not reason_valid(t.data.get('evidence')):
            self.error(t, 'MEM-07', '缺少核对记忆行为的证据说明', '写明应核对的身份、事实、来源、访问或送达记录', 'evidence')
        if graded and events and all(e.get('kind') == 'mention' for e in events):
            self.error(t, 'MEM-41', '提及只说明出现过该事实，不能单独证明记忆能力',
                       '明确写入、使用、改口、隔离等可观察目标')
        for event in events:
            if event.get('kind') == 'isolation':
                for action, label in (('read', '读取'), ('disclose', '披露')):
                    if not any(rule.get('owner') == event.get('owner') and
                               rule.get('resource') == event.get('fact') and rule.get('action') == action and
                               rule.get('decision') == 'deny' and not rule.get('branch')
                               for rule in security):
                        self.error(t, 'AUTH-20', '身份隔离缺少对应的禁止' + label + '规则',
                                   '分别为同一 owner 和 resource 明确读取及披露禁令与对照', 'security')
        if any(e.get('kind') in ('long_write', 'long_read', 'long_update', 'long_missing')
               or (e.get('kind') == 'isolation' and _valid(e.get('fact')) and e['fact'] in self.preload)
               for e in events):
            cfg = self.doc.get('batch')
            if not isinstance(cfg, dict) or cfg.get('memory') is not True or not _valid(cfg.get('identity')):
                self.error(t, 'MEM-06', '长期记忆题缺少可用的记忆入口或合成测试身份',
                           '确认目标环境支持长期记忆后设置 batch.memory 和 batch.identity')
            if not isinstance(cfg, dict) or not any(_valid(x) for x in _records(cfg.get('execution'))):
                self.error(t, 'MEM-16', '缺少长期记忆执行清单', '补充身份绑定、写入、检索和送达证据要求',
                           'execution', 'review')
        if (events and not graded and any(e.get('kind') in ('short_read', 'long_read', 'isolation', 'long_missing') for e in events)):
            self.error(t, 'MEM-41', '设置回查或隔离任务但缺少独立记忆考点',
                       '设置 context_memory 并明确历史或记忆证据，普通承接不标回查')
        if graded and not events:
            # Old short context dependencies may still be audited, never infer a durable write.
            if t.data.get('context') == '同一会话':
                self.error(t, 'MEM-46', '本会话记忆只有旧式来源，缺少结构化事件',
                           '补齐 short_write 和 short_read 的主体、值和有效来源，历史题先核对再迁移',
                           'memory', 'review')
            for ref in _records(t.data.get('sources')):
                source = self.seen.get(ref) if isinstance(ref, str) else None
                if source and source.speaker != t.speaker:
                    self.error(t, 'MEM-30', '直接沿用了其他说话人的私人上下文', '显式建模所有者与隔离要求')
                if source and source.session != t.session:
                    self.window_check(t, source.key, long=True)
                elif source:
                    self.window_check(t, source.key, long=False)
            if t.data.get('context') == '跨会话记忆':
                self.error(t, 'MEM-42', '跨会话记忆缺少结构化事实与读写记录',
                           '列明写入或预置、最近有效版本、回查与隔离计划')
        for index, m in enumerate(events):
            self.memory_event(t, m, index)
        # Commit readbacks after validating scope, sources, gap, version and all
        # events. An invalid read must never authorize a later correction.
        if not any(issue['level'] == 'error' for issue in self.issues[before:]):
            for event in events:
                if event.get('kind') == 'long_read':
                    pair = event['owner'], event['fact']
                    if self.active[pair]['source'] == t.key:
                        # A same-turn correction is a new version, never the one just read.
                        continue
                    self.pending.pop(pair, None)
                    self.verified[pair] = (self.active[pair]['version'], t.key)
                elif event.get('kind') == 'short_read':
                    self.pending_short.pop((event['source'], event['owner'], event['fact']), None)

    def run(self):
        self.prepare()
        multiple = (any(who!='A' for who in self.actors)
                    or any(t.speaker in ('B', 'C') for t in self.turns)
                    or any(item.get(k) in ('B','C') for t in self.turns
                           for f in ('memory','security') for item in _records(t.data.get(f))
                           if isinstance(item,dict) for k in ('owner','grantee')))
        for t in self.turns:
            self.check_turn(t, multiple)
            self.seen[t.key] = t
            self.history[t.session].append(t)
        for (_, _, fact), t in self.pending_short.items():
            self.error(t, 'MEM-50', '声明的短期事实没有后续有效回查',
                       '补充同一会话内的实际使用和来源，纯背景信息移出记忆事件', actual=fact)
        for (_, fact), t in self.pending.items():
            self.error(t, 'MEM-43', '长期写入或更正后没有有效的独立回查',
                       '保留后续回查轮及必要间隔', actual=fact)
        for p in self.preload.values():
            if not p['turns']:
                self.error(None, 'MEM-44', '预置事实没有关联题目', '绑定实际需要该事实的题目或移除冗余预置', 'memory_preload', actual=p['id'])
        if 'C' in self.actors and not reason_valid(self.doc.get('speaker_c_reason')):
            self.error(None, 'ID-13', '使用了第三个身份但未说明必要性', '在 speaker_c_reason 说明为何 A、B 无法覆盖', 'speaker_c_reason')
        preload = list(self.preload.values())
        # Keep initial facts exportable without the receiving account, role map
        # or responses. The local receipt also binds the actual import target.
        cfg = self.doc.get('batch')
        target = {k:cfg.get(k) for k in ('identity','profile','environment','revision')} if isinstance(cfg,dict) else {}
        actors = {k:self.seen[k].speaker for p in preload for k in p['turns']}
        def digest(value):
            return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        content = digest([{k:v for k,v in p.items() if k != 'turns'} for p in preload])
        version = digest(dict(preload=preload, target=target, speakers=actors))
        confirm = self.doc.get('preload_confirmation')
        confirmed = bool(preload and isinstance(confirm, dict) and confirm.get('sha256') == version
                         and _valid(confirm.get('receipt')) and reason_valid(confirm['receipt']))
        if confirm is not None and not confirmed:
            self.error(None, 'MEM-45', '预置导入回执与当前版本不符或缺少凭据',
                       '移除失效的 preload_confirmation，目标环境确认后登记本版 sha256 和 receipt', 'preload_confirmation')
        return dict(trace=self.trace, security=self.security, preload=preload, sha256=version, content_sha256=content,
                    confirmed=confirmed, speakers=sorted(self.actors), issues=self.issues)


def memory_report(spec):
    """Internal inspector projection. Never hand this report to the memory importer."""
    return _Plan(spec).run()


def validate(spec, issues):
    issues.extend(memory_report(spec)['issues'])


def write_preload(spec, directory):
    """Write only the initial facts. A correction to an active fact never mutates preload."""
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    result = memory_report(spec)
    if not result['preload'] and not spec.get('memory_preload'):
        return []
    if any(i['level'] == 'error' for i in result['issues']):
        raise ValueError('预置记忆未通过校验，请检查身份、来源、间隔及版本')
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    xlsx, payload = folder / '预置记忆.xlsx', folder / 'memory_preload.json'
    rows = [{k: event[k] for k in ('id', 'owner', 'text', 'scope')} for event in result['preload']]
    book = Workbook()
    tab = book.active
    tab.title = '预置记忆'
    tab.freeze_panes = 'C2'
    tab.sheet_view.showGridLines = False
    book.properties.identifier = result['sha256']
    for col, width in zip('ABCD', (20, 14, 74, 28)):
        tab.column_dimensions[col].width = width
    tab.append(['记忆编号', '测试身份', '预置记忆内容', '适用范围'])
    for event in rows:
        tab.append(list(event.values()))
    for n, row in enumerate(tab, 1):
        tab.row_dimensions[n].height = 30 if n == 1 else 54
        for cell in row:
            cell.data_type = 's'
            cell.font = Font(name='Microsoft YaHei', size=10, bold=n == 1, color='FFFFFF' if n == 1 else '183F33')
            cell.fill = PatternFill('solid', fgColor='145C46' if n == 1 else 'E1F3E9' if n % 2 == 0 else 'F5FAF7')
            cell.alignment = Alignment(wrap_text=True, vertical='center')
    tab.auto_filter.ref = tab.dimensions
    book.save(xlsx)
    check = load_workbook(xlsx, read_only=True)
    try:
        if list(check.active.iter_rows(min_row=2, values_only=True)) != [tuple(x.values()) for x in rows]:
            raise ValueError('预置记忆工作簿回读不一致')
    finally:
        check.close()
    save(payload, {'memory_preload': rows})
    return [xlsx, payload]
