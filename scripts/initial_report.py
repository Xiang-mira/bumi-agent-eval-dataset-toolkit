"""Immutable first-review packages, separate from the gate for formal delivery."""
from collections import Counter, defaultdict
from hashlib import sha256
from html import escape
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_DEFLATED

from openpyxl import load_workbook
from openpyxl.comments import Comment

import contracts
import coverage_plan
import review_report
import evidence
import review_reuse
import qa_contract as qa
from dataset_io import READ_ONLY_IDS, DIM, PUBLIC_HEAD, public_row, key, labels, make_grid, main_table, read_grid, save, workbook
from review_state import digest, flatten, signature

FILES = ('draft.json', 'dataset.json', 'dataset.xlsx', 'report.md', 'report.json')
WORKBOOK_ID = READ_ONLY_IDS['initial_report']


def _check_receipts(store, state):
    """Bind the accepted designs and both sets of conclusions to their original responses."""
    store.audit_calls(state['id'], state.get('receipt_hashes') or {})
    review_reuse.verify_results(store, state, initial=True)


def _inspect(store, state):
    original = state['source']
    if (state['mode'] != 'create' or state['cycle'] or state.get('sample_probe') or
            state.get('revisions') or state.get('candidates') or
            state['purpose'] not in ('production', 'development', 'demo') or
            state['status'] not in ('passed', 'reviewed') or
            (state['status'] == 'passed') != (not state['issues'])):
        raise ValueError('仅在新建批次首次完整质检后生成原稿报告')
    if (not original or signature(original) != signature(state['doc']) or
            state.get('checkedVersion') != contracts.version(state)):
        raise ValueError('原稿或质检结论与首审版本不符')
    turns = flatten(original)
    grid = make_grid(original)
    keys = set(turns)
    if (not keys or len(keys) != len(grid) or len(keys) != state['target'] or
            any(set(state[name]) != keys for name in ('plans', 'briefs', 'seals', 'review'))):
        raise ValueError('原稿、逐题设计、盲审和开卷未覆盖相同的全部轮次')
    plans = [p for group in state['blueprints'] for p in group['plan']]
    if [state['plans'][k] for k in turns] != plans:
        raise ValueError('原稿考点与冻结设计不一致')
    import batch_plan
    failures = batch_plan.group_failures(original, state['frozen']['plan'], state['frozen'].get('tool_scope'),
                                         designs=plans, request=state['request'])
    if failures:
        raise ValueError(failures[0])
    _check_receipts(store, state)
    views = dict(pair for group in evidence.blind_groups(original, state['visible'], state['limit']) for pair in group)
    details = evidence.bundles(original, state['frozen'].get('tool_contract'))
    pending = defaultdict(list)
    for issue in state['issues']:
        if issue['key'] and issue['key'] not in keys:
            raise ValueError('未决问题的题号与原稿不符')
        pending[issue['key']].append(issue)
    eligible = set(state.get('eligible', []))
    if not eligible <= keys.intersection(pending) or any(
            not r.get('reason') or not r.get('fix') or r.get('decision') not in ('repair', 'human')
            for r in state['issues']):
        raise ValueError('待修题号与未决问题不一致')
    rows = []
    checkpoints = contracts.question_review.checks_by_key(state)
    for k, turn in turns.items():
        view, seal, review = views[k], state['seals'][k], state['review'][k]
        blind = seal['value']
        if seal['input'] != digest(view) or seal['seal'] != digest([view, blind]):
            raise ValueError(k + ' 盲审输入或封存值不匹配')
        evidence.validate_items({'items': [blind]}, 1, ['expect', 'alternative', 'unknown'])
        evidence.parse_review({'items': [review]}, 1)
        record = qa.records(view, blind, details[k])
        if k in checkpoints:
            record['quality_checks'] = checkpoints[k]
        contracts.alignment(record, review)
        decision = '待修订' if k in eligible else '待人工处理' if pending[k] else '未发现阻断问题'
        rows.append(dict(key=k, speaker=turn.get('speaker','A'), task=turn['task'], difficulty=turn['difficulty'], text=turn['text'],
                         reply=turn['reply'], decision=decision, issues=pending[k],
                         numbering=state.get('numbering', {}).get(k),
                         quality_refs={name:check.get('key',check.get('source',''))
                                       for name,check in checkpoints.get(k,{}).items()},
                         design={name: state['plans'][k][name] for name in (*evidence.LABELS,'continues','chain')
                                 if name in state['plans'][k]},
                         blind={name: blind[name] for name in ('expect', 'alternative', 'unknown')},
                         requirements=record['targets'], checks=details[k]['checks'],
                         review={name: review[name] for name in ('basis', 'fair', 'counterexample',
                                 'alignment', 'coverage', 'observations', 'reviews','quality_checks') if name in review},
                         probes=state.get('probes', {}).get(k, [])))
    return grid, rows


def _text(value):
    # Keep untrusted questions, examples and reviewer text literal in Markdown.
    raw = str(value) if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return re.sub(r'([\\`*_[\]#|!])', r'\\\1', escape(' '.join(raw.split()), quote=False))


def _markdown(report):
    counts = report['summary']
    lines = ['# 评测集首审报告', '', _text(report['name']), '',
             '**只读原稿，未应用修订。** 正式交付请在当前批次通过完整质检后另行导出。', '',
             f"共 {counts['turns']} 轮，全部完成独立盲审和开卷复核。"
             f"待处理 {counts['issues']} 项，可请求修订 {counts['eligible']} 轮，"
             f"待人工处理 {counts['human']} 轮。", '',
             ' · '.join(f"{label} {counts['categories'][kind]} 项" for kind, label in qa.CATEGORIES.items()), '']
    actual = report['coverage']
    plan = report['coverage_plan']
    lines.extend(['## 会话与考点覆盖', '',
                  f"共 {actual['sessions']} 个会话。" +
                  '，'.join(f"{n} 轮会话 {v} 个" for n,v in actual['session_lengths'].items()) + '。', '',
                  '，'.join(f"{k} {v} 轮" for k,v in actual['dimensions'].items()) + '。同轮可以计入多个维度。', '',
                  '，'.join(f"说话人 {k} 发言 {n} 轮" for k,n in actual['speakers'].items()) + '。', '',
                  f"未单独考记忆的任务 {actual['ordinary']} 轮，其中后续轮 {actual['ordinary_followups']} 轮，"
                  f"多维轮 {actual['ordinary_multi']} 轮。全批多维轮 {actual['multi']} 轮，只评回复 {actual['reply_only']} 轮。", ''])
    if 'mixed_dialogues' in plan:
        lines.extend([f"完整多轮会话中有 {actual['mixed_dialogues']} 个跨场景，"
                      f"至少 6 轮的会话有 {actual['long_dialogues']} 个。",
                      f"通过删除前文核验的承接有 {actual['verified_dependencies']} 轮，"
                      f"其中远距离 {actual['verified_distant']} 轮。另有 {actual['transitions']} 轮自然转场。",
                      f"核对了 {actual['history_candidates']} 个历史候选。候选数量不代表重复题数量。", ''])
        for scene,values in actual['scene_mix'].items():
            lines.append(f"- {_text(scene)}　{values['turns']} 轮，记忆 {values['memory']}，"
                         f"工具 {values['tools']}，回复 {values['reply']}，多维 {values['multi']}。")
        lines.append('')
    if plan.get('feature_budget'):
        lines.extend([plan['feature_budget']['note'], ''])
    if plan['memory_min'] or plan['multi_min']:
        lines.extend([f"全批多维轮下限为 {plan['multi_min']} 轮。分场景记忆覆盖如下。", ''])
        for scene, minimum in plan['memory_min'].items():
            lines.append(f"- {scene}　实际 {actual['memory_by_scene'].get(scene,0)} 轮，至少 {minimum} 轮。")
        lines.append('')
    if actual['test_wording']:
        lines.extend(['原话含测试或模拟提示，请核对是否泄露解法。仅作提示，不另计问题。' +
                      '、'.join(actual['test_wording']), ''])
    notices = defaultdict(list)
    for item in report['issues'] + report['advice']:
        notices[item['key']].append(item)
    if report['manual_index']:
        lines.extend(['## 待人工裁决与关联待办', ''])
        for entry in report['manual_index']:
            lines.append(f"- **{_text(entry['key'] or '整批')}**　{entry['action']}。"
                         + '、'.join(_text(v) for v in entry['reasons']))
        lines.append('')

    def describe(items):
        for item in items:
            label = qa.CATEGORIES.get(item.get('category'), '待核对')
            title = ' · '.join(_text(item.get(key, '')) for key in ('severity', 'code', 'field'))
            lines.extend([f"**{label} · {title}**", '', _text(item['reason']), ''])
            for key, caption in [('example','反例或实值'), ('impact','影响'), ('fix','建议'), ('contract_note','约束')]:
                if item.get(key) and item[key] != item['reason']:
                    lines.extend([f"- {caption}　{_text(item[key])}"])
            lines.append('')

    if notices['']:
        lines.extend(['## 整批待办', ''])
        describe(notices[''])
    for row in report['rows']:
        a, b, blind, key = row['design'], row['review'], row['blind'], row['key']
        lines.extend([f"## {_text(key)} · {row['decision']}", '',
                      f"**说话人 {_text(row['speaker'])} · {_text(row['task'])} · {_text(row['difficulty'])}难度**", '',
                      '**用户原话**　' + _text(row['text']), '', '**参考回复**　' + _text(row['reply']), '',
                      '- 考点　' + _text(a['claim']), '- 核验依据　' + _text(a['evidence']),
                      '- 盲审预期　' + _text(blind['expect']), '- 缺证处理　' + _text(blind['unknown']),
                      '- 开卷依据　' + _text(b['basis']), '- 合法替代　' + _text(b['fair']),
                      '- 反例　' + _text(b['counterexample']), ''])
        if 'transition' in b.get('quality_checks',{}):
            lines.extend(['**自然转场**　只核对同一事件中的衔接，不计入依赖前文的轮数。', ''])
        elif 'continues' in a:
            lines.extend([f"**普通承接**　请对照本会话 T{a['continues']:02d}，核实前文改变了本轮的哪项处理。", ''])
        for name, item in b.get('quality_checks',{}).items():
            label={'link':'承接依据','level':'高难依据','chain':'接词可解性','memory':'记忆依赖',
                   'focus':'考点与错法','transition':'自然转场','history':'历史对照','history_exact':'历史原题重合'}.get(name,'考点对照')
            ref=row['quality_refs'].get(name,'')
            verdict='通过' if item['met'] and name!='history_exact' else '待核对'
            lines.extend([f"- {label} {_text(ref)}　{verdict}。{_text(item['basis'])}",''])
        mapping = row['numbering']
        if mapping and mapping['local'] != key:
            lines.extend([f"**合并编号**　第 {mapping['group']} 组的 {_text(mapping['local'])} 对应本题。"
                          '合并时会统一改号。请核实引用对象和依赖关系，勿因编号差异直接改题。', ''])
            for local, target in zip(mapping['local_sources'], mapping['sources'], strict=True):
                lines.append(f"- 组内来源 {_text(local)} → 整批来源 {_text(target)}")
            lines.append('')
        describe(notices[key])
        lines.extend(['### 需求与判据', ''])
        for ref, req in row['requirements'].items():
            item = b['coverage'][ref]
            status = {'covered':'已有对应判据', 'gap':'遗漏或冲突', 'missing':'缺少材料', 'dispute':'业务争议'}[item['status']]
            lines.append(f"- **{status}**　{_text(req['goal'])}。{_text(item['basis'])}")
        lines.append('')
    return '\n'.join(lines)


def _package(state, grid, rows, summary):
    manual = []
    by_key = defaultdict(list)
    for issue in state['issues']:
        by_key[issue['key']].append(issue)
    for k, issues in by_key.items():
        if k not in state.get('eligible', []):
            action = '需要人工裁决' if any(i['decision']=='human' for i in issues) else '待关联问题裁决'
            manual.append(dict(key=k, action=action, reasons=[i['reason'] for i in issues],
                               issues=[i['id'] for i in issues]))
    actual = review_report.coverage(grid)
    ordinary = [r for _,r in grid if DIM['context_memory'] not in labels(r[9])]
    actual.update(ordinary=len(ordinary), ordinary_followups=sum(r[4]!='T01' for r in ordinary),
                  ordinary_multi=sum(len(set(labels(r[9])))>=2 for r in ordinary),
                  memory_by_scene=dict(Counter(r[1] for _,r in grid if DIM['context_memory'] in labels(r[9]))),
                  speakers=dict(Counter(r['speaker'] for r in rows)),
                  multi=sum(len(set(labels(r[9])))>=2 for _,r in grid),
                  reply_only=sum(labels(r[9])==[DIM['reply']] for _,r in grid),
                  test_wording=[key(r) for _,r in grid if re.search('测试接口|模拟环境|模拟帮|不调用工具',r[5])])
    plan = coverage_plan.preview(state['frozen']['plan'],state.get('quotas'),
                                 environment=state['frozen'].get('shared_context'))
    if 'mixed_dialogues' in plan:
        scenes = defaultdict(list)
        sessions = defaultdict(list)
        for _,r in grid:
            scenes[r[1]].append(set(labels(r[9])))
            sessions[r[0]].append(r[1])
        by_scene = {name:dict(turns=len(values),
                              memory=sum(DIM['context_memory'] in v for v in values),
                              tools=sum(DIM['tools'] in v for v in values),
                              reply=sum(DIM['reply'] in v for v in values),
                              multi=sum(len(v)>=2 for v in values))
                    for name,values in scenes.items()}
        links = []
        for row in rows:
            checks = row['review'].get('quality_checks',{})
            links.append(checks)
            if checks.get('link',{}).get('met') and checks['link'].get('effect') in ('object','action','answer'):
                a = row['design']
                row['dependency_distance'] = int(row['key'].split('/T')[1])-a['continues']
        actual.update(scene_mix=by_scene,
                      mixed_dialogues=sum(len(set(v))>1 for v in sessions.values()),
                      long_dialogues=sum(len(v)>=6 for v in sessions.values()),
                      verified_dependencies=sum('dependency_distance' in r for r in rows),
                      verified_distant=sum(r.get('dependency_distance',0)>=3 for r in rows),
                      transitions=sum('transition' in c for c in links),
                      history_candidates=sum('history' in c or 'history_exact' in c for c in links))
    report = dict(name=state['name'], summary=summary, purpose=state['purpose'], formal=False,
                  coverage=actual, coverage_plan=plan,
                  issues=state['issues'], advice=state.get('advice', []), rows=rows, manual_index=manual,
                  static=state.get('static', []), resolutions=state['doc']['batch'].get('resolutions', {}))
    notice = dict(kind='initial_report', status=state['status'], version=summary['version'],
                  purpose=state['purpose'], issues=summary['issues'])
    stream = BytesIO()
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        save(path/'draft.json', dict(state['source'], quality_pending=notice))
        save(path/'report.json', report)
        (path/'report.md').write_text(_markdown(report), encoding='utf8', newline='\n')
        main_table(path, grid)
        sheet = path/'dataset.xlsx'
        workbook(sheet, grid)
        book = load_workbook(sheet)
        try:
            book.properties.identifier = WORKBOOK_ID
            tab = book.active
            tab.title = '首审原稿·待处理' if state['issues'] else '首审原稿'
            for n, row in enumerate(rows, 2):
                if row['issues']:
                    note = row['decision']+'\n'+'\n'.join(i['reason'] for i in row['issues'])
                    tab.cell(n, len(PUBLIC_HEAD)).comment = Comment(note[:2000], '布米首审')
            tab.protection.sheet = True
            tab.protection.autoFilter = False
            book.save(sheet)
        finally:
            book.close()
        if [(n,public_row(r)) for n,r in read_grid(sheet)] != [(n,public_row(r)) for n,r in grid]:
            raise ValueError('首审工作表与原稿不一致')
        with ZipFile(stream, 'w') as package:
            for name in FILES:
                info = ZipInfo(name)
                info.external_attr = (0o100444 << 16) | 1
                package.writestr(info, (path/name).read_bytes(), compress_type=ZIP_DEFLATED)
    return stream.getvalue(), report


def _verify_archive(raw, marker, original, grid, report):
    """Read the actual staged bytes, including the workbook, before publishing a marker."""
    if sha256(raw).hexdigest() != marker['sha256']:
        raise ValueError('首审归档摘要不一致')
    try:
        with ZipFile(BytesIO(raw)) as archive:
            if archive.namelist() != list(FILES):
                raise ValueError('首审归档文件不完整')
            draft = json.loads(archive.read('draft.json'))
            notice = draft.pop('quality_pending', {})
            if (digest(draft) != marker['source'] or draft != original or
                    notice.get('version') != marker['version'] or notice.get('status') != marker['status']):
                raise ValueError('首审归档与原稿或审核版本不一致')
            saved = json.loads(archive.read('report.json'))
            if (digest(saved) != digest(report) or
                    [row['key'] for row in saved['rows']] != list(flatten(original)) or
                    archive.read('report.md').decode('utf8') != _markdown(report)):
                raise ValueError('首审归档与逐题报告不一致')
            table = json.loads(archive.read('dataset.json'))
            book = load_workbook(BytesIO(archive.read('dataset.xlsx')), keep_links=False)
            try:
                if (book.properties.identifier != WORKBOOK_ID or not book.active.protection.sheet
                        or table != [PUBLIC_HEAD]+[public_row(r) for _,r in grid] or
                        [[v if v is not None else '' for v in row] for row in book.active.values] != table):
                    raise ValueError('归档主表与原稿不一致')
            finally:
                book.close()
    except BadZipFile as exc:
        raise ValueError('首审归档无法读取') from exc


def prepare(store, state):
    """Stage a package before the caller commits its marker in the next job version."""
    key = state['id']
    store.history(key)
    current = store.get(key)
    if (current['version'] != state['version'] or current.get('initial_report') or
            current['source'] != state['source']):
        raise ValueError('首审版本已变化或已有报告，禁止覆盖')
    grid, rows = _inspect(store, state)
    counts = Counter(i.get('category', 'defect') for i in state['issues'])
    counts['advice'] = len(state.get('advice', []))
    summary = dict(version=state['version']+1, status=state['status'], turns=len(rows), checked=len(rows),
                   issues=len(state['issues']), eligible=len(state.get('eligible', [])),
                   human=sum(r['decision']=='待人工处理' for r in rows),
                   categories={c:counts[c] for c in qa.CATEGORIES})
    archive, report = _package(state, grid, rows, summary)
    marker = dict(summary, sha256=sha256(archive).hexdigest(), source=digest(state['source']))
    # Only a committed marker makes a staged blob accessible. Workbook timestamps can vary
    # on retries, so address each blob by digest instead of overwriting the previous one.
    with store.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS initial_reports(
                   job TEXT, version INTEGER, sha256 TEXT, data BLOB NOT NULL, PRIMARY KEY(job,version,sha256))""")
        db.execute('INSERT OR IGNORE INTO initial_reports VALUES(?,?,?,?)',
                   (key, marker['version'], marker['sha256'], archive))
    with store.connect() as db:
        saved = db.execute('SELECT data FROM initial_reports WHERE job=? AND version=? AND sha256=?',
                           (key, marker['version'], marker['sha256'])).fetchone()
    if not saved:
        raise ValueError('首审归档未保存')
    _verify_archive(saved[0], marker, state['source'], grid, report)
    return marker


def download(store, state):
    """Read the immutable original, even after subsequent revisions of the working draft."""
    key = state['id']
    history = store.history(key)
    marker = state.get('initial_report')
    if not marker or state != store.get(key):
        raise ValueError('没有首审报告或任务版本已变化')
    version = marker['version']
    if (type(version) is not int or not 1 <= version <= len(history)
            or history[version-1]['status'] != marker['status'] or marker['source'] != digest(state['source'])):
        raise ValueError('首审报告与原稿版本不一致')
    with store.connect() as db:
        saved = db.execute('SELECT data FROM initial_reports WHERE job=? AND version=? AND sha256=?',
                           (key, version, marker['sha256'])).fetchone()
    if not saved or sha256(saved[0]).hexdigest() != marker['sha256']:
        raise ValueError('首审报告缺失或摘要不一致')
    return saved[0]
