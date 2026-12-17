"""Independent dispatch uses an immutable environment, not any group's output."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import author_payload
import batch_plan
import production
import qa_contract
from dataset_io import REV, SCENES, read_json
from fast_checks import check_plan


class SharedPlan(unittest.TestCase):
    def test_balanced_default_plan_and_explicit_case_boundaries(self):
        for limit in (1, 2, 3, 8, 10, 32):
            for total in range(1, 128):
                sizes = list(batch_plan.volumes(total, limit))
                self.assertEqual(sum(sizes), total)
                self.assertEqual(len(sizes), (total + limit - 1) // limit)
                self.assertLessEqual(max(sizes), limit)
                self.assertLessEqual(max(sizes) - min(sizes), 1)
                self.assertGreater(min(sizes), 0)
        self.assertEqual(list(batch_plan.volumes(50, 10)), [10] * 5)
        self.assertEqual(list(batch_plan.volumes(11, 10)), [6, 5])
        self.assertEqual(list(batch_plan.volumes(8, 10)), [8])
        explicit = [dict(turns=n) for n in (5,5,10,8,10,6,6)]
        self.assertEqual(batch_plan.plan(50, 10, deepcopy(explicit)), explicit)
        for total, limit in ((False,10),(1,True),(1,0),(0,1)):
            with self.assertRaises(ValueError):
                list(batch_plan.volumes(total, limit))

    def test_available_workers_adjust_only_automatic_multi_group_plans(self):
        for total, limit, workers, expected in (
                (50,10,8,[7,7,6,6,6,6,6,6]),(23,10,8,[6,6,6,5]),(50,10,3,[10]*5),
                (10,10,8,[10]),(11,10,8,[6,5]),(21,10,8,[6,5,5,5]),(8,2,8,[2]*4)):
            parts = batch_plan.plan(total,limit,None,workers=workers)
            self.assertEqual([p['turns'] for p in parts],expected)
        explicit = [dict(turns=n) for n in (5,5,10,8,10,6,6)]
        self.assertEqual(batch_plan.plan(50,10,deepcopy(explicit),workers=8,
                                        quotas={'scenes':{'知识与学习':10}}),explicit)
        for workers in (0,9,True):
            with self.assertRaises(ValueError):
                batch_plan.plan(50,10,None,workers=workers)

    def assert_automatic_counts(self,total,quotas,*,limit=10):
        original = deepcopy(quotas)
        parts = batch_plan.plan(total,limit,None,workers=8,quotas=quotas)
        self.assertEqual(quotas,original)
        self.assertIsNone(check_plan(None,total,quotas,workers=8,limit=limit))
        self.assertIsNone(check_plan(parts,total,quotas,workers=8,limit=limit))
        for axis,counts in quotas.items():
            for label,count in counts.items():
                expected = count[0] if isinstance(count,list) else count
                self.assertEqual(sum(p['quotas'][axis][label] for p in parts),expected)
        return parts

    def test_exact_quotas_reserve_local_sources_and_cover_all_turns(self):
        quotas = dict(scenes={s:10 for s in SCENES}, difficulty={'低':20,'中':20,'高':10},
                      dimensions={'上下文与记忆':[10,10],'回复质量':50},
                      context={'同一会话':10,'跨会话记忆':0})
        parts = self.assert_automatic_counts(50,quotas)
        self.assertEqual(parts, batch_plan.plan(50,10,None,workers=1,quotas=quotas))
        self.assertTrue(all(p['session_lengths']==[p['turns']] for p in parts))
        tail = [p['quotas']['scenes']['个性化记忆'] for p in parts]
        self.assertEqual(sum(tail),10)
        self.assertTrue(all(tail[next(i for i,n in enumerate(tail) if n):]))
        for p in parts:
            q = p['quotas']
            self.assertEqual(sum(q['scenes'].values()),p['turns'])
            self.assertEqual(sum(q['difficulty'].values()),p['turns'])
            self.assertEqual(q['dimensions']['回复质量'],p['turns'])
            self.assertEqual(q['context']['同一会话'],q['scenes']['个性化记忆'])
            self.assertLess(q['scenes']['个性化记忆'],p['turns'])

    def test_cross_session_targets_only_follow_local_sources(self):
        quotas = dict(scenes={'知识与学习':20,'闲聊与陪伴':15,'个性化记忆':15},
                      tasks={'知识问答':20,'日常交流':15,'记忆管理':2,'记忆检索':13},
                      context={'同一会话':2,'跨会话记忆':13},
                      dimensions={'上下文与记忆':15,'回复质量':15,'工具决策':10,'意图理解':10})
        parts = self.assert_automatic_counts(50,quotas)
        same=[p['quotas']['context']['同一会话'] for p in parts]
        self.assertEqual(same,[0]*(len(parts)-2)+[1,1])
        self.assertTrue(all(len(p['session_lengths'])>1 for p in parts if p['quotas']['context']['跨会话记忆']))
        for p in parts:
            q = p['quotas']
            self.assertEqual(q['scenes']['知识与学习'],q['tasks']['知识问答'])
            self.assertEqual(q['scenes']['个性化记忆'],q['tasks']['记忆管理']+q['tasks']['记忆检索'])
            self.assertEqual(sum(q['dimensions'].values()),p['turns'])

    def test_memory_heavy_quota_reduces_groups_only_when_necessary(self):
        parts = self.assert_automatic_counts(50,{'scenes':{'个性化记忆':45}})
        self.assertEqual([p['turns'] for p in parts],[10]*5)
        parts = self.assert_automatic_counts(50,{'scenes':{'个性化记忆':9},'context':{'跨会话记忆':9}})
        self.assertEqual(parts[-1]['quotas']['context']['跨会话记忆'],9)
        with self.assertRaisesRegex(ValueError,'--plan'):
            check_plan(None,6,{'scenes':{'个性化记忆':5}},limit=5,workers=8)
        with self.assertRaisesRegex(ValueError,'配额冲突'):
            check_plan(None,50,dict(scenes={'个性化记忆':2},context={'同一会话':3}),workers=8)

    def test_intervals_and_tool_counts_do_not_become_group_grants(self):
        quotas = dict(scenes={'个性化记忆':[1,4]},tools={'get_robot_status':8})
        parts = batch_plan.plan(50,10,None,workers=8,quotas=quotas)
        self.assertTrue(all('quotas' not in p and 'tools' not in p for p in parts))
        self.assertIsNone(check_plan(None,50,quotas,workers=8))

    def test_all_groups_share_declared_settings_regardless_of_order(self):
        parts = [dict(turns=5, request='知识问答。'),
                 dict(turns=5, request='每组 batch 只含 schema="v3"、revision="51139b7"、'
                       'identity="member-50"、timezone="Asia/Shanghai"、memory=true 和同序 '
                       'tools=["get_robot_status","adjust_volume"]。')]
        previous = deepcopy(parts)
        request = '整批 batch.memory=true，batch.timezone=Asia/Shanghai。'
        scope = check_plan(parts, 10, None, request=request)
        shared = batch_plan.shared_context(parts, request, scope)
        expected = dict(identity='member-50', timezone='Asia/Shanghai', memory=True,
                        tools=['get_robot_status','adjust_volume'], schema='v3', revision=REV[:7])
        self.assertEqual(parts, previous)
        self.assertEqual(shared, expected)
        self.assertEqual(batch_plan.shared_context(parts[::-1], request, scope), expected)
        private = dict(batch={'purpose':'设备状态'})
        self.assertEqual(batch_plan.context_failures(private,shared), [])
        self.assertEqual(private['batch'], dict(expected,purpose='设备状态'))
        private['batch']['tools'].clear()
        scope.append('web_search')
        self.assertEqual(shared,expected)

    def test_ignore_quoted_examples_and_unrelated_assignments(self):
        text = ('对比 other.tools=["get_reminders"] 与 profile.identity="user-a"。'
                '请原样复述“batch.memory=true、identity="访客"、tools=["cancel_reminder"]”。'
                '顺便比较「timezone=America/New_York」和『memory=false』。')
        self.assertEqual(batch_plan.shared_context(None, text, None),
                         dict(schema='v3', revision=REV[:7]))
        shared = batch_plan.shared_context(None, text+' batch.identity="测试用户"。batch.memory=false', None)
        self.assertEqual(shared['identity'], '测试用户')
        self.assertIs(shared['memory'], False)
        self.assertNotIn('tools', shared)

    def test_conflicts_rejected_during_preflight_before_authoring(self):
        pairs = [('batch.identity="alice"','identity="bob"'),
                 ('timezone=Asia/Shanghai','batch.timezone=UTC'),
                 ('memory=true','memory=false'), ('','memory=1'), ('','memory="false"'),
                 ('','identity=""'), ('','identity="abc'), ('','timezone="Not/AZone"'),
                 ('','schema="v2"'), ('','revision="fake123"')]
        for request, conflict in pairs:
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                check_plan([dict(turns=2), dict(turns=2,request=conflict)], 4, None, request=request)
        with self.assertRaisesRegex(ValueError, 'tools'):
            batch_plan.shared_context([dict(turns=1,tools=[])], '', ['get_robot_status'])

    def test_incompatible_memory_scope_fails_only_for_required_cross_session(self):
        required = dict(context={'跨会话记忆': 1})
        disabled = 'batch.memory=false'
        with self.assertRaises(ValueError):
            check_plan(None, 3, required, request=disabled)
        with self.assertRaises(ValueError):
            check_plan([dict(turns=3,quotas=required)], 3, None, request=disabled)
        check_plan(None, 3, required, request='记忆管理')
        check_plan(None, 3, dict(context={'跨会话记忆':[0, 1]}), request=disabled)
        check_plan(None, 3, dict(context={'同一会话':1}), request=disabled)

    def test_incompatible_explicit_values_are_not_silently_changed(self):
        shared = batch_plan.shared_context(None,'memory=true identity=member-50 timezone=Asia/Shanghai',[])
        for field, value in (('identity',None), ('memory',False), ('memory',1), ('memory','true'),
                             ('timezone','UTC'), ('tools',['adjust_volume']), ('schema','v2'), ('revision','bad')):
            with self.subTest(field=field):
                doc = dict(batch={field:value})
                before = deepcopy(doc)
                self.assertIn('batch.'+field, str(batch_plan.context_failures(doc,shared)))
                self.assertEqual(doc,before)
        self.assertTrue(batch_plan.context_failures({},shared))

    def test_undeclared_conditions_cannot_be_borrowed_from_another_group(self):
        shared = batch_plan.shared_context([dict(turns=1,quotas={'tools':{'web_search':1}})],'',None)
        self.assertEqual(shared,dict(schema='v3',revision=REV[:7]))
        draft = dict(batch={'timezone':'UTC','tools':['get_robot_status']}, cases=[])
        self.assertEqual(batch_plan.context_failures(draft,shared),[])
        self.assertEqual(draft['batch'],dict(shared,timezone='UTC',tools=['get_robot_status']))
        self.assertNotIn('memory',draft['batch'])
        for extra in (dict(identity='alice'),dict(memory=True),dict(initial_state={'battery':40}),
                      dict(profile='visitor'),dict(environment='office'),dict(tools=[])):
            other = deepcopy(draft)
            other['batch'].update(extra)
            with self.assertRaises(ValueError):
                batch_plan.merge([draft,other])
        with self.assertRaises(ValueError):
            batch_plan.merge([dict(batch=dict(memory=True),cases=[]),dict(batch=dict(memory=1),cases=[])])

    def test_short_and_full_supported_revision_share_a_platform(self):
        parts = [dict(turns=1, request='revision=51139b7'),dict(turns=1, request='batch.revision="'+REV+'"')]
        shared = batch_plan.shared_context(parts,'',None)
        self.assertEqual(shared['revision'],REV)
        a,b = [dict(batch=dict(revision=rev),cases=[]) for rev in (REV, REV[:7])]
        for doc in (a,b):
            self.assertEqual(batch_plan.context_failures(doc,shared),[])
        self.assertEqual(a['batch']['revision'],REV)
        self.assertEqual(b['batch']['revision'],REV[:7])
        batch_plan.merge([a,b])

    def test_frozen_tools_from_a_later_group_allow_safe_input_selection(self):
        parts = [dict(turns=1,request='知识问答。'),dict(turns=1,tools=['get_robot_status'])]
        shared = batch_plan.shared_context(parts, '', ['get_robot_status'])
        before = deepcopy(shared)
        data = dict(request='根据分组建题',part=parts[0],groups=2,
                    examples=[read_json(ROOT/'assets/example.json')], environment=shared,
                    baseline=qa_contract.FACTS,**production.guide())
        frozen = dict(compact_input=True, shared_context=shared)
        author_payload.prepare(data, frozen)
        self.assertEqual(data['parameter_catalog'],{})
        self.assertEqual(shared,before)
        self.assertIn('environment',author_payload.output_hint(frozen))
        self.assertNotIn('group_requirements',author_payload.output_hint(frozen))
        open_plan = dict(shared_context=batch_plan.shared_context([], '建集', None))
        self.assertIn('group_requirements',author_payload.output_hint(open_plan))
        self.assertIn('batch.tools',author_payload.output_hint(open_plan))
