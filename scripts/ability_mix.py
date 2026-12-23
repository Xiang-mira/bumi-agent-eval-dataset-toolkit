"""Plan and recheck scoring diversity and dialogue peaks for integrated briefs.

Coverage floors count distinct turns. The scene bands are per group, with
inclusive bounds on 'multi' (two or more dimensions) and 'reply' turns.
'peaks' specifies the maximum attained difficulty in each complete session.
'high_target' is guidance within the frozen hard difficulty intervals.
"""
from collections import Counter

from dataset_io import DIM, LEVELS, PARENT, SCENES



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


def _difficulty(parts, exact):
    """Only explicitly commissioned difficulty totals are binding."""
    lengths = [n for p in parts for n in p['session_lengths']]
    peaks = _peaks(lengths,exact['高'],exact['低'],exact['中'])
    h0 = [int(x=='高') for x in peaks]
    m0 = [int(x=='中') for x in peaks]
    l0 = [n if x=='低' else 0 for x,n in zip(peaks,lengths)]
    hcap = [n if h else 0 for n,h in zip(lengths,h0)]
    high = _between(exact['高'],h0,hcap)
    low = _between(exact['低'],l0,[n-h-m for n,h,m in zip(lengths,high,m0)])
    mid = [n-l-h for n,l,h in zip(lengths,low,high)]
    floors = {'低':low,'中':mid,'高':high}
    if any(sum(v)!=exact[k] for k,v in floors.items()):
        raise ValueError('会话难度规划与整批精确难度不一致')
    start = 0
    for p in parts:
        stop = start+len(p['session_lengths'])
        span = slice(start,stop)
        p.setdefault('mix',{}).update(peaks=peaks[span],high_target=sum(high[span]))
        p['quotas']['difficulty'] = {level:sum(values[span]) for level,values in floors.items()}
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
    """Provide variety hints without inventing quotas, tool access or memory permission."""
    if not (quotas or {}).get('difficulty'):
        sizes = [p['turns'] for p in parts]
        for part, goal in zip(parts, _spread(_count(sum(sizes),40), sizes)):
            if part.get('quality')=='integrated' and not part['quotas'].get('difficulty'):
                part['challenge_hint'] = goal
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
        cov = part.get('coverage',{})
        if isinstance(cov,dict) and type(cov.get('multi_min')) is int and (
                sum(b['multi'][1] for b in bands.values())<cov['multi_min']):
            raise ValueError('场景多维上限无法满足本组多维下限')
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


def guidance(part, batch_quotas=None):
    mix = part.get('mix',{})
    text = (' 低、中、高按真实任务的认知和执行复杂度定档。challenge_hint 仅供设计取材，'
            '综合题可参考低中高26%、34%、40%，未明示配额时不强制比例或维度交叠。')
    if 'scenes' in mix:
        text += (' part.mix.scenes 逐场景限制轮数区间。multi 指至少两个能分别判错的维度，含记忆题。'
                 'reply 只计有 points.reply 的轮次。每轮必写参考回复，独立考查交付时才写回复判据。'
                 '多维轮要能分别举出只错一个维度的反例，不扩充工具或记忆权限。')
    if 'peaks' in mix:
        text += (' part.mix.peaks 是各会话按顺序必须达到且不得超过的最高档。high_target 是本组高难参考轮数，'
                 '实际按主考依据及难度区间核验。')
    return text
