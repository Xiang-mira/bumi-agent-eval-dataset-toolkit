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
import evidence
import qa_contract as qa
from dataset_io import HEAD, make_grid, main_table, read_grid, save, workbook
from review_state import digest, flatten, signature

FILES = ('draft.json', 'dataset.json', 'dataset.xlsx', 'report.md', 'report.json')


def _check_receipts(store, state):
    """Bind the accepted designs and both sets of conclusions to their original responses."""
    key, frozen = state['id'], state['frozen']
    store.audit_calls(key, state.get('receipt_hashes') or {})
    records = {'blind': Counter(), 'review': Counter()}
    designs = {}
    with store.connect() as db:
        for raw, receipt in db.execute('SELECT result,receipt FROM calls WHERE job=?', (key,)):
            result, proof = json.loads(raw), json.loads(receipt)
            role = proof['role']
            model = frozen['author'] if role == 'author' else frozen['reviewer']
            if role not in ('author', 'blind', 'review') or proof['model'] != model:
                raise ValueError('首审回执角色或模型不匹配')
            if role == 'author':
                if isinstance(result, dict) and isinstance(result.get('blueprint'), list):
                    designs[proof['output']] = result['blueprint']
            else:
                records[role].update(digest(item) for item in result['items'])
    for group in state['blueprints']:
        source = designs.get(group['receipt'])
        if not source or Counter(map(digest, source)) != Counter(map(digest, group['plan'])):
            raise ValueError('考点与原交稿回执不一致')
    for role, items in [('blind', (s['value'] for s in state['seals'].values())),
                        ('review', state['review'].values())]:
        if Counter(map(digest, items)) - records[role]:
            raise ValueError('首审结论缺少对应的逐轮回执')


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
    for k, turn in turns.items():
        view, seal, review = views[k], state['seals'][k], state['review'][k]
        blind = seal['value']
        if seal['input'] != digest(view) or seal['seal'] != digest([view, blind]):
            raise ValueError(k + ' 盲审输入或封存值不匹配')
        evidence.validate_items({'items': [blind]}, 1, ['expect', 'alternative', 'unknown'])
        evidence.parse_review({'items': [review]}, 1)
        record = qa.records(view, blind, details[k])
        contracts.alignment(record, review)
        decision = '待修订' if k in eligible else '待人工处理' if pending[k] else '未发现阻断问题'
        rows.append(dict(key=k, task=turn['task'], difficulty=turn['difficulty'], text=turn['text'],
                         reply=turn['reply'], decision=decision, issues=pending[k],
                         numbering=state.get('numbering', {}).get(k),
                         design={name: state['plans'][k][name] for name in evidence.LABELS},
                         blind={name: blind[name] for name in ('expect', 'alternative', 'unknown')},
                         requirements=record['targets'], checks=details[k]['checks'],
                         review={name: review[name] for name in ('basis', 'fair', 'counterexample',
                                 'alignment', 'coverage', 'observations', 'reviews') if name in review},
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
                      f"**{_text(row['task'])} · {_text(row['difficulty'])}难度**", '',
                      '**用户原话**　' + _text(row['text']), '', '**参考回复**　' + _text(row['reply']), '',
                      '- 考点　' + _text(a['claim']), '- 核验依据　' + _text(a['evidence']),
                      '- 盲审预期　' + _text(blind['expect']), '- 缺证处理　' + _text(blind['unknown']),
                      '- 开卷依据　' + _text(b['basis']), '- 合法替代　' + _text(b['fair']),
                      '- 反例　' + _text(b['counterexample']), ''])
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
    report = dict(name=state['name'], summary=summary, purpose=state['purpose'], formal=False,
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
            tab = book.active
            tab.title = '首审原稿·待处理' if state['issues'] else '首审原稿'
            for n, row in enumerate(rows, 2):
                if row['issues']:
                    note = row['decision']+'\n'+'\n'.join(i['reason'] for i in row['issues'])
                    tab.cell(n, 16).comment = Comment(note[:2000], '布米首审')
            tab.protection.sheet = True
            tab.protection.autoFilter = False
            book.save(sheet)
        finally:
            book.close()
        if read_grid(sheet) != grid:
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
                if (not book.active.protection.sheet or table != [HEAD]+[r for _,r in grid] or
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
