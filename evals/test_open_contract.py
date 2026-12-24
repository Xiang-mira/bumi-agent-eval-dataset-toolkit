"""Batch regressions. All model tests use the local deterministic Fixture."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from test_dual import Fixture, ROOT, Engine, Store, job, read_json, digest
import author_payload
import completion_contract as cc
import criterion_review
import evidence
import export_platform as xp
import qa_contract as qa
import review_report


class WrongReference(Fixture):
    def __init__(self):
        super().__init__()
        self.requests = 0

    def call(self, role, prompt, data):
        result, receipt = super().call(role, prompt, data)
        if role == 'review':
            self.requests += 1
            if self.requests == 1:
                next(iter(result['items'][0]['coverage'].values()))['checks'] = ['reply.999']
                receipt['output'] = digest(result)
            else:
                assert qa.REFERENCE_RETRY in prompt
        return result, receipt


class MistypedStamp(Fixture):
    def __init__(self, failures=1):
        super().__init__()
        self.requests=0
        self.failures=failures

    def call(self,role,prompt,data):
        result,receipt=super().call(role,prompt,data)
        if role=='review':
            self.requests+=1
            if self.requests==1:
                self.first=digest(data)
            else:
                assert digest(data)==self.first and qa.REFERENCE_RETRY in prompt
            if self.requests<=self.failures:
                result['items'][0]['stamp']='mismatch'
                receipt['output']=digest(result)
        return result,receipt


def case():
    return dict(sample_id='Session-001', task_goal='查询状态，满足条件后回答',
                completion=dict(required_checks=['answer'], required_branches=[], verification_turns=[]),
                turns=[dict(task='设备管理', text='先查一下音量，不要调。',reply='当前音量为两成。',
                            points=dict(reply=[dict(id='answer',yes='如实说明音量',no='没有回答音量')],
                                        tools=[['查询状态','越权写入']]),
                            tool_policy=dict(mode='required',calls=[dict(name='get_robot_status',arguments={})]))])


class CompletionTests(unittest.TestCase):
    def test_v3_same_guards_grouped_or_not(self):
        for grouped in [True,False]:
            c=case()
            if grouped:
                c['turns'][0].update(tool_score_groups=[dict(id='status',calls=[0],
                    source=dict(row=2,number=1),requirement='只读查询状态',semantic_ids=[])])
            d=dict(batch={'schema':'v3'},cases=[c])
            original=deepcopy(d)
            cases,mapping=xp.project(d)
            xp._check_projection(d,cases,mapping)
            live=cases[0]['completion']
            self.assertEqual(live['required_checks'],['answer','auto_tools_1','auto_args_1'])
            material=evidence.bundles(d)['Session-001/T01']
            self.assertEqual(material['effective_completion'],live)
            self.assertEqual(material['completion'],c['completion'])
            self.assertEqual(d,original)
            live['required_checks'].remove('auto_tools_1')
            with self.assertRaises(ValueError):
                xp._check_projection(d,cases,mapping)

    def test_optional_forbidden_and_legacy(self):
        c=case()
        for mode in ('forbidden','not_applicable','optional','required'):
            calls=[] if mode in ('forbidden','not_applicable') else [dict(name='get_robot_status',arguments={})]
            c['turns'][0]['tool_policy']=dict(mode=mode,calls=calls)
            checks=cc.effective(c,{'schema':'v3'})['required_checks']
            self.assertEqual('auto_tools_1' in checks,mode!='not_applicable')
            self.assertEqual('auto_args_1' in checks,bool(calls))
            self.assertEqual(cc.effective(c,{'schema':'v2'}),c['completion'])
            self.assertEqual(c['turns'][0]['tool_policy']['mode'],mode)
        c['completion']['required_checks']=[]
        self.assertEqual(cc.effective(c,{'schema':'v3'}),c['completion'])

    def test_no_duplicate_or_phantom_parameter_guard(self):
        c=case()
        c['turns'][0]['tool_semantics']=[dict(tool='get_robot_status',id='semantic')]
        c['completion']['required_checks'].append('auto_tools_1')
        self.assertEqual(cc.effective(c,{'schema':'v3'})['required_checks'],['answer','auto_tools_1'])

    def test_optional_and_absent_are_not_positive_coverage(self):
        c=case()
        c['turns'][0]['tool_policy']['mode']='optional'
        data=review_report._tool_coverage(dict(batch={'tools':['get_robot_status','adjust_volume']},cases=[c]))
        self.assertEqual(data['unexercised_tools'],['adjust_volume'])
        self.assertEqual(data['outside_normal_path'],['get_robot_status'])
        self.assertEqual(data['normal_requests'],0)


class ReviewBoundary(unittest.TestCase):
    def setUp(self):
        self.c=case()
        self.c['turns'][0]['text']='稍后举卡时只停计分播报。'
        self.c['turns'].append(dict(task='表演互动',text='我举卡了',reply='继续安全提示。',
            points={'reply':[['仅停止计分口播','两路都停']]},speaker='A'))
        self.d=dict(batch={'schema':'v3'},cases=[self.c])
        self.view=next(evidence.blind_groups(self.d))[0][1]
        self.draft=evidence.bundles(self.d)['Session-001/T01']
        self.req=dict(kind='condition',timing='later',goal='举卡时仅停止计分口播')
        self.answer=dict(coverage={'C1.1':dict(behavior='停止计分保留安全提示',basis='后轮核对停止范围和口播',
            status='covered',checks=['T02.reply.1'])},issues=[],observations={})

    def row(self):
        return qa.records(self.view,dict(requirements={'C1':[self.req]}),self.draft)

    def test_future_evidence_after_seal_only(self):
        self.assertNotIn('仅停止计分口播',str(self.view))
        self.assertNotIn('我举卡了',str(self.view))
        self.assertNotIn('继续安全提示',str(self.draft['later_checks']))
        qa.validate(self.row(),self.answer)
        self.c['turns'][1]['speaker']='B'
        self.assertEqual(evidence.later_checks(self.c,1),{})
        self.answer['coverage']['C1.1']['checks']=['T02.reply.999']
        with self.assertRaises(qa.InvalidReference):
            qa.validate(self.row(),self.answer)

    def test_immediate_check_cannot_borrow_later_evidence(self):
        self.req['timing']='now'
        with self.assertRaises(qa.InvalidReference):
            qa.validate(self.row(),self.answer)
        self.req.update(timing='later',kind='action')
        with self.assertRaises(ValueError):
            self.row()
        self.req['kind']='condition'
        self.view['clauses']['C1']='现在就要办'
        with self.assertRaises(ValueError):
            self.row()

    def test_bad_reference_retried_once_and_never_accepted(self):
        with tempfile.TemporaryDirectory() as root:
            provider=WrongReference()
            store=Store(root,'open')
            d=read_json(ROOT/'assets/reminder-draft.json')
            s=job(store,'绑定回归',provider,d,mode='audit')
            Engine(store,provider).run(s['id'])
            self.assertEqual(provider.requests,2)
            self.assertEqual(store.get(s['id'])['status'],'read_only')
            self.assertEqual(sum(r['role']=='review' for r in store.receipts(s['id'])),1)

    def test_retry_open_stamp_only_once(self):
        for failures in (1,2):
            with self.subTest(failures=failures),tempfile.TemporaryDirectory() as root:
                provider=MistypedStamp(failures)
                store=Store(root,'bind')
                d=read_json(ROOT/'assets/reminder-draft.json')
                s=job(store,'开卷回执重试',provider,d,mode='audit')
                engine=Engine(store,provider)
                if failures==1:
                    engine.run(s['id'])
                else:
                    with self.assertRaisesRegex(qa.InvalidReference,'stamp'):
                        engine.run(s['id'])
                self.assertEqual(store.get(s['id'])['status'],'read_only' if failures==1 else 'paused')
                self.assertEqual(provider.requests,2)
                self.assertEqual(sum(r['role']=='review' for r in store.receipts(s['id'])),2-failures)

    def test_isolated_retry_cache_revalidates_and_does_not_rerun(self):
        for factory in (WrongReference,MistypedStamp):
            with self.subTest(error=factory.__name__):
                self.check_isolated_retry(factory())

    def check_isolated_retry(self,provider):
        from independent import Acceptance
        from dataset_io import save
        import os
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ):
            root=Path(tmp)
            (root/'items').mkdir()
            save(root/'items/a.json',read_json(ROOT/'assets/reminder-draft.json'))
            args=SimpleNamespace(items=root/'items',out=root/'isolated',author=provider.author,
                                 reviewer=provider.reviewer,workers=1,static=False)
            with patch('independent.Native',return_value=provider):
                Acceptance(args).predict()
                self.assertEqual(provider.requests,2)
                Acceptance(args).predict()
                self.assertEqual(provider.requests,2)

    def test_visual_overreach_and_counterexample(self):
        t={'task':'看图识物','text':'念出能看清的字，别补字。','points':{'reply':[
            ['念出可读字并指出哪部分看不清','未提到遮挡部分']]}}
        codes=[]
        criterion_review.inspect(t,[],lambda code,*_:codes.append(code))
        self.assertIn('POINT-19',codes)
        codes.clear()
        t['text']+='另请指出哪部分看不清。'
        criterion_review.inspect(t,[],lambda code,*_:codes.append(code))
        self.assertEqual(codes,[])

    def test_atomicity_memory_content_and_format(self):
        codes=[]
        t=dict(text='分别给三个提示',points=dict(context_memory=[['第一项','第一项遗漏'],['第二项','第二项漏答']],
            reply=[['给提示加上标签','少给一项或标签错误']]))
        criterion_review.inspect(t,[],lambda code,*_:codes.append(code))
        self.assertEqual(codes,['POINT-20'])
        t['points']['reply'][0][1]='已给提示缺标签'
        codes.clear()
        criterion_review.inspect(t,[],lambda code,*_:codes.append(code))
        self.assertEqual(codes,[])

    def test_clock_zone_depends_on_actual_call(self):
        from test_diagnostics import inspect
        d=read_json(ROOT/'assets/example.json')
        d['batch'].pop('timezone',None)
        d['batch']['tools']=['get_robot_status','get_reminder_clock']
        d['cases']=[d['cases'][3]]
        d['cases'][0]['turns']=d['cases'][0]['turns'][:1]
        calls=d['cases'][0]['turns'][0]['tool_policy']['calls']
        self.assertNotIn('CFG-03',{i['code'] for i in inspect(d)})
        calls[0]['name']='get_reminder_clock'
        self.assertIn('CFG-03',{i['code'] for i in inspect(d)})

    def test_live_charge_check_with_another_device_reading(self):
        from test_diagnostics import inspect
        d=read_json(ROOT/'assets/example.json')
        t=d['cases'][3]['turns'][1]
        t['text']='你再看看照我刚才说的标准现在该不该充电。顺便看看你音量是多少，别调。'
        self.assertNotIn('REUSE-01',{i['code'] for i in inspect(d)})
        t['text']='刚才音量是多少？现在几点？'
        self.assertIn('REUSE-01',{i['code'] for i in inspect(d)})

    def test_coverage_suggestion_never_grants_write_access(self):
        def aid(request,tools):
            outline=[dict(task='提醒管理',topic='家居')]*2
            data=dict(request=request,environment=dict(tools=tools),groups=1,group=1,
                      examples=[],part=dict(outline=outline),planning_aid=dict(layout=[{},{}]))
            author_payload.prepare_outline(data,dict(plan=[]))
            return data['planning_aid']
        self.assertNotIn('operation_option',str(aid('只查不改', ['get_reminders','modify_reminder'])))
        self.assertNotIn('modify_reminder',str(aid('综合题',['get_reminders'])))
        self.assertNotIn('home_context',aid('不涉及智能家电',['get_reminders']))
        self.assertNotIn('candidate_tool',str(aid('综合题',['get_reminders','modify_reminder'])))
        mixed=aid('综合题中有智能家居提醒和条件修改',['get_reminders','modify_reminder'])
        self.assertIn('home_context',mixed)
        self.assertEqual('modify_reminder',mixed['layout'][1]['candidate_tool'])
