"""Cross-entry regressions for audit, revisions, scoped feedback and sampling."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import bumi
from dataset_io import grid_rows, HEAD, public_row, read_grid, read_json, save, workbook, make_grid
from feedback import run
from inspector_io import load_inputs
from inspector_work import Work, archived_report, example
from review_state import blockers
from sample_cases import align_append, sample


def issues(doc):
    found = []
    bumi.check(doc, make_grid(doc), found)
    return found


class Integrity(unittest.TestCase):
    def setUp(self):
        self.doc = read_json(ROOT/'assets/example.json')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def test_stale_dimensions_and_original_rows(self):
        rows = make_grid(self.doc)
        rows = [(num + 1 if num > 2 else num, public_row(r)) for num, r in rows]
        # A workbook can include physical blank lines; write one in with openpyxl.
        from openpyxl import load_workbook
        p = self.folder/'source.xlsx'
        workbook(p, make_grid(self.doc))
        book = load_workbook(p)
        book.active.insert_rows(3)
        book.active.row_dimensions[9].hidden = True
        book.save(p)
        book.close()
        with ZipFile(BytesIO(p.read_bytes())) as src, ZipFile(p, 'w') as dst:
            for name in src.namelist():
                raw = src.read(name)
                if name == 'xl/worksheets/sheet1.xml':
                    self.assertIn(b'A1:L9', raw)
                    raw = raw.replace(b'A1:L9', b'A1:L8')
                dst.writestr(name, raw)
        for parsed in (read_grid(p), load_inputs({'x.xlsx': p.read_bytes()})['rows']):
            self.assertEqual([(n, public_row(r)) for n, r in parsed], rows)

    def test_short_rows_whitespace_and_notes(self):
        rows = make_grid(self.doc)
        with self.assertRaises(ValueError):
            grid_rows([HEAD, rows[0][1][:-2]])
        rows[0][1][15] = 'N/A'
        with self.assertRaises(ValueError):
            bumi.extract(rows)
        rows[0][1][5] += ' '
        with self.assertRaisesRegex(ValueError, 'F2'):
            grid_rows([HEAD, rows[0][1]])

    def test_hidden_changes_are_protected_and_logged(self):
        doc = deepcopy(self.doc)
        doc['batch'].update(schema='v2', timezone='Asia/Tokyo')
        doc['batch'].pop('turns')
        t = doc['cases'][0]['turns'][0]
        t['points']['reply'][0]['critical'] = not t['points']['reply'][0].get('critical')
        found = []
        changes = bumi.changes_from(self.doc, doc, found, 'revise', [], 'G')
        self.assertEqual({f for c in changes for f in c['fields']}, {'schema', 'timezone', 'turns', '配套规则'})
        self.assertEqual(len([i for i in found if i['code'] == 'PROTECT-01']), 4)

    def test_batch_domains(self):
        for field, bad, code in [('protect', ['Session-999'], 'CFG-04'),
                                 ('followups', ['Session-005/T03'], 'CFG-04'),
                                 ('execution', ['先执行 Session-999'], 'CFG-04'),
                                 ('timezone', 'Invalid/Zone', 'CFG-03'),
                                 ('tools', self.doc['batch']['tools'] * 2, 'TOOL-00'),
                                 ('quotas', {'tools': {'get_robot_stats': [0, 1]}}, 'QUOTA-02')]:
            with self.subTest(field=field):
                doc = deepcopy(self.doc)
                doc['batch'][field] = bad
                self.assertIn(code, {x['code'] for x in blockers(issues(doc))})
        self.assertFalse(issues(self.doc))

    def test_sample_execution_and_original_lineage(self):
        self.doc['batch']['execution'] = ['Session-003', 'Session-005/T01']
        part = sample(self.doc, 4)
        self.assertEqual(part['batch']['execution'], ['Session-002', 'Session-003/T01'])
        again = sample(part, 4)
        self.assertEqual(again['origin_map']['Session-005'], 'Session-003')
        self.assertEqual(again['renumber']['Session-003'], 'Session-003')
        self.assertFalse(issues(again))

    def test_memory_tail_append_rebases_protected_sources(self):
        self.doc['batch']['protect'] = ['Session-005/T02']
        b = deepcopy(self.doc)
        new = deepcopy(b['cases'][1])
        new['turns'][0]['text'] = '我的自行车修好了，陪我庆祝一下吧。'
        b['cases'].insert(3, new)
        for n, case in enumerate(b['cases'], 1):
            case['sample_id'] = f'Session-{n:03}'
        b['cases'][-1]['turns'][1]['sources'] = ['Session-006/T01']
        b['cases'][-1]['turns'][1]['memory'][0]['source'] = 'Session-006/T01'
        for group in b['cases'][4]['turns'][1]['tool_score_groups']:
            group['source']['row']+=1
        b['batch'].update(turns=8, sessions=6)
        old, protected, mapping = align_append(self.doc, b, ['Session-004'])
        self.assertEqual(protected, ['Session-005'])
        self.assertEqual(mapping['Session-005'], 'Session-006')
        self.assertEqual(b['batch']['protect'], ['Session-006/T02'])
        found = []
        bumi.changes_from(old, b, found, 'append', protected, None)
        self.assertFalse(found)
        b['cases'][-1]['turns'][0]['reply'] = '换掉了原题。'
        self.assertFalse(align_append(self.doc, b, [])[2])

    def test_order_scope(self):
        w = Work()
        w.load({'demo.json': json.dumps(example()).encode()}, demo=True)
        name, raw = w.attachment(dict(action='handoff', code='DIFF-03'))
        order = self.folder/name
        order.write_bytes(raw)
        run('prepare', order, self.folder/'input')
        doc = read_json(self.folder/'input/draft.json')
        doc['cases'][3]['turns'][1].update(difficulty='中', review='分别读取两项，旧值不算复查。')
        doc['cases'][0]['turns'][0]['reply'] = '顺便改动无关内容。'
        save(self.folder/'changed.json', doc)
        with self.assertRaisesRegex(ValueError, '超出修订单'):
            run('return', order, self.folder/'result', self.folder/'changed.json')

    def test_review_reimport_and_archive(self):
        self.doc['batch']['followups'] = ['Session-002/T01']
        finding, = issues(self.doc)
        w = Work()
        w.load({'draft.json': json.dumps(self.doc).encode()})
        for text in ('。', '正确！', 'OK', '。。。。', '12345', '已核验。'):
            with self.assertRaises(ValueError):
                w.change(dict(action='review', id=finding['id'], reason=text))
            self.doc['batch']['resolutions'] = {finding['id']: text}
            self.assertTrue(blockers(issues(self.doc)))
        reason = '已比对来源中的存放位置，位置和有效范围都没有变化。'
        report = w.change(dict(action='review', id=finding['id'], reason=reason))['report']
        entry, = archived_report(report)['issues']
        self.assertTrue(entry['reviewed'])
        self.assertEqual((entry['decision'], entry['id']), (reason, finding['id']))
        self.doc['cases'][0]['turns'][0]['review'] = '。'
        self.assertIn('REVIEW-02', {x['code'] for x in issues(self.doc)})
