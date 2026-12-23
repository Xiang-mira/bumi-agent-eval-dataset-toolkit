"""Real draft validation with scripted, receipt-bound A submissions."""
from copy import deepcopy
import json
import tempfile
import unittest
from unittest.mock import patch

from test_dual import Engine, Fixture, Store, Unavailable, job, read_json, digest, ROOT
import author_payload
import author_retry
import batch_plan
import export_platform
import production
import qa_contract


def pair():
    first = read_json(ROOT / 'assets/reminder-draft.json')
    other = json.loads(json.dumps(first, ensure_ascii=False).replace('西门', '东门'))
    return batch_plan.merge([first, other])


class Submission(Fixture):
    def __init__(self, problem=None):
        super().__init__()
        self.problem = problem
        self.raw = None
        self.attempts = []

    def call(self, role, prompt, data):
        result, receipt = super().call(role, prompt, data)
        if role != 'author':
            return result, receipt
        if 'slots' in data:
            result['draft'] = pair()
            turn = result['draft']['cases'][1]['turns'][0]
            turn.pop('review')
            self.raw = result
            if self.problem:
                turn['tool_policy']['calls'][1]['condition'] = 'unique'
        else:
            self.attempts.append(deepcopy(data))
            row = data['targets'][0]
            # A is allowed to return only the field named in the actual error.
            edit = {k:row[k] for k in ('key','ref','stamp')}
            edit['changes'] = {'tool_policy.calls[1].condition':dict(branch='unique', when='met')}
            result = {'patches':[edit]}
            if self.problem == 'interrupt' and len(self.attempts)==1:
                raise Unavailable('模拟局部重交中断')
            if self.problem == 'foreign':
                edit['key'] = 'Session-001/T01'
            if self.problem == 'whole':
                result = {'draft':pair()}
            if self.problem == 'stale':
                edit['stamp'] = 'stale'
            if self.problem == 'widen':
                edit['changes']['text'] = '请改成给所有提醒改期。'
            if self.problem == 'bad':
                edit['changes']['tool_policy.calls[1].condition']['when'] = 'anything'
        receipt['output'] = digest(result)
        return result, receipt


class LocalAuthorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name, 'local-author')

    def start(self, provider):
        state = job(self.store, '局部交稿', provider, mode='create', purpose='development',
                    turns=2, request='写两个独立提醒管理用例，每题一轮')
        return state['id']

    def test_assemble_missing_review_without_mutating_receipt_or_manual_notes(self):
        provider = Submission()
        state = Engine(self.store,provider).run(self.start(provider))
        self.assertEqual(state['status'], 'passed', state.get('error'))
        plan = state['blueprints'][0]['plan'][1]
        note = state['doc']['cases'][1]['turns'][0]['review']
        self.assertIn(plan['alternative'], note)
        self.assertIn(plan['shortcut'], note)
        self.assertEqual(state['doc']['cases'][0], pair()['cases'][0])
        self.assertNotIn('review', provider.raw['draft']['cases'][1]['turns'][0])
        self.assertEqual(state['blueprints'][0]['receipt'], digest(provider.raw))
        self.assertEqual(len([c for c in provider.calls if c[0]=='author']), 1)

    def test_recover_exact_local_retry_and_keep_other_session_untouched(self):
        provider = Submission('interrupt')
        key = self.start(provider)
        with self.assertRaisesRegex(Unavailable, '模拟局部'):
            Engine(self.store,provider).run(key)
        result = Engine(self.store,provider).run(key)
        self.assertEqual(result['status'], 'passed', result.get('error'))
        self.assertEqual(provider.attempts[0], provider.attempts[1])
        retry = provider.attempts[0]
        self.assertEqual([t['key'] for t in retry['targets']], ['Session-002/T01'])
        self.assertEqual(retry['targets'][0]['fields'], ['tool_policy.calls[1].condition'])
        self.assertNotIn('previous_draft', retry)
        self.assertNotIn('examples', retry)
        self.assertNotIn('西门', str(retry))
        self.assertIn('tool_policy.calls[1].condition', str(retry['rejection']['errors']))
        self.assertEqual(result['doc']['cases'][0], pair()['cases'][0])
        self.assertEqual(result['doc']['cases'][1]['turns'][0]['tool_policy'],
                         pair()['cases'][1]['turns'][0]['tool_policy'])
        self.assertEqual(self.store.audit_calls(key, result['receipt_hashes']), len(self.store.receipts(key)))

    def test_block_wider_malformed_and_unbound_responses(self):
        for issue in ('foreign','whole','stale','widen','bad'):
            with self.subTest(issue=issue):
                provider = Submission(issue)
                state = Engine(self.store,provider).run(self.start(provider))
                self.assertEqual(state['status'], 'author_rejected')
                self.assertFalse(state['doc'])
                self.assertTrue(all(role == 'author' for role,_ in provider.calls))
                self.assertTrue(all('targets' in data for data in provider.attempts))
                self.assertTrue(1 <= len(provider.attempts) <= 2)

    def test_partial_changes_are_bound_to_snapshot_and_entire_target_set(self):
        doc = pair()
        plan = [dict(task='提醒管理',ref=str(n)) for n in (1,2)]
        errors = [f'Session-{n:03}/T01 DIFF-02 定档依据缺失' for n in (1,2)]
        payload = author_retry.prepare({},doc,plan,dict(errors=errors))
        patches = [dict(key=t['key'],ref=t['ref'],stamp=t['stamp'],changes=dict(difficulty='中'))
                   for t in payload['targets']]
        before = deepcopy(doc)
        for edits in [patches[:1],patches+patches[:1],[dict(patches[0],changes=dict(text='另写一题')),patches[1]]]:
            with self.assertRaises(ValueError):
                author_retry.apply(doc,payload,dict(patches=edits))
        changed = author_retry.apply(doc,payload,dict(patches=patches[::-1]))
        self.assertEqual(changed['cases'][0]['turns'][0]['difficulty'],'中')
        self.assertEqual(doc,before)
        with self.assertRaises(ValueError):
            author_retry.apply(changed,payload,dict(patches=patches))
        self.assertIsNone(author_retry.prepare({},doc,plan,dict(errors=['全批配额冲突'])))

    def test_memory_edit_keeps_source_and_sibling_as_read_only_context(self):
        doc = read_json(ROOT/'assets/example.json')
        plan = [dict(task=t['task'],ref=str(i)) for i,t in enumerate(
            t for c in doc['cases'] for t in c['turns'])]
        key = 'Session-005/T01'
        doc['cases'][-1]['turns'][0]['sources']=['Session-002/T01']
        data = author_retry.prepare({},doc,plan,dict(errors=[key+' MEM-01 缺少证据']))
        target = data['targets'][0]
        self.assertEqual(target['key'],key)
        self.assertEqual(set(data['context']['Session-005']['read_only']),
                         {'Session-002/T01','Session-005/T02'})
        self.assertEqual(data['short_term_window'],10)
        self.assertNotIn('speaker',target['fields'])
        self.assertNotIn('task',target['fields'])
        self.assertNotIn('text',target['fields'])

    def test_prior_tool_name_is_context_but_extra_or_unbound_tools_rejected(self):
        plan = [dict(task='提醒管理')] * 2
        doc = pair()
        point = doc['cases'][0]['turns'][0]['points']['tools'][2]
        point[0] = '在 modify_reminder 之后，' + point[0]
        self.assertEqual(production.feedback(doc, plan), [])
        point[0] = 'modify_reminder 再尝试改动。'
        self.assertIn('对应工具名', str(production.feedback(doc, plan)))
        point[0] = '在 adjust_volume 之后，调用 get_reminders 核对。'
        self.assertIn('对应工具名', str(production.feedback(doc, plan)))

    def test_platform_projection_only_once_and_readback_still_checked(self):
        doc = pair()
        with (patch.object(export_platform, 'project', wraps=export_platform.project) as project,
              patch.object(export_platform, '_check_projection', wraps=export_platform._check_projection) as check):
            self.assertFalse(production.feedback(doc, [dict(task='提醒管理')] * 2))
            self.assertEqual(project.call_count, 1)
            import os
            repo=production.Path(os.environ.get('BUMI_PLATFORM_REPO') or production.Path.home()/('.codex/bumi-platform-'+doc['batch']['revision'][:7]))
            self.assertEqual(check.call_count, 2 if (repo/'src/agentDatasetV3.js').exists() else 1)

    def test_full_mixed_quota_selects_bounded_examples_and_tools(self):
        tools = ['get_robot_status','adjust_volume','get_reminder_clock','get_reminders','create_reminder']
        data = dict(request='按分组出题', part=dict(request='提醒管理、日常交流',turns=6,
                    quotas={'scenes':{'行动与办事':1,'闲聊与陪伴':5}}), groups=2,
                    environment={'tools':tools}, examples=[read_json(ROOT/'assets/example.json')],
                    baseline=qa_contract.FACTS, **production.guide())
        author_payload.prepare(data, {'compact_input':True})
        self.assertEqual(set(data['parameter_catalog']), set(tools[2:]))
        self.assertIn('get_reminders', str(data['examples']))
        self.assertIn('context_memory', str(data['examples']))
        self.assertNotIn('modify_reminder', str(data['examples']))
        self.assertNotIn('知识问答', str(data['examples']))
        self.assertEqual(data['environment']['tools'], tools)
        example = data['examples'][1]
        self.assertFalse(production.feedback(example,[dict(task='提醒管理')]))
