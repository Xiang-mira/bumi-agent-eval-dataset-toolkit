"""Cross-session examples for open review. Never evidence about another user's task."""
from collections import Counter, defaultdict, deque
from itertools import pairwise
import re
import unicodedata

from dataset_io import iter_turns, point

# This vocabulary is for safe human-readable *hints* only. Unknown subjects
# still participate in the hashed comparison, without exposing the old text.
_TOPICS = {
    '水汽凝结': r'水蒸气.{0,20}(?:水珠|凝结|液化)|凝结|冷凝|凝露|杯.{0,16}水珠',
    '热传递': r'热传[递导]|导热|散热|传热|热量.{0,10}传',
    '周长与面积': r'周长.{0,30}面积|面积.{0,30}周长',
    '反射与影子': r'光的反射|镜面反射|影子|倒影',
    '液体渗漏': r'渗漏|漏水|漏液|水漏出来',
    '浮沉与密度': r'浮力|浮沉|浮在水|沉入水|密度',
    '时间换算': r'时差|跨时区|夏令时|换算.{0,6}(?:时刻|当地时间)',
    '距离与速度': r'时速|平均速度|千米每小时|路程.{0,10}速度',
    '比例与折扣': r'百分比变化|打折|折扣|满减|折上折|按比例',
    '单位换算': r'单位换算|换算成|折合成|相当于多少',
    '动物习性': r'冬眠|迁徙|候鸟|夜行性',
    '植物生长': r'光合作用|发芽|向光性|种子萌发',
    '词语接龙': r'接词|接龙|首尾相接|词链',
    '谜面与谜底': r'猜谜|谜面|谜底|谜语',
    '绕口令': r'绕口令',
    '藏头与押韵': r'藏头|藏尾|押韵|韵脚',
    '物品位置与特征': r'收纳|放在.{0,8}(?:柜|架|抽屉)|挂袋|格子里',
    '饮品偏好': r'少冰|去冰|微糖|无糖|半糖|常温.{0,6}(?:饮料|奶茶|豆浆)',
    '舞台与排练': r'彩排|上台|排练|忘词|试讲',
}
_DECISIONS = {
    '证据边界': r'不能排除|无法排除|证据不足|能否排除|不足以证明|不能证明',
    '控制变量': r'对照|控制变量|只改变|其他条件相同',
    '构造反例': r'反例|举例反驳|不能推出|相等吗',
    '现象解释': r'原因|原理|解释|为什么|怎么来的',
    '数量推算': r'计算|推算|相差多少|总共多少|换算',
    '对象消歧': r'指代|不唯一|消歧|重名|同名|区分对象',
    '暂缓或撤回': r'撤回|暂缓|先别|先不|取消前',
    '变更后复查': r'读回|回查|调后再查|修改后再查',
    '例外与恢复': r'临时例外|恢复平时|恢复默认|例外期|例外结束',
    '无依据不猜': r'未提及|没有提过|未提供.{0,6}信息|不猜|不能臆测',
    '限制表达': r'不揭底|不揭晓|不能说出|仅给提示|只给谜面',
}

# Match content in three independent fields, not model instructions, API names
# or schema boilerplate. Separators do not join otherwise unrelated fragments.
_BOILERPLATE = re.compile(
    r'用户|助手|本轮|原话|题目|题面|指出|接住|说明|明确|给出|回复|回应|回答|只能|根据|分别|理解|使用|依据|'
    r'结合|合理|仅需|内容|已有|判断|直接|具体|问题|要求|错误|先前|当前|完成|时候|遗漏|忽略|提供|允许|'
    r'擅自|尝试|重复|拒绝|如果|正确|只有|已经|额外|同时|只说|只给|这个|需要|没有|两个|一种|测试接口|模拟环境|'
    r'查询|回执|工具|条件|执行|状态|请求|参数|结果|报告|有效|失败|成功|授权|确认|调用|读数|告诉我|百分之|'
    r'一下|一次|一句|[为的着了过和在与且于时你我它是有才又就也或把并不应要让将]')


def _label(patterns, text):
    return next((key for key, pattern in patterns.items() if re.search(pattern, text)), '')


def _classify(turn, plan):
    text = '。'.join(s for s in (turn.get('text'), plan.get('claim'), turn.get('reply'),
                                 plan.get('evidence'), plan.get('shortcut')) if isinstance(s, str))
    return _label(_TOPICS, text), _label(_DECISIONS, text)


def _terms(strings):
    terms = set()
    for value in strings:
        if not isinstance(value, str):
            continue
        text = _BOILERPLATE.sub(' ', unicodedata.normalize('NFKC', value))
        for word in re.findall('[一-鿿]{2,}', text):
            terms.update(word[i:i+2] for i in range(len(word)-1))
    return terms


def _features(turn, plan):
    # API policies and boilerplate failure handling recur by construction.
    checks = [point(item) for dim, items in turn.get('points', {}).items()
              if dim != 'tools' for item in items]
    reasons = [v[1] for v in turn.get('basis', {}).values() if isinstance(v, list) and len(v)==2]
    return (_terms([turn.get('text'), plan.get('claim'), plan.get('evidence'), *reasons]),
            _terms([turn.get('reply'), plan.get('completion'), *(p.get('yes') for p in checks)]),
            _terms([plan.get('shortcut'), *(p.get('no') for p in checks)]))


def _pair_score(left, right, *, dense):
    intent, outcome, risk = (a & b for a, b in zip(left, right))
    shared = intent | outcome | risk
    if not risk or len(intent) < 3 or len(shared - intent) < 2:
        return 0
    # Very common terms may be format boilerplate. Require substantial
    # agreement in two independent fields for this fallback path.
    if dense and (len(risk) < 2 or sum(
            2*len(a & b) >= min(len(a), len(b)) and len(a & b) >= 3
            for a, b in zip(left, right)) < 2):
        return 0
    if ((len(outcome) >= 3 and len(shared) >= 7)
            or (len(intent) >= 5 and len(risk - intent) >= 5)):
        return len(shared)
    return 0


def candidates(doc, plans):
    """Return up to two reciprocal candidates per turn, never an automatic verdict.

    Compare the task goal, expected behavior and wrong path separately. Only
    a bounded sample of very common failure terms is retained per posting.
    A different decision can still justify keeping both turns after review.
    """
    rows = []
    freq = Counter()
    subjects = defaultdict(dict)
    counts = Counter()
    for case, n, turn in iter_turns(doc):
        sid = case['sample_id']
        key = f'{sid}/T{n:02}'
        plan = plans.get(key) or {}
        fields = _features(turn, plan)
        label, _ = _classify(turn, plan)
        if label:
            subjects[label].setdefault(sid, key)
            counts[label] += 1
        rows.append((sid, key, fields))
        freq.update(set.union(*fields))

    # A task may occur more than twice or occupy over 20% of a batch. Keep
    # representatives of dense clusters so another copy cannot hide them.
    ceiling = min(48, max(2, len(rows)//5))
    uncommon = {word for word,count in freq.items() if 2 <= count <= ceiling}
    postings = defaultdict(list)
    frequent = defaultdict(lambda: deque(maxlen=6))
    pairs = []
    for sid, key, fields in rows:
        rare = tuple(section & uncommon for section in fields)
        scores = {}
        for dense, terms in ((False, rare), (True, fields)):
            seen = set()
            for word in terms[2]:
                if dense and freq[word] <= ceiling:
                    continue
                bucket = frequent[word] if dense else postings[word]
                for peer, other_key, previous, original in bucket:
                    if sid == peer or other_key in seen:
                        continue
                    seen.add(other_key)
                    score = _pair_score(terms, previous, dense=dense)
                    if not score and not dense:
                        score = _pair_score(fields, original, dense=True)
                    if score:
                        scores[other_key] = max(scores.get(other_key, 0), score)
                # Long conversations must not evict all the earlier sessions.
                if not dense or not bucket or bucket[-1][0] != sid:
                    bucket.append((sid, key, terms, fields))
        pairs.extend((-score, other, key) for other, score in scores.items())

    # A crowded subject can have different surface actions. Compare one
    # representative per conversation, after stronger lexical pairs. B
    # distinguishes a legitimate contrast from a repeated decision.
    for topic, examples in subjects.items():
        if counts[topic] >= 3:
            pairs.extend((0, a, b) for a, b in pairwise(examples.values()))

    result = {}
    pairs.sort()
    # First cover previously unseen turns, then fill any remaining capacity.
    # Otherwise three early turns can form a triangle and exclude a fourth.
    for new in (2, 1, 0):
        for _, first, second in pairs:
            if (int(first not in result) + int(second not in result) != new
                    or second in result.get(first, ()) or len(result.get(first, ())) >= 2
                    or len(result.get(second, ())) >= 2):
                continue
            result.setdefault(first, []).append(second)
            result.setdefault(second, []).append(first)
    return result
