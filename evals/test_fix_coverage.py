"""Business regressions for commissioned scope, evidence and coverage diagnostics."""
from pathlib import Path
import sys
from copy import deepcopy
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import batch_plan
import bumi
import coverage_plan
import dataset_insights as di
import fast_checks
import language_checks
from dataset_io import read_json,make_grid


def findings(doc):
    issues=[]
    bumi.check(doc,make_grid(doc),issues)
    return issues


class CommissionChecks(unittest.TestCase):
    def test_restricted_full_is_replayable_and_cannot_drop_explicit_goals(self):
        request='batch.tools=["move_robot"] batch.coverage_targets={"full":true}'
        declaration={'tools':{'move_robot':{'parameters':{'properties':{'direction':{'enum':['forward']}}}}}}
        parts=batch_plan.plan(20,10,None,request=request)
        batch_plan.include_actions(parts,request,declaration)
        fast_checks.check_plan(parts,20,None,request=request)
        self.assertEqual(batch_plan.plan(20,10,parts,request=request),parts)
        env=batch_plan.shared_context(parts,request,None)
        goals=env['coverage_targets']
        self.assertEqual([k for k in goals['features'] if k.startswith('move_robot.')],['move_robot.forward'])
        self.assertEqual(len(goals['unavailable']),5)
        self.assertEqual(coverage_plan.preview(parts,environment=env)['unavailable'],goals['unavailable'])
        q=dict(batch=env,cases=[])
        di.check_availability(q,declaration)
        report=di.coverage(q)
        self.assertIn('move_robot.forward',report['requested'])
        self.assertNotIn('move_robot.backward',report['requested'])
        self.assertNotIn('move_robot.backward',' '.join(report['gaps']))
        with self.assertRaisesRegex(ValueError,'部署声明'):
            di.check_availability(q,{})
        conflict=request.replace('true','true,"features":["move_robot.backward"]')
        with self.assertRaisesRegex(ValueError,'move_robot.backward'):
            batch_plan.include_actions(batch_plan.plan(20,10,None,request=conflict),conflict,declaration)
        explicit=[dict(turns=5,features=['move_robot.backward'])]
        with self.assertRaisesRegex(ValueError,'move_robot.backward'):
            batch_plan.include_actions(batch_plan.plan(5,5,explicit,request=request),request,declaration,explicit_parts=explicit)

    def test_impossible_vision_and_tool_quotas_rejected_before_authoring(self):
        q=coverage_plan.task_quotas(4,None,['看图识物'])
        with self.assertRaisesRegex(ValueError,'视觉工具'):
            fast_checks.check_plan(None,4,q,request='batch.tools=[]')
        fast_checks.check_plan(None,4,q,request='batch.tools=["capture_robot_camera"]')
        request='batch.tools=["get_robot_status"] batch.coverage_targets={"features":["get_robot_status.volume"]}'
        for quotas in [{'dimensions':{'工具调用':0}},{'tools':{'get_robot_status':0}}]:
            with self.assertRaisesRegex(ValueError,'配额'):
                fast_checks.check_plan(None,7,quotas,request=request)
        fast_checks.check_plan(None,7,{'dimensions':{'工具调用':3}},request=request)
        fast_checks.check_plan(None,7,{'dimensions':{'工具调用':0}},
                               request='batch.coverage_targets={"features":["home.窗帘"]}')


class CoverageChecks(unittest.TestCase):
    def setUp(self):
        self.doc=read_json(ROOT/'assets/example.json')
        self.turn=self.doc['cases'][3]['turns'][0]

    def codes(self):
        return {i['code'] for i in findings(self.doc)}

    def test_field_exclusions_and_colloquial_reading(self):
        self.doc['batch']['coverage_targets']={'features':['get_robot_status.battery']}
        t=self.turn
        criterion=t['points']['reply'][0]
        for phrase in ('电量不用报','不要报电量','不必读电量','电量不作报告'):
            t['text']='只读音量，'+phrase+'。'
            criterion['yes']='按查询结果报出音量。电量不作报告。'
            self.assertIn('COVER-03',self.codes())
            self.assertNotIn('get_robot_status.battery',di.positives(t))
        for phrase in ('还剩多少电','还有几格电','剩余电量'):
            t['text']=phrase+'？'
            criterion['yes']='报出本轮回执中的电量。'
            self.assertIn('get_robot_status.battery',di.positives(t))
            self.assertNotIn('COVER-03',self.codes())
        self.assertTrue(di.positive_field('查一下音量，不要调整。','音量'))

    def test_home_and_action_tags_must_match_the_turn(self):
        t=self.doc['cases'][0]['turns'][0]
        t['coverage']={'boundary':['action.hand_shake','home.窗帘']}
        self.assertIn('COVER-04',self.codes())
        self.assertFalse(di.comparison_supported(t,'home.窗帘','boundary'))
        self.assertFalse(di.comparison_supported(t,'action.hand_shake','boundary'))
        t['coverage']={'home':['灯光']}
        for noun,ok in [('红绿灯',False),('交通信号灯',False),('家庭智能灯',True)]:
            t['text']='五个'+noun+'，熄灭了三个，剩几个？'
            t['points']['reply'][0]['yes']='答出还有两个'+noun+'亮着。'
            self.assertEqual('home.灯光' in di.positives(t),ok)
        t['text']='帮我和访客握手，若没说清对象先问。'
        t['points']['reply'][0]['yes']='握手前若不明确对象就先问用户。'
        self.assertTrue(di.comparison_supported(t,'action.hand_shake','boundary'))

    def test_disabled_tool_does_not_fill_quota(self):
        self.doc['batch']['coverage_targets']={'features':['get_robot_status.volume']}
        self.assertEqual(di.insights(self.doc,[])['metrics']['指定功能覆盖'],'1/1')
        self.doc['batch']['tools'].remove('get_robot_status')
        issues=findings(self.doc)
        data=di.insights(self.doc,issues)
        self.assertIn('COVER-03',{x['code'] for x in issues})
        self.assertEqual(data['metrics']['指定功能覆盖'],'0/1')
        self.assertEqual(data['metrics']['已设计的指定功能'],'1/1')
        f=next(f for f in data['coverage']['features'] if f['id']=='get_robot_status.volume')
        self.assertEqual((f['positive'],f['draft_positive'],f['status']),(0,2,'本批未开启'))

    def test_single_and_composite_turns_share_followup(self):
        self.turn['points']['reply'][0]['evidence'][0]['paths']=['battery']
        candidates=di.insights(self.doc,findings(self.doc))['similar']['SRC-05']
        self.assertEqual(candidates,['Session-004/T01','Session-004/T02'])

    def test_scene_and_difficulty_consistency(self):
        t=self.turn
        self.assertNotIn('SCN-04',self.codes())
        t['task']='提醒管理'
        self.assertIn('SCN-04',self.codes())
        t.update(task='设备管理',primary='tools',basis={'tools':['高','区分多个分支上的授权。']},
                 complexity={'execution':['低','只需一次状态查询。'],'cognitive':['低','直接读取音量数值。']})
        self.assertIn('DIFF-03',self.codes())
        self.assertIsNone(fast_checks.derived_tier(t))
        t['difficulty']='高'
        t['complexity']['cognitive']=['高','需要处理多重冲突和条件授权。']
        self.assertNotIn('DIFF-03',self.codes())
        self.assertEqual(fast_checks.derived_tier(t),'高')
        t['basis']['tools']=['高','只需要一次最简单的设备查询。']
        self.assertIn('DIFF-09',self.codes())

    def test_open_ended_chain_must_follow_actual_word(self):
        case=self.doc['cases'][2]
        t=case['turns'][0]
        t.update(text='玩双字词接龙，我先说雪山，你接一个双字词。',reply='山水')
        after=deepcopy(t)
        after.update(text='继续接一个双字词。',reply='水果')
        case['turns'].append(after)
        p=after['points']['reply'][0]
        p['yes']='回答一个以水字开头的双字词。'
        self.assertIn('LANG-05',self.codes())
        after['text']='继续接一个以水字开头的双字词。'
        self.assertFalse(language_checks.fixed_continuation(case,2))
        after['text']='继续接一个双字词。'
        p['yes']='回答一个以上轮实际末字开头的双字词。'
        self.assertNotIn('LANG-05',self.codes())


if __name__=='__main__':
    unittest.main()
