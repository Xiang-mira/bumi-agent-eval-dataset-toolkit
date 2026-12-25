"""Offline, instrumented native fixtures. No live model or transport is contacted."""
from collections import Counter
from copy import deepcopy
import os
import tempfile
import unittest
from unittest.mock import patch

from test_dual import Engine, Fixture, Native, Store, Unavailable, digest, job, snapshot
import batch_plan
import evidence
import performance
import review_reuse


class PipelineFixture(Fixture):
    bad = ()
    dropout = None
    identical = False

    def call(self, role, prompt, data):
        if role == 'blind' and self.dropout and data[0]['user'].startswith(self.dropout):
            self.dropout = None
            raise Unavailable('模拟一组盲审中断')
        result, receipt = super().call(role, prompt, data)
        if role == 'author':
            number = data['group']
            if not self.identical:
                turn = result['draft']['cases'][0]['turns'][0]
                turn['text'] = f'第{number}组咨询，' + turn['text']
            if number in self.bad:
                result['draft']['unexpected'] = True
            receipt['output'] = digest(result)
        return result, receipt


class GroupPipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name, 'offline')
        self.fake = PipelineFixture()
        self.provider = Native(self.fake.author, self.fake.reviewer)
        self.provider.reply_trials = False  # Legacy, fixed-call transport fixture.
        self.enterContext(patch.object(self.provider, 'call', self.fake.call))
        self.enterContext(patch.dict(os.environ, BUMI_WORKERS='8', BUMI_AUTHOR_WORKERS='8',
                                      BUMI_REVIEW_WORKERS='8', BUMI_ADAPTIVE='0'))

    def start(self, n, **kwargs):
        return job(self.store, '并行测试', self.provider, mode='create', turns=n, limit=1,
                   request='提醒管理', purpose='development', **kwargs)['id']

    def run_job(self, key):
        return Engine(self.store, self.provider).run(key)

    def test_first_and_middle_rejected_still_process_every_other_group(self):
        self.fake.bad = {1, 4}
        key = self.start(10)
        state = self.run_job(key)
        self.assertEqual(state['status'], 'author_rejected')
        self.assertEqual(set(state['failed_groups']), {'1', '4'})
        saved = [2, 3, 5, 6, 7, 8, 9, 10]
        self.assertEqual(state['draft_group_ids'], saved)
        self.assertEqual(state['blind_groups_done'], saved)
        self.assertEqual(state['blind_group_turns'], len(saved))
        for i, doc in zip(saved, state['draft_groups'], strict=True):
            self.assertTrue(doc['cases'][0]['turns'][0]['text'].startswith(f'第{i}组'))
            self.assertEqual(state['group_blind'][str(i)]['source'], digest(doc))
        self.assertEqual(Counter(d['group'] for r,d in self.fake.calls if r=='author'),
                         {i: 2 if i in self.fake.bad else 1 for i in range(1,11)})
        self.assertEqual(Counter(r for r,d in self.fake.calls), {'author':12, 'blind':8})
        self.assertEqual(self.store.audit_calls(key, state['receipt_hashes']), 20)
        self.assertFalse(state['doc'] or state['seals'] or state['review'])
        self.assertFalse(snapshot(self.store,key)['exportable'])
        self.assertFalse(performance.summary(self.store,key)['ready'])

    def test_interrupted_blind_resumes_without_redrafting_or_rechecking_peers(self):
        self.fake.dropout = '第1组'
        key = self.start(4)
        with self.assertRaisesRegex(Unavailable, '盲审中断'):
            self.run_job(key)
        paused = self.store.get(key)
        self.assertEqual(paused['status'], 'paused')
        self.assertEqual(paused['draft_group_ids'], [1,2,3,4])
        self.assertEqual(paused['blind_groups_done'], [2,3,4])
        self.assertFalse(paused['doc'] or paused['seals'])
        self.assertNotIn('review', [r for r,d in self.fake.calls])
        n = len(self.fake.calls)
        final = self.run_job(key)
        self.assertEqual(final['status'], 'passed')
        self.assertEqual(final['reused'], dict(blind=4,review=0))
        self.assertEqual([r for r,d in self.fake.calls[n:]], ['blind'] + ['review']*4)
        self.assertEqual(self.store.audit_calls(key, final['receipt_hashes']),12)
        self.assertEqual(len(final['seals']),4)

    def test_missing_peer_receipt_blocks_resume_before_more_requests(self):
        self.fake.dropout = '第1组'
        key = self.start(4)
        with self.assertRaisesRegex(Unavailable, '盲审中断'):
            self.run_job(key)
        paused = self.store.get(key)
        call = paused['group_blind']['2']['proofs']['Session-001/T01']['call']
        with self.store.connect() as db:
            db.execute('DELETE FROM calls WHERE job=? AND key=?',(key,call))
        before = len(self.fake.calls)
        with self.assertRaisesRegex(ValueError, '回执'):
            self.run_job(key)
        self.assertEqual(len(self.fake.calls),before)
        self.assertEqual(self.store.get(key)['status'],'paused')

    def test_same_local_ids_and_identical_prompts_cannot_share_or_swap_receipts(self):
        self.fake.identical = True
        state = self.store.get(self.start(2))
        engine = Engine(self.store, self.provider)
        engine.create(state)
        proofs = state['early_blind']
        a,b = 'Session-001/T01', 'Session-002/T01'
        self.assertEqual(proofs[a]['input'], proofs[b]['input'])
        self.assertNotEqual(proofs[a]['call'], proofs[b]['call'])
        self.assertNotEqual(proofs[a]['ref'], proofs[b]['ref'])
        self.assertEqual(proofs[a]['local'], proofs[b]['local'])
        rows = dict(pair for batch in evidence.blind_groups(state['doc']) for pair in batch)
        for field in ('early_blind','numbering'):
            changed = deepcopy(state)
            changed[field][a], changed[field][b] = changed[field][b], changed[field][a]
            with self.assertRaises(Unavailable):
                review_reuse.reusable(self.store,changed,'blind',rows,opener=True)

    def test_global_fact_uses_final_numbering_only(self):
        key = self.start(2, visible={'Session-002/T01':['第二组独有事实']})
        state = self.run_job(key)
        self.assertEqual(state['status'],'passed')
        sent = {row['user'][:3]:row['facts'] for r,rows in self.fake.calls if r=='blind' for row in rows}
        self.assertEqual(sent, {'第1组':[], '第2组':['第二组独有事实']})
        self.assertEqual(state['reused']['blind'],0)
        self.assertFalse(any(e.get('group_blind') for e in performance.records(self.store,key)))

    def test_shared_declaration_conflict_rejected_before_any_job_or_model_request(self):
        parts = [dict(turns=1,request='batch.timezone=Asia/Shanghai'),
                 dict(turns=1,request='batch.timezone=America/New_York')]
        with self.assertRaisesRegex(ValueError,'timezone'):
            self.start(2, parts=parts)
        self.assertFalse(self.store.list_jobs())
        self.assertFalse(self.fake.calls)

    def test_auto_plan_frozen_using_effective_author_capacity(self):
        for width, sizes in [(8,[7,7,6,6,6,6,6,6]), (6,[9,9,8,8,8,8]), (3,[10]*5)]:
            with patch.dict(os.environ, BUMI_AUTHOR_WORKERS=str(width)):
                initial=job(self.store,'布局',self.provider,mode='create',turns=50,
                            request='提醒管理',purpose='development')
            self.assertEqual([p['turns'] for p in initial['frozen']['plan']],sizes)
            self.assertEqual(initial['frozen']['plan'],batch_plan.plan(50,10,None,workers=width))
        self.assertFalse(self.fake.calls)
