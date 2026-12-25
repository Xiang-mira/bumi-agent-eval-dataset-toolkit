"""只在整批离线校验和回读对账均通过后交付。"""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import tempfile
import hashlib
import json
import shutil
from dataset_io import (read_json, read_grid, make_grid, save, sha, clean, point,
                        CTX, PARENT, ORDER, iter_turns, HEAD)
from check_dependencies import policy
from review_report import coverage
from review_state import blockers
from verify_export import verify_file
from completion_contract import effective, scoring_cases


def _canonical(obj):
    # bool 和 int 在 Python 中可能相等，在 JSON 契约中含义不同。
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _digest(obj):
    return hashlib.sha256(_canonical(obj).encode('utf-8')).hexdigest()


def _project_turn(t, n, row):
    x = {k: deepcopy(t[k]) for k in ('rules', 'branches', 'tool_score_groups', 'tool_semantics') if k in t}
    x.update(text=t['text'], scenario=PARENT[t['task']]+' / '+t['task'],
             tool_policy=deepcopy(policy(t)), checks=[])
    links = []
    pts = t['points']
    if set(pts) - set(ORDER):
        raise ValueError('有无法映射的考点维度')
    groups = x.get('tool_score_groups', [])
    for g in groups:
        src = g['source']
        if (src['row'] != row or type(src['number']) is not int
                or not 1 <= src['number'] <= len(pts.get('tools', []))):
            raise ValueError(f"工具组 {g.get('id')} 的来源行或条款号不符，主表第 {row} 行")
    for d in ORDER:
        for j, item in enumerate(pts.get(d, []), 1):
            p = point(item)
            if not all(isinstance(p.get(k), str) and clean(p[k]) for k in ('yes', 'no')):
                raise ValueError(f'{d} 第 {j} 条缺少正向或负向判据')
            link = dict(dimension=d, number=j, yes=p['yes'], no=p['no'])
            if d == 'tools':
                # 无分组时，平台按整轮策略判工具，不把文字复制成语义考点。
                if set(p) != {'yes', 'no'}:
                    raise ValueError(f'工具第 {j} 条含无法映射的附加字段')
                ids = [g['id'] for g in groups if g['source']['number'] == j]
                if groups and not ids:
                    raise ValueError(f'工具第 {j} 条在已声明的工具组里没有对应来源')
                link.update(groups=ids, policy=f'auto_tools_{n}', mode=x['tool_policy']['mode'],
                            scope='tool_score_groups' if ids else 'turn_policy')
            else:
                check = {k: deepcopy(v) for k, v in p.items() if k not in ('yes', 'no','category','core_reason')}
                check.setdefault('id', f't{n}_{d}_{j}')
                check.setdefault('critical', False)
                check.update(dimension=d, requirement=clean(p['yes'])+' 错误表现包括'+clean(p['no']))
                if d == 'context_memory':
                    check.setdefault('contextScope', 'memory' if t.get('context') == CTX[1] else 'session')
                x['checks'].append(check)
                link['id'] = check['id']
            links.append(link)
    return x, links


def project(doc, *, historical=False):
    if any(t.get('memory') for _,_,t in iter_turns(doc)):
        from identity_memory import memory_report
        for issue in memory_report(doc)['issues']:
            if issue['code'] in ('MEM-03','MEM-19','MEM-49'):
                raise ValueError(issue['code']+' '+issue['reason'])
    cases, mapping = [], []
    sources = scoring_cases(doc, historical=historical)
    for i, (original, c) in enumerate(zip(doc['cases'], sources, strict=True), 1):
        case = {k: deepcopy(v) for k, v in c.items() if k not in ('turns', 'completion_review')}
        if 'completion' in c:
            case['completion'] = effective(c, doc['batch'])
        case['turns'] = []
        for n, t in enumerate(c['turns'], 1):
            sid, tid = c.get('sample_id', f'第 {i} 例'), f'T{n:02}'
            row = len(mapping)+2
            try:
                x, links = _project_turn(t, n, row)
            except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                raise ValueError(f'{sid}/{tid} 本轮无法映射到平台，{exc}') from exc
            mapping.append(dict(session=sid, turn=tid, row=row, links=links,
                                sources=t.get('sources', []), evidence=t.get('evidence', ''),
                                turn_sha256=_digest(original['turns'][n-1]), projected_sha256=_digest(x)))
            case['turns'].append(x)
        cases.append(case)
    return cases, mapping


def _check_projection(doc, cases, mapping):
    """从原始建集稿核对每个独立考点。前后端接受合法 JSON 无法证明题意未变。"""
    if len(cases) != len(doc['cases']):
        raise ValueError('会话数和建集稿不一致')
    seen = set()
    cursor = 0
    for raw, source, case in zip(doc['cases'], scoring_cases(doc), cases, strict=True):
        sid = source['sample_id']
        if sid in seen:
            raise ValueError(f'{sid} 用例编号重复')
        seen.add(sid)
        original = {k: v for k, v in source.items() if k not in ('turns', 'completion_review')}
        if 'completion' in source:
            original['completion'] = effective(source, doc['batch'])
        if (_canonical(original) != _canonical({k: v for k, v in case.items() if k != 'turns'})
                or len(source['turns']) != len(case['turns'])):
            raise ValueError(f'{sid} 目标、完成条件、会话属性或轮数与建集稿不一致')
        for n, (t, x) in enumerate(zip(source['turns'], case['turns']), 1):
            tid = f'T{n:02}'
            loc = f'{sid}/{tid}'
            if cursor >= len(mapping):
                raise ValueError(f'{loc} 缺少考点对照记录')
            m = mapping[cursor]
            if (m['session'], m['turn'], m['row'], m['turn_sha256']) != (sid, tid, cursor+2, _digest(raw['turns'][n-1])):
                raise ValueError(f'{loc} 来源或行号不符')
            cursor += 1
            if (x.get('text') != t['text'] or x.get('scenario') != PARENT[t['task']]+' / '+t['task']
                    or _canonical(policy(t)) != _canonical(x.get('tool_policy'))):
                raise ValueError(f'{loc} 原话、场景或工具策略有差异')
            for k in ('rules', 'branches', 'tool_semantics', 'tool_score_groups'):
                if (k in t) != (k in x) or _canonical(t.get(k)) != _canonical(x.get(k)):
                    raise ValueError(f'{loc} {k} 与建集稿不一致')
            checks = {p['id']: p for p in x['checks']}
            links = {(l['dimension'], l['number']): l for l in m['links']}
            if len(links) != len(m['links']) or len(checks) != len(x['checks']):
                raise ValueError(f'{loc} 平台考点或映射编号重复')
            for d, items in t['points'].items():
                for j, item in enumerate(items, 1):
                    p = point(item)
                    link = links.pop((d, j), None)
                    error = f'{loc} {d} 第 {j} 条'
                    if not link or (link['yes'], link['no']) != (p['yes'], p['no']):
                        raise ValueError(error+' 正负判据映射不符')
                    if d == 'tools':
                        ids = [g['id'] for g in x.get('tool_score_groups', [])
                               if g['source'] == {'row': m['row'], 'number': j}]
                        if (ids != link['groups'] or link['policy'] != f'auto_tools_{n}'
                                or link['mode'] != x['tool_policy']['mode']
                                or link['scope'] != ('tool_score_groups' if ids else 'turn_policy')):
                            raise ValueError(error+' 工具组或策略关联错误')
                        continue
                    pid = p.get('id', f't{n}_{d}_{j}')
                    target = checks.pop(pid, {})
                    if (link['id'] != pid or target.get('dimension') != d
                            or target.get('requirement') != clean(p['yes'])+' 错误表现包括'+clean(p['no'])):
                        raise ValueError(error+' 正负判据未完整映射至同一考点')
                    if target.get('critical') is not p.get('critical', False):
                        raise ValueError(error+' 考点属性映射错误')
                    for k in ('condition', 'evidence', 'prefixOnly'):
                        if (k in p) != (k in target) or _canonical(p.get(k)) != _canonical(target.get(k)):
                            raise ValueError(error+f' {k} 映射错误')
                    if d == 'context_memory':
                        scope = p.get('contextScope', 'memory' if t.get('context') == CTX[1] else 'session')
                        if target.get('contextScope') != scope:
                            raise ValueError(error+' 记忆范围映射错误')
            if links or checks or m['projected_sha256'] != _digest(x):
                raise ValueError(f'{loc} 存在额外考点或输出投影已变化')
    if len(mapping) != cursor:
        raise ValueError('映射清单含未匹配的轮次')


def _edges(doc):
    seen = {}
    for c, n, t in iter_turns(doc):
        sid = c['sample_id']
        target = f'{sid}/T{n:02}'
        for ref in t.get('sources', []):
            if ref not in seen:
                raise ValueError(f'{target} 无法关联在前的来源轮 {ref}')
            if seen[ref] != sid:
                yield seen[ref], sid
        seen[target] = sid


def chunks(cases, doc):
    # 优先保留连续会话区间。区间本身超限时再退到实际相连的依赖组。
    index = {c['sample_id']: i for i, c in enumerate(cases)}
    ends = list(range(len(cases)))
    for src, dst in _edges(doc):
        ends[index[src]] = max(ends[index[src]], index[dst])
    spans = []
    start = stop = 0
    for i, end in enumerate(ends):
        stop = max(end, stop)
        if i == stop:
            spans.append(cases[start:i+1])
            start = i+1
    return spans


def _components(span, doc):
    parent = {c['sample_id']: c['sample_id'] for c in span}

    def root(k):
        while k != parent[k]:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for src, dst in _edges(doc):
        if dst in parent:
            parent[root(dst)] = root(src)
    groups = {}
    for c in span:
        groups.setdefault(root(c['sample_id']), []).append(c)
    return list(groups.values())


def emit(doc, to, repo, verifier=verify_file):
    cases, mapping = project(doc)
    _check_projection(doc, cases, mapping)
    version = 'bumi-agent-dataset-'+doc['batch']['schema']
    packages = []
    index = {c['sample_id']: i for i, c in enumerate(cases)}
    positions = {}

    def write(groups, contiguous=True):
        pack = [c for group in groups for c in group]
        if not pack:
            raise ValueError('没有可导出的完整会话')
        if not contiguous:
            pack.sort(key=lambda c: index[c['sample_id']])
        file = to/f'agent-{len(packages)+1:03}.json'
        try:
            if len(pack) > 2000:
                raise ValueError('SIZE_LIMIT: 用例数超限')
            save(file, dict(schemaVersion=version, cases=pack), True)
            result = verifier(file, repo, doc['batch']['revision'])
        except ValueError as exc:
            if not str(exc).startswith('SIZE_LIMIT:'):
                raise ValueError(f'{file.name} 预检失败，{exc}') from exc
            if len(groups) == 1 and contiguous:
                groups = _components(pack, doc)
                contiguous = False
            if len(groups) < 2:
                raise ValueError(f'{pack[0]["sample_id"]} 所在依赖组不能再拆分，{exc}') from exc
            mid = len(groups)//2
            write(groups[:mid], contiguous)
            write(groups[mid:], contiguous)
            return
        if (result['version'] != version or result['cases'] != len(pack) or
                result['turns'] != sum(len(c['turns']) for c in pack) or result['sha256'] != sha(file)):
            raise ValueError(f'{file.name} 前后端回读与本批记录不一致')
        for i, case in enumerate(pack, 1):
            positions[case['sample_id']] = (file.name, i)
        packages.append(dict(file=file.name, **result))

    write(chunks(cases, doc))
    actual = {}
    for pkg in packages:
        file = to/pkg['file']
        pack = read_json(file)
        if pkg['sha256'] != sha(file) or pack['schemaVersion'] != version:
            raise ValueError(f'{file.name} 在回读前发生变化')
        for i, case in enumerate(pack['cases'], 1):
            sid = case['sample_id']
            if sid in actual or positions.get(sid) != (file.name, i):
                raise ValueError(f'{sid} 分包后有重复或顺序变化')
            actual[sid] = case
    if set(actual) != set(index):
        raise ValueError('分包后用例清单有缺失或新增')
    restored = [actual[sid] for sid in index]
    _check_projection(doc, restored, mapping)
    if _canonical(restored) != _canonical(cases):
        raise ValueError('回读时发现用例或字段类型有变化')
    for m in mapping:
        m['package'], m['case_in_package'] = positions[m['session']]
    return packages, mapping


def _verify_parameters(doc,tool_contract,*,publishing=False):
    from production import extra_checks
    from check_dependencies import tool_group_checks
    from check_structure import structure
    problems=[]
    # A paired sheet, the inspector and CLI can enter preflight independently.
    # Validate rubric text before projection loses special rules and tool negatives.
    structure(make_grid(doc), problems)
    for issue in problems:
        if issue['level'] == 'error' and issue['code'] in {
                'POINT-11', 'POINT-14', 'POINT-29', 'SCORE-02', 'SCORE-03'}:
            raise ValueError(f"{issue['session']}/{issue['turn']} {issue['code']} {issue['field']} {issue['reason']}")
    problems.clear()
    for row,(case,n,turn) in enumerate(iter_turns(doc), 2):
        def reject(code, reason, fix, field, level='error', actual=''):
            if level in ('error','pending'):
                raise ValueError(f"{case['sample_id']}/T{n:02} {code} {field} {reason}。{fix}")
        tool_group_checks(turn, row, reject, schema=doc['batch'].get('schema','v3'))
        for item in turn['points'].get('reply', []):
            if type(point(item).get('critical', False)) is not bool:
                raise ValueError(f"{case['sample_id']}/T{n:02} POINT-16 critical 仅支持 true 或 false")
    extra_checks(doc,tool_contract,problems,publishing=publishing)
    if problems:
        raise ValueError(problems[0]['reason'])


def preflight(doc, repo, *, tool_contract=None):
    """短暂生成与发布相同的导入包，核对后销毁。此处只验证平台契约。"""
    try:
        _verify_parameters(doc,tool_contract)
        with tempfile.TemporaryDirectory(prefix='bumi-preflight-') as tmp:
            packages, mapping = emit(doc, Path(tmp), repo)
        return {'packages': packages, 'cases': len(doc['cases']), 'turns': len(mapping)}
    except (AttributeError, KeyError, TypeError, IndexError, OverflowError, RecursionError, OSError) as exc:
        raise ValueError(f'平台离线预检无法完成，请核对本批字段与环境，{exc}') from exc


def _check_delivery(doc, stage, manifest):
    # 副本与本次核验的内容逐一比对，不能凭文件名或打包脚本内部的对象放行。
    if _canonical(read_json(stage/'draft.json')) != _canonical(doc):
        raise ValueError('交付底稿与本批核准内容不一致')
    rows = make_grid(doc)
    from dataset_io import public_row,PUBLIC_HEAD
    table=[public_row(r) for _,r in rows]
    if ([public_row(r) for _,r in read_grid(stage/'dataset.json')]!=table or
            read_json(stage/'dataset.json')!=[PUBLIC_HEAD]+table):
        raise ValueError('交付 JSON 与建集稿不一致')
    if [public_row(r) for _,r in read_grid(stage/'dataset.xlsx')]!=table:
        raise ValueError('交付主表与建集稿不一致')
    report = read_json(stage/'report.json')
    if Counter(report['counts']) != Counter(i['level'] for i in report['issues']):
        raise ValueError('问题统计与问题记录不一致')
    if blockers(report['issues']):
        raise ValueError('核验报告仍有未解决的错误或待复核项')
    if _canonical(report['coverage']) != _canonical(coverage(rows, doc)):
        raise ValueError('核验报告与本批覆盖统计不一致')
    files = {**manifest['files'], **{'platform/'+p['file']: p['sha256'] for p in manifest['packages']}}
    if read_json(stage/'manifest.json') != manifest:
        raise ValueError('发布前交付清单发生变化')
    actual = {p.relative_to(stage).as_posix() for p in stage.rglob('*') if p.is_file()}
    if actual != set(files) | {'manifest.json'}:
        raise ValueError('发布前文件有缺失或新增')
    for name, digest in files.items():
        if sha(stage/name) != digest:
            raise ValueError(f'发布前 {name} 内容发生变化')


def release(doc, folder, repo, pre_publish=None, *, source_rows=None, tool_contract=None, review=None):
    if 'quality_pending' in doc:
        raise ValueError('工作副本尚未完成原批次质检，不能正式发布')
    _verify_parameters(doc,tool_contract,publishing=True)
    if doc['batch'].get('coverage_targets',{}).get('full'):
        from dataset_insights import coverage,declared_actions,check_availability
        check_availability(doc,tool_contract)
        from dataset_io import TOOLS
        available=declared_actions(doc['batch'].get('tools',TOOLS),tool_contract)
        designed={x['id'] for x in coverage(doc)['features'] if x['positive']}
        missing=sorted(set(available)-designed)
        if missing:
            raise ValueError('缺少已声明的动作考点 '+'、'.join(missing))
    # 待检文件仅在私有临时目录内存在，完成后同盘重命名。
    out = folder/'正式交付'
    if out.exists():
        raise ValueError('输出目录已有正式交付，请使用新目录')
    with tempfile.TemporaryDirectory(dir=folder, prefix='.verify-') as tmp:
        stage = Path(tmp)/'delivery'
        stage.mkdir()
        platform = stage/'platform'
        platform.mkdir()
        packages, mapping = emit(doc, platform, repo)
        support = ('dataset.xlsx','dataset.json', 'draft.json', 'report.json', 'report.md')
        if not (folder/'dataset.json').exists():
            from dataset_io import main_table
            main_table(stage,make_grid(doc))
            support=tuple(k for k in support if k!='dataset.json')
        for file in support:
            shutil.copyfile(folder/file, stage/file)
            if sha(folder/file) != sha(stage/file):
                raise ValueError(file+' 交付副本不一致')
        if source_rows is not None:
            source = {r[0] + '/' + r[4]: n for n, r in source_rows}
            for entry in mapping:
                entry['source_row'] = source.get(entry['session'] + '/' + entry['turn'])
        save(stage/'mapping.json', mapping)
        if _canonical(read_json(stage/'mapping.json')) != _canonical(mapping):
            raise ValueError('考点映射清单回读不一致')
        from delivery_bundle import companion
        companion(stage,doc,packages,mapping,review=review)
        manifest = dict(packages=packages, rows=len(mapping), sessions=len(doc['cases']),
                        files={p.relative_to(stage).as_posix(): sha(p) for p in stage.rglob('*')
                               if p.is_file() and platform not in p.parents},
                        checks='离线导入和整批对账通过。未核实线上部署，未运行真实 Agent。')
        save(stage/'manifest.json', manifest)
        if pre_publish is not None:
            pre_publish()
        _check_delivery(doc, stage, manifest)
        if any(sha(folder/k) != manifest['files'][k] for k in support):
            raise ValueError('发布前有本地交付文件发生变化')
        if out.exists():
            raise ValueError('发布时目标目录已被占用，请使用新目录')
        stage.rename(out)
    return out
