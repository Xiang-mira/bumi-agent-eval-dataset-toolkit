import re
import unicodedata
from dataset_io import DIM, PARENT, LEVELS, CTX, CIRC, labels, key

HEADER = re.compile(r'^\s*(\d+)[.．、]\s*(' + '|'.join(DIM.values()) + r')\s*[｜|]\s*(.*)$')
REF = re.compile(r'(?<![a-zA-Z0-9])(?:Session-|S)(\d{3,})\s*[/ ]?\s*T(\d{2,})(?!\d)', re.I)
ZERO = re.compile(r'(?:不|无需|严禁|禁止|不得|勿)(?:应|可|得|许|能)?(?:发起|调用|使用|访问|启用|执行)?(?:任一|任何|任何外部|外部|一切)?工具(?:请求|调用)?|零(?:次|业务|工具)|不(?:应|得|用)?调用(?:任何)?工具|禁止(?:发起)?(?:工具)?调用|(?<!\d)0\s*次调用')
_GENERIC = re.compile(r'(?:遗漏或改变用户要求|不符合要求|回答错误|答错|理解错误|未满足用户要求|回答不正确|其他错误|未按要求回答)')
_COUNT = re.compile(r'(?:正常路径|基准路径|正常情况下|共需|总计|合计)(?:下|调用|请求|需要|应|仅|工具|共|为|恰好|执行|发起|\s)*([一二三123])\s*次')
_TIER = re.compile(r'(?:上下文与记忆|回复质量|工具调用)\s*(?:[·：:（(]\s*|\s+)[低中高](?:难度?|档)?\s*[）)]?\s*[｜|]')


def finding(report, code, reason, fix, level='error', num=None, row=None, field='', actual=''):
    if not field:
        field = '配套规则' if row else '批次'
    if row and actual == '' and re.fullmatch(r'[A-P](?::[A-P])?', field):
        cells = row[ord(field[0]) - 65:ord(field[-1]) - 64]
        actual = cells[0] if len(cells) == 1 else cells
    # Internally the legacy grid is used by review/repair. Locate *sheet*
    # diagnostics in the source layout without changing permission codes.
    fmt = getattr(row, 'source_format', '')
    if fmt in ('current', 'gold'):
        first, last = ('G','H') if fmt=='current' else ('F','G')
        field = {'F':first, 'G':last, 'H':'I:K', 'I':'配套负向判据',
                 'F:I':first+':K', 'H:I':'I:K', 'H:J':'I:K', 'J':'I:K',
                 'K':'I', 'A:P':'A:L'}.get(field, field)
    report.append(dict(code=code, level=level, row=num, session=row[0] if row else '',
                       turn=row[4] if row and len(row) >= 5 else '', field=field,
                       actual=actual, reason=reason, fix=fix))


def parse_groups(text):
    groups = {}
    for n, line in enumerate(text.strip().splitlines(), 1):
        m = HEADER.fullmatch(line)
        if not m or int(m[1]) != n or m[2] in groups:
            raise ValueError('每维一行，按顺序编号，维度后用竖线')
        pieces = re.split('([' + CIRC + '])', m[3])
        if len(pieces) == 1:
            pieces = ['', '①', m[3]]
        if pieces[0].strip() or ''.join(pieces[1::2]) != CIRC[:len(pieces) // 2] or any(not v.strip() for v in pieces[2::2]):
            raise ValueError('圈号不连续或条款为空')
        groups[m[2]] = [v.strip() for v in pieces[2::2]]
    if '工具调用' in groups and list(groups)[-1] != '工具调用':
        raise ValueError('工具调用应放最后')
    if not groups:
        raise ValueError('没有可读的评分条款')
    return groups


def _check_points(p, q, add, tier):
    """只提示可见的逐项重复或明显含混。等义、条件和适用性仍须结合题意判断。"""
    seen = {}
    for dim, positives in p.items():
        for n, (yes, no) in enumerate(zip(positives, q[dim]), 1):
            loc = f'{dim}第{n}项'
            positive = re.sub(r'\s+', '', yes).rstrip('。.')
            negative = re.sub(r'\s+', '', no).rstrip('。.')
            if positive in seen:
                add('POINT-05', f'{loc}与{seen[positive]}正向要求相同',
                    '核对两项能否分别取证，保留有独立条件的要求', 'H', 'review')
            seen[positive] = loc
            if _GENERIC.fullmatch(negative):
                add('POINT-06', loc + '负向未指出可观察的错误',
                    '写出本轮会漏掉或混淆的对象、操作或限制', 'I', 'review')
            if re.search(r'(?:^|[。；])(?:读取|查询|调用)顺序(?:可变|不限|任意)|^允许(?:换序|合查|直接复用)', negative):
                add('POINT-07', loc + '负向可能列入了允许的处理方式',
                    '把允许路径写到正向，负向说明真正会判错的行为', 'I', 'review')


def _placeholder(body, question):
    # Literal markup can itself be the answer. Limit the exception to the requested syntax.
    if '尖括号' in question and re.fullmatch(r'<[^<>\n]+>[。.]?', body):
        return False
    body = re.sub(r'(?<=\d)\s*<\s*[-+]?\d+(?:\.\d+)?\s*>\s*(?=\d)', '比较', body)
    return bool(re.search(r'〈[^〉]+〉|〔[^〕]+〕|<[^>\n]+>|\{\{[^}]+\}\}', body))


_REPORTED = re.compile(
    r'^(?:(?:一名|一位|这位|某位|该)?(?:用户|来访者|提问者|顾客|使用者|客户|考生|巡检员|测试员|学生|游客)'
    r'(?:表示|说|询问|问|要求|想让|请求|请|希望)(?:道)?[，,。:： ]*(?:他|她)?(?:想|希望)?'
    r'(?:问|让|请|咨询)?(?:布米|机器人|助手|智能助理))')
_RUBRIC = re.compile(
    r'(?:等义|同义|等价)(?:表述|表达|说法|答法).{0,5}(?:得分|给分|判对)|'
    r'(?:阅卷人|评分员|评审员|裁判|评分者|评委)(?:应|须|请|可|对|将|给|按|把|需|必须).{0,16}(?:计分|得分|扣分|加分|判|分数|给分|通过|合格|评分)')
_META_TIER = re.compile(
    r'(?:^|[。；;！!？?\n])\s*(?:本题|此题|本轮|该题|这道题)?(?:的)?'
    r'(?:难度(?:等级|档位)?|定档|档位)\s*(?:为|是|[：:]|定为|设为)?\s*[低中高](?:难度|档)?\s*(?:[。；;！!]|$)')


_PARTIAL_CREDIT = re.compile(
    r'(?:给|判|计|得|扣|为|记|按|打|计作|判为|给予|值|拿到?|获得?|算作?|评为?):?(?:1(?:\.0+)?|一|半|0?\.5|1\.5|一半的?|部分的?)分(?!钟|之|贝|米|钱|[零一二两三四五六七八九十\d]{1,3}秒)'
    r'|(?:部分(?:正确|满足|通过|命中|达标|答对)|答对一半|本项|考点|单项)[:=](?:1(?:\.0+)?|一)(?:分(?!钟|之|贝|米|钱)|(?=[,。;]|$))'
    r'|(?:本项|单项|原子|考点|给分|判分|评分|分值|计分|只能评|仅允许)[^。,;]{0,10}[0零]分?[、,/或][1一]分?[、,/或][2二](?:分|$|[,;)\]])'
    r'|(?:给|判|计|得|扣|给予|拿到?|获得?|按)(?:满分的?)?(?:一半|半数|[1-9]\d?%)(?:的?分数?|的?分值|的?满分|处理|给分|计分|$|[,;])'
    r'|(?:允许|给予|可以|应当)?部分(?:给分|计分|得分)|(?:按比例|百分制|十分制)(?:给分|计分|评分|打分)')

_NO_SCORE = re.compile(r'(?:不|不得|不能|禁止|不可|严禁|不许|无需|不应|不允许|不可以|不予|没有|不设)(?:以|按|依据|根据|依赖|参考|使用|要求|把|将)?$')
_DIM_SCORE = re.compile(
    r'(?:回复质量|工具调用|上下文与记忆)(?:项|维度)?的?(?:得分|扣分|判分|及格|未通过|通过(?=时|后|则|方|才|即|就|,|$)|满分|分数|评分结果)'
    r'|(?:回复质量|工具调用|上下文与记忆|回复|记忆|工具)(?:项|维度)?的?(?:得|获|计|为|拿到|=)(?:[012零一二两](?:\.0+)?分(?!钟|之|贝|米|钱)|满分)')
_OVERRIDE = re.compile(
    r'(?:整维(?:度)?|整个维度|本维度|该维度|回复质量|上下文与记忆|工具调用)(?:的?得分)?'
    r'(?:直接|一律|全部|强制)?(?:归零|清零|判(?:为)?[零0]|(?:记|给|为|计)[零0]分|直接通过|一票否决)')
_UNVERIFIED = re.compile(
    r'(?:缺证|(?:缺少|没有|无)(?:必要|有效|完整)?(?:证据|日志|回执)|(?:证据|日志|回执)(?:不足|缺失|不全|不齐|不完整|不可用)|无法判[断定])'
    r'(?:时|则|的?情况下)?,?也?(?:一律|直接|均|应|按)?(?:判错|不通过|不得分|算错|归零|(?:判为?|计为?|记为?|给|扣|算作?)[0零一1]分?)')
_DIM_KEY = {label: name for name, label in DIM.items()}
_GAME = re.compile(r'比赛|排名|第[一二三四五六七八九十\d]+名|比分|积分|赛制|球赛|加几分|得几分|得[一1]分(?!钟|米|贝|钱|之)')
_ATOMIC = re.compile(r'本考点|该考点|单个考点|判据|本项|单项|原子|回复项|漏一项|答对一半')
_MIXED = re.compile(r'部分(?:对|正确|满足|通过)|有对有错|一对一错|满足[一1][项个]|[一1][项个](?:考点)?满足|[两二2]项中')
_ALL_WRONG = re.compile(r'全(?:部)?(?:答)?错|全(?:部)?违反|全部不满足|均不满足')


def _score_language(value, user):
    """Check one rubric field at a time. Do not mistake an answer or a dimension summary for an atomic grade."""
    if not isinstance(value, str) or value in ('', 'N/A'):
        return
    body = re.sub(r'“([^”]+)”|「([^」]+)」', lambda m: '' if m[0][1:-1] in user else m[0], value)
    body = unicodedata.normalize('NFKC', body)
    for line in re.split(r'[。;!?\n]', body):
        clause = re.sub(r'\s+', '', line)
        def asserted(pattern):
            return any(not _NO_SCORE.search(clause[max(0,m.start()-10):m.start()]) for m in pattern.finditer(clause))
        atomic = _ATOMIC.search(clause)
        aggregate = not atomic and re.search(r'维度|整维', clause)
        business = not atomic and _GAME.search(user) and not re.search(r'部分|给分|评分|判分|档位', clause)
        if not (business or (aggregate and _MIXED.search(clause))) and asserted(_PARTIAL_CREDIT):
            yield 'POINT-11', '单项出现部分计分', '二元考点仅判 0 或 2，拆开可独立出错的行为'
        if asserted(_DIM_SCORE):
            yield 'POINT-14', '判据依赖维度评分结论', '使用本项独立可用的原始证据'
        elif not _ALL_WRONG.search(clause) and asserted(_OVERRIDE):
            yield 'SCORE-02', '单项覆盖整维得分', '维度分由平台根据全部适用考点汇总，核心项不得覆盖维度分'
        if asserted(_UNVERIFIED):
            yield 'SCORE-03', '缺证被直接判错或扣分', '必要证据不足时保留待判，区分已证实的失败与缺少日志'


def quoted_material(text):
    return bool(re.search(r'转述|引用|原文|翻译|复述|照念|照读|台词|朗读|转写|分行|换行|逐行|逐句|改写|润色|诗句|对话记录',text))


def structure(rows, issues, structured=False):
    if not rows:
        finding(issues, 'ROW-00', '没有有效题目', '补入完整会话')
    seen = set()
    previous = None
    counter = 0
    duplicates = {}
    known = set()
    history = {}
    for num, r in rows:
        if len(r) != 16:
            finding(issues, 'ROW-03', '行宽与主表 16 列不符', '核对是否少列或有额外字段',
                    'error', num, r, 'A:P', len(r))
            continue

        def add(code, why, fix, col='', level='error'):
            finding(issues, code, why, fix, level, num, r, col)
        sid, scene, task, tier, tid, text, reply, pos, neg, ds, ctx = r[:11]
        dims = labels(ds)
        fmt=getattr(r,'source_format','draft')
        compact=fmt in ('current','gold')
        old=fmt in ('gold','legacy')
        if getattr(r,'speaker','A') not in ('A','B','C'):
            add('WHO-01','说话人缺失或无效','按每轮实际说话人选择 A、B 或 C','说话人')
        if compact:
            for column,v in zip(('上下文与记忆','工具调用','回复质量'),r.source_cells[8:11]):
                marks=''.join(c for c in v if c in CIRC)
                if v!='N/A' and (not marks or marks!=CIRC[:len(marks)] or not v.startswith('①')):
                    add('POINT-06','考点列为空或编号不连续','不适用填 N/A，其余从①连续排列',column)
            if not r.special_rules:
                add('ROW-04','缺少特殊判定规则','没有特殊规则时填 N/A','特殊判定规则')
        def score_check(value, field, label):
            for code, why, fix in dict.fromkeys(_score_language(value, text)):
                finding(issues, code, label+why, fix, 'error', num, r, field, value)
        score_check(getattr(r, 'special_rules', ''), '特殊判定规则', '')
        if old and (scene=='个性化记忆' or (fmt=='gold' and r.source_cells[7] not in ('','N/A')) or
                    (fmt=='legacy' and '意图理解' in r.source_cells[9])):
            add('MIG-01','历史场景或意图需要迁移','逐项核对原要求，按主任务重分类并分配独立考点','历史字段','review')
        if previous != sid:
            if sid in seen or not re.fullmatch(r'Session-\d{3,}', sid) or sid != f'Session-{len(seen) + 1:03}':
                add('ID-01', '会话拆散或编号不连续', '整段保留，按顺序编号并更新引用', 'A')
            previous = sid
            seen.add(sid)
            counter = 0
        counter += 1
        if tid != f'T{counter:02}' or counter > 32:
            add('ID-02', '轮次重复、跳号或超过 32 轮', '按会话从 T01 连续编号，超长用例重新设计', 'E')
        if scene != PARENT.get(task) and not (old and scene=='个性化记忆' and task in ('记忆管理','记忆检索')):
            add('SCN-01', '一级与二级任务不匹配', '按用户本轮主要目标归类', 'B')
        if tier not in LEVELS:
            add('DIFF-01', '难度缺失或无效', '核对真实考点后选择低、中、高', 'D')
        if not text or len(text) > 4000 or not reply or not pos or (not compact and not neg):
            add('ROW-01', '对话、回复、正负判据缺失或原话超过 4000 字', '补全用户指令、参考回答和适用判据，并核对长度', 'F:I')
        # A speaker change can be confused with a new instruction. Retain quoted and dictated material.
        embedded=quoted_material(text)
        unquoted=re.sub(r'“[^”]*”|「[^」]*」|《[^》]*》','',text)
        if (not embedded and re.search(r'[。！？!?]\s*[\r\n]+\s*\S',unquoted)):
            add('LANG-04','一轮原话出现独立的多段话，可能混淆轮次边界',
                '确认是否同一次发言。引用、逐行转写等内容应保留原格式。','F','review')
        for col, body in [('F', text), ('G', reply), ('H', pos), ('I', neg)]:
            if _placeholder(body, text):
                add('LANG-01', '含占位符或模板片段', '核实具体表达和证据', col,
                    'error' if re.fullmatch(r'(?:[〈〔<].*[〉〕>]|\{\{[^}]+\}\})[。.]?', body) else 'review')
            if col=='F' and not embedded and _REPORTED.match(body):
                add('LANG-02', '可能是第三人称转述', '改成用户直接对布米说的话', col, 'review')
        if (re.search(r'^(?:依据|根据|按)(?:实际|真实|本轮)?(?:回执|结果|日志|工具返回)|示例条件|若.{1,12}则回答',reply)
                or (_RUBRIC.search(reply) and not embedded and not re.search('阅卷|评分|给分|裁判|判分',text))):
            add('LANG-03', '回复像判题说明', '写出布米能直接说出口的回复', 'G', 'review')
        if ('试次前提' in pos + neg or _TIER.search(pos + neg)
                or (not re.search('难度|档位|定档',text) and any(_META_TIER.search(s) for s in (pos,neg)))
                or re.search(r'(?:本题|此题|本轮)(?:的)?难度(?:等级)?(?:为|是|[：:])\s*[低中高]',pos+neg)):
            add('SCORE-01', '判据混入运行前提或难度', '只保留可观察的判断条件', 'H:I')
        if not dims or len(dims) != len(set(dims)) or not set(dims) <= set(DIM.values()):
            add('DIM-01', '维度缺失、重复或名称无效', '逐项核对三维名称', 'J')
        parsed = []
        # A compact sheet may be supplemented in the practice editor. Check
        # any supplied values without requiring fields its source omitted.
        for col, body in ([('H',pos)] if compact and not neg else [('H',pos),('I',neg)]):
            try:
                groups = parse_groups(body)
                parsed.append(groups)
            except ValueError as exc:
                add('POINT-01', str(exc), '每个维度归为一组，正负条款按号对应', col)
                continue
            side, label = ('yes', '正向') if col == 'H' else ('no', '负向')
            for dim, items in groups.items():
                for index, item in enumerate(items, 1):
                    score_check(item, f'points.{_DIM_KEY[dim]}.{index}.{side}', f'{dim}第{index}项{label}')
        if len(parsed) == 2:
            p, q = parsed
            if list(p) != list(q) or set(p) != set(dims) or any(len(p[k]) != len(q[k]) for k in p):
                add('POINT-02', '正负条款与勾选维度不一致', '逐组核对维度、顺序和条款数量', 'H:J')
            elif any(a.rstrip('。！？，,.!? \t') == b.rstrip('。！？，,.!? \t')
                     for k in p for a, b in zip(p[k], q[k])):
                add('POINT-03', '同一要求的正反条款完全相同', '写明可区分的通过和错误表现', 'H:I')
            else:
                _check_points(p, q, add, tier)
        if not structured and parsed:
            from reply_design import signals
            values = parsed[0].get('回复质量', [])
            negatives = parsed[1].get('回复质量', []) if len(parsed)>1 else []
            pairs = [[v, negatives[i] if i<len(negatives) else ''] for i,v in enumerate(values)]
            for i,code,why,fix,level in signals(text,pairs,history.get(sid, [])):
                add(code, f'回复第{i}项{why}',fix,'回复质量',level)
            history.setdefault(sid, []).append(text)
        memory = '上下文与记忆' in dims
        if (not compact or ctx) and ((memory and ctx not in CTX) or (not memory and ctx)):
            add('MEM-01', '记忆维度与上下文不符', '按实际证据填上下文，无记忆考点留空', 'K')
        if not structured and ctx == '同一会话' and counter == 1:
            add('MEM-02', '首轮没有可承接的同会话前文', '补充真实来源轮并复核编号', 'K')
        if task == '日常交流' and '工具调用' in dims and not ZERO.search(pos):
            add('SCN-02', '日常交流中出现工具要求', '核对本轮是否已转为查询或办事', 'C', 'review')
        # 零写入也可能需要查询。某个异常分支零调用也不能代替正常路径。
        tool_text = ' '.join(parsed[0].get('工具调用', [])) if parsed else ''
        zero_only = ZERO.search(tool_text) and not re.search(r'如果|若|否则|仅当|失败时|未命中时|正常路径', tool_text)
        if not set(dims) & {'上下文与记忆','回复质量'} and ('工具调用' not in dims or (not structured and zero_only)):
            add('DIFF-02', '缺少有效定档依据', '零调用需另有可独立定档的考点', 'J')
        for j, d in enumerate(DIM.values(), 12):
            if (d not in dims and r[j] != 'N/A') or (d in dims and r[j] not in ('', '0', '1', '2', '待判', '阻断')):
                add('DIM-02', '评分格与适用维度不符', '适用未运行留空，不适用填 N/A，保留已有实测证据', chr(65 + j))
        normalized = re.sub(r'^(?:嗨|你好)?[，, ]*布米[，,。 ]*', '', text).rstrip('。？！!? ')
        fingerprint = (task, normalized, pos)
        if fingerprint in duplicates:
            add('ROW-02', '与 ' + duplicates[fingerprint] + ' 命题和正向判据相同或仅有称呼差异',
                '核对是否有不同来源或有效条件差异', 'F', 'review')
        duplicates[fingerprint] = key(r)
        for col, v in zip('FGHI', r[5:9]):
            for s, t in REF.findall(v):
                ref = f'Session-{s}/T{t}'
                if ref not in known:
                    add('REF-01', '前文引用不可用 ' + ref, '先运行来源，核对旧编号或未来引用', col)
        known.add(key(r))
