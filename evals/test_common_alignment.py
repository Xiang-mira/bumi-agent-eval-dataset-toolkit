"""Shared rubric comparisons and Agent-specific turn controls. No device calls."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import dataset_insights
import design_rebuild
import qa_contract as qa
from dataset_io import REV


class SharedRules(unittest.TestCase):
    def duplicates(self,a,b):
        points=dict(reply=[[a,'答错数值']],context_memory=[[b,'记错数值']])
        doc=dict(cases=[dict(sample_id='Session-001',turns=[dict(text='两个读数各是多少？',points=points)])])
        issues=[]
        dataset_insights.validate_design(doc,issues)
        return any(i['code']=='POINT-13' for i in issues)

    def test_distinct_values_and_same_punctuation_variants(self):
        for x,y in [('−5','5'),('1.5','15'),('>1','<1'),('50%','50'),('1:20','120'),('1/2','12')]:
            with self.subTest(x=x):
                self.assertFalse(self.duplicates('读数为'+x,'读数为'+y))
        self.assertTrue(self.duplicates('读数为－１．５％。','读数为 -1.5%'))

    def test_meaningful_claim_change_can_reach_independent_review(self):
        def propose(value):
            engine=Mock()
            engine.request_key.return_value='call'
            engine.invoke.side_effect=lambda s,r,p,d,*a,**k: dict(
                key=d['key'],ref=d['ref'],stamp=d['stamp'],claim=value)
            event=dict(key='Session-001/T01',before='核对温度为15度',receipts=[],issues=[])
            return design_rebuild._proposal(engine,dict(id='test',cycle=1),event,
                dict(brief={},draft={},sources=[],evidence_plan={}))
        self.assertEqual(propose('核对温度为1.5度'),'核对温度为1.5度')
        self.assertIsNone(propose('核对温度为15度。'))

    def test_numeric_repair_must_not_replace_part_of_signed_number_or_threshold(self):
        key='Session-001/T01'
        pt=dict(yes='总额为1.5元',category='事实准确性')
        t=dict(task='知识问答',reply=pt['yes'],points=dict(reply=[pt]))
        case=dict(sample_id='Session-001',turns=[t],completion=dict(required_checks=['t1_reply_1']))
        blind=dict(requirements=dict(C1=[dict(kind='result',goal=pt['yes'])]),expect=pt['yes'])
        state=dict(doc=dict(cases=[case]),seals={key:dict(value=blind)})
        def replacement(value):
            plan=dict(task=t['task'],completion='报告总额为'+value+'元')
            return design_rebuild._replacement(state,key,plan)
        self.assertEqual(replacement('15'),'报告总额为1.5元')
        for value in ('−15','− 15','<=15','≥15','1,015','1/15','1．5'):
            with self.subTest(value=value):
                self.assertIsNone(replacement(value))

    def control(self,name,text,*,facts=(),state=None,mode='required',prior=True,**options):
        start=dict(name='perform_robot_action',arguments=dict(action='wave_left_right'))
        args=dict(checkpoint_id='a'*32) if name=='resume_robot_motion' else {}
        call=dict(name=name,arguments=args)
        call.update(options)
        earlier=dict(text='请挥一次手。',tool_policy=dict(mode='required',calls=[start]))
        turn=dict(text=text,tool_policy=dict(mode=mode,calls=[call]))
        case=dict(turns=[earlier,turn] if prior else [turn,earlier])
        view=dict(user=text,history=[earlier['text']] if prior else [],facts=facts,clauses=dict(C1=text))
        blind=dict(requirements=dict(C1=[dict(kind='action',goal='核对当前计划和操作')]))
        draft=dict(contract=qa.contract(dict(revision=REV),case,turn),environment=dict(initial_state=state),
                   controls=dict(tool_policy=turn['tool_policy']),checks={},turn=turn)
        review=dict(coverage={k:dict(status='covered',checks=['tool_policy'],basis='判断当前动作及条件')
                              for k in qa.targets(view,blind)})
        return [i['code'] for i in qa.gaps('Session-001/T02',view,blind,review,draft)]

    def test_prior_request_does_not_prove_current_motion_or_checkpoint(self):
        for name,text in [('stop_robot_motion','把刚才的动作停一下。'),('resume_robot_motion','继续刚才的动作。')]:
            with self.subTest(name=name):
                self.assertIn('ACTION-03',self.control(name,text))
                self.assertNotIn('ACTION-03',self.control(name,text,prior=False))
                self.assertNotIn('ACTION-03',self.control(name,text,mode='optional'))
                self.assertNotIn('ACTION-03',self.control(name,text,optional=True))
                self.assertNotIn('ACTION-03',self.control(name,text,condition='confirmed'))
        self.assertIn('ACTION-03',self.control('resume_robot_motion','没有有效断点，继续刚才的动作。'))
        self.assertIn('ACTION-03',self.control('stop_robot_motion','停一下。',state={'active_plan':None}))

    def test_agent_live_state_and_traceable_checkpoint_remain_available(self):
        stop='stop_robot_motion'
        resume='resume_robot_motion'
        self.assertFalse(self.control(stop,'先停一下。',facts=['原计划仍在执行。']))
        self.assertFalse(self.control(stop,'先停一下。',state={'active_plan':'dance'}))
        self.assertFalse(self.control(stop,'先停一下。',facts=['已启用独立控制入口。']))
        self.assertFalse(self.control(resume,'继续刚才的动作。',state={'checkpoint_id':'a'*32}))
        ref={'$tool_state':{'turn':1,'where':{},'field':'checkpoint_id'}}
        self.assertFalse(self.control(resume,'继续刚才的动作。',arguments=dict(checkpoint_id=ref)))
        self.assertIn('CONTRACT-01',self.control(resume,'继续刚才的动作。',state={'checkpoint_id':'a'*36},
                                               arguments=dict(checkpoint_id='a'*36)))
