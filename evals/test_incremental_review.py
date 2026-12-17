"""Offline tests for exact-input reuse, prompt sharing and interruption recovery."""
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch
from test_dual import Engine, Fixture, Store, job, digest, flatten, Unavailable
from test_review_queue import FIRST, SECOND, different
import evidence
import review_queue
import review_reuse as reuse
import contracts
import initial_report
import performance

class TwoGroups(Fixture):
    def call(self,role,prompt,data):
        result,receipt=super().call(role,prompt,data)
        if role=='author' and data['group']==2:
            result['draft']=different(result['draft'])
            result['draft']['batch']['execution']=['只用于第二组的执行说明。']
            receipt['output']=digest(result)
        return result,receipt

class Recheck(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(tmp.name,'reuse')
        self.p=TwoGroups()
        self.engine=Engine(self.store,self.p)

    def start(self):
        seed=job(self.store,'合并核验',self.p,mode='create',turns=2,request='提醒管理',
                 parts=[dict(turns=1),dict(turns=1)])
        self.key=seed['id']
        s=self.engine.run(self.key)
        self.assertEqual(s['status'],'passed',s.get('issues'))
        return s

    def edit(self,s):
        t=deepcopy(flatten(s['doc'])[FIRST])
        t['reply']+='要是有多条，我会先和你确认。'
        return review_queue.mutate(self.store,s['id'],s['version'],'edit',key=FIRST,
                                   turn=t,reason='根据同名提醒条数确认回复范围。')

    def test_blind_opener_and_exact_recheck(self):
        s=self.start()
        self.assertEqual(s['blind_groups_done'],[1,2])
        self.assertEqual(s['blind_group_turns'],2)
        self.assertEqual(s['reused'],dict(blind=2,review=0))
        roles=[r for r,d in self.p.calls]
        self.assertCountEqual([role for role in roles if role!='blind'],['author','author','review'])
        self.assertEqual(sum(len(d) for r,d in self.p.calls if r=='blind'),2)
        self.assertEqual((roles[0],roles[-1]),('author','review'))
        self.assertEqual(len(self.p.calls[-1][1]),2)
        old=initial_report.download(self.store,s)
        n=len(self.p.calls)
        pending=self.edit(s)
        self.assertFalse(pending['review'])
        self.assertFalse(pending['seals'])
        self.assertNotIn('checkedVersion',pending)
        after=self.engine.run(s['id'])
        self.assertEqual(after['status'],'passed',after['issues'])
        self.assertEqual(after['reused'],dict(blind=2,review=1))
        self.assertEqual([(r,[t['key'] for t in rows]) for r,rows in self.p.calls[n:]], [('review',[FIRST])])
        self.assertEqual(after['review'][SECOND],s['review'][SECOND])
        self.assertEqual(after['seals'],s['seals'])
        self.assertEqual(initial_report.download(self.store,after),old)
        evidence.verify_seals(after)
        self.assertEqual(self.store.audit_calls(s['id'],after['receipt_hashes']),n+1)
        self.assertEqual(contracts.version(after),after['checkedVersion'])
        perf=performance.summary(self.store,s['id'])
        self.assertEqual(perf['first_pass']['calls'],n)
        self.assertEqual(perf['calls'],n+1)

    def test_pause_after_reuse_never_promotes_an_incomplete_review(self):
        s=self.start()
        self.edit(s)
        self.p.crash='review'
        with self.assertRaises(Unavailable):
            self.engine.run(self.key)
        paused=self.store.get(self.key)
        self.assertNotIn('checkedVersion',paused)
        self.assertEqual(paused['status'],'paused')
        done=Engine(self.store,self.p).run(self.key)
        self.assertEqual(done['reused'],dict(blind=2,review=1))
        self.assertEqual(done['status'],'passed')
        self.assertEqual(sum(len(d) for r,d in self.p.calls if r=='blind'),2)
        self.assertNotIn('qa_prior',done)

    def test_mismatched_proof_or_receipt_never_silently_reused(self):
        s=self.start()
        pending=self.edit(s)
        pending['qa_prior']['blind'][FIRST]['input']='tamper'
        self.store.save(pending,'测试损坏的复用材料')
        with self.assertRaisesRegex((ValueError,Unavailable),'凭据|摘要|回执'):
            self.engine.run(self.key)
        self.assertEqual(self.store.get(self.key)['status'],'paused')

    def test_current_and_prior_receipts_cannot_move_between_keys(self):
        s=self.start()
        pending=self.edit(s)
        entries=pending['qa_prior']['blind']
        entries[FIRST],entries[SECOND]=entries[SECOND],entries[FIRST]
        self.store.save(pending,'测试互换引用')
        with self.assertRaisesRegex((ValueError,Unavailable),'凭据|摘要|回执'):
            self.engine.run(self.key)

    def test_control_disables_cross_cycle_reuse(self):
        with patch.dict('os.environ',BUMI_INCREMENTAL='0'):
            s=self.start()
        self.edit(s)
        result=self.engine.run(s['id'])
        self.assertEqual(result['reused'],dict(blind=0,review=0))
        self.assertEqual(len(result['review']),2)

    def test_outstanding_rows_are_not_cleared_by_input_equality(self):
        s=self.start()
        s['issues']=[dict(key=SECOND,code='REQ-01',id='previous')]
        reuse.retain(s,s['doc'],set())
        self.assertIn(FIRST,s['qa_prior']['review'])
        self.assertNotIn(SECOND,s['qa_prior']['review'])
        self.assertIn(SECOND,s['qa_prior']['blind'])

    def test_affected_scope_and_new_evidence(self):
        s=self.start()
        pending=self.edit(s)
        pending['visible']={SECOND:['核验时可见的新增事实']}
        self.store.save(pending,'对照新增材料')
        result=self.engine.run(self.key)
        self.assertEqual(result['reused'],dict(blind=1,review=0))
        self.assertEqual(len(result['review']),2)
        self.assertNotEqual(result['seals'][SECOND],s['seals'][SECOND])

    def test_cross_session_dependents_invalidated_in_both_directions(self):
        s=self.start()
        new=deepcopy(s['doc'])
        flatten(new)[SECOND]['sources']=[FIRST]
        self.assertEqual(reuse.affected_sessions(s['doc'],new,{SECOND}),{'Session-001','Session-002'})
        self.assertEqual(reuse.affected_sessions(new,s['doc'],{FIRST}),{'Session-001','Session-002'})

class RepairPacking(unittest.TestCase):
    def test_dependent_pair_crossing_limit_stays_together(self):
        from dual import repair_groups,repair_width
        doc=dict(cases=[dict(sample_id=f'Session-{i:03}',turns=[{}]*(2 if i==10 else 1)) for i in range(1,12)])
        keys=list(flatten(doc))
        groups=repair_groups(doc,keys,10)
        self.assertEqual(len(groups),2)
        self.assertCountEqual([k for g in groups for k in g],keys)
        self.assertTrue(any(set(keys[9:11])<=set(g) for g in groups))
        self.assertEqual(repair_width(doc,groups,8),8)
        groups=repair_groups(doc,keys,1)
        self.assertEqual(repair_width(doc,groups,8),1)

class PackTests(unittest.TestCase):
    def test_no_loss_no_field_alias_and_no_blind_changes(self):
        shared={'title':'不同中文符号与材料'*24, 't':'A'}
        rows=[dict(ref=str(n),stamp='a'+str(n),visible={'tools':shared},draft=dict(environment=shared,
                checks={'x':{'a':'b'}},turn=dict(text=str(n))),brief=shared) for n in range(4)]
        before=deepcopy(rows)
        rows[-1]['draft']['environment']={'foo':'B'*200}
        encoded,hint=reuse.pack(rows)
        self.assertTrue(hint)
        self.assertEqual(reuse.unpack(encoded),rows)
        self.assertEqual(encoded[0],before[0])
        self.assertEqual(encoded[-1]['draft']['environment'],rows[-1]['draft']['environment'])
        self.assertLess(len(str(encoded)),len(str(rows)))
        self.assertNotIn('$same',str(rows))
        self.assertEqual(reuse.pack(rows[:1]),(rows[:1],''))
        collision=deepcopy(rows)
        collision[0]['brief']={'$same':3}
        self.assertEqual(reuse.pack(collision),(collision,''))
        encoded[1]['brief']={'$same':3}
        with self.assertRaises(ValueError):reuse.unpack(encoded)

