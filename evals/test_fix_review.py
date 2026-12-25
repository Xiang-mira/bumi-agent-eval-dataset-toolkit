"""Regression cases for the review handoff, deliberately using no live model."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from test_dual import ROOT, Fixture, Engine, Store, adjudicate, digest, flatten, job, read_json, snapshot
from review_queue import download, mutate
from delivery_bundle import measures
from dataset_insights import insights
import bumi
import qa_contract as qa
from dataset_io import make_grid

KEY='Session-001/T01'


class Review(Fixture):
    def __init__(self,case):
        super().__init__(dispute=case=='dispute')
        self.case=case

    def call(self,role,prompt,data):
        response,receipt=super().call(role,prompt,data)
        for source,row in zip(data,response.get('items',[])):
            if role=='blind':
                if self.case in ('misroute','action'):
                    row['requirements']['C3']=[dict(kind='action',goal='仅当唯一时调用修改提醒接口改期')]
                if self.case=='omit':
                    row['requirements']={cid:[] for cid in source['clauses']}
                    row['requirements']['C2']=[dict(kind='action',goal='查询取件提醒的实际数量')]
            if role=='review':
                if self.case in ('misroute','action'):
                    row['coverage']['C3.1']['checks']=['reply.1' if self.case=='misroute' else 'tools.2']
                if self.case=='omit':
                    row['coverage']['C2.1']['checks']=['tools.1']
                if self.case=='missing':
                    row['observations']['tools.1'].update(missing=True,observable=True,source='缺少本轮工具声明。')
        receipt['output']=digest(response)
        return response,receipt


class ReviewIntegrity(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(Path(tmp.name),'review-integrity')
        self.doc=read_json(ROOT/'assets/reminder-draft.json')

    def check(self,mode):
        self.p=Review(mode)
        self.engine=Engine(self.store,self.p)
        task=job(self.store,mode,self.p,deepcopy(self.doc))
        return self.engine.run(task['id'])

    def test_comment_does_not_clear_dispute(self):
        first=self.check('dispute')
        row=deepcopy(flatten(first['doc'])[KEY])
        row.update(review='补充查询数量已经核实。')
        state=mutate(self.store,first['id'],first['version'],'edit',key=KEY,turn=row,reason=row['review'])
        self.assertEqual([i['id'] for i in state['unresolved']],[first['issues'][0]['id']])
        self.p.dispute=False
        final=self.engine.run(first['id'])
        self.assertEqual(final['status'],'waiting')
        self.assertFalse(snapshot(self.store,first['id'])['exportable'])
        review=[data[0] for role,data in self.p.calls if role=='review'][-1]
        self.assertEqual(review['risks'][0]['id'],first['issues'][0]['id'])

    def test_missing_wins_over_observable(self):
        state=self.check('missing')
        self.assertEqual(state['status'],'waiting')
        self.assertIn(('OBS-01','missing'),[(q['code'],q['category']) for q in state['issues']])
        m=measures(self.doc,insights(self.doc,[]),state['review'])
        self.assertIn('5/6',m['原子考点有可观察依据'])
        self.assertEqual(m['缺少设计材料的考点'],1)

    def test_tool_action_has_its_own_evidence(self):
        bad=self.check('misroute')
        self.assertEqual(bad['status'],'waiting')
        self.assertIn('REQ-01',{x['code'] for x in bad['issues']})
        self.assertEqual(self.check('action')['status'],'passed')
        self.assertFalse(qa.tool_action(dict(kind='action',goal='追问要修改哪条提醒'),{'tool_policy':{'calls':[{}]}}))

    def test_action_phrasings_cannot_be_skipped_or_marked_as_reply_only(self):
        for text in ('把音量调到20%', '把音量调高10%', '请把音量设为50%', '把提醒改成45分钟后', '拍照'):
            with self.subTest(goal=text):
                self.assertTrue(qa.tool_action(dict(kind='action',goal=text),{'tool_policy':{'calls':[{}]}}))
                blind = dict(requirements={'C1':[]},exclusions={'C1':'用户提供的背景情况。'})
                self.assertEqual(list(qa.uncovered_clauses({'clauses':{'C1':text}},blind)),[('C1',text)])

    def test_request_omitted_or_explained_as_context(self):
        bad=self.check('omit')
        self.assertEqual(bad['status'],'waiting')
        self.assertIn('C3',{x['field'] for x in bad['issues'] if x['code']=='REQ-04'})
        view={'clauses':qa.clauses('布米，我在家，告诉我时间。')}
        blind=dict(requirements={'C1':[], 'C2':[], 'C3':[dict(kind='result',goal='说明当前具体时刻')]},
                   exclusions={'C2':'家庭地点仅提供背景信息。'})
        self.assertFalse(list(qa.uncovered_clauses(view,blind)))
        with self.assertRaises(ValueError):
            qa.targets(view,dict(blind,exclusions={'C3':'试图隐藏实际时间要求。'}))

    def test_unjustified_name(self):
        doc=read_json(ROOT/'assets/example.json')
        turn=flatten(doc)[KEY]
        turn['points']['reply'].append(dict(yes='开头明确称呼用户为张老师。',no='没有称呼张老师。',category='表达适配度'))
        def findings():
            issues=[]
            bumi.check(doc,make_grid(doc),issues)
            return [q['code'] for q in issues]
        self.assertIn('REQ-05',findings())
        turn['text']+='请先叫我张老师。'
        self.assertNotIn('REQ-05',findings())

    def test_delivery_reports_scope_but_not_private_decision(self):
        state=self.check('dispute')
        reason='私有裁决原文只在本地项目中查阅。'
        adjudicate(self.store,state['id'],state['version'],KEY,'supply',reason)
        done=self.engine.run(state['id'])
        self.assertEqual(done['status'],'passed')
        content=download(self.store,done['id'],done['version'],'work',None)[1]
        with ZipFile(BytesIO(content)) as archive:
            from delivery_bundle import published_reviews
            html=archive.read('质检摘要.html').decode()
            self.assertIn(KEY,html)
            self.assertIn('补充材料',html)
            entry=published_reviews(done)[KEY]
            summary=entry['decision_summary']
            self.assertEqual(summary['scope'],KEY)
            self.assertEqual(summary['issues'],[state['issues'][0]['id']])
            self.assertEqual(summary['conclusion'],'补充材料')
            self.assertIn(entry['requirements']['C2.1']['quote'],flatten(self.doc)[KEY]['text'])
            self.assertEqual(entry['requirements']['C2.1']['checks'],entry['coverage']['C2.1']['checks'])
            for name in archive.namelist():
                if name.endswith(('.html','.json')):
                    self.assertNotIn(reason.encode(),archive.read(name))
