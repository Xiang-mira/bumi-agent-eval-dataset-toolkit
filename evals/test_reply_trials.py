"""Offline, controlled trials of individual reply criteria through the dual workflow."""
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'evals')]
from dataset_io import read_json, point
from dual import Engine, adjudicate, deliver, job, receipts_complete
from native_session import Unavailable
from quality_store import Store
from review_queue import mutate
from review_state import digest, flatten
from test_dual import Fixture
import reply_trials
import review_reuse


KEY = 'Session-001/T01'
# The review fixture classifies by wording, independently of the request order.
SAMPLES = {
    '说明西门取件提醒的匹配情况。':
        ['找到了两条西门取件提醒。', '我来处理一下。', '西门取件没有匹配项。', 'pass', '明确给出匹配数量或无匹配结论。'],
    '答有多条时，追问改哪条。':
        ['有两条，你想改哪一条？', '有两条，我替你挑第一条。', '只有一条提醒。', 'skip', '报告多条后才需要追问选择。'],
    '答只有一条时，说明是否已改到四十五分钟后。':
        ['只有一条，改到四十五分钟后了。', '只有一条。', '只查到一条，改期没成功。', 'pass', '仅有一条时应交代改期结果。'],
}


class TrialFixture(Fixture):
    reply_trials = True

    def __init__(self):
        super().__init__()
        self.trial_calls = []
        self.fault = None

    def call(self, role, prompt, data):
        if not prompt.startswith((reply_trials.WRITE, reply_trials.READ)):
            return super().call(role, prompt, data)
        self.trial_calls.append((role, prompt, deepcopy(data)))
        self.calls.append((role, deepcopy(data)))
        output = {}
        for ref, card in data.items():
            sample = SAMPLES[card['criterion']]
            if role == 'author':
                output[ref] = sample.copy()
            else:
                marks = dict(zip(sample[:3], ('pass', 'fail', sample[3])))
                output[ref] = [marks[v] for v in card['answers']]
        if self.fault:
            self.fault(role, prompt, data, output)
        model = self.author if role == 'author' else self.reviewer
        return output, dict(model=model, requested=model, provider='openai', status='completed',
                            input=digest(dict(role=role, instructions=prompt, data=data)), output=digest(output),
                            role=role, thread=uuid4().hex, turn=uuid4().hex, tools=[], environments=[], roots=[],
                            rerouted=False, sandbox=dict(type='readOnly', networkAccess=False))


class ReplyTrials(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = Store(self.path, 'reply-trials')
        self.provider = TrialFixture()
        self.engine = Engine(self.store, self.provider)

    def start(self, create=False):
        args = (dict(mode='create', request='提醒管理', turns=1) if create else
                dict(mode='revise', doc=read_json(ROOT / 'assets/reminder-draft.json')))
        self.key = job(self.store, '试判', self.provider, **args)['id']
        return self.engine.run(self.key)

    def test_new_job_covers_each_point_with_shuffled_blind_answers(self):
        state = self.start(create=True)
        self.assertTrue(state['frozen']['reply_trials'])
        self.assertEqual(state['status'], 'passed', state['issues'])
        self.assertEqual(state['trial_issues'], [])
        row = flatten(state['doc'])[KEY]
        expected = [point(p)['yes'] for p in row['points']['reply']]
        self.assertEqual(len(state['trial_proofs']), len(expected))
        cards = {'author': {}, 'blind': {}}
        for role, _, group in self.provider.trial_calls:
            self.assertEqual(len(group), 1)  # Sibling criteria cannot leak to one another.
            ref, card = next(iter(group.items()))
            self.assertNotIn(ref, cards[role])
            cards[role][ref] = card
        self.assertCountEqual((c['criterion'] for c in cards['author'].values()), expected)
        self.assertEqual(cards['author'].keys(), cards['blind'].keys())
        orders = set()
        for ref, card in cards['author'].items():
            self.assertEqual(card, dict(history=[], user=dict(speaker='A', text=row['text']),
                                        criterion=card['criterion']))
            answers = cards['blind'][ref]['answers']
            self.assertEqual(cards['blind'][ref], dict(card, answers=answers))
            originals = SAMPLES[card['criterion']][:3]
            self.assertCountEqual(answers, originals)
            orders.add(tuple(originals.index(answer) for answer in answers))
        self.assertGreater(len(orders), 1)
        before = len(self.provider.calls)
        self.assertTrue(receipts_complete(self.store, state))
        self.assertEqual(len(self.provider.calls), before)

    def test_history_only_prior_user_turns_in_same_session(self):
        doc = read_json(ROOT / 'assets/example.json')
        turns = flatten(doc)
        history = {}
        expected = {}
        for key, t in turns.items():
            prior = history.setdefault(key.split('/')[0], [])
            user = dict(speaker=t.get('speaker', 'A'), text=t['text'])
            for i, p in enumerate(t['points'].get('reply', []), 1):
                expected[key, i] = dict(history=prior.copy(), user=user, criterion=point(p)['yes'])
            prior.append(user)
        self.assertTrue(any(x['history'] for x in expected.values()))
        for group in reply_trials.groups(doc, 2):
            self.assertLessEqual(len(group), 2)
            self.assertEqual(len({key.split('/')[0] for _, key, _, _ in group}), len(group))
            for _, key, index, card in group:
                self.assertEqual(card, expected.pop((key, index)))
        self.assertFalse(expected)

    def test_source_chains_do_not_share_a_trial_or_dialogue_history(self):
        doc = read_json(ROOT / 'assets/reminder-draft.json')
        for n in (2, 3, 4):
            case = deepcopy(doc['cases'][0])
            case['sample_id'] = f'Session-{n:03}'
            if n < 4:
                case['turns'][0]['sources'] = [f'Session-{n-1:03}/T01']
            doc['cases'].append(case)
        groups = list(reply_trials.groups(doc, 8))
        self.assertEqual(sum(map(len, groups)), 4 * len(SAMPLES))
        self.assertTrue(any(len(group) == 2 for group in groups))
        for group in groups:
            self.assertEqual(sum(not key.startswith('Session-004/') for _,key,_,_ in group), 1)
            self.assertTrue(all(not card['history'] for *_,card in group))

    def test_wrong_mark_requires_review_even_when_open_review_accepts(self):
        def wrong(role, prompt, cards, output):
            if role == 'blind':
                for ref, card in cards.items():
                    if card['criterion'] == next(iter(SAMPLES)):
                        j = card['answers'].index(SAMPLES[card['criterion']][1])
                        output[ref][j] = 'pass'
        self.provider.fault = wrong
        state = self.start(create=True)
        self.assertNotEqual(state['status'], 'passed')
        self.assertEqual(len(state['trial_issues']), 1)
        issue = state['trial_issues'][0]
        self.assertEqual((issue['code'], issue['key'], issue['field']), ('POINT-28', KEY, 'reply.1'))
        self.assertEqual(issue['example'], '我来处理一下。')
        self.assertIn(issue['id'], {i['id'] for i in state['issues']})
        with self.assertRaises(ValueError):
            deliver(self.store, self.key, self.path / 'out', verified=True)
        state['trial_issues'].clear()
        with self.assertRaises(ValueError):
            review_reuse.verify_results(self.store, state)

    def test_duplicate_answer_retries_once_and_replays_corrected_receipt(self):
        def repeat(role, prompt, cards, output):
            if role == 'author' and prompt == reply_trials.WRITE:
                for v in output.values():
                    v[1] = v[0].rstrip('。') + '！'
        self.provider.fault = repeat
        state = self.start()
        self.assertEqual(state['status'], 'passed', state['issues'])
        retries = [p for role, p, _ in self.provider.trial_calls if p.endswith(reply_trials.RETRY)]
        self.assertEqual(len(retries), len(SAMPLES))
        self.assertTrue(receipts_complete(self.store, state))

    def test_failed_trial_is_a_missing_result_and_cannot_leak_labels(self):
        def bad(role, prompt, cards, output):
            for ref, card in cards.items():
                if role == 'author' and card['criterion'] == next(iter(SAMPLES)):
                    output[ref][0] = '正例：' + output[ref][0]
        self.provider.fault = bad
        state = self.start(create=True)
        self.assertEqual(state['status'], 'reviewed')
        issue, = state['trial_issues']
        self.assertEqual((issue['category'], issue['decision'], issue['field']), ('missing', 'human', 'reply.1'))
        self.assertEqual(state['issues'], [issue])
        self.assertEqual(len(self.provider.trial_calls), 6)
        self.assertFalse(any(role=='blind' and next(iter(cards.values()))['criterion']==next(iter(SAMPLES))
                             for role, _, cards in self.provider.trial_calls))
        self.assertTrue(receipts_complete(self.store, state))
        self.engine.run(self.key)
        self.assertEqual(len(self.provider.trial_calls), 6)
        with self.assertRaises(ValueError):
            deliver(self.store, self.key, self.path / 'out', verified=True)
        proof = next(p for p in state['trial_proofs'].values() if 'author_retry' in p)
        proof.pop('author_retry')
        self.assertFalse(receipts_complete(self.store, state))

    def test_recheck_after_ruling_fails_closed_on_old_proofs(self):
        def bad(role, prompt, cards, output):
            if role == 'blind' and next(iter(cards.values()))['criterion'] == next(iter(SAMPLES)):
                output.clear()
        self.provider.fault = bad
        state = self.start(create=True)
        self.assertEqual(state['trial_issues'][0]['category'], 'missing')
        self.assertEqual(sum(p.endswith(reply_trials.RETRY) for _,p,_ in self.provider.trial_calls), 1)
        adjudicate(self.store,self.key,state['version'],KEY,'author','核对西门提醒条数，保留当前匹配判据。')
        self.provider.fault = None
        self.provider.trial_calls.clear()
        current = self.engine.run(self.key)
        self.assertEqual(current['status'], 'passed', current['issues'])
        self.assertEqual([role for role,_,_ in self.provider.trial_calls], ['author', 'blind'])
        for role,_,cards in self.provider.trial_calls:
            card, = cards.values()
            self.assertEqual(card['criterion'], next(iter(SAMPLES)))
            self.assertEqual(set(card) - {'answers'}, {'criterion','user','history'})
        self.assertTrue(receipts_complete(self.store, current))
        current.update(trial_proofs=state['trial_proofs'], trial_issues=state['trial_issues'])
        self.assertFalse(receipts_complete(self.store, current))

    def test_retry_retains_good_rows_across_a_transport_pause(self):
        doc = read_json(ROOT / 'assets/reminder-draft.json')
        doc['cases'].append(dict(deepcopy(doc['cases'][0]), sample_id='Session-002'))
        state = job(self.store,'试判',self.provider,doc=doc)
        key = state['id']
        def bad(role, prompt, cards, output):
            if role == 'blind' and next(iter(cards.values()))['criterion'] == next(iter(SAMPLES)):
                if prompt.endswith(reply_trials.RETRY):
                    raise Unavailable('模拟传输中断')
                output.pop(next(iter(output)))
        self.provider.fault = bad
        with self.assertRaises(Unavailable):
            self.engine.run(key)
        self.assertEqual(self.store.get(key)['status'], 'paused')
        self.provider.fault = None
        current = self.engine.run(key)
        self.assertEqual(current['trial_issues'], [])
        self.assertTrue(receipts_complete(self.store, current))
        calls = [(role,len(cards)) for role,_,cards in self.provider.trial_calls
                 if next(iter(cards.values()))['criterion']==next(iter(SAMPLES))]
        self.assertEqual(calls, [('author',2), ('blind',2), ('blind',1), ('blind',1)])

    def test_copying_one_trial_set_across_criteria_is_a_dispute(self):
        first, _, last = SAMPLES
        with patch.dict(SAMPLES, {last: SAMPLES[first].copy()}):
            state = self.start()
        self.assertNotEqual(state['status'], 'passed')
        self.assertEqual([(i['code'], i['field']) for i in state['trial_issues']], [('POINT-28', 'reply.3')])
        self.assertIn('复用', state['trial_issues'][0]['reason'])
        self.assertTrue(receipts_complete(self.store, state))

    def test_no_unconditional_skip_or_missing_card(self):
        data = {'r': dict(criterion='说明西门取件提醒的匹配情况。')}
        for out in ({}, {'other': ['pass'] * 3}, {'r': ['pass', 'fail']},
                    {'r': ['pass', 'fail', 'skip']}, {'r': ['pass', 'fail', 'unknown']}):
            with self.subTest(out=out), self.assertRaises(ValueError):
                reply_trials._validate(data, out, False)

    def test_hour_or_duration_does_not_make_a_criterion_conditional(self):
        for author in (True, False):
            row = list(SAMPLES.values())[1] if author else ['pass','fail','skip']
            for criterion in ('报出当前小时，分钟另计。', '报出剩余用时，精确到秒。', '当地小时，按二十四小时制。'):
                with self.subTest(author=author,criterion=criterion), self.assertRaises(ValueError):
                    reply_trials._validate({'r':dict(criterion=criterion)}, {'r':row}, author)
            for criterion in ('答有多条时，追问改哪条。', '若用户提到小时，说明取整方式。'):
                reply_trials._validate({'r':dict(criterion=criterion)}, {'r':row}, author)

    def test_user_quoted_term_is_not_a_hidden_source(self):
        card = dict(user=dict(text='“工具失败”是什么意思？'),criterion='解释“工具失败”的意思。')
        row = ['工具操作没成功。','已经成功了。','操作没有执行成功。','pass','解释“工具失败”的含义即可。']
        reply_trials._validate({'r':card}, {'r':row}, True)
        row[-1] = '要根据后台日志核对实际状态。'
        with self.assertRaises(ValueError):
            reply_trials._validate({'r':card}, {'r':row}, True)

    def test_recheck_only_refreshes_changed_criterion_and_rejects_old_proof(self):
        state = self.start(create=True)
        row = deepcopy(flatten(state['doc'])[KEY])
        row['points']['reply'][0]['no'] = '漏报西门取件提醒的匹配情况。'
        mutate(self.store, self.key, state['version'], 'edit', key=KEY, turn=row,
               reason='负项明确西门取件提醒的核对对象。')
        self.provider.trial_calls.clear()
        updated = self.engine.run(self.key)
        self.assertEqual(updated['status'], 'passed', updated['issues'])
        self.assertEqual([r for r, _, _ in self.provider.trial_calls], ['author', 'blind'])
        self.assertEqual(len(set(state['trial_proofs']) & set(updated['trial_proofs'])), len(SAMPLES) - 1)
        self.assertTrue(receipts_complete(self.store, updated))
        updated['trial_proofs'] = state['trial_proofs']
        self.assertFalse(receipts_complete(self.store, updated))

    def test_multiple_sessions_pack_together_and_only_changed_group_is_refreshed(self):
        doc = read_json(ROOT / 'assets/reminder-draft.json')
        doc['cases'] = [dict(deepcopy(doc['cases'][0]),sample_id=f'Session-{i:03}') for i in range(1,31)]
        state = job(self.store,'模拟三十轮',self.provider,doc=doc,purpose='demo',limit=10)
        for cycle, calls in enumerate([18,0,2]):
            state['cycle'] = cycle
            if cycle==2:
                flatten(state['doc'])[KEY]['points']['reply'][0]['no'] = '遗漏数量。'
            self.provider.trial_calls.clear()
            self.assertEqual(reply_trials.evaluate(state,self.store,self.engine), [])
            self.assertEqual(reply_trials.evaluate(state,self.store), [])
            self.assertEqual(len(self.provider.trial_calls), calls)
            self.assertTrue(all(len(cards)==10 for _,_,cards in self.provider.trial_calls))

    def test_disabling_reuse_binds_every_receipt_to_its_cycle(self):
        doc = read_json(ROOT / 'assets/reminder-draft.json')
        with patch.dict('os.environ', BUMI_INCREMENTAL='0'):
            state = job(self.store,'全量复检',self.provider,doc=doc,purpose='demo')
        reply_trials.evaluate(state,self.store,self.engine)
        old = state['trial_proofs']
        state['cycle'] += 1
        reply_trials.evaluate(state,self.store,self.engine)
        self.assertEqual(len(self.provider.trial_calls), 4 * len(SAMPLES))
        self.assertEqual(reply_trials.evaluate(state,self.store), [])
        state['trial_proofs'] = dict(zip(state['trial_proofs'],old.values()))
        with self.assertRaises(ValueError):
            reply_trials.evaluate(state,self.store)

    def test_removed_swapped_or_altered_trial_receipts_do_not_replay(self):
        state = self.start()
        self.assertTrue(receipts_complete(self.store, state))
        lost = deepcopy(state)
        lost['trial_proofs'].popitem()
        self.assertFalse(receipts_complete(self.store, lost))
        swapped = deepcopy(state)
        a, b, *_ = swapped['trial_proofs'].values()
        a['blind'], b['blind'] = b['blind'], a['blind']
        self.assertFalse(receipts_complete(self.store, swapped))
        call = next(iter(state['trial_proofs'].values()))['blind']
        with self.store.connect() as db:
            db.execute("UPDATE calls SET result='{}' WHERE job=? AND key=?", (self.key, call))
        self.assertFalse(receipts_complete(self.store, state))
        with self.assertRaises(ValueError):
            deliver(self.store, self.key, self.path / 'out', verified=True)
