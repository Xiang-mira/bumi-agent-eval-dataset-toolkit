"""Offline regressions for preflight, declared capabilities and remapping."""
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import batch_plan
import sample_cases
from fast_checks import check_plan
from test_dual import Engine, Fixture, Store, job, digest
from test_sample import data


class PlanGuards(unittest.TestCase):
    def test_scope_distinguishes_no_declaration_from_explicit_none(self):
        self.assertIsNone(check_plan(None, 1, None))
        self.assertEqual(check_plan(None, 1, None, request='全批 batch.tools=[]'), [])
        self.assertEqual(batch_plan.tool_failures({'batch': {'tools': []}}, []), [])
        self.assertTrue(batch_plan.tool_failures({'batch': {'tools': ['adjust_volume']}}, []))
        self.assertTrue(batch_plan.tool_failures({'batch': {'tools': ['get_robot_status','adjust_volume']}},
                                                 ['get_robot_status']))
        self.assertTrue(batch_plan.group_failures({'batch': {'tools': ['get_robot_status','adjust_volume']}},
                                                 None, ['get_robot_status']))
        self.assertEqual(batch_plan.tool_failures({'batch': {'tools': ['get_robot_status']}}, None), [])

    def test_whole_request_or_later_part_can_bind_first_group(self):
        tools = ['get_robot_status']
        parts = [{'turns': 1}, {'turns': 1, 'request': '全组batch.tools 必须同序为 ["get_robot_status"]'}]
        self.assertEqual(check_plan(parts, 2, None), tools)
        self.assertTrue(batch_plan.group_failures({'batch': {'tools': tools+['cancel_reminder']}}, parts))
        self.assertEqual(check_plan([{'turns': 2, 'tools': tools}], 2, None), tools)
        self.assertEqual(check_plan(parts, 2, None, request='同序 tools=["get_robot_status"]'), tools)
        for declaration in ['batch.tools=[]', 'batch.tools=["unknown_name"]', 'batch.tools=[123]',
                            'batch.tools=["get_robot_status","get_robot_status"]', 'batch.tools=[不明]']:
            with self.subTest(declaration=declaration), self.assertRaises(ValueError):
                check_plan(parts, 2, None, request=declaration)
        self.assertIsNone(check_plan(None, 1, None, request='接口 other.tools=[]，可否使用 get_robot_status？'))

    def test_required_tool_must_be_available(self):
        quotas = {'tools': {'get_robot_status': 1}}
        parts = [{'turns': 2, 'request': 'batch.tools=["adjust_volume"]'}]
        with self.assertRaises(ValueError):
            check_plan(parts, 2, quotas)
        with self.assertRaises(ValueError):
            check_plan([dict(parts[0], quotas=quotas)], 2, None)
        check_plan(parts, 2, {'tools': {'get_robot_status': [0, 2]}})

    def test_invalid_plan_stops_before_first_request(self):
        p = Fixture()
        with TemporaryDirectory() as work:
            store = Store(work, 'plan')
            for parts in [[dict(turns=1,quotas={'context':{'同一会话':1}})],
                          [dict(turns=1,tools=['adjust_volume'])]]:
                with self.assertRaises(ValueError):
                    job(store,'preflight',p,mode='create',turns=1,parts=parts,
                        request='全批 batch.tools=["get_robot_status"]')
            self.assertEqual(p.calls, [])
            self.assertEqual(store.list_jobs(), [])

    def test_guard_applies_to_first_response_before_independent_review(self):
        class Widen(Fixture):
            def call(self,role,prompt,data):
                result,receipt = super().call(role,prompt,data)
                if role=='author':
                    result['draft']['batch']['tools'].append('cancel_reminder')
                    receipt['output']=digest(result)
                return result,receipt
        provider = Widen()
        with TemporaryDirectory() as work:
            store = Store(work, 'guard')
            request='全批 batch.tools=["get_reminders","modify_reminder"]'
            s=job(store,'create',provider,mode='create',turns=1,request=request)
            result=Engine(store,provider).run(s['id'])
        self.assertEqual(result['status'],'author_rejected')
        self.assertEqual(result['frozen']['tool_scope'],['get_reminders','modify_reminder'])
        self.assertIn('batch.tools',result['error'])
        self.assertEqual(set(role for role,_ in provider.calls),{'author'})

    def test_declared_scope_can_fill_missing_tools_without_changing_receipt(self):
        class Omit(Fixture):
            def call(self,role,prompt,data):
                result,receipt=super().call(role,prompt,data)
                if role=='author':
                    self.raw=result['draft']
                    del self.raw['batch']['tools']
                    receipt['output']=digest(result)
                return result,receipt
        provider=Omit()
        tools=['get_reminders','modify_reminder']
        with TemporaryDirectory() as work:
            store=Store(work,'frozen')
            s=job(store,'create',provider,mode='create',turns=1,request='提醒管理',
                  parts=[dict(turns=1,tools=tools)])
            result=Engine(store,provider).run(s['id'])
        self.assertEqual(result['status'],'passed',result.get('error'))
        self.assertEqual(result['doc']['batch']['tools'],tools)
        self.assertEqual(provider.calls[0][1]['environment']['tools'],tools)
        self.assertNotIn('tools',provider.raw['batch'])

    def test_memory_source_capacity_and_order(self):
        for quotas in [{'tasks': {'记忆检索': 2}}, {'scenes': {'个性化记忆': 2}},
                       {'dimensions': {'上下文与记忆': 2}}, {'context': {'同一会话': 2}},
                       {'context': {'同一会话': 1, '跨会话记忆': 1}},
                       {'context': {'同一会话': 1}, 'scenes': {'个性化记忆': 0}}]:
            with self.subTest(quotas=quotas), self.assertRaises(ValueError):
                check_plan(None, 2, quotas)
        with self.assertRaises(ValueError):
            check_plan([{'turns': 5}, {'turns': 10,'quotas':{'scenes':{'个性化记忆':10}}}],15,None)
        with self.assertRaises(ValueError):
            check_plan([{'turns': 1}],1,{'context':{'同一会话':1}})
        mixed = {'turns': 6, 'quotas': {'scenes': {'行动与办事': 1, '个性化记忆': 5}}}
        business = {'turns': 2, 'quotas': {'scenes': {'行动与办事': 2}}}
        with self.assertRaises(ValueError):
            check_plan([mixed,business], 8, None)
        check_plan([business,mixed,mixed], 14, {'context': {'同一会话': 10}})
        check_plan(None, 2, {'context': {'跨会话记忆': 1}})
        with self.assertRaises(ValueError):
            check_plan(None, 6, {'scenes': {'个性化记忆': 5}}, limit=5)
        with self.assertRaises(ValueError):
            check_plan([mixed,{'turns': 2, 'quotas': {'context': {'同一会话': 0}}}], 8, None)
        check_plan([{'turns': 2, 'quotas': {'context': {'跨会话记忆': 1}}}, mixed], 8, None)


class RemapGuards(unittest.TestCase):
    def setUp(self):
        self.parts = [data(1), data(1,1,1)]
        t = self.parts[1]['cases'][-1]['turns'][0]
        t.update(sources=['Session-001/T01','Session-002/T01'],
                 text='请看 Session-001/T01，货号 Session-001。',
                 reply='看 S002 T01。',
                 tool_policy={'calls':[{'arguments':{'text':'Session-001/T01'}}]},
                 points={'reply':[['对照 Session-001/T01 和 S002 T01','误用 S001/T01'],
                                  {'yes':'Session-001/T01','no':'Session-002/T01'}],
                         'intent':[['核对 S001 T01','漏掉 S002/T01']],
                         'tools':[['Session-001/T01','Session-002/T01']]})

    def test_arrays_and_objects_are_remapped_once(self):
        original = deepcopy(self.parts)
        joined = batch_plan.merge(self.parts)
        self.assertEqual(original, self.parts)
        record = joined['cases'][-1]['turns'][0]
        self.assertEqual(record['points']['reply'][0], ['对照 Session-002/T01 和 S003 T01','误用 S002/T01'])
        self.assertEqual(record['points']['reply'][1], {'yes':'Session-002/T01','no':'Session-003/T01'})
        self.assertEqual(record['points']['tools'][0], ['Session-002/T01','Session-003/T01'])
        self.assertEqual(record['points']['intent'][0], ['核对 S002 T01','漏掉 S003/T01'])
        self.assertEqual(record['text'], '请看 Session-002/T01，货号 Session-001。')
        self.assertEqual(record['reply'], '看 S003 T01。')
        self.assertEqual(record['tool_policy']['calls'][0]['arguments']['text'],'Session-001/T01')
        self.assertEqual(len(batch_plan.numbering(self.parts, joined)), 4)

    def test_wrong_score_reference_cannot_pass_through_matching_sources(self):
        joined = batch_plan.merge(self.parts)
        record = joined['cases'][-1]['turns'][0]
        record['points']['reply'][0][0] = '对照 Session-003/T01 和 S003 T01'
        with self.assertRaises(ValueError):
            batch_plan.numbering(self.parts, joined)

    def test_nonoverlapping_target_can_never_be_treated_as_an_unresolved_old_id(self):
        last = data(1,1)
        last['cases'][1]['turns'][0]['points']={'reply':[['来自 Session-001/T01','不是 S001 T01']]}
        joined=batch_plan.merge([data(1,1,1),last])
        self.assertEqual(joined['cases'][-1]['turns'][0]['points']['reply'][0],
                         ['来自 Session-004/T01','不是 S004 T01'])

    def test_execution_scope_clips_to_retained_sessions_and_omits_unrelated_steps(self):
        a,b = data(5),data(1,1,1)
        a['batch']['execution']=['空白起始。']
        b['batch']['execution']=['保留完整会话。']
        joined=batch_plan.merge([a,b])
        self.assertEqual(joined['batch']['execution'],
                         ['【适用会话 Session-001】空白起始。',
                          '【适用会话 Session-002 至 Session-004】保留完整会话。'])
        sampled=sample_cases.sample(joined,2)
        self.assertEqual(sampled['batch']['execution'],
                         ['【适用会话 Session-001 至 Session-002】保留完整会话。'])
        one=sample_cases.sample(sampled,1)
        self.assertEqual(one['batch']['execution'],['【适用会话 Session-001】保留完整会话。'])
        # Inserting another session in the middle may not extend the original scope.
        sample_cases.remap_batch(sampled['batch'],{'Session-001':'Session-001','Session-002':'Session-003'})
        self.assertEqual(sampled['batch']['execution'],
                         ['【适用会话 Session-001、Session-003】保留完整会话。'])

    def test_execution_prose_and_local_references_survive_remerge(self):
        a,b=data(1),data(1,1)
        b['batch']['execution']=['按 Session-001 和 S002/T01 的顺序核验。']
        joined=batch_plan.merge([a,b])
        merged=batch_plan.merge([data(1),joined])
        self.assertEqual(merged['batch']['execution'],
                         ['【适用会话 Session-003 至 Session-004】按 Session-003 和 S004/T01 的顺序核验。'])
        with self.assertRaisesRegex(ValueError,'未入选'):
            sample_cases.remap_batch(merged['batch'],{'Session-004':'Session-001'})
        b['batch']['execution']=['请参照 Session-099 的记录']
        with self.assertRaises(ValueError):
            batch_plan.merge([a,b])
