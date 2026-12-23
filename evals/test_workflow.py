"""Run with python -B -X utf8 -m unittest discover -s evals."""
from openpyxl import load_workbook
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
import contextlib
from unittest.mock import patch
from copy import deepcopy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from review_report import coverage  # noqa: E402
from dataset_io import read_json, make_grid, save, workbook, sha, REV  # noqa: E402
import export_platform  # noqa: E402
import bumi  # noqa: E402


def codes(d):
    items = []
    bumi.check(d, make_grid(d), items)
    return {x['code'] for x in items}


class Workflow(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.doc = read_json(ROOT/'assets/example.json')
        self.rem = read_json(ROOT/'assets/reminder-draft.json')
        self.first = self.doc['cases'][0]['turns'][0]
        self.last = self.doc['cases'][-1]['turns'][-1]

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return bumi.run(bumi.parser().parse_args(list(map(str, args))))

    def test_batch_counts(self):
        self.assertFalse(codes(self.doc))
        self.assertFalse(codes(self.rem))
        cov = coverage(make_grid(self.doc), self.doc)
        self.assertEqual((cov['sessions'], cov['turns'], cov['normal_requests']), (5, 7, 3))
        self.assertEqual(coverage(make_grid(self.rem), self.rem)['tools']['get_reminders']['requests'], 2)
        self.doc['batch']['quotas']['tools'] = {'get_robot_status': 1}
        self.assertIn('QUOTA-01', codes(self.doc))

    def test_difficulty(self):
        for v in ('', 'N/A', '普通'):
            self.first['difficulty'] = v
            self.assertIn('DIFF-01', codes(self.doc))
        self.first['difficulty'] = '高'
        self.assertIn('DIFF-03', codes(self.doc))
        self.first['difficulty'] = '中'
        self.first.pop('basis')
        self.assertIn('DIFF-02', codes(self.doc))
        self.first['points'].pop('tools')
        self.first.pop('tool_policy')
        self.assertIn('DIFF-02', codes(self.doc))

    def test_no_relabel(self):
        self.first.pop('basis')
        self.assertIn('DIFF-02', codes(self.doc))
        self.rem['cases'][0]['turns'][0]['difficulty'] = '低'
        self.assertIn('DIFF-03', codes(self.rem))

    def test_memory(self):
        self.last['sources'] = ['Session-005/T02']
        self.assertTrue({'MEM-34', 'REF-03'} <= codes(self.doc))
        self.last['sources'] = ['Session-005/T01']
        memory = read_json(ROOT/'evals/memory-draft.json')
        memory['batch']['memory'] = False
        self.assertIn('MEM-06', codes(memory))
        self.last.pop('context')
        self.assertIn('MEM-01', codes(self.doc))

    def test_bad_policy(self):
        t = self.rem['cases'][0]['turns'][0]
        del t['tool_policy']['calls'][1]['condition']
        self.assertIn('BR-02', codes(self.rem))
        t['tool_policy']['calls'][0]['name'] = 'set_output_light'
        self.assertIn('TOOL-02', codes(self.rem))
        t['tool_policy']['calls'][0]['name'] = 'render_output'
        self.assertIn('TOOL-05', codes(self.rem))
        t['tool_score_groups'].pop()
        self.assertIn('TOOL-14', codes(self.rem))

    def test_optional_short_path(self):
        t = self.first
        t['points']['tools'] = [['可选查询设备状态。', '擅自修改音量。']]
        t['tool_policy'] = dict(mode='optional', calls=[dict(name='get_robot_status', arguments={})])
        self.assertNotIn('DIFF-03', codes(self.doc))
        t['normal'] = [0]
        self.assertIn('TOOL-06', codes(self.doc))

    def test_reuse_requires_review_not_false_fail(self):
        recent = self.doc['cases'][3]['turns'][1]
        recent['text'] = '刚才的音量是多少。'
        self.assertIn('REUSE-01', codes(self.doc))
        recent['text'] = '我刚碰了音量键，请重新看一下音量。'
        self.assertNotIn('REUSE-01', codes(self.doc))

    def test_forbidden_and_unavailable(self):
        t = self.doc['cases'][3]['turns'][1]
        t['tool_policy']['calls'][1]['name'] = 'web_search'
        t.pop('evidence')
        self.assertTrue({'TOOL-03', 'TOOL-04', 'SRC-01'} <= codes(self.doc))

    def test_no_unknown_leak(self):
        d = self.doc
        cases, mapping = export_platform.project(d)
        self.assertEqual(len(mapping), 7)
        self.assertEqual(cases[-1]['turns'][1]['checks'][0]['contextScope'], 'session')
        memory, _ = export_platform.project(read_json(ROOT/'evals/memory-draft.json'))
        self.assertEqual(memory[-1]['turns'][-1]['checks'][0]['contextScope'], 'memory')
        for c in cases:
            for t in c['turns']:
                self.assertFalse(set(t) & {'difficulty', 'basis', 'reply', 'review', 'sources', 'points',
                                            'memory', 'speaker', 'security'})
        self.assertEqual(export_platform.project(self.rem)[0], read_json(ROOT/'evals/reminder.json')['cases'])

    def test_xlsx_hidden_rows_and_literal_formula(self):
        self.first['text'] = '=1+1'
        file = self.tmp/'x.xlsx'
        workbook(file, make_grid(self.doc))
        wb = load_workbook(file)
        ws = wb.active
        self.assertEqual(ws['F2'].value, 'A')
        self.assertEqual((ws['G2'].data_type, ws['G2'].value), ('s', '=1+1'))
        ws.row_dimensions[3].hidden = True
        ws['D3'] = ''
        ws.auto_filter.add_filter_column(1, ['行动与办事'])
        wb.save(file)
        wb.close()
        before = sha(file)
        self.assertEqual(self.cli('audit', file, '--out', self.tmp/'a'), 2)
        a = read_json(self.tmp/'a/report.json')
        self.assertEqual(a['coverage']['turns'], 7)
        self.assertIn('DIFF-01', a['issue_counts'])
        self.assertEqual(before, sha(file))

    def test_extract(self):
        rows = make_grid(self.doc)
        self.assertEqual(make_grid(bumi.extract(rows)), rows)
        self.assertIn('MAP-01', codes(bumi.extract(rows)))

    def test_sync(self):
        file = self.tmp/'x.xlsx'
        self.first['reply'] = '我改过这句。'
        workbook(file, make_grid(self.doc))
        result = self.cli('export', file, '--spec', ROOT/'assets/example.json', '--out', self.tmp/'blocked')
        self.assertEqual(result, 2)
        self.assertFalse((self.tmp/'blocked/正式交付').exists())
        self.assertIn('SYNC-02', read_json(self.tmp/'blocked/report.json')['issue_counts'])

    def test_platform_only(self):
        self.assertEqual(self.cli('audit', ROOT/'evals/reminder.json', '--out', self.tmp/'only'), 2)
        self.assertEqual(read_json(self.tmp/'only/report.json')['issue_counts'], {'SCOPE-02': 1})

    def test_protect(self):
        self.doc['cases'][-1]['turns'][0]['sources'] = ['Session-002/T01']
        updated = deepcopy(self.doc)
        updated['cases'][1]['turns'][0]['text'] = '对话有改动。'
        found = []
        diff = bumi.changes_from(self.doc, updated, found, 'revise', ['Session-002'], None)
        self.assertEqual(diff[0]['fields'], ['F'])
        self.assertTrue({'PROTECT-01', 'LINK-01'} <= {x['code'] for x in found})
        found = []
        bumi.changes_from(self.doc, updated, found, 'append', None, None)
        self.assertIn('PROTECT-01', {x['code'] for x in found})

    def test_gate_one_failure_out_of_500(self):
        template = self.doc['cases'][1]
        d = dict(batch=dict(turns=500, revision=REV, schema='v3'), cases=[])
        for i in range(500):
            c = deepcopy(template)
            c['sample_id'] = f'Session-{i+1:03}'
            c['turns'][0]['text'] = str(i)+c['turns'][0]['text']
            d['cases'].append(c)
        t = d['cases'][-1]['turns'][0]
        t['points'] = {'reply': [dict(yes='回应喜悦。',no='忽略喜悦。',category='任务满足度')]}
        del t['basis']
        save(self.tmp/'draft.json', d)
        save(self.tmp/'grid.json', [bumi.HEAD]+[r for _, r in make_grid(d)])
        out = self.tmp/'bad'
        with patch.object(bumi, 'release') as release:
            self.assertEqual(self.cli('export', self.tmp/'grid.json',
                             '--spec', self.tmp/'draft.json', '--out', out), 2)
            release.assert_not_called()
        self.assertEqual(read_json(out/'report.json')['issue_counts'], {'DIFF-02': 1})
        self.assertFalse((out/'正式交付').exists())

    def test_failure_last_package(self):
        staged = []

        def fail_at_end(doc, folder, repo):
            f = folder/'first.json'
            f.write_text('[]', encoding='utf-8')
            staged.append(f)
            raise ValueError('末包失败')
        with patch.object(export_platform, 'emit', fail_at_end):
            with self.assertRaises(ValueError):
                export_platform.release(self.doc, self.tmp, 'offline')
        self.assertFalse((self.tmp/'正式交付').exists())
        self.assertFalse(staged[0].exists())

    def test_whole_dependency_groups(self):
        self.doc['cases'][-1]['turns'][0]['sources'] = ['Session-002/T01']
        c, _ = export_platform.project(self.doc)
        self.assertEqual([len(group) for group in export_platform.chunks(c, self.doc)], [1, 4])
        memory = read_json(ROOT/'evals/memory-draft.json')
        self.assertEqual([len(g) for g in export_platform.chunks(export_platform.project(memory)[0], memory)], [2])

        def probe(file, repo, revision):
            cases = read_json(file)['cases']
            if len(cases) > 4:
                raise ValueError('SIZE_LIMIT: 合成边界')
            return dict(version='bumi-agent-dataset-v3', cases=len(cases), turns=sum(len(c['turns']) for c in cases), sha256=sha(file))
        packages, _ = export_platform.emit(self.doc, self.tmp, 'dummy', probe)
        self.assertEqual([p['cases'] for p in packages], [1, 4])

    def test_real_export(self):
        folder = self.tmp/'draft'
        self.assertEqual(self.cli('build', ROOT/'assets/example.json', '--out', folder), 0)
        # A physical gap before Session-002 must survive in source_row, not in platform indexes.
        book = load_workbook(folder/'dataset.xlsx')
        book.active.insert_rows(3)
        book.save(folder/'dataset.xlsx')
        book.close()
        folder2 = self.tmp/'export'
        repo = os.environ.get('BUMI_PLATFORM_REPO', Path.home()/'.codex'/('bumi-platform-'+REV[:7]))
        self.assertEqual(self.cli('export', folder/'dataset.xlsx', '--spec',
                         folder/'draft.json', '--out', folder2, '--repo', repo), 0)
        full = folder2/'正式交付'
        second = read_json(full/'mapping.json')[1]
        self.assertEqual((second['source_row'], second['row']), (4, 3))
        manifest = read_json(full/'manifest.json')
        self.assertEqual((manifest['sessions'], manifest['rows']), (5, 7))
        self.assertTrue(all(sha(full/name) == v for name, v in manifest['files'].items()))


if __name__ == '__main__':
    unittest.main()
