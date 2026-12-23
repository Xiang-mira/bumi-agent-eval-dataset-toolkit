"""Regression checks for per-component previews and whole-batch blind-seal validation."""
from copy import deepcopy
import tempfile
import unittest

from test_dual import Engine, Fixture, Store, digest, job
from test_review_queue import FIRST, SECOND, different
from test_design_rebuild import Conflict
import contracts
import design_rebuild
import dual
import evidence
import initial_report
import review_queue


class TwoIssues(Fixture):
    bad = None

    def call(self, role, prompt, data):
        raw, proof = super().call(role, prompt, data)
        if role == 'author' and data['group'] == 2:
            raw['draft'] = different(raw['draft'])
        if role == 'review':
            for item in raw['items']:
                item['issues'].append(dict(category='defect', severity='P1', field='reply',
                    reason='回复未说明多条时不能写入', example='多个目标时误写', fix='补充追问路径', decision='repair'))
        if role == 'repair':
            for row, edit in zip(data, raw['edits'], strict=True):
                edit.update(changes=dict(reply=row['turn']['reply']+'有多条时我会先问你。',
                                         review='仅确认一个目标时才写入，其他情况必须先追问。'))
                if edit['key'] == FIRST:
                    if self.bad == 'case':
                        edit['case_changes'] = {'task_goal': '未经授权的新目标'}
                    elif self.bad == 'empty':
                        edit['changes'] = {}
                    elif self.bad == 'turn':
                        edit['changes']['evidence_plan'] = {'claim':'无法写入此字段'}
        proof['output'] = digest(raw)
        return raw, proof


class DeliveryIntegrity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.store = Store(tmp.name, 'fixture')

    def start(self, provider):
        key = job(self.store, '两组提醒管理', provider, request='提醒管理', mode='create',
                  turns=2, limit=1, purpose='development')['id']
        state = Engine(self.store, provider).run(key)
        self.assertEqual(state['status'], 'reviewed')
        return state

    def test_bad_selected_edit_cannot_block_other_independent_rows_or_loop(self):
        for problem in ('case', 'empty', 'turn'):
            with self.subTest(problem=problem):
                # The same two authored turns are injected for every independent fault.
                self.store = Store(self.root, 'selected-'+problem)
                provider = TwoIssues()
                provider.bad = problem
                state = self.start(provider)
                key = state['id']
                original = initial_report.download(self.store, state)
                dual.request_revision(self.store, key, state['version'], [FIRST])
                failed = Engine(self.store, provider).run(key)
                self.assertEqual(failed['status'], 'reviewed')
                self.assertEqual(failed['eligible'], [SECOND])
                self.assertEqual(failed['doc'], state['doc'])
                self.assertEqual(failed['checkedVersion'], contracts.version(failed))
                self.assertTrue(all(q['decision']=='human' for q in failed['issues'] if q['key']==FIRST))
                dual.request_revision(self.store, key, failed['version'], [SECOND])
                other = Engine(self.store, provider).run(key)
                self.assertEqual(other['status'], 'preview')
                self.assertEqual(list(other['candidates']), [SECOND])
                self.assertEqual(initial_report.download(self.store, other), original)
                self.assertFalse(other.get('error'))
                self.assertEqual(self.store.audit_calls(key, other['receipt_hashes']), len(provider.calls))

    def test_valid_independent_preview_survives_a_bad_component(self):
        for problem in ('turn','case'):
            with self.subTest(problem=problem):
                self.store = Store(self.root, 'component-'+problem)
                provider = TwoIssues()
                provider.bad = problem
                state = self.start(provider)
                key = state['id']
                dual.request_revision(self.store, key, state['version'])
                preview = Engine(self.store, provider).run(key)
                self.assertEqual(preview['status'], 'preview', preview.get('error'))
                self.assertEqual(list(preview['candidates']), [SECOND])
                self.assertEqual(preview['doc'], state['doc'])
                self.assertTrue(all(q['decision']=='human' for q in preview['issues'] if q['key']==FIRST))
                changed = review_queue.mutate(self.store, key, preview['version'], 'apply', keys=[SECOND])
                self.assertEqual(changed['status'], 'pending')
                self.assertFalse(changed['seals'])
                self.assertFalse(changed['review'])
                self.assertEqual(changed['doc']['cases'][0], state['doc']['cases'][0])
                self.assertEqual(self.store.audit_calls(key, changed['receipt_hashes']), len(provider.calls))

    def test_interleaved_sessions_are_not_forced_into_one_repair(self):
        cases = [dict(sample_id='Session-%03d'%n, turns=[{}]) for n in range(1,6)]
        cases[3]['turns'][0]['sources'] = [FIRST]
        cases[4]['turns'][0]['sources'] = ['Session-004/T01']
        doc = dict(cases=cases)
        self.assertEqual(list(evidence.related_sessions(doc)), [
            {'Session-001','Session-004','Session-005'}, {'Session-002'}, {'Session-003'}])
        self.assertEqual([len(group) for group in evidence.components(doc)], [5])
        self.assertEqual(dual.repair_width(doc, [[FIRST],[SECOND]], 2), 2)
        self.assertEqual(dual.repair_width(doc, [[FIRST],['Session-005/T01']], 2), 1)

    def test_claim_rebuild_rechecks_even_unrelated_blind_inputs_before_any_call(self):
        class Separate(Conflict):
            def call(self, role, prompt, data):
                raw, proof = super().call(role, prompt, data)
                if role == 'author' and data.get('group') == 2:
                    raw['draft'] = different(raw['draft'])
                    raw['blueprint'][0]['claim'] = '核实名下提醒与改期目标一致'
                proof['output'] = digest(raw)
                return raw, proof
        provider = Separate()
        state = self.start(provider)
        key = state['id']
        ready = dual.request_revision(self.store, key, state['version'], [FIRST])
        before = len(provider.calls)
        for field in ('input','seal'):
            corrupt = deepcopy(ready)
            corrupt['seals'][SECOND][field] = '错误摘要'
            corrupt['checkedVersion'] = contracts.version(corrupt)
            self.assertFalse(dual.receipts_complete(self.store, corrupt))
            with self.assertRaisesRegex(ValueError, '盲审封存'):
                design_rebuild.process(Engine(self.store, provider), corrupt)
        stale = deepcopy(ready)
        stale['visible'][SECOND] = ['这是一份发布后新增的可见事实']
        self.assertNotEqual(stale['checkedVersion'], contracts.version(stale))
        self.assertFalse(dual.receipts_complete(self.store, stale))
        self.assertEqual(before, len(provider.calls))

    def test_single_group_keeps_both_task_and_global_quota_constraints(self):
        for which,part,overall in [
            ('task', {'tasks':{'知识问答':1}}, {'difficulty':{'高':1}}),
            ('difficulty', {'difficulty':{'低':1}}, {'tasks':{'提醒管理':1}}),
        ]:
            with self.subTest(which=which):
                provider = Fixture()
                created = job(self.store, '双重配额', provider, mode='create', request='按配额建集',
                              turns=1, parts=[dict(turns=1, quotas=part)], quotas=overall)
                state = Engine(self.store, provider).run(created['id'])
                self.assertEqual(state['status'], 'author_rejected')
                self.assertTrue(state['author_returns'])
                self.assertTrue(all(role=='author' for role, _ in provider.calls))
                self.assertEqual(len(state['blueprints']), 0 if which=='task' else 1)

    def test_per_group_limits_still_apply_after_merge(self):
        import batch_plan
        from test_dual import ROOT, read_json
        doc = read_json(ROOT/'assets/reminder-draft.json')
        joined = batch_plan.merge([doc,different(doc)])
        parts = [dict(turns=1, quotas={'difficulty':{'高':1}}) for _ in range(2)]
        self.assertFalse(batch_plan.group_failures(joined, parts))
        joined['cases'][1]['turns'][0]['difficulty'] = '低'
        failures = batch_plan.group_failures(joined, parts)
        self.assertTrue(any('第2组 QUOTA-01' in error for error in failures))
        joined['cases'][0]['turns'].extend(joined['cases'][1]['turns'])
        joined['cases'].pop()
        self.assertIn('会话边界', batch_plan.group_failures(joined, parts)[0])
