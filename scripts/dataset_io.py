"""题库、16 列工作表及平台语义考点的共用读写。"""
import hashlib
import json
import re
from pathlib import Path
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Side, Border
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter

REV = '51139b762f7cd19f1b44718f0231adee39690bcb'
SCENES = {'知识与学习': ['知识问答', '实时查询', '看图识物'], '闲聊与陪伴': ['日常交流', '交互控制'],
          '玩乐与互动': ['表演互动', '语言娱乐'], '行动与办事': ['设备管理', '提醒管理'], '个性化记忆': ['记忆管理', '记忆检索']}
PARENT = {task: s for s, tasks in SCENES.items() for task in tasks}
TOOLS = """get_robot_status adjust_volume set_tts_voice sleep_conversation
capture_robot_camera locate_target identify_visible_people get_reminder_clock get_reminders create_reminder
modify_reminder cancel_reminder move_robot perform_robot_action execute_robot_plan stop_robot_motion
resume_robot_motion web_search render_output""".split()
DIM = dict(intent='意图理解', context_memory='上下文与记忆', tools='工具决策', reply='回复质量')
HEAD = ['用例 ID', '一级场景', '二级场景', '难度', '轮次', '对话文本', '预期回复',
        '正向答分点', '负向答分点', '评测维度', '上下文', *DIM.values(), '问题备注']
LEVELS = ['低', '中', '高']
CTX = ['同一会话', '跨会话记忆']
ORDER = ['intent', 'context_memory', 'reply', 'tools']
CIRC = '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳'


def clean(s):
    return '' if s is None else str(s).strip()


def pairs(p):
    d = {}
    for k, v in p:
        if k in d:
            raise ValueError(f'JSON 键重复 {k}')
        d[k] = v
    return d


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'), object_pairs_hook=pairs,
                      parse_constant=lambda x: (_ for _ in ()).throw(ValueError('非法数值 '+x)))


def save(path, obj, compact=False):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=None if compact else 2,
                                     separators=(',', ':') if compact else None)+'\n', encoding='utf-8')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def key(row):
    return row[0]+'/'+row[4]


def labels(v):
    return [x.strip() for x in re.split(r'[,，、;；\n]', v) if x.strip()]


def grid_rows(data, *, excel=False, max_rows=100000):
    """Keep source coordinates. Excel omits trailing empty cells in its XML."""
    rows = []
    num = 0
    for num, row in enumerate(data, 1):
        if num > max_rows + 1:
            raise ValueError(f'工作表超过 {max_rows} 行，请分批检查')
        if not isinstance(row, (list, tuple)) or any(isinstance(v, (dict, list)) for v in row):
            raise ValueError(f'第 {num} 行不是二维表格数据')
        if any(clean(v) for v in row[16:]):
            raise ValueError(f'第 {num} 行 P 列后有非空字段，请先核对表头')
        values = [clean(v) for v in row[:16]]
        if num == 1:
            if [v.replace(' ', '') for v in values] != [v.replace(' ', '') for v in HEAD]:
                raise ValueError('请使用 16 列标准题头，顺序为 ' + '、'.join(HEAD))
        elif any(values):
            if not excel and len(row) != len(HEAD):
                raise ValueError(f'第 {num} 行须显式给出 16 列，空值用空字符串')
            for col, value in enumerate(row[:16], 1):
                if isinstance(value, str) and value != value.strip():
                    raise ValueError(f'{get_column_letter(col)}{num} 有首尾空白，请核实原文后再对账')
            rows.append((num, values + [''] * (16 - len(values))))
    if not num:
        raise ValueError('缺少标准题头')
    return rows


# The 16-column grid has no provenance column. Carry read-only origin in XLSX
# metadata so detached workbooks and their extracted drafts retain the restriction.
READ_ONLY_IDS = {'initial_report': 'bumi-initial-report-v1',
                 'local_demo': 'bumi-local-demo-v1', 'pending': 'bumi-pending-v1'}


def legacy_initial_layout(stream):
    """Recognize pre-marker initial reports without buffering an entire worksheet."""
    tail = b''
    frozen = protected = False
    while chunk := stream.read(65536):
        xml = tail + chunk.replace(b'\x00', b'')
        pane = xml.partition(b'<pane ')[2].partition(b'>')[0]
        protection = xml.partition(b'<sheetProtection ')[2].partition(b'>')[0]
        frozen |= b'topLeftCell="C2"' in pane and b'state="frozen"' in pane
        protected |= b'sheet="1"' in protection and b'autoFilter="0"' in protection
        if frozen and protected:
            return True
        # Both tags written by the legacy exporter are shorter than 1 KiB.
        tail = xml[-1024:]
    return False


def workbook_origin(book, tab, *, legacy=None, path=None):
    for kind, identifier in READ_ONLY_IDS.items():
        if book.properties.identifier == identifier:
            return kind
    if len(book.worksheets) == 1 and tab.title in ('首审原稿', '首审原稿·待处理'):
        if legacy is None and path is not None:
            from zipfile import ZipFile
            with ZipFile(path) as archive:
                name = 'xl/worksheets/sheet1.xml'
                if name in archive.namelist():
                    with archive.open(name) as stream:
                        legacy = legacy_initial_layout(stream)
        if legacy:
            return 'initial_report'
    return None


def read_grid(path, sheet=None):
    return read_grid_with_origin(path, sheet)[0]


def read_grid_with_origin(path, sheet=None):
    p = Path(path)
    if p.suffix.lower() in ('.xlsx', '.xlsm'):
        book = load_workbook(p, read_only=True, data_only=False, keep_links=False)
        try:
            options = [t for t in book.worksheets if (t.title == sheet if sheet else
                       clean(t.cell(1, 1).value).replace(' ', '') == '用例ID')]
            if len(options) != 1:
                raise ValueError('请用 --sheet 指定唯一题库分页')
            tab = options[0]
            tab.reset_dimensions()
            return grid_rows(tab.iter_rows(values_only=True), excel=True), workbook_origin(book, tab, path=p)
        finally:
            book.close()
    data = read_json(p)
    if not isinstance(data, list):
        raise ValueError('需要首行有题头的二维 JSON')
    return grid_rows(data), None


def point(item):
    if isinstance(item, list) and len(item) == 2:
        return dict(yes=item[0], no=item[1])
    if isinstance(item, dict):
        return item
    raise ValueError('答分点应为 [正向,负向] 或含 yes、no 的对象')


def iter_turns(doc):
    for case in doc['cases']:
        for n, t in enumerate(case['turns'], 1):
            yield case, n, t


def render_points(pts, side):
    lines = []
    for d in ORDER:
        if not pts.get(d):
            continue
        if len(pts[d]) > len(CIRC):
            raise ValueError('每维最多支持 20 个圈号，请核对是否过度拆分')
        parts = [CIRC[i]+' '+clean(point(v).get(side)) for i, v in enumerate(pts[d])]
        lines.append(f'{len(lines)+1}. {DIM[d]}｜'+' '.join(parts))
    return '\n'.join(lines)


def make_grid(doc):
    rows = []
    for case, n, t in iter_turns(doc):
        pts = t.get('points', {})
        task = clean(t.get('task'))
        r = [clean(case.get('sample_id')), PARENT.get(task, ''), task, clean(t.get('difficulty')), f'T{n:02}',
             clean(t.get('text')), clean(t.get('reply')), render_points(pts, 'yes'), render_points(pts, 'no'),
             ','.join(DIM[k] for k in DIM if pts.get(k)), clean(t.get('context')),
             *['' if pts.get(d) else 'N/A' for d in DIM], '']
        rows.append((len(rows)+2, r))
    return rows


def main_table(folder,rows):
    # The JSON is a dense grid. Physical worksheet row numbers need not be dense.
    path=Path(folder)/'dataset.json'
    expected=[HEAD]+[row for _,row in rows]
    save(path,expected)
    if read_json(path)!=expected or [r for _,r in read_grid(path)]!=expected[1:]:
        raise ValueError('16列主表 JSON 回读不一致')
    return path


def workbook(path, rows, template=None, sheet=None, *, pending=None):
    if template:
        book = load_workbook(template)
        tab = book[sheet] if sheet else book.active
        if [clean(tab.cell(1, i+1).value).replace(' ', '') for i in range(16)] != [x.replace(' ', '') for x in HEAD] or any(
                clean(v) for row in tab.iter_rows(min_row=2, values_only=True) for v in row):
            raise ValueError('仅支持表头匹配的空白 xlsx 模板')
        if '评分准则' in book.sheetnames and book['评分准则'] is not tab:
            book.remove(book['评分准则'])
        if tab.merged_cells.ranges:
            raise ValueError('主表需保留一轮一行，请用未合并的空白模板')
    else:
        book = Workbook()
        tab = book.active
        tab.title = '评测数据集'
        tab.append(HEAD)
        for i, w in enumerate([18, 17, 17, 9, 9, 46, 40, 57, 54, 24, 17, 14, 18, 14, 14, 28], 1):
            tab.column_dimensions[get_column_letter(i)].width = w
        tab.row_dimensions[1].height = 30
        for col, choices in {'B': SCENES, 'D': LEVELS, 'J': DIM.values(), **{k: ['0', '1', '2', 'N/A','待判','阻断'] for k in 'LMNO'}}.items():
            dv = DataValidation(type='list', formula1='"'+','.join(choices) +
                                '"', allow_blank=True, showErrorMessage=True)
            if col=='J':
                dv.showErrorMessage=False  # Multi-dimension text remains valid.
            dv.error = '请从有效选项中选择'
            tab.add_data_validation(dv)
            dv.add(f'{col}2:{col}1048576')
        for scene,tasks in SCENES.items():
            for col,items in [('C',tasks)]+([('K',CTX)] if scene=='个性化记忆' else []):
                cells=' '.join(f'{col}{n}' for n,r in rows if r[1]==scene)
                if cells:
                    tab.add_data_validation(DataValidation(type='list',formula1='"'+','.join(items)+'"',
                                                           allow_blank=True,showErrorMessage=True,sqref=cells))
        tab.freeze_panes = 'C2'
        tab.sheet_view.showGridLines = False
    edge = Side(style='thin', color='CFDDD6')
    border = Border(left=edge, right=edge, top=edge, bottom=edge)
    for i, row in [(1, HEAD), *rows]:
        if i > 1:
            import math
            import unicodedata

            def wrapped(j):
                width = max(10, tab.column_dimensions[get_column_letter(j+1)].width-2)
                return sum(max(1, math.ceil(sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in l)/width)) for l in row[j].split('\n'))
            tab.row_dimensions[i].height = min(405, max(58, 18*max(wrapped(j) for j in (5, 6, 7, 8, 9))+16))
            tab.row_dimensions[i].hidden = False
        for j, v in enumerate(row, 1):
            cell = tab.cell(i, j)
            if len(v) > 32767:
                raise ValueError(f'{i} 行第 {j} 列过长，Excel 会截断')
            cell.value = v or None
            if v:
                cell.data_type = 's'
            if template:
                if i > 2 and not cell.has_style:
                    from copy import copy
                    cell._style = copy(tab.cell(2, j)._style)
                continue
            header = i == 1
            cell.font = Font(name='Microsoft YaHei', size=10, bold=header, color='FFFFFF' if header else '183F33')
            cell.border = border
            cell.alignment = Alignment(horizontal='center' if header or j not in (
                6, 7, 8, 9, 16) else 'left', vertical='center', wrap_text=True)
            cell.fill = PatternFill('solid', fgColor='164D3D' if header else 'E8F5EC' if j == 2 else 'FFFFFF')
    from openpyxl.worksheet.filters import AutoFilter
    tab.auto_filter = AutoFilter(ref=f'A1:P{max((n for n,_ in rows),default=2)}')
    if pending is not None:
        kind = pending.get('kind') if isinstance(pending, dict) else None
        if kind not in ('initial_report', 'local_demo'):
            kind = 'pending'
        book.properties.identifier = READ_ONLY_IDS[kind]
        tab.protection.sheet = True
        tab.protection.autoFilter = False
    book.save(path)
    book.close()
    saved_rows, origin = read_grid_with_origin(path, tab.title)
    if pending is not None and origin != kind:
        raise ValueError('保存后工作簿缺少只读标识，停止交付')
    if saved_rows != rows:
        raise ValueError('保存后回读与原题库不一致，停止交付')
