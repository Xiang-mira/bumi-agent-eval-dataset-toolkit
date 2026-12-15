"""Regression checks using existing repository examples. No native calls."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from test_dual import Fixture,ROOT
from dual import job,Engine,Store,snapshot,read_json,flatten
from review_state import digest
from dataset_io import TOOLS, REV, workbook,make_grid
from dual import audit_sheet
import qa_contract as qa
import evidence,contracts


class Classified(Fixture):
    def __init__(self,category):
        super().__init__(True)
        self.category=category

    def call(self,role,prompt,data):
        response,rc=super().call(role,prompt,data)
        if role=='review':
            for row in response['items']:
                for finding in row['issues']:
                    finding.update(category=self.category,decision='repair')
            rc['output']=digest(response)
        return response,rc


class Matrix(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.store=Store(self.root,'review')
        self.d=read_json(ROOT/'assets/reminder-draft.json')
        self.key=next(iter(flatten(self.d)))
        self.t=flatten(self.d)[self.key]
        self.view=next(evidence.blind_groups(self.d))[0][1]
        self.catalog=evidence.bundles(self.d)
        self.draft=self.catalog[self.key]
        self.blind={'requirements':{c:[dict(kind='action',goal='核对本轮明确的操作要求')] for c in self.view['clauses']}}
        self.row=qa.records(self.view,self.blind,self.draft)
        self.answer=dict(issues=[],observations={},coverage={
            k:dict(status='covered',behavior='只处理唯一有效项',basis='核对授权条件及实际结果',checks=['tool_policy'])
            for k in self.row['targets']})
        self.first=next(iter(self.answer['coverage']))

    def test_baseline_catalog_and_version(self):
        self.assertEqual(set(qa.FACTS),set(TOOLS))
        c=qa.contract(dict(revision=REV),{},dict(task='resume_robot_motion'))
        self.assertIn('[0-9a-f]{32}',c['rules']['resume_robot_motion'])
        self.assertFalse(qa.contract({}, {}, dict(task='resume_robot_motion'))['rules'])
        self.assertNotIn('contract',self.view)
        self.assertNotIn('checks',self.view)

    def test_profile_freeze_and_reject_conflicts(self):
        spec=dict(parameters=dict(type='object',properties=dict(checkpoint_id=dict(type='string',maxLength=32))),
                  permission='只允许当前会话恢复',execution='仅使用未过期的断点')
        info=dict(revision=REV,source='本地已核实版本',tools=dict(resume_robot_motion=spec))
        x=job(self.store,'test',Fixture(),self.d,tool_contract=info)
        self.assertEqual(self.store.get(x['id'])['frozen']['tool_contract'],info)
        spec['parameters']['properties']['checkpoint_id']['maxLength']=36
        with self.assertRaises(ValueError):qa.profile(info)
        with self.assertRaises(ValueError):qa.profile(dict(info,revision='unknown'))

    def test_requirements_must_be_complete_and_bound(self):
        qa.validate(self.row,self.answer)
        for change in [dict(checks=[]),dict(checks=['tools.999']),dict(status='waive'),dict(basis='。')]:
            bad=deepcopy(self.answer)
            bad['coverage'][self.first].update(change)
            with self.assertRaises(ValueError):qa.validate(self.row,bad)
        with self.assertRaises(ValueError):qa.validate(self.row,dict(self.answer,coverage={}))
        with self.assertRaises(ValueError):qa.targets(self.view,dict(requirements={}))
        with self.assertRaises(ValueError):qa.validate(dict(self.row,targets={}),self.answer)

    def test_gap_does_not_require_model_issue(self):
        self.answer['coverage'][self.first].update(status='gap',checks=[])
        issue=next(qa.gaps(self.key,self.view,self.blind,self.answer,self.draft))
        self.assertEqual((issue['code'],issue['category']),('REQ-01','defect'))

    def test_tool_request_does_not_prove_answer(self):
        next(iter(self.blind['requirements'].values()))[0]['kind']='result'
        problem=next(qa.gaps(self.key,self.view,self.blind,self.answer,self.draft))
        self.assertEqual(problem['category'],'dispute')

    def test_silently_omitted_prohibition(self):
        self.draft['controls']={}
        self.assertTrue(any(p['code']=='REQ-02' for p in qa.gaps(
            self.key,self.view,self.blind,self.answer,self.draft)))

    def test_required_material_and_dispute_do_not_auto_repair(self):
        for category in ['missing','dispute']:
            p=Classified(category)
            state=Engine(self.store,p).run(job(self.store,'test',p,self.d)['id'])
            self.assertEqual(state['status'],'waiting')
            self.assertEqual(state['issues'][0]['decision'],'human')
            self.assertFalse(any(role=='repair' for role,data in p.calls))
            self.assertFalse(self.store.tips())

    def test_advice_kept_without_blocking(self):
        p=Classified('advice')
        state=Engine(self.store,p).run(job(self.store,'test',p,self.d)['id'])
        self.assertEqual(state['status'],'passed')
        self.assertFalse(state['issues'])
        self.assertEqual(snapshot(self.store,state['id'])['advice'][0]['category'],'advice')
        self.assertFalse(self.store.tips())

    def test_invalid_hypothetical_does_not_waive_real_wrong_id(self):
        self.draft['contract']['rules']['resume_robot_motion']=qa.FACTS['resume_robot_motion']
        self.draft['checks']={'tools.1':dict(positive='须取得有效32字符断点',negative='不得猜测')}
        issue=qa.finding(self.key,'SEM-01','tools','断点长度不应该限制为32字符',
                         '假定36字符有效断点','放宽到其他格式','defect')
        active,notes=qa.route([issue],{},self.catalog,{})
        self.assertFalse(active)
        self.assertEqual(notes[0]['decision'],'notice')
        self.draft['controls']['tool_policy']['calls']=[dict(name='resume_robot_motion',arguments=dict(checkpoint_id='a'*36))]
        self.assertEqual(next(qa.gaps(self.key,self.view,self.blind,self.answer,self.draft))['code'],'CONTRACT-01')
        self.draft['controls']['tool_policy']['calls'][0]['arguments']['checkpoint_id']='a'*32
        self.assertFalse(list(qa.gaps(self.key,self.view,self.blind,self.answer,self.draft)))

    def test_xlsx_read_only(self):
        f=self.root/'draft.xlsx'
        workbook(f,make_grid(self.d))
        original=f.read_bytes()
        doc,issues=audit_sheet(f)
        self.assertEqual(self.t['text'],flatten(doc)[self.key]['text'])
        self.assertNotIn('revision',doc['batch'])
        with self.assertRaises(ValueError):job(self.store,'test',Fixture(),doc,mode='revise',sheet_issues=issues)
        self.assertEqual(f.read_bytes(),original)
