"""Author-only normalization and targeted resubmissions paired with strict input checks."""
from copy import deepcopy
import unittest

from test_author_payload import compact, payload
from test_author_recovery import bound, retry
from test_device_contract import read_pair
from test_local_author import pair
import author_retry
import lessons
import production
from fast_checks import canonical_draft
from review_state import flatten


class AuthorStructureGate(unittest.TestCase):
    def test_mixed_tasks_show_real_call_keys_without_adding_permissions(self):
        names=['get_reminder_clock','capture_robot_camera']
        data=payload('按分组任务出题',dict(tasks={'知识问答':2,'实时查询':2,'看图识物':1}),
                     environment={'tools':names})
        compact(data)
        self.assertTrue(all(not e['batch']['tools'] for e in data['examples']))
        prompt=production.author_prompt(data)
        self.assertIn('"name":"get_reminder_clock"',prompt)
        self.assertIn('"arguments":{"timezone_name":',prompt)
        self.assertIn('省略 predicate',prompt)
        self.assertIn('规则对象',author_retry.PROMPT)
        self.assertEqual(data['environment']['tools'],names)
        prompt=production.author_prompt(dict(data,frozen_tools=['capture_robot_camera']))
        self.assertIn('"name":"capture_robot_camera"',prompt)
        self.assertNotIn('"name":"get_reminder_clock"',prompt)

    def test_authors_check_a_solution_before_freezing_any_word_game(self):
        data=payload('角色表演和字词游戏',dict(tasks={'语言娱乐':2,'表演互动':1}),
                     environment={'tools':[]})
        compact(data)
        text=production.author_prompt(dict(data,parameter_catalog={}))
        self.assertIn('完整词链',text)
        self.assertIn('分成两对正负判据',text)
        self.assertNotIn('询问是否存在',text)
        self.assertNotIn('get_reminders',text)

    def test_reminder_guidance_respects_scope_and_distinguishes_partial_hits(self):
        data=payload('查询我的提醒',environment={'tools':['get_reminders']})
        self.assertIn('部分命中可证明存在',production.author_prompt(data))
        locked=production.author_prompt(dict(data,frozen_tools=['get_robot_status']))
        self.assertNotIn('部分命中可证明存在',locked)
        self.assertNotIn('完整词链',locked)

    def test_optional_camera_width_and_authorized_limit_only(self):
        import json
        import tool_contracts
        info=payload('看图识物',environment={'tools':['capture_robot_camera']})
        prompt=production.author_prompt(info)
        example=prompt.split('arguments={"max_width":',1)[1]
        width=json.JSONDecoder().raw_decode(example)[0]
        self.assertEqual(width,{'$optional':{'$number':{'min':128,'max':1920,'integer':True}}})
        tool_contracts.validate('capture_robot_camera',{'max_width':width},[])
        self.assertIn('max_calls=2',prompt)
        self.assertNotIn('arguments={"max_width":',production.author_prompt(dict(info,frozen_tools=[])))
        self.assertNotIn('arguments={"max_width":',production.author_prompt(dict(info,deployment={'tools':{}})))

    def test_rule_needs_call_selection_while_semantic_review_can_read_all(self):
        doc,_,_=read_pair()
        doc,_=canonical_draft(doc)
        t=doc['cases'][0]['turns'][0]
        t['tool_policy']['calls'][0]['max_calls']=2
        self.assertEqual(retry(doc)[0],[])
        source={'turn':1,'tool':'get_robot_status','path':'volume'}
        t['branches'][0]['predicate']={'op':'present','source':source}
        self.assertIn('EVID-01',str(retry(doc)[0]))
        source['call']='last'
        self.assertNotIn('EVID-01',str(retry(doc)[0]))

    def test_unambiguous_aliases_before_compact_expansion_only(self):
        original,_,t=read_pair()
        expected,_=canonical_draft(original)
        for call in t['tool_policy']['calls']:
            call.update(tool=call.pop('name'),args=call.pop('arguments'))
        initial=deepcopy(original)
        doc,counts=canonical_draft(original)
        self.assertEqual(doc,expected)
        self.assertEqual(original,initial)
        self.assertEqual((counts['tool_to_name'],counts['args_to_arguments']),(2,2))
        self.assertEqual(canonical_draft(doc),(doc,{}))
        self.assertEqual(retry(doc)[0],[])
        # No alias translation on existing files, raw submissions or publication.
        entered=deepcopy(doc)
        flatten(entered)['Session-001/T01']['tool_policy']=deepcopy(t['tool_policy'])
        self.assertIn('calls[1].name',str(retry(entered)[0]))
        self.assertEqual(flatten(entered)['Session-001/T01']['tool_policy'],t['tool_policy'])

    def test_conflicts_and_foreign_tool_names_are_rejected(self):
        raw,_,t=read_pair()
        call=t['tool_policy']['calls'][1]
        call.update(tool='adjust_volume',args={'timezone_name':'Europe/Paris'})
        doc,_=canonical_draft(raw)
        self.assertEqual(flatten(doc)['Session-001/T01']['tool_policy']['calls'][1],call)
        errors=str(retry(doc)[0])
        self.assertIn('calls[1].tool',errors)
        self.assertIn('calls[1].args',errors)
        self.assertIn('Europe/Paris',errors)
        raw,_,t=read_pair()
        t['tool_policy']['calls'][0]=dict(tool='adjust_volume',args={'action':'increase'})
        changed,_=canonical_draft(raw)
        self.assertNotIn('adjust_volume',changed['batch']['tools'])
        self.assertIn('TOOL-03',str(retry(changed)[0]))

    def test_all_failures_located_before_projection(self):
        doc=pair()
        for t in flatten(doc).values():
            t['tool_policy']['calls'][0]={}
            t['branches'][0]['predicate']='响应可用时才算完成'
            t['points']['reply']=[{},{}]
        errors,_=retry(doc)
        for key in flatten(doc):
            own=' '.join(e for e in errors if e.startswith(key+' '))
            for path in ('calls[0].name','calls[0].arguments','branches[0].predicate',
                         'points.reply 第1项','points.reply 第2项'):
                self.assertIn(path,own)
        self.assertNotIn('底稿结构或引用无效',str(errors))

    def test_two_text_conditions_get_one_narrow_retry(self):
        doc,_,_=read_pair()
        doc,_=canonical_draft(doc)
        second=deepcopy(doc['cases'][0])
        second['sample_id']='Session-002'
        doc['cases'].append(second)
        for t in flatten(doc).values():
            t['branches'][0]['predicate']='所有读数均来自本轮回执。'
        errors,request=retry(doc)
        self.assertEqual(len(errors),2)
        self.assertTrue(all('BR-11 branches[0].predicate' in e for e in errors))
        self.assertNotIn('DONE-07',str(errors))
        self.assertEqual([t['fields'] for t in request['targets']],[['branches'],['branches']])
        patches=[]
        for row in request['targets']:
            b=deepcopy(row['turn']['branches'][0])
            b['requirement']+=b.pop('predicate')
            patches.append(bound(row,changes={'branches':[b]}))
        result=author_retry.apply(doc,request,dict(patches=patches))
        for t in flatten(result).values():
            self.assertNotIn('predicate',t['branches'][0])
        for field in ('requirement','id','evidence'):
            attempted=deepcopy(patches)
            del attempted[0]['changes']['branches'][0][field]
            with self.assertRaises(ValueError):
                author_retry.apply(doc,request,dict(patches=attempted))

    def test_authorized_write_requires_a_rule_not_a_downgrade_to_prose(self):
        doc=pair()
        t=flatten(doc)['Session-001/T01']
        b=t['branches'][0]
        rule=b['predicate']
        b['predicate']='仅当完整命中一条时'
        errors,request=retry(doc)
        row,=request['targets']
        self.assertIn('BR-11',str(errors))
        self.assertIn('BR-11',{i['code'] for i in lessons.diagnose(doc)})
        branches=deepcopy(t['branches'])
        branches[0]['requirement']+=branches[0].pop('predicate')
        with self.assertRaisesRegex(ValueError,'控制调用'):
            author_retry.apply(doc,request,dict(patches=[bound(row,changes=dict(branches=branches))]))
        branches[0]['predicate']=rule
        fixed=author_retry.apply(doc,request,dict(patches=[bound(row,changes=dict(branches=branches))]))
        self.assertEqual(retry(fixed)[0],[])

    def test_nested_invalid_conditions_and_valid_controls(self):
        doc=pair()
        self.assertEqual(retry(doc)[0],[])
        b=flatten(doc)['Session-001/T01']['branches'][0]
        for bad,path in [(None,'predicate'),({'all':[]},'predicate.all'),
                         ({'any':[{'not':'yes'}]},'predicate.any[0].not')]:
            b['predicate']=bad
            self.assertIn('branches[0].'+path,str(retry(doc)[0]))


if __name__=='__main__':
    unittest.main()
