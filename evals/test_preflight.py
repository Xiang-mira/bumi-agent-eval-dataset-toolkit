"""离线平台核验、逐轮映射、依赖分包和最终发布检查。"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from dataset_io import read_json, make_grid, save, workbook, sha  # noqa: E402
from review_report import write_report  # noqa: E402
import export_platform as exporter  # noqa: E402
from verify_export import REVISION  # noqa: E402

REPO = Path(os.environ.get('BUMI_PLATFORM_REPO', Path.home()/'.codex'/('bumi-platform-'+REVISION[:7])))


def simulated_limit(capacity):
    def verify(file, repo, revision):
        payload = read_json(file)
        cases = payload['cases']
        if len(cases) > capacity:
            raise ValueError('SIZE_LIMIT: 分包测试')
        return dict(version=payload['schemaVersion'], cases=len(cases),
                    turns=sum(len(c['turns']) for c in cases), sha256=sha(file))
    return verify


class PlatformPreflight(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.example = read_json(ROOT/'assets/example.json')
        self.reminder = read_json(ROOT/'assets/reminder-draft.json')

    def test_offline_receipt_only(self):
        seen = []
        emit = exporter.emit

        def track(doc, folder, repo):
            seen.append(folder)
            return emit(doc, folder, repo)
        with patch.object(exporter, 'emit', track):
            result = exporter.preflight(self.example, REPO)
        self.assertEqual((result['cases'], result['turns']), (5, 7))
        self.assertEqual(len(result['packages']), 1)
        self.assertFalse(result['packages'][0]['profile_checked'])
        self.assertFalse(seen[0].exists())
        packages, _ = exporter.emit(self.example, self.folder, REPO)
        self.assertEqual(result['packages'], packages)

    def test_identity_and_preload_are_not_platform_fields(self):
        for src in ('evals/memory-draft.json', 'assets/preload-example.json'):
            doc = read_json(ROOT / src)
            result = exporter.preflight(doc, REPO)
            self.assertEqual((result['cases'], result['turns']), (2, 12))
            self.assertEqual(result['packages'][0]['point_scoring'], 'binary')
            cases, _ = exporter.project(doc)
            for case in cases:
                for turn in case['turns']:
                    self.assertFalse(set(turn) & {'speaker', 'security', 'memory', 'memory_preload'})
                    self.assertTrue(all(c['dimension'] in ('context_memory', 'reply') for c in turn['checks']))

    def test_offline_parser_identifies_turn(self):
        turn = self.example['cases'][3]['turns'][1]
        turn['tool_policy']['calls'][0]['condition'] = {'when': 'met', 'branch': 'missing'}
        with self.assertRaisesRegex(ValueError, 'Session-004/T02.*分支'):
            exporter.preflight(self.example, REPO)

    def test_offline_backend_identifies_turn(self):
        self.example['cases'][3]['turns'][1]['rules'] = {'unknown': True}
        with self.assertRaisesRegex(ValueError, 'Session-004/T02.*unknown'):
            exporter.preflight(self.example, REPO)

    def test_tool_text_and_scoring_route(self):
        cases, links = exporter.project(self.reminder)
        self.assertEqual(cases, read_json(ROOT/'evals/reminder.json')['cases'])
        t = self.reminder['cases'][0]['turns'][0]
        linked = [p for p in links[0]['links'] if p['dimension'] == 'tools']
        self.assertEqual([[p['yes'], p['no']] for p in linked], t['points']['tools'])
        self.assertEqual([p['groups'] for p in linked], [['lookup'], ['change'], ['readback']])
        t['tool_score_groups'][2]['source']['row'] += 1
        with self.assertRaisesRegex(ValueError, 'Session-001/T01.*来源'):
            exporter.preflight(self.reminder, REPO)

    def test_projection_cannot_drop_negative(self):
        cases, mapping = exporter.project(self.reminder)
        cases[0]['turns'][0]['checks'][0]['requirement'] = mapping[0]['links'][0]['yes']
        with patch.object(exporter, 'project', return_value=(cases, mapping)):
            with self.assertRaisesRegex(ValueError, 'Session-001/T01.*正负判据'):
                exporter.preflight(self.reminder, REPO)

    def test_projected_branch_cannot_disappear(self):
        cases, mapping = exporter.project(self.reminder)
        cases[0]['turns'][0]['branches'].pop()
        with patch.object(exporter, 'project', return_value=(cases, mapping)):
            with self.assertRaisesRegex(ValueError, 'Session-001/T01.*branches'):
                exporter.preflight(self.reminder, REPO)

    def test_long_range_can_split_but_related_cases_stay_together(self):
        doc = read_json(ROOT / 'evals/memory-draft.json')
        # Place independent sessions between the source and its long read.
        independent = self.example['cases'][:3]
        for i, c in enumerate(independent, 3):
            c['sample_id'] = f'Session-{i:03}'
        doc['cases'][1:1] = independent
        packages, mapping = exporter.emit(doc, self.folder, None, simulated_limit(2))
        self.assertEqual(sum(p['cases'] for p in packages), 5)
        self.assertTrue(all(p['cases'] <= 2 for p in packages))
        by_id = {m['session']: m['package'] for m in mapping}
        self.assertEqual(by_id['Session-001'], by_id['Session-002'])
        for i, record in enumerate(mapping, 2):
            pack = read_json(self.folder/record['package'])
            sid = pack['cases'][record['case_in_package']-1]['sample_id']
            self.assertEqual((record['row'], record['session']), (i, sid))

    def test_cannot_split_the_actual_dependency(self):
        with self.assertRaisesRegex(ValueError, 'Session-001.*不能再拆分'):
            doc = read_json(ROOT / 'evals/memory-draft.json')
            exporter.emit(doc, self.folder, None, simulated_limit(1))

    def test_staging_interference_blocks_whole_delivery(self):
        rows = make_grid(self.example)
        workbook(self.folder/'dataset.xlsx', rows)
        save(self.folder/'draft.json', self.example)
        write_report(self.folder, rows, [], self.example)

        def mutate():
            target = next(self.folder.glob('.verify-*/delivery/platform/agent-*.json'))
            target.write_text('{}', encoding='utf-8')

        with self.assertRaisesRegex(ValueError, '发布前.*平台|发布前.*platform'):
            exporter.release(self.example, self.folder, REPO, mutate)
        self.assertFalse((self.folder/'正式交付').exists())
        self.assertFalse(list(self.folder.glob('.verify-*')))


if __name__ == '__main__':
    unittest.main()
