"""Tool-policy recovery must not rewrite signed proposals or widen user restrictions."""
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import Mock

from test_dual import Engine, Store, digest, flatten, job
from test_delivery_integrity import TwoIssues
from test_review_queue import FIRST, SECOND
import dual
import repair_policy
import review_queue
from check_dependencies import tool_mismatch


def ban():
    return dict(changes=dict(tool_policy=dict(mode='forbidden', calls=[])))


def row(text):
    return dict(text=text, points={'intent': [['按前文选择', '忽略前文']]}, review='保留原有依据')


class ToolRepairTests(unittest.TestCase):
    def test_policy_matrix(self):
        for mode in ('required', 'optional', 'forbidden', 'not_applicable'):
            for calls in ([], [{'name':'get_robot_status','arguments':{}}]):
                for scoring in ([], [['核对调用','错误调用']]):
                    bad = tool_mismatch(dict(mode=mode,calls=calls),dict(tools=scoring))
                    self.assertEqual(bool(bad), (bool(calls) != (mode in ('required','optional'))
                                                 or bool(scoring) != (mode != 'not_applicable')))

    def test_explicit_ban_and_completion(self):
        self.assertTrue(repair_policy.explicit_ban('只按上文选择，不要调用工具。'))
        old = row('本轮禁止调用任何工具，只根据前文选择。')
        proposal = ban()
        del proposal['changes']['tool_policy']['calls']
        self.assertFalse(repair_policy.tool_edit(old,proposal))
        new = dict(old,**proposal['changes'])
        self.assertEqual(new['tool_policy']['calls'],[])
        self.assertTrue(new['points']['tools'])
        self.assertNotIn('tools',old['points'])
        self.assertEqual(new['points']['intent'],old['points']['intent'])
        before = dict(turns=[old],completion=dict(required_checks=['t1_intent_1'],required_branches=['branch']))
        after = deepcopy(before)
        after['turns'][0] = new
        repair_policy.align_completion(before,after,{'schema':'v3'})
        self.assertEqual(after['completion'],dict(required_checks=['t1_intent_1','auto_tools_1'],required_branches=['branch']))
        self.assertEqual(before['completion']['required_checks'],['t1_intent_1'])
        after['completion']['required_checks'] = ['special']
        repair_policy.align_completion(before,after,{'schema':'v3'})
        self.assertEqual(after['completion']['required_checks'],['special'])

    def test_scoped_ban_is_not_a_global_ban(self):
        for text in ('别查新读数，也别改设置。','别调用工具改音量。','别调用工具  修改音量。','他刚才说“不要使用工具”。',
                     '别调用任何工具，除非需要核对。','不要使用工具，但是可以查时间。','别调用工具，但可查时间。',
                     '不调用工具，能做到吗？','请复述禁止调用工具这句话。'):
            proposal = ban()
            self.assertTrue(repair_policy.tool_edit(row(text),proposal),text)
            self.assertNotIn('points',proposal['changes'])
        proposal = ban()
        proposal['changes']['text']='别调用工具。'
        self.assertTrue(repair_policy.tool_edit(row('只查一下，不要改。'),proposal))

    def test_conflicting_call_and_explicit_empty_score_not_overwritten(self):
        for extra in (dict(points={'tools':[]}),dict(tool_policy=dict(mode='forbidden',calls=[{}]))):
            proposal=ban()
            proposal['changes'].update(extra)
            saved=deepcopy(proposal)
            self.assertTrue(repair_policy.tool_edit(row('禁止使用工具。'),proposal))
            self.assertEqual(proposal,saved)

    def test_shared_conditions_and_context_are_not_split(self):
        keys=[FIRST,'Session-001/T02','Session-001/T03']
        doc=dict(batch={},cases=[dict(sample_id='Session-001',turns=[row('只用前文') for _ in keys])])
        for change in ('score','completion','text'):
            edited=deepcopy(doc)
            for key in keys[::2]:
                flatten(edited)[key]['points']['intent'][0][0]+='且区分例外'
            if change=='completion':
                edited['cases'][0]['completion']={'required_checks':['auto_tools_2']}
            if change=='text':
                flatten(edited)[FIRST]['text']='新的来源'
            state=dict(doc=doc,revision_requested=keys,issues=[dict(key=keys[1],code='REQ-01')],
                       rounds={},decisions={})
            engine=Mock()
            if change=='score':
                review_queue.prepare(engine,state,edited,keys,tool_errors={keys[1]:'缺少工具判据'})
                self.assertEqual(set(state['candidates']),set(keys[::2]))
                self.assertEqual(state['issues'][0]['decision'],'human')
                engine.validate_patch.assert_called_once_with(state,edited,keys[::2])
                self.assertNotIn('tools',flatten(doc)[FIRST]['points'])
            else:
                with self.assertRaisesRegex(ValueError,'TOOL-01'):
                    review_queue.prepare(engine,state,edited,keys,tool_errors={keys[1]:'缺少工具判据'})

    def test_one_bound_correction_only_for_failed_turn(self):
        class Provider(TwoIssues):
            def call(self,role,prompt,data):
                raw,proof=super().call(role,prompt,data)
                if role=='repair':
                    for edit in raw['edits']:
                        if edit['key']==FIRST and (self.fail or 'tool_correction' not in data[0]):
                            edit['changes']['tool_policy']=dict(mode='forbidden',calls=[])
                    proof['output']=digest(raw)
                return raw,proof

        for fail in (True, False):
            with self.subTest(fail=fail),tempfile.TemporaryDirectory() as tmp:
                store=Store(tmp,'test')
                provider=Provider()
                provider.fail=fail
                key=job(store,'修订',provider,request='提醒管理',mode='create',turns=2,limit=1,purpose='development')['id']
                run=Engine(store,provider)
                start=run.run(key)
                dual.request_revision(store,key,start['version'])
                state=run.run(key)
                requests=[r for role,r in provider.calls if role=='repair']
                first=[r[0] for r in requests if r[0]['key']==FIRST]
                self.assertEqual(len(requests),3)
                self.assertEqual(len(first),2)
                self.assertIn('tool_correction',first[1])
                self.assertNotEqual(first[0]['ref'],first[1]['ref'])
                self.assertEqual(state['status'],'preview')
                self.assertEqual(set(state['candidates']),{SECOND} if fail else {FIRST,SECOND})
                self.assertEqual(state['doc'],start['doc'])
                self.assertEqual(store.audit_calls(key,state['receipt_hashes']),len(provider.calls))
