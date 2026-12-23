"""Initial reports and opt-in revision. Uses only isolated, scripted responses."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dual import Fixture, Engine, Store, job, digest
from test_review_queue import FirstGroup, FIRST
import contracts
import dual
import initial_report
import launch
import performance
import review_queue
from dataset_io import PUBLIC_HEAD, public_row, make_grid
from inspector import Handler, Server


class InitialReportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = self.root/'settings.json'
        self.cfg = self.cli('setup', '--root', str(self.root), '--project', 'first')
        self.store = Store(self.root, 'first')

    def cli(self, *args):
        return launch.run(launch.parse(['--config', str(self.config), *args]))

    def run_batch(self, provider, turns=1, **kw):
        provider.interrupted = True
        state = job(self.store, '报告测试', provider, request='提醒管理', mode='create',
                    turns=turns, limit=1, purpose='development', **kw)
        return Engine(self.store, provider).run(state['id'])

    def test_report_has_originals_complete_review_and_no_internal_receipts(self):
        p = FirstGroup()
        s = self.run_batch(p, 2)
        k = s['id']
        self.assertEqual(s['status'], 'reviewed')
        self.assertNotIn('repair', [role for role, _ in p.calls])
        self.assertEqual(s['eligible'], [FIRST])
        self.assertFalse(dual.snapshot(self.store, k)['exportable'])
        with self.assertRaises(ValueError):
            review_queue.download(self.store, k, s['version'], 'work', None)
        stats = performance.summary(self.store, k)
        self.assertTrue(stats['report_ready'])
        self.assertEqual(stats['checked'], 2)
        raw = initial_report.download(self.store, s)
        self.assertEqual(self.store.get(k), s)
        self.assertEqual(s['initial_report']['version'], s['version'])
        with ZipFile(BytesIO(raw)) as files:
            self.assertEqual(set(files.namelist()), {'dataset.xlsx','dataset.json','draft.json','report.json','report.md'})
            self.assertTrue(all(entry.external_attr & 1 for entry in files.infolist()))
            draft = json.loads(files.read('draft.json'))
            self.assertEqual(draft.pop('quality_pending')['status'], 'reviewed')
            self.assertEqual(draft, s['source'])
            table = json.loads(files.read('dataset.json'))
            self.assertEqual(table, [PUBLIC_HEAD] + [public_row(row) for _, row in make_grid(draft)])
            book = load_workbook(BytesIO(files.read('dataset.xlsx')))
            try:
                self.assertTrue(book.active.protection.sheet)
                self.assertIn('待修订', book.active['L2'].comment.text)
                self.assertEqual([[v or '' for v in row] for row in book.active.values], table)
            finally:
                book.close()
            doc = json.loads(files.read('report.json'))
            self.assertFalse(doc['formal'])
            self.assertEqual(doc['issues'], s['issues'])
            self.assertEqual([r['key'] for r in doc['rows']], list(s['review']))
            self.assertEqual(doc['summary']['categories']['defect'], 1)
            for row in doc['rows']:
                self.assertEqual(set(row['requirements']), set(row['review']['coverage']))
            text = files.read('report.md').decode()
            self.assertIn(FIRST, text)
            self.assertIn('合并时会统一改号', text)
            self.assertIn(s['issues'][0]['reason'], text)
            for receipt in self.store.receipts(k):
                self.assertNotIn(receipt['thread'], text + str(doc))
            self.assertNotIn('receipt_hashes', str(doc))
            self.assertNotIn('history', doc)
        with self.assertRaises(ValueError):
            initial_report.prepare(self.store, s)

    def test_cli_and_inspector_share_an_immutable_first_report(self):
        provider = FirstGroup()
        s = self.run_batch(provider, 2)
        k = s['id']
        path = self.root/'first.zip'
        before = len(provider.calls)
        result = self.cli('report', k, '--out', str(path))
        self.assertEqual(result['model_requests_sent'], 0)
        with self.assertRaises(FileExistsError):
            self.cli('report', k, '--out', str(path))
        self.assertEqual(self.cli('profile', k)['eligible'], [FIRST])
        with Server(0, quality=self.store) as server:
            handler = Handler.__new__(Handler)
            handler.server = server
            shown = handler.quality_task(dict(job=k, op='show'))['current']
            self.assertTrue(shown['editable'])
            self.assertEqual(shown['initial_report'], result['initial_report'])
            args = dict(job=k, revision=s['version'])
            name, blob = handler.quality_task(dict(args, op='download', kind='initial'))
            self.assertTrue(name.endswith('.zip'))
            self.assertEqual(blob, path.read_bytes())
            with self.assertRaises(ValueError):
                handler.quality_task(dict(args, op='revise', keys=[]))
            with self.assertRaises(ValueError):
                handler.quality_task(dict(args, op='revise', keys=['Session-002/T01']))
            ready = handler.quality_task(dict(args, op='revise', keys=[FIRST]))
            self.assertEqual(ready['current']['status'], 'repair')
            with self.assertRaises(ValueError):
                handler.quality_task(dict(args, op='download', kind='initial'))
        self.assertEqual(len(provider.calls), before)
        preview = Engine(self.store, provider).run(k)
        self.assertEqual(preview['status'], 'preview')
        self.assertEqual(initial_report.download(self.store, preview), blob)
        review_queue.mutate(self.store, k, preview['version'], 'apply', keys=[FIRST])
        rechecked = Engine(self.store, provider).run(k)
        self.assertNotEqual(rechecked['doc'], s['doc'])
        self.assertEqual(initial_report.download(self.store, rechecked), blob)
        self.assertEqual(rechecked['initial_report'], s['initial_report'])
        with self.assertRaises(ValueError):
            initial_report.download(self.store, s)

    def test_human_only_and_no_issue_still_receive_a_report(self):
        for dispute in (False, True):
            s = self.run_batch(Fixture(dispute=dispute))
            self.assertEqual(s['status'], 'reviewed' if dispute else 'passed')
            self.assertEqual(s['initial_report']['human'], int(dispute))
            self.assertEqual(s['initial_report']['categories']['dispute'], int(dispute))
            with self.assertRaises(ValueError):
                dual.request_revision(self.store, s['id'], s['version'])
            with ZipFile(BytesIO(initial_report.download(self.store, s))) as files:
                manual = json.loads(files.read('report.json'))['manual_index']
                self.assertEqual([m['key'] for m in manual], [FIRST] if dispute else [])

    def test_staged_report_must_be_readable_before_first_result_is_committed(self):
        with patch.object(initial_report, '_package', return_value=(b'broken-zip', {})):
            with self.assertRaisesRegex(ValueError, '无法读取'):
                self.run_batch(Fixture())
        key = self.store.list_jobs()[0]['id']
        s = self.store.get(key)
        self.assertEqual(s['status'], 'paused')
        self.assertNotIn('initial_report', s)
        self.assertFalse(performance.summary(self.store, key)['ready'])
        recovered = Fixture()
        completed = Engine(self.store, recovered).run(key)
        self.assertEqual(completed['status'], 'passed')
        self.assertFalse(recovered.calls)
        self.assertTrue(initial_report.download(self.store, completed).startswith(b'PK'))

    def test_corrupt_archive_and_mismatched_version_fail_closed(self):
        s = self.run_batch(Fixture())
        with self.store.connect() as db:
            db.execute('UPDATE initial_reports SET data=? WHERE job=?', (b'broken', s['id']))
        with self.assertRaisesRegex(ValueError, '摘要'):
            initial_report.download(self.store, s)
        with self.assertRaises(ValueError):
            self.cli('report', s['id'], '--out', str(self.root/'broken.zip'))
        self.assertFalse((self.root/'broken.zip').exists())

    def test_incomplete_or_unverified_review_cannot_prepare_an_archive(self):
        original = initial_report.prepare
        def verify(store, state):
            for field in ('plans','seals','review','receipt_hashes'):
                with self.subTest(missing=field):
                    damaged = deepcopy(state)
                    damaged[field].clear()
                    damaged['checkedVersion'] = contracts.version(damaged)
                    with self.assertRaises(ValueError):
                        original(store, damaged)
            for phase in ('seals', 'review'):
                damaged = deepcopy(state)
                damaged[phase][FIRST]['stamp'] = 'tampered'
                if phase == 'seals':
                    damaged[phase][FIRST]['seal'] = 'tampered'
                damaged['checkedVersion'] = contracts.version(damaged)
                with self.assertRaises(ValueError):
                    original(store, damaged)
            return original(store, state)
        with patch.object(initial_report, 'prepare', side_effect=verify) as create:
            self.run_batch(Fixture())
            create.assert_called_once()

    def test_create_switch_and_opt_in_revise_command(self):
        with patch.object(launch, 'background', return_value={}), patch.object(launch, 'show'):
            for flag, expected in [([], True), (['--auto-repair'], False)]:
                self.cli('create', '--turns', '1', '--request', '提醒管理', *flag)
                saved = self.store.get(self.store.list_jobs()[0]['id'])
                self.assertIs(saved['frozen']['report_first'], expected)
            s = self.run_batch(FirstGroup(), 2)
            with self.assertRaises(ValueError):
                self.cli('revise', s['id'], '--revision', str(s['version'] - 1), '--all')
            self.cli('revise', s['id'], '--revision', str(s['version']), '--keys', FIRST)
            self.assertEqual(self.store.get(s['id'])['status'], 'repair')

    def test_auto_repair_preserves_preview_mode(self):
        s = self.run_batch(FirstGroup(), 2, report_first=False)
        self.assertEqual(s['status'], 'preview')
        self.assertNotIn('initial_report', s)
        with self.assertRaises(ValueError):
            initial_report.download(self.store, s)
