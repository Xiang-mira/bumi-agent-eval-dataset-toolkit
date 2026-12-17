"""Integrated commission checks against signed offline responses."""
import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from test_dual import Engine, Store, digest, job
from test_coverage_plan import Dialogue, quotas
from test_topic_review import area, dialogue
from dataset_io import PARENT, SCENES
import batch_plan
import coverage_plan
import initial_report
import launch
import question_review
import review_reuse


class IntegratedPreflight(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = ['--config', str(Path(tmp.name)/'empty.json')]

    def test_task_pool_and_difficulty_match_real_commission(self):
        tasks=['知识问答','日常交流','语言娱乐','设备管理','提醒管理','记忆检索']
        args=launch.parse([*self.config,'check-plan','--turns','30','--task-pool',*tasks,'--workers','8'])
        preview=launch.run(args)
        self.assertEqual(preview['model_requests_sent'],0)
        self.assertEqual(preview['quotas']['scenes'],dict.fromkeys(SCENES,6))
        self.assertEqual(preview['quotas']['tasks']['设备管理'],3)
        self.assertEqual(sum(p['quotas']['tasks']['提醒管理'] for p in preview['plan']),3)
        for p in preview['plan']:
            for t,n in p['quotas']['tasks'].items():
                self.assertEqual(sum(row['task']==t for row in p['outline']),n)
        self.assertEqual(preview['coverage']['high_min'],10)
        self.assertEqual(preview['coverage']['integrated_groups'],7)
        self.assertEqual(preview['coverage']['multi_min'],13)
        self.assertEqual(sum(preview['coverage']['intent_min'].values()),14)
        self.assertEqual(sorted(n for p in preview['plan'] for n in p['session_lengths']),[2,3,3,4,5,5,8])
        self.assertGreaterEqual(preview['coverage']['mixed_dialogues'],3)
        self.assertTrue(all('tools' not in p for p in preview['plan']))

    def test_open_coverage_preserves_enabled_task_mix_and_memory_source(self):
        p=launch.run(launch.parse([*self.config,'check-plan','--turns','50','--task-pool',*PARENT,'--workers','8']))
        self.assertEqual(set(p['quotas']['tasks']),set(PARENT))
        self.assertTrue(all(n>0 for n in p['quotas']['tasks'].values()))
        self.assertEqual(sum(p['quotas']['tasks'].values()),50)
        self.assertEqual(p['plan'][-1]['quotas']['tasks']['日常交流'],1)
        self.assertEqual(p['coverage']['high_min'],17)
        self.assertNotIn('tools',p['quotas'])

    def test_explicit_difficulty_and_dimensions_win(self):
        q=dict(quotas(),difficulty={'低':30},dimensions={'意图理解':0})
        parts=batch_plan.plan(30,10,None,workers=8,quotas=q)
        self.assertEqual(sum(p['quotas']['difficulty']['低'] for p in parts),30)
        self.assertTrue(all('coverage' not in p and p['quality']=='integrated' for p in parts))
        self.assertTrue(all('quality' not in p for p in batch_plan.plan(30,10,None,quotas={'tasks':{'知识问答':30}})))
        for q,items in [({'tasks':{}},['知识问答']),({},['知识问答']*2),({},['未知任务']),
                        ({'scenes':{'行动与办事':30}},['知识问答']),({},[])]:
            with self.assertRaises(ValueError):
                coverage_plan.task_quotas(30,q,items)

    def test_each_followup_is_bound_and_scope_is_session_local(self):
        part=dict(quality='integrated',session_lengths=[2,3])
        t=dict(task='知识问答')
        a=dict(t,continues=1)
        entries=[t,a,t,a,dict(t,continues=2)]
        coverage_plan.check_design(entries,part,{})
        for pos,bad in [(0,a),(1,t),(2,a),(3,dict(t,continues=3)),(4,t),(4,dict(t,continues=False))]:
            rows=deepcopy(entries)
            rows[pos]=bad
            with self.assertRaises(ValueError):
                coverage_plan.check_design(rows,part,{})

    def test_unrelated_blocks_and_meta_instructions_get_rejected(self):
        part=dict(quality='integrated',turns=4,session_lengths=[2,2],
                  quotas=dict(scenes={'知识与学习':2,'行动与办事':2}))
        a=dict(task='知识问答',text='为什么天会变暗？',points={})
        b=dict(task='设备管理',text='用测试接口查剩下多少电。',points={})
        doc=dialogue([a,a],[b,b])
        self.assertEqual(len(coverage_plan.issues(part,doc['cases'],1)),3)
        b['text']='现在先别调音量，帮我看看电够不够。'
        self.assertEqual(coverage_plan.issues(part,dialogue([a,b],[a,b])['cases'],1),[])
        b['text']='用测试接口查剩下多少电。'
        with self.assertRaisesRegex(ValueError,'测试接口'):
            coverage_plan.check_submission(part,dialogue([a,b],[a,b]),[a,b,a,b],1)


class QualityReview(unittest.TestCase):
    def test_candidate_visible_only_for_review_and_recomputed_after_edits(self):
        doc=dialogue([dict(area('桌面'),difficulty='高')],[dict(area('地面'),difficulty='中')])
        a,b='Session-001/T01','Session-002/T01'
        part={'quality':'integrated'}
        s=dict(mode='create',frozen=dict(plan=[part]),doc=doc,plans={a:{},b:{}},
               blueprints=[dict(plan=[{},{}])],briefs={k:dict(part=part) for k in (a,b)})
        checks=question_review.checks_by_key(s)
        self.assertIn('level',checks[a])
        self.assertEqual(checks[b]['compare1']['key'],a)
        self.assertNotIn('compare1',checks[a])
        doc['cases'][0]['turns'][0]['reply']+='可以举例。'
        updated=question_review.checks_by_key(s)
        self.assertNotEqual(digest(checks[b]),digest(updated[b]))
        s['mode']='audit'
        self.assertFalse(question_review.checks_by_key(s))

    def test_missing_and_negative_checks(self):
        req={'link':{},'level':{},'compare1':{}}
        ok=dict(met=True,basis='改变了原定的交付范围。')
        for invalid in ({},{'link':ok},{k:dict(ok,met=0) for k in req},{k:dict(ok,basis='同上') for k in req}):
            with self.assertRaises(ValueError):
                question_review.validate(req,dict(quality_checks=invalid))
        no=dict(quality_checks={k:dict(ok,met=False) for k in req})
        question_review.validate(req,no)
        issues=list(question_review.findings('a',no))
        self.assertEqual({r['code'] for r in issues},{'MIX-01','MIX-02','MIX-03'})

    def test_signed_review_and_report_bind_continuation_and_block_bad_answer(self):
        class CheckDialogue(Dialogue):
            def call(self,role,prompt,data):
                obj,receipt=super().call(role,prompt,data)
                if role=='review' and self.fault=='link':
                    for row in obj['items']:
                        if 'quality_checks' in row:
                            row['quality_checks']['link']=dict(met=False,basis='仅主题相同，未复用先前条件。')
                    receipt['output']=digest(obj)
                return obj,receipt
        for fault in (None,'link'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                store=Store(tmp,'topic')
                provider=CheckDialogue(fault)
                part=dict(quality='integrated',turns=2,session_lengths=[2])
                task=job(store,'普通多轮',provider,request='知识问答',mode='create',turns=2,
                         purpose='development',parts=[part])
                state=Engine(store,provider).run(task['id'])
                self.assertTrue(all('quality_checks' not in str(data) for r,data in provider.calls if r=='blind'))
                self.assertTrue(any('quality_checks' in str(data) for r,data in provider.calls if r=='review'))
                self.assertEqual(any(i['code']=='MIX-01' for i in state['issues']),bool(fault))
                if fault:
                    self.assertEqual(state['status'],'reviewed')
                review_reuse.verify_results(store,state)
                with ZipFile(BytesIO(initial_report.download(store,state))) as z:
                    report=json.loads(z.read('report.json'))
                    self.assertEqual(report['rows'][1]['review']['quality_checks']['link']['met'],not fault)
                    self.assertIn('承接依据',z.read('report.md').decode())
