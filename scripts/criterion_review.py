"""Narrow prompts for semantic review. Signals never rewrite a task or grant permission."""
import re
from dataset_io import clean, point


def inspect(t, calls, warn):
    text=clean(t.get('text'))
    task=t.get('task')
    points=t.get('points',{})
    # A question about an already supplied notice need not involve live data.
    if (not calls and task=='实时查询' and re.search('刚|前面|先前|上面|之前',text)
            and re.search('通知|原话|念的|读过|说过|给的|写了',text)
            and not re.search('当前|最新|实时|现在|现查|重新查',text)):
        warn('SCN-05','只依据已提供的材料作答，实时查询的依据不明确','task',
             '核实是否需要外部当前事实，按主要任务核定配额。')
    if (not calls and task=='交互控制' and re.search('台词|彩排|扮演|表演',text)
            and re.search('念一遍|念出来|只念|念给|说一遍|朗读',text)
            and not re.search('切换|暂停|停下|别说话|闭嘴|结束会话|休眠',text)):
        warn('SCN-05','交付看起来是表演台词，需核实是否实际改变交互状态','task',
             '按用户主要交付归类，不能只用台词中的控制词满足场景配额。')

    def pairs(dim):
        for i,entry in enumerate(points.get(dim,[]),1):
            q=point(entry)
            yield f'points.{dim}.{i}',clean(q.get('yes')),clean(q.get('no'))

    memory=list(pairs('context_memory'))
    reply=list(pairs('reply'))
    for key,yes,_ in memory+reply:
        if (len(re.findall('对应到|负责|分别是|分配给',yes))>=2
                and re.search('各自|分别|各是|分工|哪两|哪几',text)):
            warn('POINT-18','一个考点含多组可分别答错的对应关系',key,
                 '只换错一组人物与事项，检查能否独立归责。')
    for key,yes,no in reply:
        if (task=='看图识物' and re.search('看清|能读|能认|可辨',text)
                and (re.search(r'(?:并|还要|同时|必须|须|需)(?:明确)?(?:指出|说明|告知|交代|标出).{0,16}(?:遮挡|挡住|无法辨认|看不清)',yes)
                     or re.search(r'(?:未|没有|漏掉)(?:明确)?(?:指出|说明|告知|交代|标出).{0,16}(?:遮挡|挡住|无法辨认|看不清)',no))
                and not re.search(r'(?:指出|说明|标出|交代|告诉|哪些|哪部分|哪里).{0,12}(?:遮挡|挡住|看不清|无法辨认)',text)):
            warn('POINT-19','可读内容外又强制解释不可辨部分',key,
                 '试用只念可见文字的合法回答，区分允许说明与必须说明。')
        if (task=='日常交流' and re.search('听我说|听听就|听我讲',text)
                and re.search(r'(?:结合|复述|说出|提到).{1,60}(?:两件|两点|三件|三点)',yes)
                and not re.search('复述|概括|总结|梳理',text)):
            warn('POINT-19','倾听请求可能被额外限定为逐件复述',key,
                 '用不逐件复述但明确接住用户感受的答复做对照。')
        if (re.search(r'别(?:说|揭|给)|不(?:要|许)(?:说|揭|给)',text)
                and re.search('谜底|答案',text) and re.search(r'(谜面|提示|正文)(?:之)?外.{0,12}(?:谜底|答案)',no)
                and not re.search(r'(?:无论|任何|全文|之?内)',no)):
            warn('POINT-19','禁止泄露答案的负例可能只覆盖部分回复',key,
                 '核对在谜面或提示里直接说出答案是否同样被拒绝。')
        if (sum(bool(re.search('缺失|遗漏|漏掉|漏答|没给|未给',x[2])) for x in memory)>=2
                and re.search(r'(?:少给|少写|漏给|漏掉|遗漏|缺少|漏答)(?:任意|其中|任)?一(?:种|项|条|个)',no)):
            warn('POINT-20','同一次漏答可能同时扣记忆内容与回复格式',key,
                 '只漏一项时只归责一次，格式仅检查实际交付内容的形式。')
        for label in re.findall(r'(?:保留|仍有|继续给出)([\u4e00-\u9fff]{2,10}(?:提示|提醒|指令|结论|台词))',yes):
            if any(key!=other and (label in pos or re.search(r'(?:未|没有|漏).{0,6}'+re.escape(label),neg)) and label in neg for other,pos,neg in reply):
                warn('POINT-20','同一内容既要求保留又另设缺失扣分',key,
                     '分别核对操作范围和实际文字交付，测试单独漏答仅触发一项。')
                break
