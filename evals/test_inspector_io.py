"""运行 python -B -X utf8 -m unittest discover -s evals -p test_inspector_io.py。"""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import stat
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import inspector_io as reader  # noqa: E402
from dataset_io import HEAD, make_grid, read_json  # noqa: E402


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode('utf-8')


def grid(rows):
    return encode([HEAD, *(row for _, row in rows)])


def zipped(files):
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def excel(rows, second=False):
    buffer = BytesIO()
    book = Workbook()
    tab = book.active
    tab.title = '题库'
    tab.append(HEAD)
    for _, row in rows:
        tab.append(row)
    tab.row_dimensions[3].hidden = True
    tab.auto_filter.ref = tab.dimensions
    if second:
        book.copy_worksheet(tab).title = '旧版'
    book.save(buffer)
    book.close()
    return buffer.getvalue()


class InspectorIO(unittest.TestCase):
    def setUp(self):
        self.doc = read_json(ROOT / 'assets/example.json')
        self.rows = make_grid(self.doc)
        self.rem = read_json(ROOT / 'assets/reminder-draft.json')
        self.report = {'coverage': {'turns': 7}, 'counts': {'error': 0}, 'issues': []}
        self.platform = read_json(ROOT / 'evals/reminder.json')

    def test_draft_and_readonly_inputs(self):
        for name, obj, kind in [('自定义.json', self.doc, 'draft'),
                                ('report.json', self.report, 'report'),
                                ('agent-001.json', self.platform, 'platform')]:
            with self.subTest(kind):
                result = reader.load_inputs({name: b'\xef\xbb\xbf' + encode(obj)})
                self.assertEqual(set(result), {'kind', 'rows', 'doc', 'notes', 'platform', 'report'})
                self.assertEqual(result['kind'], kind)
                self.assertEqual(result['rows'], self.rows if kind == 'draft' else [])
                self.assertEqual(result['doc'], obj if kind == 'draft' else None)
                self.assertEqual(result['platform'], obj if kind == 'platform' else None)
                self.assertEqual(result['report'], obj if kind == 'report' else None)

    def test_sheet_skeleton_does_not_invent(self):
        for name, data in [('表格.json', grid(self.rows)), ('主表.xlsx', excel(self.rows))]:
            with self.subTest(name):
                parsed = reader.load_inputs({name: data})
                self.assertEqual(parsed['kind'], 'sheet')
                self.assertEqual(parsed['rows'], self.rows)
                self.assertEqual(make_grid(parsed['doc']), self.rows)
                self.assertNotIn('schema', parsed['doc']['batch'])
                self.assertNotIn('tool_policy', parsed['doc']['cases'][0]['turns'][0])
                self.assertNotIn('completion', parsed['doc']['cases'][0])
                self.assertNotIn('basis', parsed['doc']['cases'][0]['turns'][0])
                self.assertTrue(parsed['notes'])

    def test_hidden_rows_formula_and_sheet_choice(self):
        self.rows[1][1][5] = '=1+2'
        raw = excel(self.rows, second=True)
        with self.assertRaisesRegex(ValueError, '分页'):
            reader.load_inputs({'a.xlsx': raw})
        parsed = reader.load_inputs({'a.xlsx': raw}, sheet='题库')
        self.assertEqual(parsed['rows'], self.rows)
        self.assertEqual(parsed['rows'][1][1][5], '=1+2')
        with self.assertRaisesRegex(ValueError, '分页'):
            reader.load_inputs({'a.xlsx': raw}, sheet='不存在')

    def test_grid_row_numbers_and_lossless_gate(self):
        rows = [HEAD, [], *[r for _, r in self.rows]]
        self.assertEqual(reader.load_inputs({'a.json': encode(rows)})['rows'][0][0], 3)
        for col, value in ((0, 'Session-009'), (1, '玩乐与互动'), (4, 'T02'), (7, '正向'),
                           (9, '上下文与记忆'), (11, '2'), (13, 'N/A'), (15, '运行备注'), (15, 'N/A')):
            with self.subTest(col=col, value=value):
                broken = deepcopy(self.rows)
                broken[0][1][col] = value
                result = reader.load_inputs({'a.json': grid(broken)})
                self.assertIsNone(result['doc'])
                self.assertEqual(result['rows'], broken)
                self.assertIn('只读', result['notes'][0])

    def test_import_build_and_release_without_replacing_originals(self):
        rows = make_grid(self.rem)
        rows[0][1][5] = '已改动的原话。'
        files = {'draft.json': encode(self.rem), 'dataset.xlsx': excel(rows),
                 'report.json': encode(self.report), 'report.md': b'# report'}
        for is_zip in (False, True):
            with self.subTest(is_zip=is_zip):
                if is_zip:
                    full = {**files, 'manifest.json': b'{}', 'mapping.json': b'[]',
                            'platform/agent-001.json': encode(self.platform), 'history.json': b'[]'}
                    files = {'交付.zip': zipped({'正式交付/' + k: v for k, v in full.items()})}
                loaded = reader.load_inputs(files)
                self.assertEqual(loaded['kind'], 'paired')
                self.assertEqual(loaded['doc'], self.rem)
                self.assertEqual(loaded['rows'], rows)
                self.assertEqual(loaded['report'], self.report)
                self.assertIsNone(loaded['platform'])
                self.assertIn('不一致', ''.join(loaded['notes']))

    def test_pair_retains_wrong_turn_and_scores_for_comparison(self):
        self.rows[1][1][4] = 'T07'
        self.rows[1][1][11] = '0'
        self.rows[1][1][15] = '原表有运行记录。'
        files = {'规则/草稿.json': encode(self.doc), '题库/主表.json': grid(self.rows)}
        loaded = reader.load_inputs(files)
        self.assertEqual(loaded['kind'], 'paired')
        self.assertIn('不同目录', ''.join(loaded['notes']))
        self.assertIn('不一致', ''.join(loaded['notes']))
        with self.assertRaisesRegex(ValueError, '编号'):
            reader.reconcile_grid(loaded['doc'], loaded['rows'])
        self.assertEqual(loaded['doc'], self.doc)
        self.assertEqual(loaded['rows'], self.rows)

    def test_reject_invalid_and_ambiguous_inputs(self):
        raw = encode(self.doc)
        cases = [
            {}, {'x.json': b'{"batch": {}, "cases": [], "batch": {}}'},
            {'x.json': b'{"batch": {"a": 2, "a": 3}, "cases": []}'},
            {'x.json': b'{"batch": {"a": NaN}, "cases": []}'},
            {'x.json': b'{"batch": {"a": 1e999}, "cases": []}'},
            {'x.json': b'{"batch": {}, "cases": [], "issues": []}'},
            {'x.json': b'{"batch": [], "cases": []}'}, {'x.json': b'{}'},
            {'x.json': b'\xff'}, {'x.json': b'{'}, {'x.json': b'[]'}, {'x.json': b'null'},
            {'x.json': encode([HEAD, [''] * 16 + ['extra']])},
            {'x.json': encode([HEAD, [{'extra': 'not a scalar'}]])},
            {'x.xlsx': b'damaged'}, {'x.zip': b'unknown'}, {'bad.cmd': raw},
            {'a.json': raw, 'b.json': raw}, {'a.json': grid(self.rows), 'b.xlsx': excel(self.rows)},
            {'a.json': encode(self.platform), 'b.json': raw},
            {'a.json': encode(self.platform), 'b.json': encode(self.platform)},
            {'a.zip': zipped({'a.json': raw, 'b/c.json': raw})},
        ]
        for n, files in enumerate(cases):
            with self.subTest(n=n), self.assertRaises(ValueError):
                reader.load_inputs(files)

    def test_archive_safety(self):
        raw = encode(self.doc)
        link = ZipInfo('link.json')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for files in ({'../x.json': raw}, {'/x.json': raw}, {'C:/x.json': raw},
                      {'..\\x.json': raw}, {link: raw}, {'a.zip': zipped({'x.json': raw})},
                      {'A.json': raw, 'a.json': raw}, {'a.json': raw, 'h.py': b'raise Exception()'}):
            with self.subTest(files=list(files)), self.assertRaises(ValueError):
                reader.load_inputs({'a.zip': zipped(files)})
        # Windows 的 zipfile 在写入时会规范化路径。直接检查保存成反斜杠的文件名。
        bad_name = zipped({'aa/x.json': raw}).replace(b'aa/x.json', br'..\x.json')
        with self.assertRaises(ValueError):
            reader.load_inputs({'a.zip': bad_name})
        with patch.object(reader, 'MAX_EXPANDED', len(raw) - 1), self.assertRaises(ValueError):
            reader.load_inputs({'a.zip': zipped({'draft.json': raw})})
        with patch.object(reader, 'MAX_ROWS', 6), self.assertRaises(ValueError):
            reader.load_inputs({'draft.json': raw})
        with patch.object(reader, 'MAX_INPUT', len(raw) - 1), self.assertRaises(ValueError):
            reader.load_inputs({'a.json': raw})
        with self.assertRaisesRegex(ValueError, 'XML'):
            reader.load_inputs({'x.xlsx': zipped({'xl/workbook.xml': b'<!DOCTYPE doc>'})})

    def test_reconcile_preserves_rule_metadata_and_inputs(self):
        turn = self.rem['cases'][0]['turns'][0]
        turn['points']['reply'][0]['condition'] = {'branch': 'unique', 'when': 'met'}
        snapshot = deepcopy(self.rem)
        rows = make_grid(self.rem)
        rows[0][1][7] = rows[0][1][7].replace('按实际查询', '按本轮查询').replace('首先查取件提醒', '先查取件提醒')
        rows[0][1][8] = rows[0][1][8].replace('漏报复查结果', '未报复查结果')
        rows[0][1][6] = '重新查过了，四十五分钟后提醒你去西门取件。'
        changed = reader.reconcile_grid(self.rem, rows)
        self.assertEqual(self.rem, snapshot)
        self.assertEqual(make_grid(changed), rows)
        current = changed['cases'][0]['turns'][0]
        self.assertEqual(current['review'], '')
        for field in ('branches', 'tool_policy', 'tool_score_groups', 'rules', 'normal'):
            self.assertEqual(current[field], turn[field])
        for field in ('condition', 'id', 'evidence'):
            self.assertEqual(current['points']['reply'][0][field], turn['points']['reply'][0][field])
        self.assertEqual(changed['cases'][0]['completion'], self.rem['cases'][0]['completion'])

    def test_reconcile_only_changed_turn_and_do_not_guess_difficulty_basis(self):
        self.assertEqual(reader.reconcile_grid(self.doc, self.rows), self.doc)
        self.rows[0][1][9] = '工具决策、意图理解、回复质量'
        self.assertEqual(reader.reconcile_grid(self.doc, self.rows), self.doc)
        self.rows[0][1][3] = '高'
        merged = reader.reconcile_grid(self.doc, self.rows)
        self.assertEqual(merged['cases'][1:], self.doc['cases'][1:])
        self.assertEqual(merged['cases'][0]['turns'][0]['basis'], self.doc['cases'][0]['turns'][0]['basis'])
        self.assertEqual(merged['cases'][0]['turns'][0]['difficulty'], '高')
        self.assertEqual(merged['cases'][0]['turns'][0]['review'], '')

    def test_reconcile_rejects_ambiguous_changes(self):
        for col, value in ((0, 'Session-002'), (4, 'T02'), (7, '正向'), (9, '意图理解'),
                           (11, '1'), (12, ''), (15, '已评分')):
            rows = deepcopy(self.rows)
            rows[0][1][col] = value
            with self.subTest(col=col), self.assertRaises(ValueError):
                reader.reconcile_grid(self.doc, rows)
        with self.assertRaises(ValueError):
            reader.reconcile_grid(self.doc, self.rows[:-1])
        for reverse in (False, True):
            rem = deepcopy(self.rem)
            group = rem['cases'][0]['turns'][0]['points']['tools']
            if reverse:
                group.reverse()
            else:
                group.pop()
            with self.subTest(reverse=reverse), self.assertRaises(ValueError):
                reader.reconcile_grid(self.rem, make_grid(rem))
        self.doc['batch']['protect'] = ['Session-001']
        self.rows[0][1][5] = '受保护内容已修改。'
        with self.assertRaisesRegex(ValueError, '保护'):
            reader.reconcile_grid(self.doc, self.rows)


if __name__ == '__main__':
    unittest.main()
