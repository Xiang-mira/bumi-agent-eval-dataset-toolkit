"""Plan and recheck scoring diversity and dialogue peaks for integrated briefs.

Coverage floors count distinct turns. The scene bands are per group, with
inclusive bounds on 'multi' (two or more dimensions) and 'reply' turns.
'peaks' specifies the maximum attained difficulty in each complete session.
'high_target' is guidance within the frozen hard difficulty intervals.
"""
from collections import Counter

from dataset_io import DIM, LEVELS, PARENT, SCENES

_MEMORY = PARENT['记忆检索']
_ACTION = PARENT['设备管理']


def _count(n, percent):
    return (n * percent + 50) // 100


def _spread(amount, slots):
    """Round cumulative shares once, preserving totals even with tiny groups."""
    capacity = sum(slots)
    if not 0 <= amount <= capacity:
        raise ValueError('分配量超过可用轮数')
    result = []
    used = total = 0
    for count in slots:
        total += count
        target = (amount * total + capacity // 2) // capacity if capacity else 0
        result.append(target - used)
        used = target
    return result


def _between(amount, minima, maxima):
    available = [b-a for a,b in zip(minima,maxima,strict=True)]
    take = _spread(min(sum(available),max(0,amount-sum(minima))), available)
    return [a+x for a,x in zip(minima,take,strict=True)]


def _dimensions(parts):
    for p in parts:
        p['coverage'] = dict(intent_min={},multi_min=0)
        p.setdefault('mix',{})['scenes'] = {}
    counts = {s:[p['quotas']['scenes'].get(s,0) for p in parts] for s in SCENES}
    ordinary = [s for s in SCENES if s != _MEMORY]
    sizes = [sum(counts[s]) for s in ordinary]
    # Allocate the aggregate 55% floor to scenes before dividing into groups.
    multi = dict(zip(ordinary, _spread(_count(sum(sizes),55),sizes),strict=True))
    for scene, slots in counts.items():
        n = sum(slots)
        if not n:
            continue
        memory = scene == _MEMORY
        minimum = _count(n,20) if memory and n>=4 else multi.get(scene,0)
        per_scene = _spread(minimum,slots)
        intent = _spread(_count(n,40 if scene==_ACTION else 70),slots)
        # In text-only scenes all multi turns may need both intent and reply.
        # Reserve a few independent decisions solely from the remaining slots.
        # A new authorization, a tool label or a memory tag is never required.
        spare = [k-m for k,m in zip(slots,per_scene,strict=True)]
        omitted = _spread(min(_count(n,15),sum(spare)), spare)
        reply = _spread(min(_count(n,35),minimum),per_scene)
        for i,p in enumerate(parts):
            size, floor = slots[i], per_scene[i]
            if not size:
                continue
            if not memory:
                p['coverage']['multi_min'] += floor
                if intent[i]:
                    p['coverage']['intent_min'][scene] = intent[i]
            p['mix']['scenes'][scene] = {
                'multi':[floor,size],
                'reply':[0 if memory else reply[i],size-omitted[i]]}


def _chosen(indices, lengths, count):
    """Choose a length-prioritized prefix, spreading ties across the batch."""
    if not count:
        return []
    end = lengths[indices[count-1]]
    sure = [i for i in indices[:count] if lengths[i]!=end]
    tied = [i for i in indices if lengths[i]==end]
    picks = _spread(count-len(sure),[1]*len(tied))
    return sure + [i for i,yes in zip(tied,picks) if yes]


def _peaks(lengths, high_min, low_budget, mid_budget):
    # A short all-low dialogue is useful. Preserve a medium ceiling too,
    # then distribute high turns over longer sessions, never per worker.
    sessions = len(lengths)
    ranked = sorted(range(sessions), key=lengths.__getitem__, reverse=True)
    count = min(high_min,max(1,_count(sessions,76)),max(1,sessions-1))
    capacity = sum(lengths[i] for i in ranked[:count])
    while capacity<high_min:
        capacity += lengths[ranked[count]]
        count += 1
    peaks = ['中'] * sessions
    for i in _chosen(ranked,lengths,count):
        peaks[i] = '高'
    # Each remaining dialogue needs at least one medium turn or must be
    # entirely low. Reserve enough short low sessions to honor exact totals.
    rest = [i for i in reversed(ranked) if peaks[i]=='中']
    preferred = min(_count(sessions,8),sum(lengths[i]<=3 for i in rest),
                    max(0,len(rest)-int(mid_budget>0)))
    required = max(0,len(rest)-mid_budget)
    count = 0
    for i in rest[:max(required,preferred)]:
        if lengths[i]>low_budget:
            break
        low_budget -= lengths[i]
        count += 1
    for i in _chosen(rest,lengths,count):
        peaks[i] = '低'
    return peaks


def _difficulty(parts, exact=None):
    lengths = [n for p in parts for n in p['session_lengths']]
    total = sum(lengths)
    high_min = exact['高'] if exact else _count(total,33)
    high_goal = exact['高'] if exact else _count(total,40)
    low_goal = exact['低'] if exact else _count(total,26)
    peaks = _peaks(lengths,high_min,low_goal,exact['中'] if exact else total)
    h0 = [int(x=='高') for x in peaks]
    m0 = [int(x=='中') for x in peaks]
    l0 = [n if x=='低' else 0 for x,n in zip(peaks,lengths)]
    hcap = [n if h else 0 for n,h in zip(lengths,h0)]
    high = _between(high_goal,h0,hcap)
    low = _between(low_goal,l0,[n-h-m for n,h,m in zip(lengths,high,m0)])
    mid = [n-l-h for n,l,h in zip(lengths,low,high)]
    if exact:
        floors = {'低':low,'中':mid,'高':high}
        if any(sum(v)!=exact[k] for k,v in floors.items()):
            raise ValueError('会话难度规划与整批精确难度不一致')
    else:
        floors = {'低':_between(_count(total,20),l0,low),
                  '中':_between(_count(total,25),m0,mid),
                  '高':_between(high_min,h0,high)}
    start = 0
    for p in parts:
        stop = start+len(p['session_lengths'])
        span = slice(start,stop)
        p.setdefault('mix',{}).update(peaks=peaks[span],high_target=sum(high[span]))
        floor = {level:sum(values[span]) for level,values in floors.items()}
        if exact:
            p['quotas']['difficulty'] = floor
        else:
            spare = p['turns']-sum(floor.values())
            limits = {level:[v,v+spare] for level,v in floor.items()}
            limits['高'][1] = min(limits['高'][1],sum(hcap[span]))
            limits['中'][1] = min(limits['中'][1],p['turns']-sum(l0[span])-sum(h0[span]))
            p['quotas']['difficulty'] = limits
        start = stop


def assign_explicit(parts, levels):
    """Distribute an exhaustive exact difficulty inventory, including zero tiers."""
    if (not isinstance(levels,dict) or set(levels)-set(LEVELS)
            or any(type(v) is not int or v<0 for v in levels.values())
            or sum(levels.values())!=sum(p['turns'] for p in parts)):
        raise ValueError('整批精确难度数量必须为非负整数，合计等于总轮数')
    _difficulty(parts,{k:levels.get(k,0) for k in LEVELS})
    return parts


def assign(parts, quotas):
    """Only called for automatically planned, fully scoped commissions."""
    active = [p for p in parts if p.get('quality')=='integrated' and p.get('session_lengths')]
    if not active:
        return parts
    dims = (quotas or {}).get('dimensions',{})
    if not isinstance(dims,dict):
        return parts  # The common preflight reports malformed quota axes.
    if not set(dims)-{DIM['context_memory']}:
        _dimensions(active)
    if not (quotas or {}).get('difficulty') and not any(p['quotas'].get('difficulty') for p in active):
        # A forced tools-only path derives its level from actual request counts.
        # Avoid assigning incompatible session peaks to such commissions.
        def upper(label):
            value = dims.get(DIM[label],sum(p['turns'] for p in active))
            if type(value) is int:
                return value
            return value[1] if isinstance(value,list) and len(value)==2 and type(value[1]) is int else 0
        ordinary = sum(p['turns']-p['quotas']['scenes'].get(_MEMORY,0) for p in active)
        if upper('intent') + upper('reply') >= ordinary:
            _difficulty(active)
    return parts


def _interval(value,n):
    return (isinstance(value,list) and len(value)==2 and all(type(v) is int for v in value)
            and 0<=value[0]<=value[1]<=n)


def validate(part):
    """Reject incompatible frozen ranges before sending the first request."""
    if 'mix' not in part:
        return
    mix, q = part['mix'],part.get('quotas')
    if (not isinstance(mix,dict) or not mix or set(mix)-{'scenes','peaks','high_target'}
            or ('peaks' in mix)!=('high_target' in mix) or not isinstance(q,dict)
            or part.get('quality')!='integrated' or not part.get('session_lengths')):
        raise ValueError('mix 须在综合组指定场景区间或完整的会话难度计划')
    if 'scenes' in mix:
        bands, counts = mix['scenes'],q.get('scenes')
        if (not isinstance(bands,dict) or not isinstance(counts,dict) or not set(counts)<=set(SCENES)
                or any(type(v) is not int or v<0 for v in counts.values())
                or sum(counts.values())!=part['turns'] or set(bands)!={s for s,v in counts.items() if v}):
            raise ValueError('mix.scenes 须与本组非零精确场景配额一致')
        for s,band in bands.items():
            if (not isinstance(band,dict) or set(band)!={'multi','reply'} or
                    not all(_interval(v,counts[s]) for v in band.values())):
                raise ValueError(f'{s} 的多维和回复区间须为场景容量内的整数上下限')
            if s==_MEMORY and band['reply'][0]>band['multi'][1]:
                raise ValueError('记忆题有独立回复判据时也计入多维轮')
        cov = part.get('coverage',{})
        if isinstance(cov,dict) and type(cov.get('multi_min')) is int and (
                sum(b['multi'][1] for s,b in bands.items() if s!=_MEMORY)<cov['multi_min']):
            raise ValueError('场景多维上限无法满足本组非记忆多维下限')
    if 'peaks' in mix:
        peaks, target = mix['peaks'],mix['high_target']
        lengths = part['session_lengths']
        if (not isinstance(peaks,list) or len(peaks)!=len(lengths) or any(v not in LEVELS for v in peaks)
                or type(target) is not int or not peaks.count('高')<=target<=sum(
                    n for n,level in zip(lengths,peaks) if level=='高')):
            raise ValueError('mix.peaks 或 high_target 与会话数或可用轮数不符')
        n = part['turns']
        levels = q.get('difficulty',{})
        if not isinstance(levels,dict):
            raise ValueError('会话难度需要有效的难度配额')
        def bounds(level):
            v=levels.get(level,[0,n])
            pair=[v,v] if type(v) is int else v
            if not _interval(pair,n):
                raise ValueError('难度配额区间超出本组轮数')
            return pair
        lo,hi = bounds('低')
        mo,mi = bounds('中')
        ho,hmax = bounds('高')
        required_low = sum(k for k,v in zip(lengths,peaks) if v=='低')
        if not ho<=target<=hmax or max(lo,required_low,n-target-mi)>min(hi,n-target-max(mo,peaks.count('中'))):
            raise ValueError('会话最高档和高难目标与分组难度配额冲突')


def issues(part,cases,index):
    mix = part.get('mix')
    if not mix:
        return []
    from fast_checks import derived_tier
    errors = []
    hits = Counter()
    peaks = mix.get('peaks',[])
    for i,case in enumerate(cases):
        levels = []
        for t in case['turns']:
            scene = PARENT.get(t.get('task'))
            active = {d for d in DIM if t.get('points',{}).get(d)}
            hits[scene,'multi'] += int(len(active)>=2)
            hits[scene,'reply'] += int('reply' in active)
            if peaks:
                levels.append(derived_tier(t) or t.get('difficulty'))
        if i<len(peaks) and levels and all(x in LEVELS for x in levels):
            peak = max(levels,key=LEVELS.index)
            if peak!=peaks[i]:
                errors.append(f'第{index}组会话{i+1}最高档实际为{peak}，须为{peaks[i]}。按真实主考任务重设难度')
    for scene, bands in mix.get('scenes',{}).items():
        for key,label in (('multi','多维'),('reply','回复质量')):
            a,b = bands[key]
            v = hits[scene,key]
            if not a<=v<=b:
                errors.append(f'第{index}组{scene}的{label}实际 {v} 轮，需 {a} 至 {b} 轮。调整独立考点，不能只增删标签')
    return errors


def preview(parts):
    out = {}
    for p in parts:
        mix = p.get('mix',{})
        if 'peaks' in mix:
            out.setdefault('session_peaks',Counter()).update(mix['peaks'])
            out['high_target'] = out.get('high_target',0)+mix['high_target']
        for scene, bands in mix.get('scenes',{}).items():
            row = out.setdefault('scene_bands',{}).setdefault(scene,{})
            for key,(low,high) in bands.items():
                band = row.setdefault(key,[0,0])
                band[0] += low
                band[1] += high
    if 'session_peaks' in out:
        out['session_peaks'] = {k:out['session_peaks'][k] for k in LEVELS}
    return out


def _text_counts(n, bands, intent_min, memory):
    """A feasible scoring mix for text turns, with no invented tool target."""
    lo,hi = bands['multi']
    rmin,rmax = bands['reply']
    if memory:
        # Every reply-scored memory turn already has two dimensions. When the
        # reply ceiling binds, an independent goal may account for the rest.
        both = max(lo,rmin)
        if both>hi:
            return None
        replies = min(both,rmax)
        return {'记忆+回复':replies,'记忆+意图':both-replies,'仅记忆':n-both}
    # For ordinary text turns I + R = n + M, where M is their intersection.
    # Minimize overlap, then allow reply-only turns beyond the intent floor.
    both = max(lo,intent_min+rmin-n)
    replies = min(rmax,n+both-intent_min)
    if both>hi or replies<max(rmin,both):
        return None
    return {'意图+回复':both,'仅意图':n-replies,'仅回复':replies-both}


def _text_hint(part, batch_quotas):
    """Show an optional joint witness, never new quotas or scoring labels."""
    quotas = part.get('quotas',{})
    for q in (quotas,batch_quotas or {}):
        if set(q.get('dimensions',{}))-{DIM['context_memory']} or q.get('tools'):
            return ''
    bands = part['mix']['scenes']
    coverage = part.get('coverage',{})
    # A custom plan may require more overlaps than the sum of scene floors.
    # Do not suggest a local pattern that underfills the group requirement.
    if coverage.get('multi_min',0)>sum(b['multi'][0] for s,b in bands.items() if s!=_MEMORY):
        return ''
    tasks = {r['task'] for r in part.get('outline',[]) if r.get('task')}
    tasks.update(t for t,v in quotas.get('tasks',{}).items() if (v if type(v) is int else v[1]))
    skip = {_ACTION} | {PARENT[t] for t in tasks if t in
                        ('实时查询','看图识物','表演互动','交互控制')}
    hints = []
    for scene,b in bands.items():
        if scene in skip:
            continue
        n = quotas['scenes'][scene]
        intent = coverage.get('intent_min',{}).get(scene,0)
        counts = _text_counts(n,b,intent,scene==_MEMORY)
        if counts:
            hints.append(scene+'可用'+ '、'.join(f'{k}{v}轮' for k,v in counts.items() if v))
    if not hints:
        return ''
    return (' 若该场景只考文字任务，以下组合同时满足其意图、多维和回复区间，顺序可调。'
            + '。'.join(hints) + '。另有工具决策时按实际任务重算，勿为套用建议删减判据或授权检查。')


def guidance(part, batch_quotas=None):
    mix = part.get('mix',{})
    text = ''
    if 'scenes' in mix:
        text += (' part.mix.scenes 逐场景限制轮数区间。multi 指至少两个能分别判错的维度，含记忆题。'
                 'reply 只计有 points.reply 的轮次。每轮必写参考回复，独立考查交付时才写回复判据。'
                 '仅意图轮只考选择哪个目标、对象或范围。多维轮要能分别举出只错一个维度的反例。'
                 '记忆多维可另考受众或表达限制，不扩充工具或记忆权限。')
        text += _text_hint(part,batch_quotas)
    if 'peaks' in mix:
        text += (' part.mix.peaks 是各会话按顺序必须达到且不得超过的最高档。high_target 是本组高难参考轮数，'
                 '实际按主考依据及难度区间核验。')
    return text
