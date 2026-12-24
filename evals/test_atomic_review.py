"""Delivery-focused counterexamples. No live model or runtime scoring."""
from copy import deepcopy
import unittest

from test_dual import ROOT, read_json
import criterion_review
import evidence
import lessons
import production
import qa_contract as qa
from check_dependencies import _score_groups


def reported(doc):
    return {p['code'] for p in lessons.diagnose(doc)}


class Review(unittest.TestCase):
    def setUp(self):
        self.d = read_json(ROOT/'assets/example.json')
        self.t = self.d['cases'][3]['turns'][1]

    def test_same_questions_independent_answers(self):
        for prompt in (production.author_prompt({}), evidence.BLIND, qa.REVIEW):
            self.assertIn(qa.TASK, prompt)
        self.t['text'] = '后轮独有信息'
        self.t['points']['reply'][0]['yes'] = '只给开卷审查的判据'
        key = 'Session-004/T01'
        group = next(g for g in evidence.blind_groups(self.d) if key in dict(g))
        self.assertNotIn('后轮独有信息',str(group))
        self.assertNotIn('只给开卷审查的判据',str(group))
        self.assertIn('只给开卷审查的判据',str(evidence.bundles(self.d)[key]['later_checks']))

    def test_four_requirements(self):
        for phrase in ('查西门提醒，唯一才改，多条追问，禁止改东门。',
                       '查一下西门提醒，只有一条才改，多条先问，别动东门的。',
                       '查查西门提醒，唯一才改，不止一条先问，不用改东门的。'):
            view = dict(user=phrase,clauses=qa.clauses(phrase))
            req = {k:[dict(kind=kind,goal=goal)] for k,kind,goal in zip(view['clauses'],
                   ['action','condition','result','limit'],
                   ['查询西门提醒列表','唯一匹配才修改西门提醒','多条时先询问用户','禁止改动东门提醒'])}
            self.assertEqual(len(qa.targets(view,dict(requirements=req))),4)
            for k in req:
                omitted = dict(requirements=dict(req,**{k:[]}),exclusions={k:'当作背景未提取要求'})
                self.assertEqual(list(qa.uncovered_clauses(view,omitted)),[(k,view['clauses'][k])])

    def test_visual_overreach_and_valid_short_reply(self):
        def flags(no):
            t = dict(task='看图识物',text='只念看清的字，不猜字。',
                     points=dict(reply=[['准确读出可见的字',no]]))
            issues = []
            criterion_review.inspect(t,[],lambda code,*_: issues.append(code))
            return issues
        self.assertEqual(flags('没有说明遮挡位置。'),['POINT-19'])
        self.assertEqual(flags('漏字或猜出不可辨的字。'),[])
        advice = dict(key='row',category='advice',code='SEM-01',severity='P1',id='x',
                      reason='可以再简短一点。')
        active,notes=qa.route([advice],{},{},{})
        self.assertEqual((active,notes[0]['decision']),([], 'notice'))

    def test_rebind_current_explicit_sources_once(self):
        before = deepcopy(self.d)
        for p in self.t['points']['reply']:
            p.pop('evidence')
        self.assertIn('SRC-04',reported(self.d))
        self.assertEqual(len(production.bind_existing(self.d)),2)
        self.assertEqual(self.d,before)
        self.assertEqual(production.bind_existing(self.d),[])
        self.assertEqual(reported(self.d),set())

    def test_no_inference_from_missing_conflicting_or_conditional_material(self):
        for cause in ('missing','two','write','condition','wrong','alt','unavailable','ambiguous'):
            with self.subTest(cause=cause):
                d=deepcopy(self.d)
                t=d['cases'][3]['turns'][1]
                item=t['points']['reply'][0]
                item.pop('evidence')
                calls=t['tool_policy']['calls']
                if cause=='missing': t['branches']=[]
                if cause=='two': calls.append(deepcopy(calls[0]))
                if cause=='write': calls.append(dict(name='adjust_volume'))
                if cause=='condition': calls[0]['condition']=dict(branch='read',when='met')
                if cause=='wrong': item['evidence']=[dict(turn=1,tool='get_robot_status',paths=['$'])]
                if cause=='alt': item['yes']='报出上轮的音量。'
                if cause=='unavailable': d['batch']['tools'].remove('get_robot_status')
                if cause=='ambiguous': item['yes']='报出本轮时间和音量，含北京时间。'
                before=deepcopy(d)
                self.assertEqual(production.bind_existing(d),[])
                self.assertEqual(d,before)

    def test_tool_evidence_never_comes_from_reply(self):
        key='Session-004/T01'
        t=self.d['cases'][3]['turns'][0]
        def first():
            return evidence.bundles(self.d)[key]['checks']['tools.1']
        original=first()
        self.assertEqual(original['evidence'],[dict(call=0,tool='get_robot_status')])
        t['reply']='虽然没查，我猜是三成。'
        self.assertEqual(first(),original)
        t['points']['tools'][0][1]='漏报音量。'
        self.assertIn('POINT-14',reported(self.d))
        t['tool_policy']['calls']=[]
        self.assertIn('TOOL-01',reported(self.d))
        self.assertNotEqual(first()['evidence'],original['evidence'])

    def test_negative_reply_cannot_grade_call(self):
        self.t['points']['reply'][0]['no']='未调用 get_robot_status。'
        self.assertIn('POINT-14',reported(self.d))
        self.t['points']['reply'][0]['no']='声称已查询但读数不符。'
        self.assertNotIn('POINT-14',reported(self.d))

    def test_independent_failures(self):
        def flags(pairs,no='已给提示没有标签。'):
            issues=[]
            t=dict(text='两人的分工分别是什么，再按原样给出三个提示？',
                   points=dict(context_memory=pairs,reply=[['提示旁有标签。',no]]))
            criterion_review.inspect(t,[],lambda code,*_: issues.append(code))
            return issues
        self.assertIn('POINT-18', flags([['甲负责登记，乙负责发证。','一人答错。']]))
        pairs=[['甲负责登记','答错甲'],['乙负责发证','答错乙']]
        self.assertFalse(flags(pairs))
        hints=[[f'第{i}条提示',f'遗漏第{i}条'] for i in range(1,4)]
        self.assertFalse(flags(hints))
        self.assertIn('POINT-20',flags(hints,'遗漏其中一条提示或标签错误。'))

    def test_forbidden_group_and_explicit_scope(self):
        def codes(bans):
            problems=[]
            groups=[dict(id='g1',requirement='查询',calls=[0],source=dict(number=1,row=2),semantic_ids=[]),
                    dict(id='g2',requirement='禁止调整',calls=[],source=dict(number=2,row=2),semantic_ids=[])]
            if bans is not None:
                groups[1]['forbidden_names']=bans
            _score_groups(groups,dict(tools=[['get_robot_status','没查'],['禁止 adjust_volume','擅自调整']]),
                          [dict(name='get_robot_status')],[],2,lambda code,*_,**kw:problems.append(code))
            return problems
        self.assertEqual(codes(['adjust_volume']),[])
        for bans in (None,[],['adjust_volum'],['get_robot_status'],['cancel_reminder']):
            self.assertIn('GROUP-06',codes(bans))
        t=self.d['cases'][0]['turns'][0]
        t['tool_policy']['mode']='not_applicable'
        del t['points']['tools']
        t['text']='我还能借几本书，不要调用任何工具。'
        self.assertIn('AUTH-03',reported(self.d))

    def test_one_semantic_parameter_and_its_call_stay_together(self):
        groups = [dict(id=f'g{i}',calls=[i],source=dict(row=2,number=i+1),semantic_ids=[],
                       requirement='查看读数') for i in range(2)]
        for index in range(2):
            problems=[]
            groups[index]['semantic_ids']=['sem']
            _score_groups(groups,dict(tools=[['查时','未查'],['读音量','未读']]),
                          [dict(name='get_reminder_clock'),dict(name='get_robot_status')],
                          [dict(tool='get_reminder_clock',id='sem',expected_call=0)],2,
                          lambda code,*_,**kw:problems.append(code))
            self.assertEqual(problems,[] if index==0 else ['GROUP-06'])
            groups[index]['semantic_ids']=[]


if __name__=='__main__':
    unittest.main()
