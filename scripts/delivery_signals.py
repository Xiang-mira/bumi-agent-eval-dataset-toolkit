"""Conservative checks for explicit, unconditional spoken deliverables."""
import re

from dataset_io import DIM, point

_OPTIONAL = re.compile(r'(?:若|如|如果|倘若)(?:有|已|能|实际)?(?:给出|交付|提供|输出|作答|回答|回应|回复)')
_CARE = r'(?:安慰|宽慰|鼓励|打打气|打气|慰问|安抚)'
_REQUIRED = re.compile(r'(?:给出|提供|交付|说出|明确|回应|表达|送上|有|包含|必须).{0,12}'+_CARE+
                       r'|'+_CARE+r'.{0,6}(?:用户|本人|对方|一句|落地)')
_EXCLUSIVE = re.compile(r'(?:只|仅|就)(?:要|需)?(?:说|给|念|写|输出|提供|报|读)(?:出|我|给我)?'
                        r'(?P<count>[一二两三四五六七八九十1-9][条句个段])?(?P<what>谜面|线索|提示)')
_ONLY = re.compile(r'(?:只|仅|限于|限给|限说|就说).{0,12}(?:谜面|线索|提示)|'
                   r'(?:谜面|线索|提示)(?:以外|之外|外)(?:不|无|勿|没)|'
                   r'(?:不|无|没|勿|禁止|不能|不得).{0,5}(?:附加|额外|其他内容|多余|解释|旁白|前后缀|附带)')
_EXTRA = re.compile(r'(?:额外|附加|添加|附带|多余|夹带|加上|加了).{0,7}(?:解释|旁白|内容|文字|开场|说明|话语)')


def _duplicate_pair(points):
    """Reject only an identical, unconditional rule with identical evidence.

    Similar wording, one coincident counterexample and shared evidence across
    different criteria all need semantic review. Tool calls have separate IDs.
    """
    if not isinstance(points,dict):
        return ''
    seen = {}
    for name in ('intent','context_memory','reply'):
        items = points.get(name)
        if not isinstance(items,list):
            continue
        for index,item in enumerate(items,1):
            try:
                pair = point(item)
            except ValueError:
                continue
            if set(pair)!={'yes','no'} or any(not isinstance(v,str) or not v.strip() for v in pair.values()):
                continue
            key = (pair['yes'].strip(),pair['no'].strip())
            location = f'{DIM[name]}第{index}项'
            if key in seen:
                return f'{seen[key]}与{location}的正负判据完全一致。请区分可独立判错的要求，避免同一错误重复计分。'
            seen[key] = location
    return ''


def delivery_gap(turn):
    """Return one actionable reason. Uncertain scopes stay with independent review."""
    if not isinstance(turn,dict) or not isinstance(turn.get('text'),str):
        return ''
    duplicate = _duplicate_pair(turn.get('points'))
    if duplicate:
        return duplicate
    text = re.sub(r'“[^”]*”|「[^」]*」|"[^"]*"','',turn['text'])
    policy = turn.get('tool_policy',{})
    if (not isinstance(policy,dict) or policy.get('mode') in ('required','optional')
            or re.search('如果|若是|要是|假如|除非|只要|有空|方便的话|可以的话|视情况|引用|转述|翻译|复述|照读|改写|若有|若能|不用了',text)):
        return ''
    pairs=[]
    try:
        for dim in ('reply','intent'):
            for v in turn.get('points',{}).get(dim,[]):
                p=point(v)
                if p.get('condition') or not all(isinstance(p[k],str) for k in ('yes','no')):
                    return ''
                pairs.append((dim,p['yes'],p['no']))
    except (KeyError,TypeError,ValueError,AttributeError):
        return ''
    if not pairs:
        return ''
    if (re.search(_CARE,text) and not re.search(r'(?:别|不必|不用|不想|不要|无需).{0,6}'+_CARE,text)
            and any(d=='reply' and _OPTIONAL.search(y) for d,y,_ in pairs)
            and not any((_REQUIRED.search(y) and not _OPTIONAL.search(y))
                        or re.search(r'(?:漏掉|漏给|没有|未给|未提供|缺少|遗漏).{0,7}'+_CARE,n)
                        for _,y,n in pairs)):
        return '用户明确请求鼓励或安慰，答分点却只评有交付时的质量。请明确要求交付，并覆盖漏答。'
    match = _EXCLUSIVE.search(text)
    if not match:
        return ''
    positives = '。'.join(y for _,y,_ in pairs)
    if not _ONLY.search(positives) and not any(_EXTRA.search(n) for _,_,n in pairs):
        return '原话要求只给'+match['what']+'，须能排除额外解释或旁白，仅不揭底仍可能漏判。'
    count=match['count']
    if count:
        normalize=str.maketrans('一二两三四五六七八九','1223456789')
        if count.translate(normalize) not in positives.translate(normalize):
            return '原话明确要求'+count+match['what']+'，请在答分点核对交付数量。'
    return ''
