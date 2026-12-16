"""Author-only payload selection and projection. No model calls."""
from copy import deepcopy
import json
import tempfile
import unittest

from test_dual import Fixture, Engine, Store, job, read_json, digest, ROOT
import author_payload
import production
import qa_contract
from dataset_io import make_grid
from export_platform import project, _check_projection
from evidence import blind_groups


def payload(request, quotas=None, **extra):
    return dict(request='根据分组建题', part=dict(request=request, turns=5, quotas=quotas),
                groups=1, examples=[read_json(ROOT/'assets/example.json')],
                baseline=qa_contract.FACTS, **production.guide(), **extra)


def compact(data):
    author_payload.prepare(data, {'compact_input': True})
    return data


def size(data):
    return len(json.dumps(data, ensure_ascii=False, separators=(',', ':')))


class AuthorPayload(unittest.TestCase):
    def test_input_selection_does_not_mutate_shared_data_or_grants(self):
        env = {'tools': ['get_robot_status', 'adjust_volume', 'get_reminder_clock', 'get_reminders']}
        raw = payload('知识问答。只用题内资料。', environment=env)
        original = deepcopy(raw)
        data = compact(dict(raw))
        self.assertEqual(raw, original)
        self.assertEqual(data['environment'], env)
        self.assertEqual(data['part'], original['part'])
        self.assertEqual(data['parameter_catalog'], {})
        self.assertEqual(data['baseline'], {})
        self.assertEqual(len(data['examples'][0]['cases']), 1)
        self.assertLess(size(data), size(original))
        self.assertEqual(data, compact(deepcopy(raw)))
        self.assertIn('get_reminders', production.guide()['parameter_catalog'])

    def test_missing_scope_mixed_groups_or_unverifiable_dependency_keep_full_material(self):
        broken = payload('记忆检索')
        broken['examples'][0]['cases'][-1]['turns'][0]['sources'] = ['Session-999/T01']
        first = payload('日常交流')
        first['groups'] = 2
        for raw in [broken, first, payload('自由命题'), payload('知识问答与提醒管理'),
                    payload('知识问答，另外查一下电量'),
                    payload('保持原先的配额', {'tasks': {'日常交流': 2}}),
                    payload('知识问答。batch.tools=["web_search"]', environment={'tools': []}),
                    payload('设备管理。batch.tools=[不明确]')]:
            with self.subTest(part=raw['part']['request']):
                self.assertEqual(compact(deepcopy(raw)), raw)

    def test_memory_sources_follow_selected_cases_in_order(self):
        data = compact(payload('仅按配额', {'tasks': {'记忆检索': 5}}))
        example = data['examples'][0]
        self.assertEqual(example['batch']['sessions'], 2)
        self.assertEqual(example['batch']['turns'], 3)
        self.assertNotIn('quotas', example['batch'])
        self.assertEqual(example['cases'][0]['turns'][0]['task'], '日常交流')
        self.assertEqual([t['sources'] for t in example['cases'][1]['turns']],
                         [['Session-001/T01'], ['Session-002/T01']])
        _check_projection(example, *project(example))

    def test_tool_evidence_and_reminder_dependency_chain(self):
        device = payload('设备管理。同序 tools=["get_robot_status","adjust_volume","get_reminder_clock"]')
        device['groups'] = 7
        data = compact(device)
        self.assertEqual(set(data['parameter_catalog']), {'get_robot_status', 'get_reminder_clock', 'adjust_volume'})
        example = data['examples'][0]
        _check_projection(example, *project(example))
        calls = example['cases'][0]['turns'][1]['tool_score_groups']
        self.assertEqual([item['source']['row'] for item in calls], [3, 3])
        reminder = compact(payload('提醒管理。先查原编号、改期、再复核。'))
        turn = reminder['examples'][0]['cases'][0]['turns'][0]
        self.assertEqual([c['name'] for c in turn['tool_policy']['calls']],
                         ['get_reminders','modify_reminder','get_reminders'])
        self.assertTrue({'get_reminders','modify_reminder'} <= reminder['parameter_catalog'].keys())
        self.assertNotIn('adjust_volume', reminder['parameter_catalog'])

    def test_named_quota_and_external_constraints_survive_projection(self):
        data = payload('只出日常交流', {'tools': {'get_robot_status': [1, 3]}},
                       deployment={'tools': {'render_output': {'permission': '仅允许无灯效播报'}}})
        old = deepcopy(data['deployment'])
        compact(data)
        self.assertIn('get_robot_status', data['parameter_catalog'])
        self.assertIn('render_output', data['parameter_catalog'])
        self.assertEqual(data['deployment'], old)
        self.assertEqual(data['part']['quotas'], {'tools': {'get_robot_status': [1, 3]}})

    def test_bad_revision_requires_draft_only_retry_without_losing_compact_contract(self):
        class RetryFixture(Fixture):
            def call(self, role, prompt, data):
                result, receipt = super().call(role, prompt, data)
                if role == 'author':
                    self.prompts.append(prompt)
                    if len(self.prompts) == 1:
                        result['draft']['batch']['revision'] = 'bad-version'
                        receipt['output'] = digest(result)
                return result, receipt

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp, 'compact-retry')
            provider = RetryFixture()
            provider.prompts = []
            state = job(store, '离线', provider, mode='create', turns=1, request='提醒管理。改期并回读。',
                        purpose='development')
            state['frozen'].update(compact_input=True, compact_output=True)
            Engine(store, provider).create(state)
            self.assertEqual(len(provider.prompts), 2)
            for prompt in provider.prompts:
                self.assertIn(author_payload.output_hint(state['frozen']), prompt)
            first, second = [c[1] for c in provider.calls if c[0] == 'author']
            self.assertEqual(first['parameter_catalog'], second['parameter_catalog'])
            self.assertNotIn('adjust_volume', second['parameter_catalog'])
            self.assertEqual(second['blueprint'], state['blueprints'][0]['plan'])
            self.assertNotIn('slots', second)
            self.assertIn('MAP-01', str(second['rejection']['errors']))
            self.assertEqual(state['doc']['batch']['revision'], '51139b7')

    def test_switches_independent_and_omissions_preserve_assembled_draft(self):
        full = payload('日常交流')
        prior = deepcopy(full)
        author_payload.prepare(full, {'compact_output': True})
        self.assertEqual(full, prior)
        self.assertEqual(author_payload.output_hint({'compact_input': True}), '')
        self.assertTrue(author_payload.output_hint({'compact_output': True}))

        class CompactFixture(Fixture):
            def call(self, role, prompt, data):
                result, receipt = super().call(role, prompt, data)
                if role == 'author':
                    draft = result['draft']
                    for field in ('sessions','turns','schema','revision'):
                        draft['batch'].pop(field)
                    for group in draft['cases'][0]['turns'][0]['tool_score_groups']:
                        group['source'].pop('row')
                    self.raw = draft
                    receipt['output'] = digest(result)
                return result, receipt

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp, 'compact')
            provider = CompactFixture()
            quotas = {'tasks': {'提醒管理': 1}}
            state = job(store, '离线', provider, mode='create', turns=1, request='提醒管理。改期并回读。',
                        quotas=quotas, purpose='development')
            state['frozen'].update(compact_input=True, compact_output=True)
            Engine(store, provider).create(state)
            expected = read_json(ROOT/'assets/reminder-draft.json')
            self.assertLess(size(provider.raw), size(expected))
            expected['batch']['quotas'] = quotas
            self.assertEqual(state['doc'], expected)
            self.assertEqual(make_grid(state['doc']), make_grid(expected))
            self.assertEqual(project(state['doc']), project(expected))
            self.assertEqual(list(blind_groups(state['doc'])), list(blind_groups(expected)))
