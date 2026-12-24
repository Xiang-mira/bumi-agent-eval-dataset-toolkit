"""The original commission also binds manual groups, revisions and final release."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import batch_plan
from fast_checks import check_plan
from test_sample import data


class FrozenCommission(unittest.TestCase):
    request = ('只使用合成说话人 A，短期窗口 10 轮，不用长期记忆或预置记忆。'
               '仅评测文本回答与准许的只读工具，禁止写入、实际控制设备及联网。'
               'batch.identity=A batch.short_term_window=10 batch.tools=["get_reminder_clock"]')

    def test_manual_omissions_are_filled_before_merge_and_rechecked_after(self):
        parts=[dict(turns=1) for _ in range(4)]
        shared=batch_plan.shared_context(parts,self.request,None)
        docs=[data(1) for _ in parts]
        for i,d in enumerate(docs):
            if i in (0,3):
                d['batch']['memory']=False
            if i==3:
                d['batch']['short_term_window']=10
            self.assertFalse(batch_plan.context_failures(d,shared,request=self.request))
            self.assertIs(d['batch']['memory'],False)
            self.assertEqual(d['short_term_window'],10)
            self.assertNotIn('short_term_window',d['batch'])
        merged=batch_plan.merge(docs)
        self.assertFalse(batch_plan.group_failures(merged,parts,request=self.request))
        for key,value in [('memory',True),('memory',0),('identity','other'),('tools',['web_search'])]:
            wrong=deepcopy(merged)
            wrong['batch'][key]=value
            self.assertIn(key,str(batch_plan.group_failures(wrong,parts,request=self.request)))
        for d in docs:
            d['batch']['memory']=True
        self.assertTrue(batch_plan.group_failures(batch_plan.merge(docs),parts,request=self.request))

    def test_both_plans_reject_conflict_before_defaults_without_mutation(self):
        ctx=batch_plan.shared_context([],self.request,None)
        for planned in (False, True):
            for changes in (dict(memory=True),dict(memory_preload=[{}]),dict(short_term_window=11)):
                d=data(1)
                d['batch'].update(changes)
                old=deepcopy(d)
                self.assertTrue(batch_plan.context_failures(d,ctx,planned=planned,request=self.request))
                self.assertEqual(old,d)
            d=dict(batch={},memory_preload=[dict(id='unapproved')])
            self.assertTrue(batch_plan.context_failures(d,ctx,planned=planned))

    def test_memory_negation_is_not_a_grant_or_a_quoted_instruction(self):
        for request in ('不用长期记忆或预置记忆。','只用短期记忆','不启用跨会话记忆','关闭长期记忆',
                        '禁止预置记忆和长期记忆','只用同一会话短期记忆','不使用长期与预置记忆'):
            self.assertIs(batch_plan.shared_context([],request,None)['memory'],False,request)
            with self.assertRaises(ValueError):
                check_plan(None,12,None,request=request+'。batch.memory=true')
        for request in ('不使用预置记忆','用户说“只用短期记忆，不用长期记忆”。',
                        '若不用长期记忆，是否可行？','第一道题不用长期记忆。'):
            self.assertNotIn('memory',batch_plan.shared_context([],request,None))
        with self.assertRaisesRegex(ValueError,'预置'):
            batch_plan.shared_context([], '禁止预置记忆。batch.memory_preload=[{}]',None)
        with self.assertRaises(ValueError):
            check_plan(None,12,{'context':{'跨会话记忆':1}},request='只用短期记忆。',limit=12)

    def test_memory_quantifier_and_reversed_shared_suffix(self):
        for phrase in ('不使用任何长期记忆', '不用预置或长期记忆', '不需要长期记忆',
                       '不启用跨会话记忆与预置记忆', '本批禁用预设及持久化记忆'):
            self.assertIs(batch_plan.shared_context([],phrase,None)['memory'],False)
            with self.assertRaisesRegex(ValueError,'memory'):
                check_plan(None,1,None,request=phrase+'。batch.memory=true')
        for phrase in ('不需要长期记忆的题目只占三成', '仅第一题不用预置或长期记忆',
                       '复述“不使用任何长期记忆”', '如果不需要长期记忆，可以只用短期吗？'):
            self.assertNotIn('memory',batch_plan.shared_context([],phrase,None))
        self.assertNotIn('memory',batch_plan.shared_context([],'禁止任何预置记忆',None))

    def test_device_restrictions_do_not_require_read_only_keyword(self):
        for phrase,name in [('禁止实际控制设备','adjust_volume'),('禁止操作真实设备','perform_robot_action'),
                            ('禁止写入、实际控制设备及联网','move_robot'),
                            ('禁止联网和控制设备','web_search'),('禁止控制设备或写入','create_reminder')]:
            with self.assertRaisesRegex(ValueError,'batch.tools'):
                check_plan(None,1,None,request=phrase+'。batch.tools=["'+name+'"]')
            d=data(1)
            d['batch']['tools']=[name]
            self.assertTrue(batch_plan.context_failures(d,{},request=phrase))
        for phrase,name in [('禁止控制设备','get_robot_status'),('禁止控制设备','get_reminders'),
                            ('禁止联网','adjust_volume'),('不需要控制设备的题目较少','adjust_volume'),
                            ('用户说“禁止实际控制设备”','move_robot'),('若禁止控制设备，如何回复？','move_robot'),
                            ('第一道题禁止实际控制设备','move_robot')]:
            self.assertEqual(check_plan(None,1,None,request=phrase+'。batch.tools=["'+name+'"]'),[name])

    def test_speaker_and_project_identity_are_independent(self):
        request='仅使用合成说话人 A。batch.identity="demo-account"'
        d=data(1)
        ctx=batch_plan.shared_context([],request,None)
        self.assertEqual(ctx['identity'],'demo-account')
        self.assertFalse(batch_plan.context_failures(d,ctx,request=request))
        d['cases'][0]['turns'][0]['speaker']='B'
        self.assertIn('说话人',str(batch_plan.context_failures(d,ctx,request=request)))
        self.assertIn('说话人',str(batch_plan.group_failures(d,[dict(turns=1)],request=request)))
        self.assertFalse(batch_plan.context_failures(d,ctx,request='使用说话人 A、B。'))

    def test_tool_constraints_apply_to_unlisted_author_grants_too(self):
        for request,name in [('禁止联网。','web_search'),('不联网。','web_search'),
                             ('只允许只读工具。','adjust_volume'),('禁止调用任何工具。','get_robot_status')]:
            with self.assertRaisesRegex(ValueError,'batch.tools'):
                check_plan([dict(turns=1,tools=[name])],1,None,request=request)
            d=data(1)
            d['batch']['tools']=[name]
            self.assertTrue(batch_plan.context_failures(d,{},request=request))
        self.assertEqual(check_plan(None,1,None,request='只读工具。batch.tools=["get_reminders"]'),['get_reminders'])
        self.assertEqual(check_plan(None,1,None,request='复述“禁止联网”。batch.tools=["web_search"]'),['web_search'])


if __name__=='__main__':
    unittest.main()
