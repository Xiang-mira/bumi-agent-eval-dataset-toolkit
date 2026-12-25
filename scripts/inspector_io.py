"""检测器的本地导入和显式对账。文件只在内存中读取，不把上传名称当作磁盘路径。"""
from copy import deepcopy
from io import BytesIO
import json
import math
from pathlib import PurePosixPath
import stat
import unicodedata
import zlib
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from openpyxl import load_workbook

import bumi
from check_structure import structure
from dataset_io import legacy_initial_layout, workbook_origin, grid_rows, HEAD, clean, iter_turns, key, labels, make_grid, pairs, point


MAX_INPUT = 64 * 1024 * 1024
MAX_EXPANDED = 2 * MAX_INPUT
MAX_ROWS = 100_000
MAX_FILES = 1024


def _path(name):
    if not isinstance(name, str):
        raise ValueError('文件名必须是文本')
    name = name.replace('\\', '/')
    if (not name or ':' in name
            or any(ord(c) < 32 for c in name)
            or any(p in ('', '.', '..') or p.endswith((' ', '.')) for p in name.split('/'))):
        raise ValueError('文件名必须是安全的相对路径，不能含盘符、空段或上级目录')
    return PurePosixPath(unicodedata.normalize('NFC', name).casefold())


class _Archives:
    """合计外层压缩包和内层工作簿的展开量，避免每个表格重新获得一份额度。"""

    def __init__(self):
        self.remaining = MAX_EXPANDED
        self.count = MAX_FILES

    def unpack(self, raw):
        try:
            with ZipFile(BytesIO(raw)) as archive:
                self.count -= len(archive.infolist())
                if self.count < 0:
                    raise ValueError(f'压缩包和工作簿内的文件合计不能超过 {MAX_FILES} 项')
                seen = set()
                for item in archive.infolist():
                    path = _path(item.orig_filename.removesuffix('/'))
                    if path in seen:
                        raise ValueError(f'压缩包内有重复路径 {path}')
                    seen.add(path)
                    if item.flag_bits & 1 or stat.S_ISLNK(item.external_attr >> 16):
                        raise ValueError('不支持加密文件或符号链接')
                    if item.is_dir():
                        continue
                    if item.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                        raise ValueError('请使用标准 ZIP 存储或 Deflate 压缩')
                    self.remaining -= item.file_size
                    if self.remaining < 0:
                        raise ValueError('ZIP 和工作簿合计展开后超过 128 MiB')
                    yield path, archive.read(item)
        except (BadZipFile, RuntimeError, OSError, EOFError, zlib.error) as exc:
            raise ValueError('压缩包或工作簿已损坏，无法完整读取') from exc


def _files(files, archives):
    if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
        raise ValueError(f'请选择 1 至 {MAX_FILES} 个本地文件')
    if not all(isinstance(raw, bytes) for raw in files.values()):
        raise ValueError('请提供文件的原始字节')
    if sum(map(len, files.values())) > MAX_INPUT:
        raise ValueError('上传文件合计超过 64 MiB')
    seen = set()
    for name, raw in files.items():
        path = _path(name)
        items = archives.unpack(raw) if path.suffix == '.zip' else [(path, raw)]
        for entry, content in items:
            if entry in seen:
                raise ValueError(f'输入中有重复路径 {entry}')
            seen.add(entry)
            if entry.suffix == '.zip':
                raise ValueError('不支持嵌套 ZIP，请只选择一批交付文件')
            yield entry, content


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('JSON 不支持非有限数值')
    return number


def _json(raw):
    try:
        return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=pairs,
                          parse_constant=_finite, parse_float=_finite)
    except UnicodeError as exc:
        raise ValueError('JSON 须使用 UTF-8 编码') from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f'JSON 第 {exc.lineno} 行第 {exc.colno} 列格式错误') from exc
    except RecursionError as exc:
        raise ValueError('JSON 嵌套层数过多') from exc


def _grid(data):
    return grid_rows(data, max_rows=MAX_ROWS)


def _excel(raw, sheet, archives):
    # 即使上传方把扩展名改为 xlsx，也必须先通过压缩包安全检查。
    old_layout = False
    for path, content in archives.unpack(raw):
        if path.suffix in ('.xml', '.rels'):
            xml = content.replace(b'\0', b'')
            if b'<!DOCTYPE' in xml or b'<!ENTITY' in xml:
                raise ValueError('工作簿不能含 XML 实体或外部文档声明')
            if str(path) == 'xl/worksheets/sheet1.xml':
                # 旧首审包未写入标识。只匹配当时生成器的冻结窗格、保护和筛选设置，
                # 再核对分页数和标题，避免把普通受保护的原题表或同名分页误当首审。
                old_layout = legacy_initial_layout(BytesIO(xml))
    try:
        book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            if sheet:
                options = [tab for tab in book.worksheets if tab.title == sheet]
            else:
                options = [tab for tab in book.worksheets
                           if clean(tab.cell(1, 1).value).replace(' ', '') in ('用例ID','会话编号')]
            if len(options) != 1:
                raise ValueError('请指定唯一的题库分页，可选分页有 ' + '、'.join(book.sheetnames))
            tab = options[0]
            # 一些生成器没有更新 dimension，不能因此漏掉末尾内容。
            tab.reset_dimensions()
            origin = workbook_origin(book, tab, legacy=old_layout)
            return grid_rows(tab.iter_rows(values_only=True), excel=True, max_rows=MAX_ROWS), origin
        finally:
            book.close()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('工作簿解析失败，请检查文件格式、分页和单元格内容') from exc


def _json_kind(value):
    if isinstance(value, list):
        if not value:
            raise ValueError('二维 JSON 至少要有一行标准题头')
        return 'sheet'
    if not isinstance(value, dict):
        raise ValueError('需要建集稿、二维主表、平台 JSON 或检测报告')
    keys = {'batch', 'schemaVersion', 'issues'} & value.keys()
    if keys == {'issues'} and 'cases' not in value:
        issues = value['issues']
        if not isinstance(issues, list) or not all(isinstance(i, dict) for i in issues):
            raise ValueError('报告中的 issues 应是问题对象列表')
        return 'report'
    if (keys not in ({'batch'}, {'schemaVersion'}) or not isinstance(value.get('cases'), list)
            or not all(isinstance(c, dict) and isinstance(c.get('turns'), list)
                       and all(isinstance(t, dict) for t in c['turns']) for c in value['cases'])):
        raise ValueError('无法唯一识别建集稿、平台包或报告，请检查顶层字段和 cases、turns')
    if sum(len(case['turns']) for case in value['cases']) > MAX_ROWS:
        raise ValueError(f'单个文件超过 {MAX_ROWS} 轮，请分批检查')
    if 'batch' in keys:
        if not isinstance(value['batch'], dict):
            raise ValueError('建集稿的 batch 必须是对象')
        return 'draft'
    if value['schemaVersion'] not in ('bumi-agent-dataset-v2', 'bumi-agent-dataset-v3'):
        raise ValueError('只支持读取统一平台 v2 或 v3 JSON')
    return 'platform'


def _extract(rows):
    # 复用命令行的提取器。它会重排轮次并清空评分模板，因此先确认无信息损失。
    issues = []
    structure(rows, issues)
    retired = {num for num, row in rows if getattr(row, 'source_format','')=='legacy'
               and getattr(row,'source_cells',None) and labels(row.source_cells[9])==['意图理解']}
    for issue in issues:
        # In historical intent-only rows the sole retired dimension is preserved
        # in the migration archive. Never invent replacement evidence for it.
        # Historical special rules round-trip verbatim in the migration archive.
        # Partial credit still blocks delivery when the extracted sheet is checked.
        if (issue['code']=='POINT-11' and issue['field']=='特殊判定规则'
                and rows and getattr(rows[0][1],'source_format','')=='gold'):
            continue
        if issue['row'] in retired and issue['code'] in ('DIM-01','POINT-01'):
            continue
        if issue['level'] == 'error' and issue['code'].startswith(
                ('ID-', 'DIM-', 'POINT-', 'ROW-00', 'SCN-01')):
            loc = f"第 {issue['row']} 行" if issue['row'] else ''
            raise ValueError(loc + issue['reason'])
    for num, row in rows:
        if row[15] or any(s not in ('', 'N/A') for s in row[11:15]):
            raise ValueError(f'第 {num} 行含评分或问题备注，请保留运行证据并另备空白评分模板')
    return bumi.extract(rows)


def _initial_rows(report, rows):
    # 二维 JSON 自身只有标准题头和题行。随附首审报告必须逐轮匹配。
    return (bool(rows) and bool(report) and report.get('formal') is False
            and isinstance(report.get('summary'), dict) and isinstance(report.get('manual_index'), list)
            and isinstance(report.get('rows'), list) and len(report['rows']) == len(rows)
            and all(isinstance(item, dict) and item.get('key') == key(row)
                    and item.get('text') == row[5] and item.get('reply') == row[6]
                    for item, (_, row) in zip(report['rows'], rows, strict=True)))


def load_inputs(files: dict[str, bytes], sheet=None, *, capture=None) -> dict:
    """读取一次上传。配套主表与建集稿保留各自的原始值，绝不隐式对账。"""
    notes, parts, platforms, paths = [], {}, [], {}
    extras = []
    sheet_origin = None
    archives = _Archives()
    for path, raw in _files(files, archives):
        if capture is not None:
            capture.setdefault('raw',{})[str(path)]=raw
        try:
            if path.suffix in ('.md', '.txt') or 'history' in path.parts[:-1]:
                extras.append(str(path))
                continue
            # The localized delivery folder mirrors the canonical files. It is
            # covered by the package manifest, not another independent upload.
            if ('交付' in path.parts[:-1] or path.name=='质检摘要.html' or
                    path.parts[-2:] in (('准备材料','预置记忆.xlsx'),('准备材料','memory_preload.json'),
                                        ('准备材料','说话人映射.json'))):
                extras.append(str(path))
                continue
            if path.suffix in ('.xlsx', '.xlsm'):
                kind = 'sheet'
                value, sheet_origin = _excel(raw, sheet, archives)
            elif path.suffix == '.json':
                value = _json(raw)
                if path.name in ('manifest.json', 'history.json', 'mapping.json', 'author-checklist.json', 'append-map.json'):
                    extras.append(str(path))
                    continue
                kind = _json_kind(value)
                if kind == 'sheet':
                    value = _grid(value)
            else:
                raise ValueError('不支持此文件格式，请使用 XLSX、XLSM、JSON 或 ZIP')
            if kind == 'platform':
                if capture is not None:
                    capture.setdefault('platforms',[]).append((str(path),value,raw))
                platforms.append((path, value))
                continue
            if kind=='sheet' and kind in parts:
                other=paths[kind]
                if other.parent==path.parent and {path.name,other.name}=={'dataset.xlsx','dataset.json'}:
                    def cells(grid):
                        return [(i,r,getattr(r,'speaker','A'),getattr(r,'special_rules',''),
                                 getattr(r,'source_cells',None)) for i,r in grid]
                    if cells(parts[kind])!=cells(value):
                        raise ValueError('dataset.xlsx 与 dataset.json 内容不一致，请核实原始版本')
                    notes.append('已逐格核对同目录 Excel 和 JSON 主表，两份内容相同。')
                    continue
            if kind in parts:
                label = {'sheet': '主表', 'draft': '建集稿', 'report': '报告'}[kind]
                raise ValueError(f'发现多份{label}，请只保留一个版本')
            if kind == 'report' and capture is not None:
                capture['report']=raw
            parts[kind] = value
            paths[kind] = path
        except ValueError as exc:
            raise ValueError(f'{path}，{exc}') from exc

    doc, report = parts.get('draft'), parts.get('report')
    rows = parts.get('sheet', [])
    platform = None
    if extras:
        notes.append('以下附件未用作题库或检查依据。' + '、'.join(extras[:6]) +
                     (f'等 {len(extras)} 项' if len(extras) > 6 else ''))
    if platforms:
        if doc is not None and 'sheet' in parts and all('platform' in p.parts[:-1] for p, _ in platforms):
            notes.append(f'交付包内有 {len(platforms)} 份平台文件。本次按主表与建集稿检查，未验证原平台包。')
        elif len(platforms) == 1 and not parts:
            platform = platforms[0][1]
        elif (not parts and not extras and len(files)==1 and _path(next(iter(files))).suffix=='.zip'):
            # Merge only for viewing. Each original part is separately verified.
            index = {str(path):obj for path,obj in platforms}
            names = [f'agent-{n:03}.json' for n in range(1,len(index)+1)]
            if set(index)!=set(names) or len({v['schemaVersion'] for v in index.values()})!=1:
                raise ValueError('请核对分包编号连续且平台版本相同')
            cases = [c for name in names for c in index[name]['cases']]
            ids = [c.get('sample_id') for c in cases]
            if (any(not isinstance(key,str) or not key for key in ids) or len(set(ids))!=len(ids)
                    or any(not v['cases'] for v in index.values()) or sum(len(c['turns']) for c in cases)>MAX_ROWS):
                raise ValueError('请核对分包的会话编号、重复项和总轮数')
            platform = dict(schemaVersion=index[names[0]]['schemaVersion'], cases=cases)
            notes.append(f'合并展示收到的 {len(names)} 份文件。预检逐包执行，请对照原批次核实总量。')
        else:
            raise ValueError('请单独选择一份平台 JSON，或选择包含主表、底稿和 platform 子目录的交付包')
    if doc is not None:
        try:
            expected = make_grid(doc)
        except (KeyError, TypeError, IndexError, AttributeError, RecursionError) as exc:
            raise ValueError('建集稿的轮次或答分点结构无效，请核对 turns 和 points') from exc
        if 'sheet' in parts:
            kind = 'paired'
            if paths['sheet'].parent != paths['draft'].parent:
                notes.append(f"主表 {paths['sheet']} 和建集稿 {paths['draft']} 来自不同目录，请确认属于同一批次。")
            diffs = []
            bumi.compare_rows(rows, expected, diffs)
            if diffs:
                notes.append('主表与建集稿不一致。已分别保留，选择同步前请先核对原始差异。')
        else:
            kind, rows = 'draft', expected
    elif 'sheet' in parts:
        kind = 'sheet'
        try:
            doc = _extract(rows)
            notes.append('已从主表提取不完整的工作稿。定档理由、来源、工具规则和完成条件等需依据原始材料补全。')
        except ValueError as exc:
            notes.append(f'主表仅供只读检查，无法无损提取。{exc}')
    elif platform is not None:
        kind = 'platform'
        notes.append('平台包仅供只读查看，无法由此还原主表难度、正负列和定档依据。')
    elif report is not None:
        kind = 'report'
    else:
        raise ValueError('未找到可检查的主表、建集稿、平台文件或报告')
    if doc is not None and (sheet_origin or _initial_rows(report, rows)):
        marker = doc.setdefault('quality_pending', {'kind': sheet_origin or 'initial_report'})
        if isinstance(marker,dict) and marker.get('kind')=='migration':
            marker['kind'] = sheet_origin or 'initial_report'
    if report is not None:
        notes.append('导入的报告仅供回看，不代表本次检查结果。')
    return dict(kind=kind, doc=doc, rows=rows, report=report, platform=platform, notes=notes)


def _merge_points(turn, items, num, *, public=False):
    """按维度和圈号同步正负文本，保留每条的条件、证据、稳定 ID 等。"""
    points = turn.get('points', {})
    if {d for d, group in points.items() if group} != set(items):
        raise ValueError(f'第 {num} 行的维度有增删，需先在建集稿核对考点和完成条件')
    changed = False
    for dimension, pairs_in_grid in items.items():
        group = points[dimension]
        if len(group) != len(pairs_in_grid):
            raise ValueError(f'第 {num} 行判据数量变化，无法按原条款编号关联规则')
        previous = [point(entry).copy() for entry in group]
        for i, pair in enumerate(pairs_in_grid):
            if isinstance(pair,dict):
                pair = (pair['yes'],pair.get('no',''))
            for j, side in enumerate(('yes',) if public else ('yes', 'no')):
                if clean(previous[i].get(side)) == pair[j]:
                    continue
                if any(k != i and clean(old.get(side)) == pair[j] for k, old in enumerate(previous)):
                    raise ValueError(f'第 {num} 行存在跨编号移动的判据，请核对条款与原有规则的对应关系')
                changed = True
                if isinstance(group[i], list):
                    group[i][j] = pair[j]
                else:
                    group[i][side] = pair[j]
    return changed


def reconcile_grid(doc, rows) -> dict:
    """用户选定主表后，仅把可确定的变更合入深副本，不从文字推算工具、来源或分支。"""
    if not isinstance(doc, dict) or not isinstance(doc.get('cases'), list):
        raise ValueError('请先选择配套的建集稿')
    expected = make_grid(doc)
    if len(expected) != len(rows):
        raise ValueError('主表与建集稿轮数不同，请先核对会话与轮次编号')
    for (num, row), (_, before) in zip(rows, expected):
        if len(row) != 16 or not all(isinstance(v, str) for v in row):
            raise ValueError(f'第 {num} 行缺少主表字段或包含非文本值')
        if (row[0], row[4]) != (before[0], before[4]):
            raise ValueError(f'第 {num} 行的会话或轮次编号、顺序与建集稿不符')
        if row[11:] != before[11:]:
            raise ValueError(f'第 {num} 行的评分格或问题备注与原模板不符，不能覆盖运行记录')
        if sorted(labels(row[9])) != sorted(labels(before[9])):
            raise ValueError(f'第 {num} 行的评分维度有增删，请先核对规则')
    incoming = _extract(rows)
    result = deepcopy(doc)
    protected = set(doc.get('batch', {}).get('protect', []))
    for (num, row), (_, before), (_, _, turn), (_, _, new) in zip(
            rows, expected, iter_turns(result), iter_turns(incoming), strict=True):
        public = getattr(row, 'source_format', None) in ('current','gold')
        changed = _merge_points(turn, new['points'], num, public=public)
        columns = ((2, 'task'), (3, 'difficulty'), (5, 'text'), (6, 'reply'))
        if not public:
            columns += ((10, 'context'),)
        if public:
            for name, default in (('speaker','A'), ('special_rules','')):
                if name=='speaker' and row.source_format=='gold':
                    continue
                value = getattr(row,name,default)
                if value != getattr(before,name,default):
                    changed = True
                    turn[name] = value
        for col, field in columns:
            if row[col] != before[col]:
                changed = True
                if field in new:
                    turn[field] = new[field]
                else:
                    turn.pop(field, None)
        if changed:
            if row[0] in protected or key(row) in protected:
                raise ValueError(f'第 {num} 行属于受保护范围，不能同步')
            turn['review'] = ''
    return result
