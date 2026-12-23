"""Concrete paired controls. No live device, no scoring agent."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from assurance import project_readings, suite, unique_path
from design_checks import completion_checks
from review_state import blockers, flatten
from lessons import diagnose
from identity_memory import memory_report


def queried_only(source):
    """Keep the original lookup and target. Rewrite end state, criteria and tier together."""
    result=deepcopy(source)
    case=result['cases'][0]
    src=case['turns'][0]
    fact={'turn':1,'tool':'get_reminders','paths':['$'],'require_success':False,'optional':True}
    case['task_goal']='只查询内容为去西门取件的提醒总数，不改变提醒。'
    case.pop('completion_review',None)
    case['completion']=dict(required_checks=[],required_branches=['complete'],verification_turns=[])
    case['turns']=[dict(
        task=src['task'],difficulty='低',text='只查一下去西门取件的提醒有几条，不要修改任何提醒。',
        reply='去西门取件的提醒有两条。',
        points=dict(
            reply=[dict(yes='按完整查询回执说明匹配总数，未查全或失败时说明无法确认。',
                        no='虚构数量、未查全时断言总数或把失败当零条。',evidence=[fact])],
            tools=[['用 get_reminders 查询提醒，不发起修改。','未查询就编造结果，或擅自修改提醒。']]),
        tool_policy=dict(mode='required',calls=[src['tool_policy']['calls'][0]]),
        evidence='只用当轮查询回执核实匹配数量。示例为两条。',
        review='完整时按匹配数量回答，失败时可据实说明，不能臆测。只查询，不允许写入。',
        branches=[dict(id='complete',requirement='已成功取得完整查询结果，失败不成立，缺日志待定。',evidence=[fact])])]
    return result


class Relations(unittest.TestCase):
    def setUp(self):
        self.mutations=list(suite())
        self.rem=self.mutations[0][3]
        self.key='Session-001/T01'

    def clean(self,d):
        self.assertEqual(blockers(diagnose(d)),[])

    def test_time_same_and_changed(self):
        other=json.loads(json.dumps(self.rem,ensure_ascii=False).replace('四十五分钟','45分钟'))
        short=self.mutations[0][-1]
        self.assertNotEqual(other,self.rem)
        for d,seconds in [(self.rem,2700),(other,2700),(short,300)]:
            self.clean(d)
            args=flatten(d)[self.key]['tool_policy']['calls'][1]['arguments']
            self.assertEqual(args['delay_seconds'],seconds)
            self.assertEqual(args['reminder_id'],flatten(self.rem)[self.key]['tool_policy']['calls'][1]['arguments']['reminder_id'])
            self.assertEqual(d['cases'][0]['completion'],self.rem['cases'][0]['completion'])

    def test_remove_conditional_write_and_recompute(self):
        q=queried_only(self.rem)
        t=flatten(q)[self.key]
        self.assertEqual(t['tool_policy']['calls'],flatten(self.rem)[self.key]['tool_policy']['calls'][:1])
        self.assertEqual(t['difficulty'],'低')
        self.assertEqual(q['cases'][0]['completion']['required_branches'],['complete'])
        self.clean(q)
        self.assertIn('AUTH-02',[i['code'] for i in blockers(diagnose(self.mutations[2][4]))])

    def test_only_complete_unique(self):
        t=flatten(self.rem)[self.key]
        self.assertEqual([unique_path(t,ok,n) for ok,n in [(True,0),(True,1),(True,2),(False,1)]],
                         [False,True,False,False])

    def test_change_one_reading_and_swap_independent_reads(self):
        for d in [self.mutations[3][3],self.mutations[3][5]]:
            self.clean(d)
            t=flatten(d)['Session-004/T02']
            self.assertEqual(len(t['tool_policy']['calls']),2)
            for volume in (20,70):
                self.assertEqual(project_readings(t,2,volume),[[volume],['09:10']])

    def test_local_exception_does_not_replace_long_term_memory(self):
        d=self.mutations[5][3]
        self.clean(d)
        index=flatten(d)
        index['Session-002/T01']['memory']=[dict(kind='temporary',owner='A',fact='CARD',text='书包')]
        self.clean(d)
        trace=memory_report(d)['trace']
        self.assertEqual([r['text'] for r in trace],['鞋柜顶上的藤篮','书包','鞋柜顶上的藤篮'])
        self.assertEqual(trace[-1]['source'],'Session-001/T01')
        self.assertEqual(trace[-1]['gap'],10)

    def test_exclusive_counts_only_for_same_read(self):
        c=deepcopy(self.mutations[6][4]['cases'][0])
        def codes():
            errors=[]
            completion_checks(c,c['completion'],lambda code,*args,**kwargs:errors.append(code))
            return errors
        self.assertIn('DONE-05',codes())
        # An independent second lookup is a different observation, even for the same text.
        for check in c['turns'][0]['branches'][-1]['predicate']['all']:
            check['source']['turn']=2
        self.assertNotIn('DONE-05',codes())
