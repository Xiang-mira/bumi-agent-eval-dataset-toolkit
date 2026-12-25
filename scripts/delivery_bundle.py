"""Human-readable, versioned companion files. No new fields in the platform payload."""
from pathlib import Path
from html import escape
import json
from hashlib import sha256
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from dataset_insights import insights
from dataset_io import point, read_json, save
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


def report_html(metrics, details, audit, review, *, platform_checked):
    def fmt(x):
        return escape(str(x), quote=True)
    def table(headings, rows):
        head = ''.join('<th>'+fmt(h)+'</th>' for h in headings)
        body = ''.join('<tr>'+''.join('<td>'+fmt(x)+'</td>' for x in row)+'</tr>' for row in rows)
        return '<table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table>'

    note = ('已完成平台离线导入与对账。' if platform_checked else
            '未做平台离线预检。需要导入时，请在检测器另行导出平台包。')
    text = ['<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
            '<title>题库质检摘要</title><style>body{max-width:820px;margin:2em auto;padding:0 1em;color:#143c30;font:16px/1.6 system-ui}'
            'h2{font-size:1.15rem;margin-top:2em}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.45em .75em;overflow-wrap:anywhere}'
            'th{background:#10523d;color:white}tbody tr:nth-child(odd),aside{background:#edf8f0}aside{padding:1em;border-radius:8px}'
            'summary{cursor:pointer;padding:.6em 0}details{border-bottom:1px solid #c6dece}</style><body>',
            '<h1>题库质检摘要</h1><aside>',
            fmt(f"{metrics['会话']} 个会话 · {metrics['题量']} 轮 · {metrics['原子考点']} 个考点"),
            '</aside><p>'+note+'统计对应导出时的题稿和审核规则。用新版规则重查时，结果可能变化。未运行被测 Agent。</p>']
    names = ('阻断问题','未确认风险','独立质检有依据轮次','盲审需求已匹配','待核对原话段',
             '缺少设计材料的考点','指定功能覆盖','短期回查窗口合规','长期回查间隔合规','已确认预置环境回执')
    text.append(table(['检查项','结果'],[(k,metrics[k]) for k in names
                                      if metrics.get(k) not in (None,'未指定','不适用','未核实')]))
    text.append('<h2>覆盖分布</h2><p>同一轮可以考查多个维度或功能。</p>')
    for name, axis in details['coverage']['axes'].items():
        if axis:
            text.extend(['<details><summary>'+fmt(name)+'</summary>',table(['项目','轮数'],axis.items()),'</details>'])
    decisions = [r['decision_summary'] for r in review.values() if r.get('decision_summary')]
    if decisions:
        text.extend(['<h2>已复检的人工裁决</h2>',table(['题号','结论','裁决版本'],
                     [(x['scope'],x['conclusion'],x['version']) for x in decisions])])
    if audit['issues']:
        text.extend(['<details><summary>查看本版检查记录（'+str(len(audit['issues']))+' 条）</summary>',
                     table(['题号','规则','提示'],[(i.get('session','')+'/'+i.get('turn',''),i.get('code',''),i.get('reason',''))
                                                for i in audit['issues']]),'</details>'])
    return ''.join(text)+'</body></html>'


def companion(stage, doc, packages, mapping, *, review=None):
    """Write public attachments once. The CLI keeps its separate internal audit files."""
    stage = Path(stage)
    audit = read_json(stage/'report.json')
    detail = insights(doc, audit['issues'])
    by_turn = {m['session']+'/'+m['turn']:m for m in mapping}
    if bool(mapping) != bool(packages) or (packages and
            (len(by_turn) != len(mapping) or set(by_turn) != set(detail['turns']))):
        raise ValueError('平台导入文件与题号映射不完整')
    html = report_html(measures(doc,detail,review),detail,audit,review or {},platform_checked=bool(packages))
    (stage/'质检摘要.html').write_text(html,encoding='utf-8')
    files = ['dataset.xlsx','draft.json','质检摘要.html']
    prep = stage/'准备材料'
    if write_preload(doc,prep):
        files += ['准备材料/预置记忆.xlsx','准备材料/memory_preload.json']
    actors = detail['memory']['speakers']
    if any(actor!='A' for actor in actors):
        prep.mkdir(exist_ok=True)
        speakers = {k:dict(speaker=t['speaker']) for k,t in detail['turns'].items()}
        for k,m in by_turn.items():
            speakers[k].update(package=m['package'],case_in_package=m['case_in_package'])
        save(prep/'说话人映射.json',dict(turns=speakers,actors=actors,requires_identity_binding=True,
             note='执行前请按会话和轮次绑定独立的合成账号。平台 v3 文本不携带说话人身份。'))
        files.append('准备材料/说话人映射.json')
    return files


def _archive(files):
    data = BytesIO()
    with ZipFile(data, 'w', ZIP_DEFLATED) as archive:
        for name, raw in files:
            archive.writestr(name, raw)
    return data.getvalue()


def work_archive(stage, doc, review):
    """A re-openable, checksummed pair with a readable summary. No execution logs."""
    from dataset_io import make_grid, public_row, read_grid
    stage = Path(stage)
    if ('quality_pending' in doc or read_json(stage/'draft.json') != doc or
            [public_row(r) for _,r in read_grid(stage/'dataset.xlsx')] != [public_row(r) for _,r in make_grid(doc)]):
        raise ValueError('正式主表与核准底稿不一致')
    names = companion(stage, doc, [], [], review=review)
    files = [(name,(stage/name).read_bytes()) for name in names]
    manifest = dict(turns=sum(len(c['turns']) for c in doc['cases']),sessions=len(doc['cases']),
                    checks='仅题库质检，未做平台离线预检',packages=[],
                    files={name:sha256(raw).hexdigest() for name,raw in files})
    files.append(('manifest.json', json.dumps(manifest,ensure_ascii=False,indent=2).encode()))
    return _archive(files)


def platform_archive(stage):
    """Only bytes that passed the pinned platform verifier may enter this ZIP."""
    stage = Path(stage)
    manifest = read_json(stage/'manifest.json')
    packages = manifest['packages']
    names = [f'agent-{n:03}.json' for n in range(1,len(packages)+1)]
    folder = stage/'platform'
    if (not names or [p['file'] for p in packages] != names or
            {path.name for path in folder.iterdir()} != set(names)):
        raise ValueError('平台分包缺失、重复或编号不连续')
    def checked():
        seen, total = set(), 0
        version = packages[0]['version']
        for name, item in zip(names,packages):
            raw = (folder/name).read_bytes()
            if sha256(raw).hexdigest()!=item['sha256']:
                raise ValueError(name+' 与离线核验内容不符')
            payload = json.loads(raw)
            cases = payload['cases']
            count = sum(len(c['turns']) for c in cases)
            if (set(payload)!={'schemaVersion','cases'} or payload['schemaVersion']!=version or version!=item['version']
                    or not cases or len(cases)!=item['cases'] or count!=item['turns']):
                raise ValueError(name+' 的格式或题量与核验结果不符')
            for case in cases:
                if case['sample_id'] in seen:
                    raise ValueError('分包中存在重复会话')
                seen.add(case['sample_id'])
            total += count
            yield name,raw
        if len(seen)!=manifest['sessions'] or total!=manifest['rows']:
            raise ValueError('平台分包的会话或轮数合计与核验结果不符')
    return _archive(checked())
