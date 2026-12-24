"""Human-readable, versioned companion files. No new fields in the platform payload."""
from pathlib import Path
from html import escape
import json
from shutil import copyfile

from dataset_insights import insights
from dataset_io import point, read_json, save, sha
from identity_memory import write_preload


def ratio(a, b):
    return f'{a}/{b} ({100*a/b:.1f}%)' if type(b) is int and b>0 else '不适用'


def published_reviews(state):
    """Attach public clause references and closed decision IDs, never free-form rulings."""
    from qa_contract import clauses, targets, uncovered_clauses
    from review_state import flatten
    rows=flatten(state['doc'])
    actions={'author':'保留原题','reviewer':'按质检意见修订','custom':'按指定要求修订',
             'regenerate':'重新出题','supply':'补充材料'}
    result={}
    for key,review in state['review'].items():
        view={'clauses':clauses(rows[key]['text'])}
        blind=state['seals'][key]['value']
        required=targets(view,blind)
        entry=dict(review)
        entry['requirements']={ref:dict(quote=item['quote'],kind=item['kind'],
                                         checks=review['coverage'][ref]['checks'])
                               for ref,item in required.items()}
        entry['unverified_clauses']=[c for c,_ in uncovered_clauses(view,blind)]
        entry['background_clauses']=[c for c,v in blind['requirements'].items()
                                     if not v and c not in entry['unverified_clauses']]
        decision=state['decisions'].get(key,{})
        if decision.get('action') in actions:
            entry['decision_summary']=dict(scope=key,conclusion=actions[decision['action']],
                issues=decision['issues'],version=decision['version'],note='已复检，裁决原文仅存本地')
        result[key]=entry
    return result


def measures(doc, detail, reviews):
    reviews = {k:r for k,r in (reviews or {}).items() if isinstance(r,dict)}
    data = detail['turns']
    m = dict(detail['metrics'])
    trace = detail['memory']['trace']
    gaps = [x for x in trace if x.get('kind') == 'long_read']
    short_reads = [x for x in trace if x.get('kind') == 'short_read']
    pre = detail['memory']['preload']
    observed = [r for k,r in reviews.items() if k in data and r.get('basis')]
    reqs = [v for r in observed for v in r.get('coverage',{}).values()]
    reviewed = {k for k in data if reviews.get(k,{}).get('basis')}
    core = [k for k,t in data.items() for p in t['points'].get('reply',[]) if point(p).get('critical')]
    count = sum(bool(t.get('evidence')) for t in data.values())
    atoms = [(k, f'{d}.{j}') for k,t in data.items() for d,items in t['points'].items()
             for j in range(1,len(items)+1)]
    notes = [reviews.get(k,{}).get('observations',{}).get(ref,{}) for k,ref in atoms]
    checked = [n for n in notes if n.get('source') and not n.get('missing')
               and 'duplicate_of' in n and type(n.get('observable')) is bool]
    gaps_in_text=sum(len(r.get('unverified_clauses',[])) for r in observed)
    links = [(k,ref) for k in reviewed for row in reviews[k].get('coverage',{}).values()
             for ref in row.get('checks',[])]
    direct = set(links)
    invalid = {i.get('session','')+'/'+i.get('turn','') for i in detail['memory'].get('issues',[])
               if i.get('level')=='error'}
    reads = [e for e in trace if e.get('kind') in ('long_read','short_read','long_update','isolation')]
    def bindings(node):
        if isinstance(node,dict):
            for key,value in node.items():
                if key=='$tool_state':
                    yield value
                else:
                    yield from bindings(value)
        elif isinstance(node,list):
            for value in node:
                yield from bindings(value)
    dynamic = list(bindings([t['tool_policy'] for t in data.values()]))
    m.update({'原子考点独立性已复核':ratio(len(checked),len(atoms)) if reviews else '未核实',
              '原子考点有可观察依据':ratio(sum(n['observable'] for n in checked),len(atoms)) if reviews else '未核实',
              '直接关联盲审要求的考点':ratio(len(set(atoms)&direct),len(atoms)) if reviews else '未核实',
              '复核标记的重复项':sum(bool(n['duplicate_of']) for n in checked) if reviews else '未核实',
              '动态工具状态引用已指定来源轮':ratio(sum(isinstance(v,dict) and type(v.get('turn')) is int for v in dynamic),len(dynamic)),
              '记忆回查及更新来源校验通过':ratio(sum(e['turn'] not in invalid and bool(e['source']) for e in reads),len(reads)),
              '已确认预置环境回执':detail['memory']['confirmed'] if pre else '不适用'})
    m.update({'题量满足率':ratio(len(data),doc['batch'].get('turns')),
              '题面证据说明齐备轮次':ratio(count,len(data)),
              '长期回查间隔合规':ratio(sum(x['required'] is not None and x['gap'] is not None and
                                   x['gap']>=x['required'] for x in gaps),len(gaps)),
              '短期回查窗口合规':ratio(sum(x['required'] is not None and x['gap'] is not None and
                                   0<x['gap']<=x['required'] and x['turn'] not in invalid
                                   for x in short_reads),len(short_reads)),
              '预置记忆关联':ratio(sum(bool(x['turns']) for x in pre),len(pre)),
              '独立质检有依据轮次':ratio(len(reviewed),len(data)) if reviews else '无独立质检记录',
              '盲审需求已匹配':ratio(sum(x.get('status')=='covered' for x in reqs),len(reqs)+gaps_in_text) if reviews else '未核实',
              '待核对原话段':gaps_in_text if observed and all('unverified_clauses' in r for r in observed) else '未核实',
              '未直接关联盲审要求的考点':len(set(atoms)-direct) if reviews else '未核实',
              '缺少设计材料的考点':sum(bool(n.get('missing')) for n in notes) if reviews else '未核实',
              '含核心项的复核进度':ratio(sum(k in reviewed for k in core),len(core)) if reviews else '未核实'})
    return m


def report_html(metrics, details, audit, *, platform_checked=True):
    def fmt(x):
        return escape(str(x), quote=True)
    def table(entries):
        return '<table>'+''.join('<tr><th>'+fmt(k)+'</th><td>'+fmt(v)+'</td></tr>' for k,v in entries)+'</table>'
    text = ['<!doctype html><html lang="zh"><meta charset="utf-8"><title>题库质检报告</title>',
            '<style>body{max-width:980px;margin:3em auto;color:#153e31;font:16px/1.6 system-ui;padding:0 1em}'
            'table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:.45em;overflow-wrap:anywhere}'
            'th{background:#10523d;color:white;width:35%}tr:nth-child(odd){background:#edf8f0}'
            'details{border-bottom:1px solid #c6dece;padding:.6em}summary{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style>',
            '<h1>题库质检报告</h1><p>'+('主表和导入包已经离线对账。' if platform_checked else
            '本包仅完成题库质检，未做平台离线预检，不能直接导入平台。')+'覆盖数统计题目设计，未运行被测 Agent。'
            '复核进度反映记录完整度。未标注的样本无法据此估算漏报率或误报率。</p>',
            table(metrics.items()),'<h2>设计覆盖</h2>']
    for k,axis in details['coverage']['axes'].items():
        text.extend(['<details><summary>'+fmt(k)+'</summary>',table(axis.items()),'</details>'])
    text.append('<h2>已记录的问题与复核</h2>')
    for i in audit['issues']:
        text.append('<p>'+fmt(' '.join(str(i.get(f,'')) for f in ('session','turn','code','reason','decision')))+'</p>')
    text.append('<h2>逐题规则与证据</h2>')
    for key,t in details['turns'].items():
        text.append('<details><summary>'+fmt(key+' · '+t['speaker']+' · '+t['text'])+'</summary><pre>'+
                    fmt(json.dumps(t,ensure_ascii=False,indent=2))+'</pre></details>')
    return ''.join(text)+'</html>'


def companion(stage, doc, packages, mapping, *, review=None, revisions=None, plan=None):
    platform_checked = bool(packages)
    if bool(mapping) != platform_checked:
        raise ValueError('平台导入文件与映射必须同时提供')
    directory = Path(stage)/'交付'
    reports = directory/'04_质量报告'
    source = directory/'05_配套底稿'
    for d in (reports,source):
        d.mkdir(parents=True)
    copyfile(stage/'dataset.xlsx',directory/'01_评测数据集.xlsx')
    for index,item in enumerate(packages,1):
        suffix = f'_{index:03}' if len(packages)>1 else ''
        copyfile(stage/'platform'/item['file'],directory/f'02_平台导入数据集{suffix}.json')
    write_preload(doc,directory/'03_预置记忆')
    audit = read_json(stage/'report.json')
    detail = insights(doc,audit['issues'])
    review = review or {}
    metrics = measures(doc,detail,review)
    metrics['平台离线预检'] = '已对账' if platform_checked else '未做平台离线预检'
    save(reports/'功能覆盖报告.json',detail['coverage'])
    save(reports/'质量指标.json',metrics)
    save(reports/'问题修订记录.json',dict(issues=audit['issues'],changes=audit['changes'],
                                    revisions=revisions or [],review=review))
    copyfile(stage/'draft.json',source/'draft.json')
    from completion_contract import effective
    goals = {c['sample_id']:effective(c, doc['batch']) for c in doc['cases']}
    by_turn = {m['session']+'/'+m['turn']:m for m in mapping}
    if platform_checked and (len(by_turn)!=len(mapping) or set(by_turn)!=set(detail['turns'])):
        raise ValueError('平台题号映射不完整，不能生成交付附件')
    speakers = {}
    trace = {}
    for event in detail['memory']['trace']:
        trace.setdefault(event['turn'],[]).append(event)
    for key,t in detail['turns'].items():
        t['effective_completion'] = goals[key.split('/')[0]]
        t['mapping'] = by_turn[key]['links'] if platform_checked else []
        t['review'] = review.get(key)
        r = t['review'] or {}
        t['requirements_by_check'] = {
            f'{d}.{j}':[target for target,item in r.get('coverage',{}).items()
                         if f'{d}.{j}' in item.get('checks',[])]
            for d,items in t['points'].items() for j in range(1,len(items)+1)}
        t['memory_trace'] = trace.get(key,[])
        speakers[key] = dict(speaker=t['speaker'])
        if platform_checked:
            speakers[key].update(package=by_turn[key]['package'],case_in_package=by_turn[key]['case_in_package'])
    (reports/'题库质检报告.html').write_text(
        report_html(metrics,detail,audit,platform_checked=platform_checked),encoding='utf-8')
    save(source/'rule_dictionary.json',detail['turns'])
    actors=detail['memory']['speakers']
    save(source/'speaker_map.json',dict(turns=speakers,actors=actors,
         requires_identity_binding=any(actor!='A' for actor in actors),
         note='须按身份映射到独立的合成账号。平台 v3 的文本字段不携带说话人身份。执行前核实账号隔离与记忆准备。'))
    save(source/'coverage_plan.json',dict(targets=doc['batch'].get('coverage_targets',{}),
         quotas=doc['batch'].get('quotas',{}),groups=plan or [],axes=detail['coverage']['axes']))
    save(source/'manifest.json',dict(schema=doc['batch'].get('schema'),revision=doc['batch'].get('revision'),
         turns=len(detail['turns']),sessions=len(doc['cases']),preload_sha256=detail['memory']['sha256'],
         checks=('题库设计与离线导入，未核实运行环境及线上评分' if platform_checked else '仅题库质检，未做平台离线预检'),
         files={p.relative_to(directory).as_posix():sha(p) for p in sorted(directory.rglob('*')) if p.is_file()}))
