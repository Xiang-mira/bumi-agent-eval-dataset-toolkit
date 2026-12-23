"""Coverage regressions use in-memory examples and offline model doubles only."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from test_dual import Fixture, Engine, Store, job, digest, Native
from scale_quality import batch
from dataset_io import SCENES, save
from fast_checks import check_plan
import batch_plan
import coverage_plan
import initial_report
import launch


def quotas(n=30):
    return dict(scenes={k:n//4+(i<n%4) for i,k in enumerate(SCENES)}, context={'同一会话':n//5,'跨会话记忆':0})


class Plans(unittest.TestCase):
    def test_plan_and_creation_freeze_identical_constraints(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'quotas.json'
            save(path,quotas())
            data = launch.run(launch.parse(['--config',str(Path(tmp)/'no-config'),'check-plan','--turns','30','--workers','8','--quotas',str(path)]))
            stats, parts = data['coverage'], data['plan']
            self.assertEqual(stats['sessions']+stats['followups'],30)
            self.assertEqual(stats['multi_min'],0)
            self.assertEqual(stats['memory_min'],{})
            self.assertEqual(sum(p['quotas']['context']['同一会话'] for p in parts),6)
            self.assertEqual(stats['session_lengths'],coverage_plan.preview(parts)['session_lengths'])
            self.assertEqual(data['model_requests_sent'],0)
            check_plan(parts,30,quotas(),workers=8)
            self.assertEqual(batch_plan.plan(30,10,deepcopy(parts),workers=8,quotas=quotas()),parts)
            provider = Native('fixture-a','fixture-b')
            from unittest.mock import patch
            with patch.dict('os.environ',BUMI_WORKERS='8',BUMI_AUTHOR_WORKERS='8'), patch.object(provider,'call') as mock:
                s = job(Store(tmp,'test'),'预检',provider,request='综合组',mode='create',turns=30,
                        purpose='development',quotas=quotas())
            self.assertEqual(s['frozen']['plan'],parts)
            mock.assert_not_called()

    def test_multiple_sizes_and_mixed_memory(self):
        for turns in (10,20,30,50,75):
            for width in (1,4,8):
                for cross in (0,turns//10):
                    q=quotas(turns)
                    q['context']={'同一会话':turns//5-cross,'跨会话记忆':cross}
                    if cross and turns<11+cross:
                        with self.assertRaises(ValueError):
                            check_plan(None,turns,q,workers=width,limit=20)
                        continue
                    parts=batch_plan.plan(turns,20,None,workers=width,quotas=q)
                    self.assertEqual(coverage_plan.preview(parts)['planned_turns'],turns)
                    check_plan(None,turns,q,workers=width,limit=20)
                    check_plan(parts,turns,q,workers=width,limit=20)

    def test_no_override_of_explicit_plans_narrow_briefs_or_dimensions(self):
        parts=[dict(turns=5)]*6
        self.assertEqual(batch_plan.plan(30,10,parts,quotas=quotas()),parts)
        for q in (None,{'scenes':{'知识与学习':30}}, {'tasks':{'知识问答':30}}):
            self.assertTrue(all('session_lengths' not in p for p in batch_plan.plan(30,10,None,quotas=q)))
        q=dict(quotas(),dimensions={'工具调用':0})
        parts=batch_plan.plan(30,10,None,quotas=q)
        self.assertTrue(all('coverage' not in p and 'session_lengths' in p for p in parts))
        check_plan(parts,30,q)
        q=dict(quotas(),context={'同一会话':[2,6],'跨会话记忆':[0,4]})
        parts=batch_plan.plan(30,10,None,quotas=q)
        self.assertEqual(coverage_plan.preview(parts)['planned_turns'],30)
        self.assertEqual(sum(r.get('context')=='跨会话记忆' for p in parts for r in p['outline']),0)
        self.assertTrue(all(p.get('quality')=='integrated' for p in parts))
        check_plan(parts,30,q)

    def test_memory_quota_only_keeps_ordinary_minima_and_short_source_dialogues(self):
        q=dict(quotas(),dimensions={'上下文与记忆':6},context={'同一会话':3,'跨会话记忆':3})
        p=batch_plan.plan(30,32,None,quotas=q)
        self.assertEqual(p[0]['session_lengths'][:2],[1,13])
        self.assertEqual([r.get('context') for r in p[0]['outline'][11:14]],['跨会话记忆']*3)
        check_plan(None,30,q,limit=32)

    def test_bad_session_lengths_and_coverage(self):
        for lengths in (None,'2',[],[True,1],[0,2],[1.0,1],[-1,3],[1], [2,1]):
            with self.assertRaises(ValueError):
                batch_plan.plan(2,10,[dict(turns=2,session_lengths=lengths)])
        for cov in (None,{},dict(memory_min={'个性化记忆':1},multi_min=1),
                    dict(memory_min={},multi_min=True),dict(memory_min={'知识与学习':3},multi_min=1)):
            with self.assertRaises(ValueError):
                batch_plan.plan(2,10,[dict(turns=2,session_lengths=[2],coverage=cov)])

    def test_explicit_boundaries_remain_ordered_after_merge_and_edit(self):
        doc=batch(3)
        doc['cases'][0]['turns'].extend(doc['cases'].pop(1)['turns'])
        part=dict(turns=3,session_lengths=[2,1])
        self.assertEqual(batch_plan.group_failures(doc,[part]),[])
        self.assertTrue(batch_plan.group_failures(doc,[dict(part,session_lengths=[1,2])]))
        for c in doc['cases']:
            for t in c['turns']:
                t['points']['context_memory']=[['记住本人的配额。','混淆其他用户配额。']]
                t['context']='同一会话'
        part['coverage']=dict(memory_min={'知识与学习':3},multi_min=3)
        self.assertEqual(batch_plan.group_failures(doc,[part]),[])
        doc['cases'][0]['turns'][0]['points']={'reply':[['合理回答问题。','内容错误。']]}
        self.assertEqual(len(batch_plan.group_failures(doc,[part])),2)

    def test_coverage_counts_do_not_bleed_across_scenes_or_memory(self):
        part=dict(coverage=dict(memory_min={'知识与学习':1,'闲聊与陪伴':1},multi_min=2))
        points={'context_memory':[1],'reply':[2]}
        turns=[dict(task='知识问答',points=points),dict(task='日常交流',points={'reply':[1]}),
               dict(task='提醒管理',points={'reply':[3]})]
        self.assertEqual(len(coverage_plan.issues(part,[dict(turns=turns)],1)),2)

    def test_continuations_are_local_and_memory_needs_a_source(self):
        part=dict(session_lengths=[2,2],coverage=dict(memory_min={},multi_min=1))
        t=dict(task='知识问答')
        linked=dict(t,continues=1)
        mem=dict(task='设备管理',continues=1)
        coverage_plan.check_design([t,linked,t,linked],part,{})
        coverage_plan.check_design([t,linked,t,mem],part,dict(context={'同一会话':1}))
        for bad in (None,0,True,2,3,4,'1'):
            with self.assertRaises(ValueError):
                coverage_plan.check_design([t,linked,t,t if bad is None else dict(t,continues=bad)],part,{})
        for rows in ([mem,t,t,mem],[t,t,t,linked],[t,linked,mem,t]):
            with self.assertRaises(ValueError):
                coverage_plan.check_design(rows,part,dict(context={'同一会话':1,'跨会话记忆':0}))


class Dialogue(Fixture):
    def __init__(self, fault=None):
        super().__init__()
        self.fault=fault

    def call(self, role, prompt, data):
        result, receipt = super().call(role,prompt,data)
        if role=='author':
            doc=batch(2)
            doc['batch'].pop('protect')
            doc['batch'].pop('execution')
            doc['batch']['sessions']=1
            c=doc['cases'][0]
            c['turns'].extend(doc['cases'].pop()['turns'])
            c['completion']='standard'
            for t,plan in zip(c['turns'],result['blueprint'],strict=True):
                t['basis']['reply']=['中','计算剩余数量并满足只报数字的限制']
                plan.update(task=t['task'],claim='判断借书的剩余额度',evidence='可用数量取决于先前说明的规则',
                            shortcut='误答总额度或已借数量',alternative='只说正确数字也是合法的',
                            missing='额度缺失时需要追问',completion='给出正确的剩余数量')
            c['turns'][1]['text']='换到第二分馆，限额比刚才多一本，已借数量不变。那还能借几本？只报数量。'
            if self.fault!='disconnected':
                result['blueprint'][1]['continues']=1
            if self.fault=='missing':
                c['turns'][1]['task']='设备管理'
            result['draft']=doc
            receipt['output']=digest(result)
        return result,receipt


class Submission(unittest.TestCase):
    def run_job(self,tmp,provider):
        store=Store(tmp,'test')
        part=dict(turns=2,session_lengths=[2],coverage=dict(memory_min={},multi_min=0))
        s=job(store,'普通追问',provider,request='知识问答',mode='create',turns=2,
              purpose='development',parts=[part])
        return store,Engine(store,provider).run(s['id'])

    def test_fail_before_lock_and_blind(self):
        for fault in ('disconnected','missing'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                provider=Dialogue(fault)
                _,s=self.run_job(tmp,provider)
                self.assertEqual(s['status'],'author_rejected')
                self.assertFalse(s['blueprints'])
                self.assertEqual(set(r for r,_ in provider.calls),{'author'})

    def test_speaker_order_survives_blind_review_and_initial_tables(self):
        class Pair(Dialogue):
            def call(self,role,prompt,data):
                raw,receipt=super().call(role,prompt,data)
                if role=='author' and 'draft' in raw:
                    turns=raw['draft']['cases'][0]['turns']
                    turns[0]['speaker']='A'
                    turns[1]['speaker']='B'
                    receipt['output']=digest(raw)
                return raw,receipt
        with tempfile.TemporaryDirectory() as tmp:
            provider=Pair()
            store=Store(tmp,'two')
            parts=[dict(turns=2,session_lengths=[2],coverage=dict(memory_min={},multi_min=0))]
            s=job(store,'两位管理员',provider,request='A 和 B 分别提出一个借阅额度计算问题。B 按 A 提到的公共规则继续发问。',
                  mode='create',turns=2,purpose='development',parts=parts)
            state=Engine(store,provider).run(s['id'])
            self.assertEqual(state['status'],'passed')
            views=sorted((r['speaker'],r['history_speakers']) for role,data in provider.calls
                         if role=='blind' for r in data)
            self.assertEqual(views,[('A',[]),('B',['A'])])
            with ZipFile(BytesIO(initial_report.download(store,state))) as z:
                self.assertEqual([r[5] for r in json.loads(z.read('dataset.json'))[1:]],['A','B'])
                self.assertEqual(json.loads(z.read('report.json'))['coverage']['speakers'],{'A':1,'B':1})

    def test_passed_dialogue_has_isolated_blinds_and_auditable_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider=Dialogue()
            store,s=self.run_job(tmp,provider)
            self.assertIn(s['status'],('passed','reviewed'),s.get('author_returns'))
            blinds=[rows for role,rows in provider.calls if role=='blind']
            self.assertEqual(sorted(map(len,blinds)),[1,1])
            self.assertFalse(any('continues' in str(data) for data in blinds))
            self.assertEqual(sum(r=='author' for r,_ in provider.calls),1)
            with ZipFile(BytesIO(initial_report.download(store,s))) as z:
                report=json.loads(z.read('report.json'))
                self.assertEqual(report['coverage']['ordinary_followups'],1)
                self.assertEqual(report['coverage']['ordinary_multi'],2)
                self.assertEqual(report['coverage_plan']['sessions'],1)
                self.assertIn('会话与考点覆盖',z.read('report.md').decode())
                self.assertEqual(report['rows'][1]['design']['continues'],1)
                self.assertIn('对照本会话 T01',z.read('report.md').decode())
