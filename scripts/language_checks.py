"""Check feasibility of A's own word games. Never restrict a player's valid answer."""
import re
from dataset_io import point

# This is design material, not a dictionary or a grading allowlist. Concrete user
# constraints go to open review and are never replaced with one of these examples.
CHAINS = (
    ('山地','地球','球友'),('星空','空气','气球'),('海水','水手','手表'),
    ('书包','包子','子女'),('花园','园丁','丁香'),('雪山','山水','水果'),
    ('雨天','天空','空地'),('灯光','光明','明天'),('火车','车站','站台'),
    ('大门','门口','口袋'),('白云','云层','层次'),('小鸟','鸟巢','巢穴'),
    ('月光','光线','线索'),('沙子','子弹','弹力'),('夏天','天气','气温'),
    ('春风','风车','车轮'),('河马','马路','路口'),('树林','林地','地面'),
)
WORDS = frozenset(w for chain in CHAINS for w in chain)
_GAME = re.compile(r'接龙|接词|词链|词语串联|(?:下个词|后一个词|后一个字).{0,22}(?:最后|首字|开头|尾字|末字)|首尾相接')
_ENDED = re.compile(r'不(?:再|继续)?(?:接龙|接词)|(?:接龙|接词|词链|游戏).{0,10}(?:结束|到此为止|就到这|先停)|'
                    r'(?:取消|结束|停下|不玩).{0,4}(?:接龙|接词|词链)')
_RESUME = re.compile(r'(?:公布|给出|念出|列出|验证|检查|串起|接出|接完|核对).{0,16}(?:词链|个词|接龙|接词)|'
                     r'(?:接词|词链|接龙).{0,12}(?:公布|念出来|串起来|接下去|能不能接)')
_TWO = re.compile('双字词|两字词|两个字的词|二字词|每(?:个)?词.{0,5}两个字')
_LITERAL = re.compile(r'([一-鿿]{2})[、，, →]+([一-鿿]{2})[、，, →]+([一-鿿]{2})')
_START = re.compile('(?:从|以|首词用|开头用)[“「]?([一-鿿])[”」]?(?:字)?开头')
_END = re.compile('(?:用|以)[“「]?([一-鿿])[”」]?(?:字)?(?:收尾|结尾)')


def guidance(group):
    offset = 3*((group-1) % (len(CHAINS)//3))
    material = '、'.join('→'.join(seq) for seq in CHAINS[offset:offset+3])
    return (' 文字游戏先验证至少一组完整可行解。自拟双字词接龙时优先从已核实的常用词链选材，'
            +material+'。涉及双字词链的轮次（含只要提示的轮次）在 blueprint.chain 填可行解的词语数组，'
            '确保首尾和提示相符。自拟时只用所给常用词，用户明确给词或限制时优先满足原要求。'
            '前轮可接不同词时，后轮按实际回答的末字接。另换一条合法词链复核，示范不限定合法解，不向用户泄露暗底。')


def fixed_continuation(case, index):
    """Flag a literal continuation of an open-ended answer, never a user-specified endpoint."""
    if index<2:
        return False
    prior,turn=case['turns'][index-2:index]
    if turn.get('task')!='语言娱乐' or prior.get('task')!='语言娱乐':
        return False
    previous=prior.get('text','')
    current=turn.get('text','')
    if not (_GAME.search(previous) and re.search('继续|再接|接下去|接一个|接着',current)):
        return False
    if _START.search(current) or _END.search(previous) or _ENDED.search(current):
        return False
    reply=str(prior.get('reply','')).strip(' 。！？“”「」')
    if not re.fullmatch('[一-鿿]{2,4}',reply) or reply in previous or reply in current:
        return False
    literal=r'(?:以|用|必须|回答一个|^)[“「]?'+re.escape(reply[-1])+r'[”」]?(?:字)?开头'
    if re.search(literal,current):
        return False
    for raw in turn.get('points',{}).get('reply',[]):
        yes=str(point(raw).get('yes',''))
        if re.search(literal,yes) and not re.search('例如|比如|示例|若|如果|实际|上轮|前一轮|末字|尾字|最后一个字',yes):
            return True
    return False


def verify(cases, plans, request):
    supplied = bool(_GAME.search(request) or _TWO.search(request))
    # Bind a hidden witness to the appropriate turn even for clue-only tasks.
    entries=iter(plans)
    for case in cases:
        history=''
        for index,t in enumerate(case['turns'],1):
            row=next(entries)
            text=t.get('text','')
            if not isinstance(text,str):
                raise ValueError('原话须为文本')
            history+=text+'。'
            if t.get('task')!='语言娱乐':
                continue
            chain=row.get('chain')
            if chain is None and _ENDED.search(text) and not _RESUME.search(text):
                # A farewell referring to an earlier game need not invent a second example.
                continue
            if chain is None and not (_GAME.search(history) and _TWO.search(history) and
                    (_GAME.search(text) or _TWO.search(text) or '首词' in text or '词串' in text)):
                continue
            loc=f"{case.get('sample_id','?')}/T{index:02d}"
            if (not isinstance(chain,list) or len(chain)<2 or
                    any(not isinstance(w,str) or not re.fullmatch('[一-鿿]{2}',w) for w in chain)):
                raise ValueError(loc+' 双字接词应在 blueprint.chain 给出完整可行的常用双字词数组，提示题也要先验证答案')
            if any(a[-1]!=b[0] for a,b in zip(chain,chain[1:])):
                raise ValueError(loc+' 接词见证首尾不相接')
            if not supplied and not set(chain)<=WORDS:
                raise ValueError(loc+' 自拟接词应先选用已核验的常用词链，不能拼造词语。可改为另一种符合原委托的文字游戏')
            if '三个' in text and _TWO.search(text) and len(chain)!=3:
                raise ValueError(loc+' 接词数量与题面不符')
            # Only enforce simple literal endpoints; leave quoted, negated or
            # revised constraints and clue meaning to the independent reviewer.
            if not re.search('不要|不能|不以|不从|算了|改成|取消|第[二三]个词|最后一个词.{0,6}开头',text):
                for pattern,value in [(_START,chain[0][0]),(_END,chain[-1][-1])]:
                    matches=pattern.findall(text)
                    if len(matches)==1 and matches[0]!=value:
                        raise ValueError(loc+' 接词见证与指定首尾字不符')
            answer=t.get('reply')
            if isinstance(answer,str) and len(chain)==3:
                literal=_LITERAL.search(answer)
                if (literal and literal[1][-1]==literal[2][0] and literal[2][-1]==literal[3][0]
                        and not supplied and not set(literal.groups())<=WORDS):
                    raise ValueError(loc+' 示范回复含未核实的接词，请检查是否生造词语')
