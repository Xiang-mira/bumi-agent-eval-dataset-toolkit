"""Exercise human rulings on existing datasets using isolated model receipts."""
import tempfile
import unittest
from unittest.mock import patch

from test_dual import (ROOT, Engine, Fixture, Store, Unavailable, adjudicate,
                       digest, flatten, job, read_json, snapshot)
from test_review_queue import FIRST, SECOND, different, merge


class RetryDesign(Fixture):
    """The initial design has a duplicate reference. Only its retry is usable."""
    def call(self, role, prompt, data):
        result, receipt = super().call(role, prompt, data)
        if role == 'author' and len(self.calls) == 1:
            result['items'][1]['ref'] = result['items'][0]['ref']
            receipt['output'] = digest(result)
        return result, receipt


class RulingRecheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name, 'rulings')

    def start(self, *, linked=False, provider=Fixture):
        self.p = provider(dispute=True)
        draft = read_json(ROOT/'assets/reminder-draft.json')
        doc = merge([draft, different(draft)])
        if linked:
            flatten(doc)[SECOND]['sources'] = [FIRST]
        self.key = job(self.store, '两会话裁决', self.p, doc, mode='revise')['id']
        state = self.run_job('waiting')
        self.assertEqual({i['key'] for i in state['issues']}, {FIRST, SECOND})
        return state

    def run_job(self, expected):
        state = Engine(self.store, self.p).run(self.key)
        self.assertEqual(state['status'], expected, state.get('issues'))
        return state

    def rule(self, state, key, action):
        self.p.calls.clear()
        pending = adjudicate(self.store, self.key, state['version'], key, action,
                             '仅允许当前查询，查全且只有一条时才能修改。')
        self.assertEqual(pending['status'], 'pending')
        self.assertNotIn('checkedVersion', pending)
        self.assertFalse(snapshot(self.store, self.key)['exportable'])
        return pending

    def test_multiple_rulings_recheck_current_session_and_keep_open_findings(self):
        initial = self.start(provider=RetryDesign)
        self.assertEqual(sum(role == 'author' for role, _ in self.p.calls), 2)
        self.rule(initial, FIRST, 'author')
        first = self.run_job('waiting')
        self.assertEqual(first['reused'], dict(blind=1, review=0))
        self.assertEqual({i['key'] for i in first['issues']}, {SECOND})
        self.assertNotIn('author', [role for role, _ in self.p.calls])
        self.rule(first, SECOND, 'supply')
        last = self.run_job('passed')
        self.assertEqual([(r, len(rows)) for r, rows in self.p.calls],
                         [('blind', 1), ('review', 1)])
        row = self.p.calls[-1][1][0]
        self.assertEqual(row['key'], SECOND)
        self.assertEqual(row['ruling'], last['decisions'][SECOND])
        self.assertEqual(last['plans'], initial['plans'])
        for role in ('blind', 'review'):
            self.assertEqual(last['qa_proofs'][role][FIRST], first['qa_proofs'][role][FIRST])
            self.assertNotEqual(last['qa_proofs'][role][SECOND], first['qa_proofs'][role][SECOND])
        self.assertTrue(snapshot(self.store, self.key)['exportable'])

    def test_cross_session_dependencies_invalidate_in_both_directions(self):
        state = self.start(linked=True)
        for key, status in [(FIRST, 'waiting'), (SECOND, 'passed')]:
            self.rule(state, key, 'author')
            state = self.run_job(status)
            self.assertEqual(state['reused'], dict(blind=0, review=0))
            self.assertNotIn('author', [r for r, _ in self.p.calls])
            for role in ('blind', 'review'):
                self.assertEqual(sum(len(rows) for r, rows in self.p.calls if r == role), 2)

    def assert_replay_blocked(self, pending):
        self.store.save(pending, '模拟原设计与回执不一致')
        with self.assertRaisesRegex(Unavailable, '设计|回执'):
            Engine(self.store, self.p).run(self.key)
        self.assertFalse(self.p.calls)
        self.assertEqual(self.store.get(self.key)['status'], 'paused')
        self.assertFalse(snapshot(self.store, self.key)['exportable'])

    def test_damaged_design_cannot_be_approved_or_silently_regenerated(self):
        pending = self.rule(self.start(), FIRST, 'author')
        pending['plans'][SECOND]['claim'] = '未经核验的替换考点'
        self.assert_replay_blocked(pending)

    def test_unbound_author_receipt_blocks_replay_even_if_cached(self):
        pending = self.rule(self.start(), FIRST, 'supply')
        ledger = pending['receipt_hashes']
        author = next(k for k in ledger if self.store.recall(self.key, k)[1]['role'] == 'author')
        del ledger[author]
        self.assert_replay_blocked(pending)

    def test_changed_design_input_requires_fresh_mapping(self):
        pending = self.rule(self.start(), FIRST, 'author')
        turn = flatten(pending['doc'])[SECOND]
        turn['reply'] += '有多条时我会再向你确认。'
        self.store.save(pending, '模拟待复检稿已发生变化')
        self.run_job('waiting')
        authors = [row for role, rows in self.p.calls if role == 'author' for row in rows]
        self.assertEqual([r['turn']['reply'] for r in authors if r['key'] == SECOND], [turn['reply']])

    def test_resume_replays_only_verified_receipts(self):
        self.rule(self.start(), FIRST, 'supply')
        self.p.crash = 'review'
        with self.assertRaises(Unavailable):
            Engine(self.store, self.p).run(self.key)
        self.assertFalse(snapshot(self.store, self.key)['exportable'])
        self.p.calls.clear()
        state = self.run_job('waiting')
        self.assertEqual([r for r, _ in self.p.calls], ['review'])
        self.assertEqual({i['key'] for i in state['issues']}, {SECOND})
        self.store.audit_calls(self.key, state['receipt_hashes'])

    def test_opt_out_forces_new_design_and_full_review(self):
        with patch.dict('os.environ', BUMI_INCREMENTAL='0'):
            state = self.start()
        self.rule(state, FIRST, 'supply')
        after = self.run_job('waiting')
        self.assertEqual(after['reused'], dict(blind=0, review=0))
        self.assertEqual([(role, len(rows)) for role, rows in self.p.calls],
                         [('author', 2), ('blind', 2), ('review', 2)])
