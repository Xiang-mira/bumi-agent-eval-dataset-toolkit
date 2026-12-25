"""本地建集、审校、抽测和正式导出命令。所有输出都写入新的目录。"""
import argparse
import os
from collections import Counter
from pathlib import Path
import sys
from dataset_io import (read_json, save, sha, make_grid, workbook, read_grid, read_grid_with_origin, labels, key,
                        DIM, HEAD, PUBLIC_HEAD, public_row, iter_turns, PARENT, CTX, SCENES, TOOLS, LEVELS, point)
from check_structure import structure, parse_groups, finding, REF
from check_dependencies import dependencies, policy, normal
from export_platform import release
from review_report import write_report
from review_state import digest, annotate, blockers, mark_followups, expire_reviews, affected


def extract(rows):
    """只提取原表已表达的内容。不把自然语言猜成可执行参数或完成条件。"""
    cases = []
    for num, r in rows:
        if getattr(r,'source_format','')=='legacy' and (r[15] or any(x not in ('','N/A') for x in r[11:15])):
            raise ValueError(f'第 {num} 行含运行记录，先分离保留原始证据')
        if not cases or cases[-1]['sample_id'] != r[0]:
            cases.append({'sample_id': r[0], 'turns': []})
        if getattr(r,'source_format','draft') in ('gold','current') or (getattr(r,'source_cells',None) and
                ('意图理解' in r.source_cells[9] or r[1]=='个性化记忆')):
            cells=public_row(r)
            parts=parse_groups(r[7]) if r[7] else {}
            t=dict(task=r[2],difficulty=r[3],text=r[5],reply=r[6],speaker=cells[5],
                   special_rules=cells[11],points={d:[dict(yes=y,no='') for y in parts[label]]
                    for d,label in DIM.items() if label in parts})
            if r.source_format=='legacy' and r[8]:
                negative=parse_groups(r[8])
                for d,items in t['points'].items():
                    for pt,no in zip(items,negative.get(DIM[d],[])):
                        pt['no']=no
            cases[-1]['turns'].append(t)
            continue
        p, q = parse_groups(r[7]), parse_groups(r[8])
        if list(p) != list(q) or any(len(p[k]) != len(q[k]) for k in p):
            raise ValueError(f'第 {num} 行正负条款不配对，先修订副本')
        if r[15] or any(x not in ('', 'N/A') for x in r[11:15]) or PARENT.get(r[2]) != r[1]:
            raise ValueError(f'第 {num} 行含运行记录或场景冲突，先分离保留原始证据')
        t = dict(task=r[2], difficulty=r[3], text=r[5], reply=r[6], points={},speaker=getattr(r,'speaker','A'),special_rules=getattr(r,'special_rules','N/A'))
        for d, label in DIM.items():
            if label in p:
                t['points'][d] = [list(pair) for pair in zip(p[label], q[label])]
        if r[10]:
            t['context'] = r[10]
        refs = sorted({f'Session-{s}/T{v}' for z in r[5:9] for s, v in REF.findall(z)})
        if refs:
            t['sources'] = refs
        cases[-1]['turns'].append(t)
    result=dict(batch=dict(turns=len(rows), sessions=len(cases)), cases=cases)
    if any(getattr(r,'source_format','') in ('current','gold') or
           (getattr(r,'source_cells',None) and ('意图理解' in r.source_cells[9] or r[1]=='个性化记忆')) for _,r in rows):
        result['quality_pending']={'kind':'migration','reason':'先核对历史场景、说话人、原意图、负向判据及运行条件',
                'source_rows':[{'row':n,'format':r.source_format,'values':r.source_cells} for n,r in rows]}
    return result


def compare_rows(got, expected, issues):
    if [key(r) for _, r in got] != [key(r) for _, r in expected]:
        finding(issues, 'SYNC-01', '主表会话或轮次顺序、数量与建集稿不同', '逐条核对，禁止静默跳过')
    expected = {key(r): r for _, r in expected}
    for i, r in got:
        other = expected.get(key(r))
        if other is not None:
            if getattr(r,'source_format','draft') in ('current','gold'):
                for k,(a,b) in enumerate(zip(public_row(r),public_row(other))):
                    if a!=b:
                        finding(issues,'SYNC-02','主表与配套规则不一致','核对 '+PUBLIC_HEAD[k]+' 并重建','error',i,r,PUBLIC_HEAD[k],a)
                continue
            if getattr(r,'speaker','A')!=getattr(other,'speaker','A') or getattr(r,'special_rules','N/A')!=getattr(other,'special_rules','N/A'):
                finding(issues,'SYNC-02','说话人或特殊规则与底稿不一致','重新核对身份及规则','error',i,r,'说话人')
            for k, (a, b) in enumerate(zip(r, other)):
                if a != b and not (k == 9 and sorted(labels(a)) == sorted(labels(b))):
                    finding(issues, 'SYNC-02', '主表与配套规则不一致', '核对 ' +
                            HEAD[k] + ' 并同步修订后重建', 'error', i, r, chr(k + 65), a)


def _hidden(turn):
    """Retain non-cell properties even when the human-facing criteria are identical."""
    fields = {k: v for k, v in turn.items() if k not in
              ('task', 'difficulty', 'text', 'reply', 'points', 'context', 'review','speaker','special_rules')}
    fields['points'] = {dim: [{k: v for k, v in point(p).items() if k not in ('yes', 'no')}
                              for p in items] for dim, items in turn['points'].items()}
    return fields


def changes_from(base, doc, issues, mode, protect, columns):
    def fail(reason):
        finding(issues, 'PROTECT-01', reason, '恢复受保护内容并检查本批授权范围')
    oldrows = make_grid(base)
    newrows = make_grid(doc)
    before = {key(r): r for _, r in oldrows}
    after = {key(r): r for _, r in newrows}

    def index(d):
        return {c['sample_id'] + f'/T{n:02}': t for c, n, t in iter_turns(d)}
    a, b = index(base), index(doc)
    if mode == 'revise':
        units = [k for k in ('turns', 'sessions') if k in base['batch']] or ['turns']
        if ('turns' in units and len(oldrows) != len(newrows)) or ('sessions' in units and len(base['cases']) != len(doc['cases'])):
            fail('等量修订改变了原任务的规模')
    if mode == 'append' and len(newrows) <= len(oldrows):
        fail('增补后题量没有增加')
    protected = set(protect or []) | set(base['batch'].get('protect', []))
    for item in protected:
        if item not in before and not any(k.split('/')[0] == item for k in before):
            fail('未找到指定保护对象 ' + item)
    if columns and set(columns) - set('ABCDEFGHIJKLMNOP'):
        raise ValueError('--columns 用列字母连续填写，例如 FGHI')
    changes = []
    for field in sorted(set(base['batch']) | set(doc['batch'])):
        if field in ('resolutions', 'followups'):
            continue
        original, updated = [{field: b[field]} if field in b else {} for b in (base['batch'], doc['batch'])]
        if digest(original) == digest(updated):
            continue
        changes.append(dict(key='batch', fields=[field], before=original, after=updated))
        if mode == 'append' and field in ('sessions', 'turns') and updated:
            continue
        if field in ('protect', 'quotas', 'sessions', 'turns') or columns or mode == 'append' or protected:
            fail('批次配置超出修订范围 ' + field)
    for field in ('short_term_window','speaker_c_reason','memory_preload','history_isolation_plan','preload_confirmation'):
        if base.get(field)!=doc.get(field):
            changes.append(dict(key='batch',fields=[field],before=base.get(field),after=doc.get(field)))
            if protected or columns or mode=='append':
                fail('保护范围禁止更改环境或预置记忆 '+field)
    for field in ('renumber', 'origin_map'):
        if base.get(field) != doc.get(field):
            fail('不得在修题时改写来源映射 ' + field)
    for k in dict.fromkeys([*before, *after]):
        x, y = before.get(k), after.get(k)
        if x == y and digest(a.get(k)) == digest(b.get(k)):
            continue
        fields = [chr(65 + i) for i in range(16) if not x or not y or x[i] != y[i]]
        if x and y:
            for attr in ('speaker','special_rules'):
                if getattr(x,attr)!=getattr(y,attr):
                    fields.append(attr)
        sid = k.split('/')[0]
        if x and y and columns:
            if digest(_hidden(a[k])) != digest(_hidden(b[k])):
                fail(k + ' 在限定修改列外更改了配套规则')
        if (mode == 'append' and x) or sid in protected or k in protected or (columns and x and set(fields) - set(columns)):
            fail(k + ' 修改了保护内容')
        if x and y and digest(_hidden(a[k])) != digest(_hidden(b[k])):
            fields.append('配套规则')
        changes.append(dict(key=k, fields=fields or ['配套规则'], before=a.get(k), after=b.get(k)))
    # 使用与可视化检测器相同的依赖检查和编号。
    _, linked = affected(base, doc)
    for num, r in newrows:
        if key(r) in linked:
            finding(issues, 'LINK-01', '来源或前文已更改，本轮需要复核', '对照前文检查事实、指代、判据和后续分支', 'review', num, r, '前文与来源')
    by_case = {x['sample_id']: x for x in doc['cases']}
    for c in base['cases']:
        sid = c['sample_id']
        other = by_case.get(sid, {})
        left = {k: v for k, v in c.items() if k != 'turns'}
        right = {k: v for k, v in other.items() if k != 'turns'}
        if digest(left) != digest(right):
            changes.append(dict(key=sid, fields=['会话规则'], before=left, after=right))
            if mode == 'append' or columns or sid in protected or any(x.startswith(sid + '/') for x in protected):
                fail(sid + ' 的目标或完成条件有变化')
    return changes


def check_targets(doc, rows, issues):
    counts = {'scenes': Counter(r[1] for _, r in rows), 'tasks': Counter(r[2] for _, r in rows),
              'difficulty': Counter(r[3] for _, r in rows), 'context': Counter(r[10] for _, r in rows),
              'dimensions': Counter(d for _, r in rows for d in labels(r[9])), 'tools': Counter()}
    for _, _, t in iter_turns(doc):
        for i in normal(t):
            calls = policy(t).get('calls', [])
            if type(i) == int and 0 <= i < len(calls):
                counts['tools'][calls[i]['name']] += 1
    allowed = dict(scenes=SCENES, tasks=PARENT, context=CTX, dimensions=DIM.values(),
                   tools=TOOLS, difficulty=LEVELS)
    quotas = doc['batch'].get('quotas', {})
    if not isinstance(quotas, dict):
        raise ValueError('配额须为按类别分组的对象')
    for group, targets in quotas.items():
        if group not in counts:
            raise ValueError('未知配额项目 ' + group)
        if not isinstance(targets, dict):
            raise ValueError(group + ' 配额须为对象')
        for k, v in targets.items():
            if k not in allowed[group]:
                raise ValueError(f'未知配额标签 {group} / {k}')
            if type(v) != int and not (isinstance(v, list) and len(v) == 2 and all(type(i) == int for i in v)):
                raise ValueError(f'{group} / {k} 须为整数或两个整数的闭区间')
            low, high = (v, v) if type(v) == int else v
            seen = counts[group][k]
            if not 0 <= low <= seen <= high:
                finding(issues, 'QUOTA-01', f'{group} / {k} 目标 {low} 至 {high}，实际 {seen}', '按任务单补足覆盖或重设用例')


def check(doc, rows, issues):
    # A compact sheet omits negative criteria and provenance. Check the actual
    # cells first, then validate the full source, never infer hidden criteria.
    structure(rows, issues, doc is not None)
    if doc is None:
        finding(issues, 'SCOPE-01', '仅核对主表可见信息，未验证定档理由、调用分支、来源与平台映射', '需要导出时补充配套建集稿', 'info')
        annotate(None, rows, issues)
        return
    expected = make_grid(doc)
    compare_rows(rows, expected, issues)
    if rows is not expected and any(getattr(r,'source_format','draft') in ('current','gold') for _,r in rows):
        full=[]
        structure(expected,full,True)
        issues.extend(x for x in full if x not in issues)
    dependencies(doc, expected, issues)
    from contracts import unsupported_terms
    history={}
    for (case,_,turn),(num,row) in zip(iter_turns(doc),expected,strict=True):
        prior=history.setdefault(case['sample_id'],[])
        prior.append(str(turn.get('text','')))
        facts='\n'.join(prior+[str(case.get('preconditions',{})),str(doc['batch'].get('environment',''))])
        for number,term in unsupported_terms(turn,facts):
            finding(issues,'REQ-05',f'回复第 {number} 项限定了未见依据的称呼或措辞',
                    '核对用户要求、历史授权及独立业务依据。没有依据时接受等价表达。',
                    'review',num,row,'回复质量',term)
    from identity_memory import validate
    validate(doc,issues)
    from dataset_insights import validate_design,check_targets as feature_targets
    validate_design(doc,issues)
    feature_targets(doc,issues)
    try:
        check_targets(doc, expected, issues)
    except (TypeError, KeyError, IndexError, ValueError) as exc:
        finding(issues, 'QUOTA-02', str(exc), '核对配额的类别、数值和基准工具路径')
    annotate(doc, rows, issues)


def parser():
    app = argparse.ArgumentParser(description=__doc__)
    sub = app.add_subparsers(dest='action', required=True)
    for action in ('audit', 'extract', 'build', 'sample', 'export'):
        p = sub.add_parser(action)
        p.add_argument('input', type=Path)
        p.add_argument('--out', type=Path, required=True, help='必须为新目录')
        if action in ('audit', 'extract', 'export'):
            p.add_argument('--sheet')
        if action!='extract':
            p.add_argument('--tool-contract',type=Path,help='核准的本轮工具声明')
        if action in ('audit', 'export'):
            p.add_argument('--spec', type=Path, required=action == 'export')
        if action == 'build':
            p.add_argument('--mode', choices=('new', 'append', 'revise'), default='new')
            p.add_argument('--base', type=Path)
            p.add_argument('--columns', help='沿用旧16列的修订权限代码，F 为用户指令，G 为参考回答，身份和特殊规则受保护')
            p.add_argument('--protect', nargs='+', help='需保留的会话或轮次')
            p.add_argument('--template', type=Path)
            p.add_argument('--format',choices=('current','gold','legacy'),default='current')
        if action == 'sample':
            p.add_argument('--turns', required=True, type=int)
        if action == 'export':
            p.add_argument('--repo', type=Path, default=Path(os.environ.get('BUMI_PLATFORM_REPO') or Path.home() / '.codex' / 'bumi-platform-a6f88c3'))
    return app


def run(args):
    action = args.action
    inp = args.input
    out = args.out
    sources = [getattr(args, k, None) for k in ('input', 'base', 'spec', 'template','tool_contract')]
    snapshots = {x: sha(x) for x in sources if x}
    out.mkdir(parents=True, exist_ok=False)
    issues = []
    changes = []
    rows = []
    doc = None
    origin = None

    def report():
        write_report(out, rows, issues, doc, changes)

    def blocked():
        return any(i['level'] in ('error', 'pending') for i in issues)

    def unchanged():
        if any(sha(x) != digest for x, digest in snapshots.items()):
            raise ValueError('核验期间输入文件发生变化，请按最新版本重新核对')
    try:
        if action in ('build', 'sample'):
            doc = read_json(inp)
            if action == 'sample':
                from sample_cases import sample
                doc = sample(doc, args.turns)
            elif args.mode != 'new':
                if not args.base:
                    raise ValueError('增补、等量修订须提供 --base 原始建集稿')
                base = read_json(args.base)
                if 'quality_pending' in base:
                    raise ValueError('原始工作副本尚未通过质检，请先在原批次处理')
                for field in ('followups', 'resolutions'):
                    if field in base['batch']:
                        doc['batch'][field] = base['batch'][field]
                    else:
                        doc['batch'].pop(field, None)
                protect = args.protect
                if args.mode == 'append':
                    from sample_cases import align_append
                    base, protect, mapping = align_append(base, doc, protect)
                    if mapping:
                        save(out / 'append-map.json', mapping)
                expire_reviews(base, doc)
                changes = changes_from(base, doc, issues, args.mode, protect, args.columns)
                mark_followups(base, doc)
            elif args.base or args.protect or args.columns:
                raise ValueError('保护参数需配合 --mode revise 或 append 使用')
            rows = make_grid(doc)
            if action == 'build':
                from lessons import checklist
                tips = checklist({r[2] for _, r in rows})
                if tips:
                    save(out / 'author-checklist.json', tips)
                    print('本批相关出题经验', len(tips), '条，见 author-checklist.json')
        else:
            if inp.suffix.lower() == '.json':
                raw = read_json(inp)
                if isinstance(raw, dict) and 'schemaVersion' in raw:
                    finding(issues, 'SCOPE-02', '仅提供了平台 JSON，无法核验本地难度和正负列', '提供对应主表与建集稿', 'pending')
                    report()
                    return 2
                if isinstance(raw, dict) and action == 'audit' and not args.spec:
                    doc = raw
                    rows = make_grid(doc)
                else:
                    rows = read_grid(inp)
            else:
                rows, origin = read_grid_with_origin(inp, args.sheet)
                if origin and action == 'export':
                    raise ValueError('只读工作簿不能正式导出，请回到原批次处理')
            if getattr(args, 'spec', None):
                doc = read_json(args.spec)
        check(doc, rows, issues)
        from production import extra_checks
        from qa_contract import profile
        supplied=getattr(args,'tool_contract',None)
        custom=profile(read_json(supplied)) if supplied else {}
        if doc and (custom or action=='export'):
            extra_checks(doc,custom,issues,publishing=action=='export')
        unchanged()
        if action == 'extract':
            if any(x['level']=='error' and (x['code'].startswith(('ID-','ROW-00')) or x['code'] in ('POINT-01','POINT-02','DIM-01')) for x in issues):
                finding(issues, 'MAP-04', '现有表格不能无损提取', '修正结构后再提取')
            else:
                extracted = extract(rows)
                if origin:
                    extracted.setdefault('quality_pending',{})['kind']=origin
                save(out / 'draft.json', extracted)
        if action in ('build', 'sample') and not any(i['code'] == 'PROTECT-01' for i in issues):
            save(out / 'draft.json', doc)
            workbook(out / 'dataset.xlsx', rows, template=getattr(args, 'template', None),fmt=getattr(args,'format','current'),
                     pending=(doc['quality_pending'] or {}) if 'quality_pending' in doc else None)
            from dataset_io import main_table
            main_table(out,rows)
        if action == 'export' and not blockers(issues):
            save(out / 'draft.json', doc)
            workbook(out / 'dataset.xlsx', make_grid(doc))
            from dataset_io import main_table
            main_table(out,make_grid(doc))
            report()
            unchanged()
            folder = release(doc, out, args.repo, unchanged, source_rows=rows, tool_contract=custom)
            print('已通过离线核验，仅将此目录中的 JSON 各导入一次', folder/'platform')
        else:
            report()
    except Exception as exc:
        finding(issues, 'EXPORT-01' if action == 'export' else 'INPUT-01', str(exc) or type(exc).__name__,
                '核实所列输入和平台规则，再用新目录重试')
        try:
            report()
        except Exception:
            save(out / 'report.json', dict(issues=issues))
        print('未通过，详见', out / 'report.json', str(exc), file=sys.stderr)
        return 2
    print(f'{len(rows)} 轮，', '，'.join(f'{k} {v}' for k, v in Counter(
        x['level'] for x in issues).items()) or '未发现异常', out)
    if action!='export' and not blocked() and blockers(issues):
        print('命令已完成，仍有待复核项。尚不满足正式导出条件。')
    return 2 if blocked() or (action == 'export' and blockers(issues)) else 0


if __name__ == '__main__':
    try:
        sys.exit(run(parser().parse_args()))
    except (OSError, ValueError) as ex:
        print('无法启动，' + str(ex), file=sys.stderr)
        sys.exit(2)
