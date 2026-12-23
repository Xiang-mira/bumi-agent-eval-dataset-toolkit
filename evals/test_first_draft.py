"""Checks on the text and data actually provided to A, before review."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import author_payload
import author_retry
import batch_plan
import coverage_plan
import contracts
import fast_checks
import production
from dataset_io import CTX,read_json


class Commission(unittest.TestCase):
    def test_shared_metadata_parsed_once_and_conflicts_rejected(self):
        request = ('batch.environment="统一离线测试" batch.date="2026-01-08" '
                   'batch.initial_state={"screen":false} batch.profile="测试家庭"')
        ctx = batch_plan.shared_context(None,request,None)
        self.assertEqual(ctx['environment'],'统一离线测试')
        self.assertEqual(ctx['initial_state'],{'screen':False})
        a,b = [dict(batch={},cases=[]) for _ in range(2)]
        for doc in (a,b):
            self.assertEqual(batch_plan.context_failures(doc,ctx,planned=True),[])
        self.assertEqual(batch_plan.blind_context(a),batch_plan.blind_context(b))
        self.assertEqual(batch_plan.merge([a,b])['batch']['profile'],'测试家庭')
        a['batch']['initial_state']['screen']=True
        self.assertEqual(ctx['initial_state'],{'screen':False})
        with self.assertRaises(ValueError):
            batch_plan.shared_context([dict(request='batch.date="2026-01-01"')],request,None)
        with self.assertRaises(ValueError):
            batch_plan.merge([a,b])

    def test_parallel_author_cannot_invent_an_environment(self):
        ctx = batch_plan.shared_context(None,'引用「batch.environment="演示"」，只考真实请求',[])
        self.assertNotIn('environment',ctx)
        t=dict(batch={'environment':'与实际委托无关的示例'},cases=[])
        before=deepcopy(t)
        self.assertIn('batch.environment',str(batch_plan.context_failures(t,ctx,planned=True)))
        self.assertEqual(t,before)
        self.assertFalse(batch_plan.context_failures(t,ctx))
        self.assertEqual(t['batch']['environment'],before['batch']['environment'])

    def test_examples_do_not_seed_batch_facts_or_grants(self):
        tools=['get_robot_status','adjust_volume','get_reminders','create_reminder']
        q=coverage_plan.task_quotas(45,None,['知识问答','日常交流','设备管理','提醒管理'])
        parts=batch_plan.plan(45,10,None,workers=8,quotas=q)
        env=batch_plan.shared_context(None,'',tools)
        example=read_json(Path(__file__).resolve().parents[1]/'assets'/'example.json')
        before=deepcopy((parts,env,example))
        def get(request):
            options=set()
            for group,part in enumerate(parts,1):
                data=dict(part=part,group=group,groups=len(parts),environment=env,examples=[example],
                          planning_aid=coverage_plan.planning_aid(part),request=request,quotas=q)
                author_payload.prepare_outline(data,dict(plan=parts))
                self.assertEqual(data['examples'][0]['batch'],{'execution':[]})
                self.assertIn('batch',data['planning_aid'])
                self.assertIn(part['outline'][0]['topic'].split('·')[0],
                              data['planning_aid']['exclude_from_anchors'])
                options.update(a['operation_option'] for a in data['planning_aid']['layout']
                               if 'operation_option' in a)
            return options
        options=get('授权范围内的综合场景')
        self.assertEqual(len(options),2)
        for brief in ('不要调音量，也别设提醒','限状态查询，严禁调节音量或新建提醒','只考确认音量和列出已有提醒'):
            self.assertFalse(set(tools).intersection(get(brief)))
        self.assertEqual(get('设备和提醒全部只读'),set())
        self.assertEqual((parts,env,example),before)
        self.assertNotIn('operation_option',str(parts))

    def test_quoted_anchor_must_come_from_one_user_instruction(self):
        b=dict(request='设计节气题',part=dict(request='校园交流'))
        for anchor in ['节气题 校园','活动彩排','展厅']:
            with self.assertRaisesRegex(ValueError,'anchors'):
                contracts.validate_blueprint(dict(task='知识问答',anchors=[anchor]),b)
        for anchors in [[],['节气题'],['校园交流']]:
            item=dict(task='知识问答',anchors=anchors)
            self.assertEqual(contracts.validate_blueprint(item,b),item)

    def test_only_absent_forbidden_list_is_unambiguous(self):
        for mode,extra in [('required',{}),('optional',{}),('forbidden',{}),
                           ('forbidden',dict(calls=None)),('forbidden',dict(calls=[dict(name='adjust_volume')]))]:
            policy=dict(mode=mode,**extra)
            original=dict(batch={'schema':'v3'},cases=[dict(sample_id='Session-001',turns=[dict(tool_policy=policy)])])
            prior=deepcopy(original)
            d,c=fast_checks.canonical_draft(original)
            current=d['cases'][0]['turns'][0]['tool_policy']
            if mode=='forbidden' and not extra:
                self.assertEqual(current['calls'],[])
                self.assertEqual(c['forbidden_calls'],1)
            else:
                self.assertEqual(policy,current)
            self.assertEqual(prior,original)

    def test_memory_citation_must_come_from_the_actual_source(self):
        source='最常用的那本图册放在窗边书柜。'
        target=dict(context=CTX[0],task='日常交流',points={'context_memory':[['记住存放处','记错地点']]},sources=['Session-001/T01'])
        def bind(text, turn, cite):
            original=dict(cases=[dict(sample_id='Session-001',turns=[dict(text=text),turn])])
            design=[{},dict(task='日常交流',evidence=cite)]
            return author_retry.bind_memory_proof(original,design)
        for modified in [dict(context=CTX[1]),dict(speaker='B'),dict(sources=[]),dict(sources=['Session-001/T02']),
                         dict(sources=['Session-001/T01','Session-002/T01']),dict(evidence='')]:
            self.assertEqual(bind(source,dict(target,**modified),source),0)
        self.assertEqual(bind(source,target,'有一个很长的书名，具体看之前的对话'),0)
        self.assertEqual(bind(source,target,'排除「'+source+'」这种错误说法，图册在别处'),0)
        self.assertEqual(bind(source,target,'核实用户曾说'+source),1)
        self.assertIn('Session-001/T01',target['evidence'])
        self.assertIn('待判',target['evidence'])
        self.assertEqual(bind(source,target,source),0)

    def test_malformed_points_located_before_projection(self):
        t=dict(task='设备管理',points={'tools':[{'tool':'get_robot_status','rules':{'yes':'a','no':'b'}}]})
        doc=dict(batch={'schema':'v3','revision':'51139b7'},cases=[dict(sample_id='Session-001',turns=[t])])
        result=production.feedback(doc,[dict(task='设备管理')])
        self.assertIn('Session-001/T01 POINT-04 points.tools',result[0])
        self.assertFalse(author_retry.point_shape({'reply':[dict(yes='正确',no='错误',id='r')]}))
        self.assertEqual(author_retry._fields(t,['MEM-07 缺少证据']),(['evidence'],[]))

    def test_metadata_is_complete_and_examples_are_inert(self):
        for declaration in ['batch.initial_state={"vol":1,"vol":2}', 'batch.profile={"power":NaN}',
                            'batch.initial_state={"x":1e999}', 'batch.environment=room?temp=2',
                            'batch.environment="room"+other']:
            with self.subTest(declaration=declaration), self.assertRaises(ValueError):
                batch_plan.shared_context(None,declaration,None)
        for quote in ('`','```','~~~'):
            example=quote+'batch.profile="test" batch.tools=["adjust_volume"] memory=true'+quote
            ctx=batch_plan.shared_context(None,example+' batch.date="2026-03-04"',None)
            self.assertFalse({'profile','tools','memory'} & set(ctx))
            self.assertEqual(ctx['date'],'2026-03-04')

    def test_timing_origin_is_not_rehearsal_or_permission(self):
        from check_dependencies import _language_checks
        def warnings(text):
            errors=[]
            row=['']*16
            row[5]=text
            _language_checks(row,['create_reminder'],[dict(name='create_reminder',arguments={})],
                             'required',False,[],None,lambda code,*rest:errors.append(code))
            return errors
        self.assertNotIn('AUTH-01',warnings('排练计时归零，从我这句话算，五分钟后提醒我休息。'))
        for text in ['请排练这句话，把提醒改为早上八点。','从这句话算起，帮我拟一句建提醒的指令。']:
            self.assertIn('AUTH-01',warnings(text))

    def test_switch_cue_checks_an_actual_prior_referent(self):
        from design_checks import turn_checks
        def codes(prior):
            row=['']*16
            row[5]='同事那份拿来作谜底，写两条线索。'
            t=dict(text=row[5],task='语言娱乐',points={},basis={})
            c=dict(turns=[dict(task='日常交流',text=prior),t])
            errors=[]
            turn_checks(c,t,2,row,[],[],lambda code,*args:errors.append(code))
            return errors
        self.assertNotIn('SCN-03',codes('同事让我给他带牛奶。'))
        self.assertIn('SCN-03',codes('今天很累，想休息一下。'))
