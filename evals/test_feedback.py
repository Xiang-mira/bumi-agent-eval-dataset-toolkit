"""Regression tests at the boundaries between CLI, review, Skill and platform."""
import sys
import json
import tempfile
import unittest
import base64
import io
import zipfile
from copy import deepcopy
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from feedback import run
from inspector_work import Work, example
from dataset_io import save, read_json, make_grid
from review_state import expire_reviews, mark_followups
from bumi import check, changes_from


def incoming(payload):
    return dict(action='return', files=[dict(name='revision.zip', base64=base64.b64encode(payload).decode())])


def hit(doc):
    errors = []
    check(doc, make_grid(doc), errors)
    return errors


class Safety(unittest.TestCase):
    def setUp(self):
        self.w = Work()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_stale_and_valid_skill_return(self):
        w = self.w
        w.load({'demo.json': json.dumps(example()).encode()}, demo=True)
        _, order = w.attachment({'action': 'handoff', 'code': 'DIFF-03'})
        z = self.dir / 'order.zip'
        z.write_bytes(order)
        run('prepare', z, self.dir / 'prepare')
        items = read_json(self.dir / 'prepare/selected.json')
        self.assertEqual([x['code'] for x in items], ['DIFF-03'])
        draft = read_json(self.dir / 'prepare/draft.json')
        t = draft['cases'][3]['turns'][1]
        t.update(difficulty='中', review='读取时钟和最新音量。两项可换序，只报旧值不能通过。')
        save(self.dir / 'fixed.json', draft)
        run('return', z, self.dir / 'return', self.dir / 'fixed.json')
        payload = incoming((self.dir / 'return/bumi-return.zip').read_bytes())
        view = w.change(payload)
        self.assertEqual(view['changed'], ['Session-004/T02'])
        out = w.change(dict(payload, commit=True, stamp=view['stamp']))
        self.assertNotIn('DIFF-03', out['report']['issue_counts'])
        with self.assertRaisesRegex(ValueError, '版本不同'):
            w.change(payload)

    def test_review_cannot_be_carried_with_changed_topic(self):
        d = example(False)
        edited = deepcopy(d)
        edited['cases'][0]['turns'][0]['text'] = '今天会下雨吗。'
        expire_reviews(d, edited)
        self.assertIn('REVIEW-01', {i['code'] for i in hit(edited)})

    def test_quota_scope_and_backend_protection(self):
        d = example(False)
        d['batch']['protect'] = ['Session-003']
        edited = deepcopy(d)
        del edited['batch']['quotas']
        del edited['batch']['protect']
        edited['cases'][3]['turns'][1]['tool_policy']['calls'][1]['arguments']['timezone_name'] = 'New York'
        issues = []
        changes_from(d, edited, issues, 'revise', None, 'G')
        self.assertEqual(sum(i['code'] == 'PROTECT-01' for i in issues), 3)

    def test_only_reference_group_does_not_count(self):
        d = example(False)
        t = d['cases'][0]['turns'][0]
        t['tool_score_groups'] = [dict(id='g', requirement='禁止使用工具', reference_only=True,
                                       calls=[], source=dict(row=2, number=1), semantic_ids=[])]
        self.assertIn('TOOL-19', {i['code'] for i in hit(d)})

    def test_ids_match_between_cli_and_detector(self):
        d = example(False)
        revised = deepcopy(d)
        revised['cases'][1]['turns'][0]['text'] += '我找了好久。'
        results = []
        changes_from(d, revised, results, 'revise', None, None)
        mark_followups(d, revised)
        check(revised, make_grid(revised), results)
        def ids(values): return {i['id'] for i in values if i['code'] == 'LINK-01'}
        self.assertEqual(ids(results), ids(hit(revised)))
        self.assertEqual(len(ids(results)), 2)

    def test_oversize_native_input_does_not_pass_by_reencoding(self):
        native = (ROOT / 'evals/reminder.json').read_bytes() + b' ' * (8 * 1024**2)
        self.w.load({'oversize.json': native})
        state = self.w.change({'action': 'preflight'})
        self.assertIsNone(state['receipt'])
        self.assertIn('PLATFORM-01', state['report']['issue_counts'])

    def test_archive_report_exact_bytes_and_no_granted_permission(self):
        data = self.w.snapshot()['report']
        data['changes'] = [{'explanation': '旧核验记录'}]
        old = json.dumps(data, ensure_ascii=False, indent=4).encode()
        self.w.load({'report.json': old})
        self.assertEqual(self.w.attachment({'action': 'report'})[1], old)
        with self.assertRaises(ValueError):
            self.w.attachment({'action': 'formal'})

    def test_mismatched_native_package_needs_reconciliation(self):
        draft = example(False)
        w = self.w
        w.load({'draft.json': json.dumps(draft).encode()})
        w.change(dict(action='preflight'))
        # Rebuild the legacy paired package. A standalone platform JSON has no
        # local authoring source to reconcile against.
        original = w.attachment(dict(action='formal'))[1]
        working = w.attachment(dict(action='work'))[1]
        altered = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(working)) as pair, zipfile.ZipFile(io.BytesIO(original)) as src, zipfile.ZipFile(altered, 'w') as dest:
            for name in pair.namelist():
                dest.writestr(name,pair.read(name))
            doc = json.loads(src.read('agent-001.json'))
            doc['cases'][0]['turns'][0]['text'] = '另一道题。'
            dest.writestr('platform/agent-001.json',json.dumps(doc).encode())
        w.load({'test.zip': altered.getvalue()})
        result = w.snapshot()
        self.assertIn('SYNC-04', result['report']['issue_counts'])
        self.assertFalse(result['ready'] or result['canPreflight'])


if __name__ == '__main__':
    unittest.main()
