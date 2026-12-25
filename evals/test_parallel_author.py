"""Native entry point with simulated calls, including isolation and resume checks."""
from copy import deepcopy
import os
import tempfile
import unittest
from unittest.mock import patch

from test_dual import Fixture, Engine, Native, Store, Unavailable, job, digest
from fast_checks import canonical_draft, derived_tier, local_label_fix
from evidence import blind_groups
from scale_quality import batch


class ParallelFixture(Fixture):
    interrupted=False
    def call(self,role,prompt,data):
        if role=='author' and data['group']==3 and not self.interrupted:
            self.interrupted=True
            raise Unavailable('模拟并发中的一次中断')
        result,receipt=super().call(role,prompt,data)
        if role=='author':
            turn=result['draft']['cases'][0]['turns'][0]
            turn['text']=f"第{data['group']}次咨询，"+turn['text']
            receipt['output']=digest(result)
        return result,receipt


class ParallelTests(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.st=Store(work.name,'offline')

    def test_resume_preserves_receipts_order_and_worker_count(self):
        fake=ParallelFixture()
        native=Native(fake.author,fake.reviewer)
        native.reply_trials = False  # Legacy, fixed-call transport fixture.
        with patch.object(native,'call',fake.call),patch.dict(os.environ,BUMI_AUTHOR_WORKERS='3'):
            k=job(self.st,'test',native,mode='create',turns=4,limit=1,request='提醒管理',purpose='development')['id']
            with self.assertRaisesRegex(Unavailable,'模拟并发'):
                Engine(self.st,native).run(k)
            self.assertEqual(self.st.get(k)['status'],'paused')
            paused=self.st.get(k)
            self.assertEqual(paused['draft_group_ids'],[1,2,4])
            self.assertEqual(paused['blind_groups_done'],[1,2,4])
            before=self.st.receipts(k)
            self.assertEqual(len(before),6)
            self.assertEqual(self.st.audit_calls(k),len(before))
            os.environ['BUMI_AUTHOR_WORKERS']='1'
            result=Engine(self.st,native).run(k)
        self.assertEqual(result['status'],'passed',result.get('error'))
        self.assertEqual(result['frozen']['author_workers'],3)
        self.assertCountEqual([d['group'] for r,d in fake.calls if r=='author'],[1,2,3,4])
        self.assertEqual([c['turns'][0]['text'][:3] for c in result['doc']['cases']],
                         ['第1次','第2次','第3次','第4次'])
        self.assertEqual(result['reused'],dict(blind=4,review=0))
        self.assertEqual(self.st.audit_calls(k,result['receipt_hashes']),12)
        for receipt in before:
            self.assertIn(receipt,self.st.receipts(k))

    def test_group_blind_invalidated_by_changed_facts_and_tampering(self):
        provider=Fixture()
        k=job(self.st,'test',provider,mode='create',turns=2,limit=1,request='提醒管理',purpose='development')['id']
        engine=Engine(self.st,provider)
        state=self.st.get(k)
        engine.create(state)
        rows=dict(pair for g in blind_groups(state['doc']) for pair in g)
        first='Session-001/T01'
        import review_reuse
        def reuse(s,views):
            return review_reuse.reusable(self.st,s,'blind',views,opener=True)
        self.assertEqual(set(rows),set(reuse(state,rows)))
        changed=deepcopy(rows)
        changed[first]['facts']=['临时使用访客身份']
        self.assertEqual(set(reuse(state,changed)),set(rows)-{first})
        self.assertFalse(reuse(dict(state,cycle=1),rows))
        state['early_blind'][first]['receipt']='mismatch'
        with self.assertRaises(Unavailable):
            reuse(state,rows)

    def test_preflight_only_repairs_unambiguous_metadata(self):
        raw=dict(batch={'sessions':9,'turns':7},cases=[dict(sample_id='Session-001',turns=[
            dict(task='设备管理',difficulty='高',points={'tools':[['取值','缺失']]},
                 tool_policy=dict(mode='required',calls=[dict(name='get_robot_status')])),
            dict(task='设备管理',points={'context_memory':[['记得','忘记']]},
                 sources=['Session-001/T01'],basis=dict(context_memory=['中','按前一轮事实识别目标'])),
            dict(task='设备管理',tool_policy=dict(mode='required',calls=[dict(name='adjust_volume')]))])])
        before=deepcopy(raw)
        fixed,stats=canonical_draft(raw)
        self.assertEqual(before,raw)
        self.assertEqual(stats,dict(batch_counts=2,difficulty=2,empty_arguments=1,memory_scope=1))
        one,two,three=fixed['cases'][0]['turns']
        self.assertEqual(fixed['batch'],dict(sessions=1,turns=3))
        self.assertEqual(one['difficulty'],'低')
        self.assertEqual(two['context'],'同一会话')
        self.assertNotIn('arguments',three['tool_policy']['calls'][0])
        self.assertEqual(canonical_draft(fixed),(fixed,{}))
        conflict=dict(one,points={'tools':[1],'reply':[1]},basis={'reply':['高','需要多个独立交付条件']})
        self.assertIsNone(derived_tier(conflict))
        one['tool_policy']['calls'][0]['condition']={'branch':'first','when':'met'}
        self.assertIsNone(derived_tier(one))

    def test_local_repair_requires_confirmation_and_does_not_invoke_author(self):
        p=Fixture()
        doc=batch(1)
        doc['batch'].pop('protect')
        t=doc['cases'][0]['turns'][0]
        t['basis']['reply']=['中','同时核对答案和数量限制']
        t['difficulty']='高'
        self.assertIsNone(local_label_fix(t,[dict(code='SEM-01',decision='repair')]))
        key=job(self.st,'test',p,mode='revise',doc=doc,purpose='development')['id']
        result=Engine(self.st,p).run(key)
        self.assertEqual(result['status'],'preview',result.get('error',result.get('issues')))
        self.assertEqual(result['doc'],doc)
        self.assertEqual(result['candidates']['Session-001/T01']['after']['difficulty'],'中')
        self.assertNotIn('repair',[role for role,_ in p.calls])
