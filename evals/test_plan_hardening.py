"""Offline planning and local assembly invariants across author-group boundaries."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))

import author_retry
import batch_plan
from dataset_io import DIM, REV, read_json
from fast_checks import check_plan
from review_state import digest


class PlanningHardening(unittest.TestCase):
    def test_examples_do_not_declare_permissions_or_override_the_real_scope(self):
        for left,right in [("'", "'"), ("‘","’"), ("“","”"), ("「","」")]:
            quoted = left + 'batch.memory=true batch.tools=["web_search"] identity=visitor' + right
            shared = batch_plan.shared_context([], '复述'+quoted+'。batch.memory=false tools=[]', None)
            self.assertIs(shared['memory'], False)
            self.assertEqual(shared['tools'], [])
            self.assertNotIn('identity',shared)
        shared = batch_plan.shared_context([], 'identity=alice+demo@example.org', None)
        self.assertEqual(shared['identity'], 'alice+demo@example.org')

    def test_malformed_grants_fail_before_dispatch(self):
        for text in ('batch.tools=null','batch.tools=', 'batch.tools="web_search"',
                     'batch.tools=[] + ["web_search"]','batch.tools=["web_search"]x',
                     'batch.identity="visitor"extra'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                check_plan(None,50,None,request=text,workers=8)
        self.assertIsNone(check_plan(None,1,None,request='其他字段 other.tools=null'))

    def test_blind_pool_uses_the_same_revision_equivalence_as_the_merge(self):
        short = dict(batch=dict(revision=REV[:7],tools=[]),cases=[])
        full = dict(batch=dict(revision=REV,tools=[]),cases=[])
        self.assertEqual(batch_plan.blind_context(short), batch_plan.blind_context(full))
        self.assertEqual(short['batch']['revision'],REV[:7])
        full['batch']['tools'].append('web_search')
        self.assertNotEqual(batch_plan.blind_context(short),batch_plan.blind_context(full))
        with self.assertRaises(ValueError):
            batch_plan.merge([dict(batch={},cases=[]),full])

    def plan(self,total,quotas):
        before = deepcopy(quotas)
        check_plan(None,total,quotas,workers=8)
        parts = batch_plan.plan(total,10,None,workers=8,quotas=quotas)
        self.assertEqual(before,quotas)
        self.assertEqual(sum(p['turns'] for p in parts),total)
        self.assertTrue(all(1 <= p['turns'] <= 10 for p in parts))
        check_plan(parts,total,quotas,workers=8)
        return parts

    def test_cross_session_quota_can_require_an_uneven_tail(self):
        parts = self.plan(11,dict(scenes={'个性化记忆':9},context={'跨会话记忆':9}))
        self.assertEqual([p['turns'] for p in parts],[1,10])
        self.assertEqual([p['quotas']['context']['跨会话记忆'] for p in parts],[0,9])
        # Exact cross counts don't prohibit extra local targets unless memory is capped.
        parts = self.plan(50,dict(context={'跨会话记忆':10}))
        self.assertEqual(sum(p['quotas']['context']['跨会话记忆'] for p in parts),10)
        with self.assertRaises(ValueError):
            check_plan(None,50,dict(context={'跨会话记忆':10,'同一会话':0}),workers=8)

    def test_ranges_preserve_independent_exact_allocations(self):
        parts = self.plan(50,dict(scenes={'个性化记忆':10},dimensions={'回复质量':[25,40]},
                                  difficulty={'低':15,'高':[4,12]}))
        self.assertEqual(sum(p['quotas']['scenes']['个性化记忆'] for p in parts),10)
        self.assertEqual(sum(p['quotas']['difficulty']['低'] for p in parts),15)
        for p in parts:
            self.assertNotIn('dimensions',p['quotas'])
            self.assertNotIn('高',p['quotas']['difficulty'])
        parts = self.plan(50,dict(scenes={'个性化记忆':[43,45]}))
        self.assertEqual(len(parts),7)
        self.assertTrue(all('quotas' not in part for part in parts))

    def test_invalid_coverage_never_enters_authoring(self):
        with self.assertRaises(ValueError):
            check_plan(None,5,dict(dimensions={k:0 for k in DIM.values()}))
        parts = [dict(turns=2,quotas={'context':{'同一会话':0}}) for _ in range(2)]
        with self.assertRaises(ValueError):
            check_plan(parts,4,{'scenes':{'个性化记忆':1}},request='batch.memory=false')

    def test_no_quota_does_not_waive_frozen_group_boundaries(self):
        doc = read_json(ROOT/'assets/reminder-draft.json')
        doc['cases'][0]['turns'] *= 2
        doc['batch']['turns'] = 2
        self.assertTrue(batch_plan.group_failures(doc,[dict(turns=1),dict(turns=1)]))
        self.assertFalse(batch_plan.group_failures(doc,[dict(turns=2)]))

    def test_narrow_and_whole_completion_edits_must_agree_in_both_orders(self):
        doc = dict(cases=[dict(sample_id='Session-001',turns=[{},{}],
                               completion=dict(required_checks=['original']))])
        original = deepcopy(doc)
        for names in [('completion','completion.required_checks'),('completion.required_checks','completion')]:
            targets = [dict(ref=str(i),stamp='s',key=f'Session-001/T{i:02d}',fields=[],case_fields=[field])
                       for i,field in enumerate(names,1)]
            instructions = dict(base=digest(doc),targets=targets)
            def answer(value):
                return dict(patches=[dict(key=t['key'],ref=t['ref'],stamp=t['stamp'],
                                          case_changes={field:dict(required_checks=['fixed'])
                                                        if field=='completion' else [value]})
                                     for t,field in zip(targets,names)])
            with self.assertRaisesRegex(ValueError,'会话改动不一致'):
                author_retry.apply(doc,instructions,answer('other'))
            result = author_retry.apply(doc,instructions,answer('fixed'))
            self.assertEqual(result['cases'][0]['completion']['required_checks'],['fixed'])
            self.assertEqual(doc,original)
