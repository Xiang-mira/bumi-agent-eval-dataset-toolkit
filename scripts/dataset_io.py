"""12 列交付主表及两种历史格式。旧审校器的 16 个内部位置只用于交换。"""
import hashlib
import json
import re
from pathlib import Path
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Side, Border
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter

from verify_export import BINARY_REVISIONS, PINS, REVISION as REV, LEGACY as LEGACY_REV

REVISIONS = tuple(name for version in PINS for name in (version, version[:7]))


def binary_revision(revision):
    return any(revision in (v, v[:7]) for v in BINARY_REVISIONS)


def revision_matches(batch, declared):
    """Compare only supported canonical revisions and their published short forms."""
    return batch in REVISIONS and declared in REVISIONS and batch[:7] == declared[:7]


SCENES = {'知识与学习': ['知识问答', '实时查询', '看图识物'], '闲聊与陪伴': ['日常交流', '交互控制'],
          '玩乐与互动': ['表演互动', '语言娱乐'], '行动与办事': ['设备管理', '提醒管理']}
PARENT = {task: s for s, tasks in SCENES.items() for task in tasks}
# Read-only historical labels are excluded from new batch planning.
HISTORICAL_TASKS = ('记忆检索','记忆管理')
TOOLS = """get_robot_status adjust_volume set_tts_voice sleep_conversation
capture_robot_camera locate_target identify_visible_people get_reminder_clock get_reminders create_reminder
modify_reminder cancel_reminder move_robot perform_robot_action execute_robot_plan stop_robot_motion
resume_robot_motion web_search render_output""".split()
DIM = dict(context_memory='上下文与记忆', tools='工具调用', reply='回复质量')
HEAD = ['用例 ID', '一级场景', '二级场景', '难度', '轮次', '对话文本', '预期回复',
        '正向答分点', '负向答分点', '评测维度', '上下文', "意图理解","上下文与记忆","工具决策","回复质量", '问题备注']
LEVELS = ['低', '中', '高']
CTX = ['同一会话', '跨会话记忆']
ORDER = [ 'context_memory', 'reply', 'tools']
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


PUBLIC_HEAD = '会话编号 一级场景 二级场景 难度 轮次 说话人 用户指令 参考回答 上下文与记忆 工具调用 回复质量 特殊判定规则'.split()
GOLD_HEAD = '会话编号 一级场景 二级场景 难度 轮次 用户指令 参考回答 意图理解 上下文记忆 工具决策 回复质量 特殊判定规则'.split()
FORMATS = {'current':PUBLIC_HEAD,'gold':GOLD_HEAD,'legacy':HEAD}


class GridRow(list):
    """Keep source cells, including retired labels, for lossless historical review."""
    def __init__(self, values, speaker='A', special_rules='N/A', source_format='draft', source_cells=None):
        super().__init__(values)
        self.speaker=speaker
        self.special_rules=special_rules
        self.source_format=source_format
        self.source_cells=source_cells


def layout(header):
    norm=lambda cells:[clean(v).replace(' ','') for v in cells]
    for name,h in FORMATS.items():
        if norm(header[:len(h)]) == norm(h) and not any(clean(v) for v in header[len(h):]):
            return name
    raise ValueError('题头不匹配。支持新版 12 列、历史四维金表与旧 16 列，按完整列名及顺序识别。')


def import_row(values, fmt):
    if fmt=='legacy':
        r=values.copy()
        for k in (7,8):
            lines=[]
            for line in r[k].splitlines():
                if re.match(r'^\s*\d+[.．、]\s*意图理解\s*[｜|]',line):
                    continue
                line=re.sub(r'^(\s*\d+[.．、]\s*)工具决策(?=\s*[｜|])',r'\1工具调用',line)
                lines.append(line)
            if len(lines)!=len(r[k].splitlines()):
                lines=[re.sub(r'^\s*\d+',str(i),line) for i,line in enumerate(lines,1)]
            r[k]='\n'.join(lines)
        r[9]=','.join(d.replace('工具决策','工具调用') for d in labels(r[9]) if d!='意图理解')
        r[11]=r[11] or 'N/A'
        return GridRow(r,source_format=fmt,source_cells=values)
    current=fmt=='current'
    cells=values[8:11]
    pts={}
    for dim,v in zip(DIM,cells):
        if v and v!='N/A':
            bits=re.split('(?=['+CIRC+'])',v.strip())
            entries=[b.strip() for b in bits if b.strip()]
            pts[dim]=[{'yes':b[1:].strip() if b[0] in CIRC else b} for b in entries]
    row=[*values[:5],*values[6 if current else 5:8 if current else 7],render_points(pts,'yes'),'',
         ','.join(DIM[k] for k in pts),'','N/A',*['' if k in pts else 'N/A' for k in DIM],'']
    return GridRow(row,values[5] if current else 'A',values[11],fmt,values)


def public_row(row):
    if getattr(row,'source_format','')=='current' and row.source_cells:
        return row.source_cells.copy()
    groups={}
    for line in row[7].splitlines():
        m=re.match(r'^\s*\d+[.．、]\s*([^｜|]+?)\s*[｜|]\s*(.*)',line)
        if m:
            groups[m[1].replace('工具决策','工具调用')]=re.sub(r'\s+(?=['+CIRC+'])','\n',m[2])
    return [*row[:5],getattr(row,'speaker','A'),*row[5:7],*[groups.get(d,'N/A') for d in DIM.values()],
            getattr(row,'special_rules','N/A')]


def display_row(row, fmt='current'):
    if getattr(row,'source_format','')==fmt and row.source_cells:
        return row.source_cells.copy()
    x=public_row(row)
    if fmt=='current':
        return x
    if x[5]!='A':
        raise ValueError('历史模板不能保留多人身份，请使用含说话人的新版模板')
    if fmt=='gold':
        return [*x[:5],*x[6:8],'N/A',*x[8:]]
    if x[11]!='N/A':
        raise ValueError('旧 16 列模板无法承载特殊判定规则，请使用新版模板')
    result=list(row)
    for k in (7,8,9):
        result[k]=result[k].replace('工具调用','工具决策') if k==9 else re.sub(
            r'(?m)^(\d+\. )工具调用｜',r'\1工具决策｜',result[k])
    return result


def grid_rows(data, *, excel=False, max_rows=100000):
    rows=[]
    fmt=None
    for num,row in enumerate(data,1):
        if num>max_rows+1:
            raise ValueError(f'工作表超过 {max_rows} 行，请分批检查')
        if not isinstance(row,(list,tuple)) or any(isinstance(v,(dict,list)) for v in row):
            raise ValueError(f'第 {num} 行不是二维表格数据')
        if num==1:
            fmt=layout(row)
            width=len(FORMATS[fmt])
            continue
        if any(clean(v) for v in row[width:]):
            raise ValueError(f'第 {num} 行表头范围后有非空字段，请核对列位置')
        if not any(clean(v) for v in row):
            continue
        if not excel and len(row)!=width:
            raise ValueError(f'第 {num} 行须显式给出 {width} 列，空值用空字符串')
        for col,value in enumerate(row[:width],1):
            if isinstance(value,str) and value!=value.strip():
                raise ValueError(f'{get_column_letter(col)}{num} 有首尾空白，请核实原文后再对账')
        values=[clean(v) for v in row[:width]]+['']*max(0,width-len(row))
        rows.append((num,import_row(values,fmt)))
    if fmt is None:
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
                       clean(t.cell(1, 1).value).replace(' ', '') in ('用例ID','会话编号'))]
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
        scene = PARENT.get(task, '')
        if task in HISTORICAL_TASKS and doc.get('legacy_archive'):
            scene = '个性化记忆'
        r = [clean(case.get('sample_id')), scene, task, clean(t.get('difficulty')), f'T{n:02}',
             clean(t.get('text')), clean(t.get('reply')), render_points(pts, 'yes'), render_points(pts, 'no'),
             ','.join(DIM[k] for k in DIM if pts.get(k)), clean(t.get('context')),
             'N/A', *['' if pts.get(d) else 'N/A' for d in DIM], '']
        r=GridRow(r,t.get('speaker','A'),t.get('special_rules','N/A'))
        rows.append((len(rows)+2, r))
    return rows


def main_table(folder,rows):
    # The JSON is a dense grid. Physical worksheet row numbers need not be dense.
    path=Path(folder)/'dataset.json'
    expected=[PUBLIC_HEAD]+[public_row(row) for _,row in rows]
    save(path,expected)
    if read_json(path)!=expected or [public_row(r) for _,r in read_grid(path)]!=expected[1:]:
        raise ValueError('主表 JSON 回读不一致')
    return path


def workbook(path, rows, template=None, sheet=None, *, pending=None, fmt="current"):
    if template:
        book = load_workbook(template)
        tab = book[sheet] if sheet else book.active
        fmt=layout([c.value for c in tab[1]])
        if any(clean(v) for row in tab.iter_rows(min_row=2,values_only=True) for v in row):
            raise ValueError('仅支持表头匹配的空白 xlsx 模板')
        if '评分准则' in book.sheetnames and book['评分准则'] is not tab:
            book.remove(book['评分准则'])
        if tab.merged_cells.ranges:
            raise ValueError('主表需保留一轮一行，请用未合并的空白模板')
    else:
        book = Workbook()
        tab = book.active
        tab.title = '评测数据集'
        tab.append(FORMATS[fmt])
        for i, w in enumerate([18,17,17,9,9,10,48,42,44,52,48,46] if fmt=="current" else [18, 17, 17, 9, 9, 46, 40, 57, 54, 24, 17, 14, 18, 14, 14, 28], 1):
            tab.column_dimensions[get_column_letter(i)].width = w
        tab.row_dimensions[1].height = 30
        choices_by_col={'B':SCENES,'D':LEVELS}
        if fmt=='current':
            choices_by_col['F']=['A','B','C']
        for col, choices in choices_by_col.items():
            dv = DataValidation(type='list', formula1='"'+','.join(choices) +
                                '"', allow_blank=True, showErrorMessage=True)
            if col=='J':
                dv.showErrorMessage=False  # Multi-dimension text remains valid.
            dv.error = '请从有效选项中选择'
            tab.add_data_validation(dv)
            dv.add(f'{col}2:{col}1048576')
        for scene,tasks in SCENES.items():
            for col,items in [('C',tasks)]:
                cells=' '.join(f'{col}{n}' for n,r in rows if r[1]==scene)
                if cells:
                    tab.add_data_validation(DataValidation(type='list',formula1='"'+','.join(items)+'"',
                                                           allow_blank=True,showErrorMessage=True,sqref=cells))
        tab.freeze_panes = 'C2'
        tab.sheet_view.showGridLines = False
    edge = Side(style='thin', color='CFDDD6')
    border = Border(left=edge, right=edge, top=edge, bottom=edge)
    rendered=[(n,display_row(row,fmt)) for n,row in rows]
    for i, row in [(1, FORMATS[fmt]), *rendered]:
        if i > 1:
            import math
            import unicodedata

            def wrapped(j):
                width = max(10, tab.column_dimensions[get_column_letter(j+1)].width-2)
                return sum(max(1, math.ceil(sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in l)/width)) for l in row[j].split('\n'))
            tab.row_dimensions[i].height = min(405, max(58, 18*max(wrapped(j) for j in range(5,len(row)))+16))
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
                7, 8, 9, 10, 11, 12, 16) else 'left', vertical='center', wrap_text=True)
            cell.fill = PatternFill('solid', fgColor='164D3D' if header else 'E8F5EC' if j == 2 else 'FFFFFF')
    from openpyxl.worksheet.filters import AutoFilter
    tab.auto_filter = AutoFilter(ref=f'A1:{get_column_letter(len(FORMATS[fmt]))}{max((n for n,_ in rows),default=2)}')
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
    if [(n,row.source_cells) for n,row in saved_rows] != rendered:
        raise ValueError('保存后回读与原题库不一致，停止交付')
