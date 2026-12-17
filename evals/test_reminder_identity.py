"""Check dynamic reminder keys against the production assembly and projection."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from dataset_io import REV, make_grid
from export_platform import project, _check_projection
from fast_checks import canonical_draft
from tool_contracts import check_calls


def example():
    turn = dict(task='提醒管理', difficulty='低', text='十分钟后提醒我带台词本。', reply='已设好提醒。',
                tool_policy=dict(mode='required', calls=[dict(name='create_reminder',arguments=dict(
                    text='带台词本',timezone_name='Asia/Shanghai',delay_seconds=600))]),
                tool_score_groups=[dict(calls=[0])], points=dict(tools=[[
                    '仅调用一次 create_reminder，事项为带台词本，request_id 为本次请求唯一且长度在 1 到 128 之间的文本。',
                    '漏设、重复创建或请求标识复用。']]))
    case = dict(sample_id='Session-001',task_goal='定时提醒带台词本。',turns=[turn],
                completion=dict(required_checks='standard'))
    return dict(batch=dict(schema='v3',revision=REV[:7],tools=['create_reminder']),cases=[case])


def errors(turn):
    issues=[]
    check_calls(turn,turn['tool_policy']['calls'],lambda *item:issues.append(item))
    return issues


class DynamicReminder(unittest.TestCase):
    def setUp(self):
        self.doc=example()
        self.c=self.doc['cases'][0]
        self.turn=self.c['turns'][0]
        self.p=self.turn['tool_policy']
        self.call=self.p['calls'][0]
        self.args=self.call['arguments']

    def check_output(self):
        saved=deepcopy(self.doc)
        doc,counts=canonical_draft(self.doc)
        self.assertEqual(self.doc,saved)
        self.assertEqual(counts.get('reminder_identity'),1)
        self.assertEqual(canonical_draft(doc)[0],doc)
        turn=doc['cases'][0]['turns'][-1]
        sem,=turn['tool_semantics']
        self.assertEqual(sem['fields'],['request_id'])
        self.assertEqual(sem['expected_call'],0)
        self.assertNotIn('request_id',turn['tool_policy']['calls'][0]['arguments'])
        self.assertEqual(turn['tool_score_groups'][0]['semantic_ids'],[sem['id']])
        self.assertIn(sem['id'],doc['cases'][0]['completion']['required_checks'])
        self.assertEqual(turn['points'],self.turn['points'])
        self.assertFalse(errors(turn))
        cases,mapping=project(doc)
        _check_projection(doc,cases,mapping)
        self.assertEqual(cases[0]['turns'][-1]['tool_semantics'],[sem])
        self.assertEqual(len(make_grid(doc)),len(mapping))

    def test_dynamic_positive_is_bound_to_score_and_mapped(self):
        self.assertTrue(errors(self.turn))
        self.check_output()

    def test_author_explicitly_selects_dynamic_identity(self):
        self.turn['points']['tools'][0][0]='调用 create_reminder 创建十分钟后带台词本的提醒。'
        self.args['request_id']={'$dynamic':True}
        self.turn.pop('tool_score_groups')
        self.check_output()

    def test_static_and_malformed_selections_are_not_reinterpreted(self):
        for value in ['fixed-id', '', None, {}, {'$dynamic':1},{'$dynamic':True,'bad':1}]:
            with self.subTest(value=value):
                self.args['request_id']=value
                out,counts=canonical_draft(self.doc)
                self.assertNotIn('reminder_identity',counts)
                self.assertEqual(out['cases'][0]['turns'][0]['tool_policy'],self.p)

    def test_ungranted_or_ambiguous_calls_are_not_assembled(self):
        for case in ['optional','conditional','retry','duplicate','existing','foreign','no_id','fixed','misbound']:
            self.setUp()
            if case=='optional':self.p['mode']='optional'
            if case=='conditional':self.call['condition']={'branch':'ready','when':'met'}
            if case=='retry':self.call['max_calls']=2
            if case=='duplicate':self.p['calls'].append(deepcopy(self.call))
            if case=='existing':self.turn['tool_semantics']=[dict(id='my_id',fields=['request_id'])]
            if case=='foreign':self.call['name']='modify_reminder'
            if case=='no_id':self.turn['points']['tools'][0][0]='调用 create_reminder 只创建一条提醒。'
            if case=='fixed':self.turn['points']['tools'][0][0]='调用 create_reminder，request_id 必须固定为唯一指定值。'
            if case=='misbound':self.turn['tool_score_groups'][0]['calls']=[1]
            with self.subTest(case=case):
                out,counts=canonical_draft(self.doc)
                self.assertNotIn('reminder_identity',counts)
                self.assertEqual(out['cases'][0]['turns'][0].get('tool_semantics'),self.turn.get('tool_semantics'))

    def test_other_required_arguments_stay_required(self):
        self.args.pop('text')
        doc,_=canonical_draft(self.doc)
        self.assertIn('缺少必填参数 text',str(errors(doc['cases'][0]['turns'][0])))
