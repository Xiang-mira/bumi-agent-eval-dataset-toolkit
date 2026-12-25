"""Offline checks for coalescing, dependency separation and durable mixed requests."""
from collections import Counter
from copy import deepcopy
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_group_pipeline import PipelineFixture
from test_dual import Engine, Store, Native, Unavailable, job, digest
import blind_queue
from fast_checks import profile_job
import performance
from native_session import InvalidPayload


def draft(lengths, **cfg):
    return dict(batch=cfg, cases=[
        dict(sample_id=f'Session-{n:03d}', turns=[dict(text=f'第{i}轮咨询') for i in range(1,length+1)])
        for n,length in enumerate(lengths,1)])


class Packing(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(blind_queue, 'time'))
        self.clock.monotonic.return_value = 0.
        self.state = dict(limit=10)
        self.queue = blind_queue.BlindQueue(self.state)

    def test_seven_group_shape_reduces_21_to_7_with_the_deepest_group_first(self):
        shapes = [[1]*5,[1]*5,[1,1,1,2,1,1,2,1],[2]*4,[2,2,3,3],[6],[6]]
        self.assertEqual(sum(max(s) for s in shapes),21)
        q = self.queue
        q.add(7, draft(shapes[-1]))
        jobs = [q.take(True)]
        self.assertEqual(jobs[0][1], (7,))
        self.assertIsNone(q.take(True))
        for i,shape in enumerate(shapes[:-1],1):
            q.add(i, draft(shape))
        while job_info := q.take(False):
            jobs.append(job_info)
        self.assertEqual(len(jobs),7)
        seen = set()
        for _, groups, rows, _, _ in jobs:
            self.assertEqual(len(rows),len({q.component[k] for k,_ in rows}))
            self.assertLessEqual(len(rows),10)
            self.assertTrue(seen.isdisjoint(k for k,_ in rows))
            seen.update(k for k,_ in rows)
        self.assertEqual(len(seen),50)
        self.assertTrue(all(len(t[1])>1 for t in jobs[1:]))

    def test_timer_rearms_and_never_delays_the_tail_after_authoring(self):
        q = self.queue
        q.add(7, draft([6]))
        self.assertTrue(q.take(True))
        self.assertIsNone(q.take(True))
        self.assertEqual(q.wake,15)
        self.clock.monotonic.return_value = 15.
        self.assertTrue(q.take(True))
        self.assertIsNone(q.take(True))
        self.assertEqual(q.wake,30)
        self.clock.monotonic.return_value = 16.
        q.add(2, draft([1]))
        self.assertIsNone(q.take(True))
        self.assertEqual(q.wake,18)
        self.clock.monotonic.return_value = 18.
        self.assertEqual(set(q.take(True)[1]),{2,7})
        self.assertIsNone(q.take(True))
        self.assertEqual(q.wake,30)
        self.assertTrue(all(q.take(False) is not None for _ in range(3)))
        self.assertFalse(q.free)

    def test_full_request_does_not_wait_for_authors_or_deadline(self):
        q = self.queue
        q.add(1,draft([1]))
        q.take(True)
        q.add(2,draft([1]*5))
        q.add(3,draft([1]*5))
        job_info = q.take(True)
        self.assertEqual(len(job_info[2]),10)
        self.assertEqual(set(job_info[1]),{2,3})

    def test_interleaved_references_and_incompatible_grants_are_never_batched_together(self):
        doc = draft([1,1,1],identity='member-a')
        doc['cases'][2]['turns'][0]['sources']=['Session-001/T01']
        self.queue.add(1,doc)
        self.queue.add(2,draft([1,1,1],identity='member-a'))
        self.queue.add(3,draft([1],identity='member-b'))
        while task := self.queue.take(False):
            _,groups,rows,_,_ = task
            self.assertLessEqual(sum(key[0]==1 for key,_ in rows),1)
            if 3 in groups:
                self.assertEqual(groups,(3,))

    def test_restored_partial_group_keeps_the_original_member_order(self):
        q = self.queue
        docs={1:draft([3]), 2:draft([2])}
        for group,doc in docs.items():
            q.add(group,doc)
        stamp,_,rows,_,_ = q.take(False)
        self.assertEqual(q.accept(stamp,{k:dict(group=k[0],input=digest(row))
                                          for k,row in rows},docs),[])
        second = q.take(False)
        state = deepcopy(self.state)
        def restored():
            restored = blind_queue.BlindQueue(state)
            for i in [2,1]:
                restored.add(i,docs[i])
            restored.restore()
            return restored
        new = restored()
        self.assertEqual(new.take(False)[:3],second[:3])
        self.assertEqual(len(new.free),1)
        state['blind_pending'][second[0]].reverse()
        with self.assertRaisesRegex(ValueError,'顺序'):
            restored()


class PooledFixture(PipelineFixture):
    fail = None

    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.mixed = []

    def call(self,role,prompt,data):
        if role=='author' and data['group']!=1 and not self.started.wait(15):
            raise AssertionError('首个盲审请求没有及时发出')
        if role=='blind':
            self.started.set()
            if len(data)>1:
                self.mixed.append(deepcopy(data))
                if self.fail=='json':
                    raise InvalidPayload()
                if self.fail=='network':
                    self.fail = None
                    raise Unavailable('模拟混合请求断线')
        result,receipt = super().call(role,prompt,data)
        if role=='blind' and len(data)>1:
            if self.fail=='invalid':
                result = {}
            else:
                result['items'].reverse()
            receipt['output']=digest(result)
        return result,receipt


class MixedRecovery(unittest.TestCase):
    def setUp(self):
        self.st=Store(self.enterContext(tempfile.TemporaryDirectory()),'offline')
        self.provider=PooledFixture()
        self.native=Native(self.provider.author,self.provider.reviewer)
        self.native.reply_trials = False  # This transport models only the original author / blind / review calls.
        self.enterContext(patch.object(self.native,'call',self.provider.call))
        self.enterContext(patch.dict(os.environ,BUMI_WORKERS='4',BUMI_AUTHOR_WORKERS='4',
                                      BUMI_REVIEW_WORKERS='4',BUMI_ADAPTIVE='0'))
        self.enterContext(patch.object(blind_queue,'NEW_GROUP_WAIT',30.0))
        self.key=job(self.st,'混合盲审',self.native,mode='create',turns=4,limit=10,
                     request='提醒管理',parts=[dict(turns=1) for _ in range(4)],purpose='development')['id']

    def run_batch(self):
        return Engine(self.st,self.native).run(self.key)

    def verify(self,state):
        self.assertEqual(state['status'],'passed',state.get('error'))
        self.assertEqual(state['reused'],dict(blind=4,review=0))
        self.assertEqual(len(state['review']),4)
        refs={row['user']:row['ref'] for role,rows in self.provider.calls if role=='blind'
              for row in rows}
        for n,case in enumerate(state['doc']['cases'],1):
            proof=state['qa_proofs']['blind'][f'Session-{n:03d}/T01']
            self.assertEqual(proof['group'],n)
            self.assertEqual(proof['ref'],refs[case['turns'][0]['text']])
        self.assertNotIn('blind_pending',state)
        self.st.audit_calls(self.key,state['receipt_hashes'])

    def test_mixed_network_error_replays_one_exact_request(self):
        self.provider.fail='network'
        with self.assertRaisesRegex(Unavailable,'断线'):
            self.run_batch()
        paused=self.st.get(self.key)
        self.assertEqual(paused['blind_groups_done'],[1])
        self.assertFalse(paused['seals'] or paused['review'])
        self.assertEqual(len(paused['blind_pending']),1)
        self.verify(self.run_batch())
        self.assertEqual(len(self.provider.mixed),2)
        self.assertEqual(self.provider.mixed[0],self.provider.mixed[1])
        self.assertEqual(profile_job(self.st,self.key)['cross_group_blind_requests'],1)

    def test_crash_after_receipt_is_a_cache_hit_for_the_whole_request(self):
        save=self.st.save
        def stop(state,kind,detail=None,**options):
            if kind=='盲审回执已保存' and detail['turns']==3:
                raise OSError('模拟记账后进程中断')
            return save(state,kind,detail,**options)
        with patch.object(self.st,'save',stop),self.assertRaisesRegex(OSError,'进程中断'):
            self.run_batch()
        paused=self.st.get(self.key)
        self.assertEqual(len(paused['blind_pending']),1)
        self.assertFalse(paused['seals'] or paused['review'])
        self.verify(self.run_batch())
        self.assertEqual(len(self.provider.mixed),1)
        profile=profile_job(self.st,self.key)
        self.assertEqual(sorted(profile['blind_batch_sizes']),[1,3])
        self.assertEqual(profile['by_role'],dict(combined=4,blind=2,review=1))
        self.assertEqual(profile['cross_group_blind_requests'],1)
        self.assertEqual(performance.summary(self.st,self.key)['cache_hits'],1)

    def test_invalid_json_splits_but_does_not_discard_independent_results(self):
        self.provider.fail='json'
        state=self.run_batch()
        self.verify(state)
        self.assertEqual(len(self.provider.mixed),1)
        self.assertEqual(profile_job(self.st,self.key)['by_role'],dict(combined=4,blind=4,review=1))
        failures=[e for e in performance.records(self.st,self.key)
                  if e['kind']=='request' and not e['ok']]
        self.assertEqual(len(failures),1)
        self.assertEqual(set(failures[0]['group_ids']),{2,3,4})

    def test_invalid_batch_splits_only_affected_groups_once(self):
        self.provider.fail='invalid'
        state=self.run_batch()
        self.verify(state)
        self.assertEqual(len(self.provider.mixed),1)
        self.assertEqual(Counter(len(d) for r,d in self.provider.calls if r=='blind'),{1:4,3:1})
        self.assertEqual(profile_job(self.st,self.key)['by_role'],dict(combined=4,blind=4,review=1))
        for row in self.provider.mixed[0]:
            self.assertFalse(set(row) & {'group','key','draft','answer','blueprint','task','expected'})
