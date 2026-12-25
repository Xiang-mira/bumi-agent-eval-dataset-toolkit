"""Offline checks for overlapping returns, deterministic merge order and durable retries."""
from collections import Counter
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_dual import Engine, Fixture, Native, Store, Unavailable, digest, job
import performance
import production


class Overlap(Fixture):
    def __init__(self, interrupt=False):
        super().__init__()
        self.interrupt = interrupt
        self.second_started = threading.Event()
        self.fifth_saved = threading.Event()
        self.fifth_output = None
        self.locked = {}

    def call(self, role, prompt, data):
        if role != 'author':
            return super().call(role, prompt, data)
        group = data['group']
        joint = 'slots' in data
        if group == 5 and joint and not self.second_started.wait(12):
            raise AssertionError('第 2 组重交未启动')
        if group == 2 and not joint:
            self.second_started.set()
            if not self.fifth_saved.wait(12):
                raise AssertionError('第 5 组重交被第 2 组阻塞')
            if self.interrupt:
                self.interrupt = False
                raise Unavailable('模拟第 2 组重交中断')
        result, receipt = super().call(role, prompt, data)
        turn = result['draft']['cases'][0]['turns'][0]
        turn['text'] = f'第{group}次咨询，' + turn['text']
        if joint:
            self.locked[group] = result['blueprint']
            if group in (2, 5):
                result.pop('draft')
        receipt['output'] = digest(result)
        if group == 5 and not joint:
            self.fifth_output = receipt['output']
        return result, receipt


class GroupResubmissionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(Native,'reply_trials',False))  # Only group submissions are simulated.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name, 'resubmit')
        settings = patch.dict(os.environ, BUMI_WORKERS='5', BUMI_AUTHOR_WORKERS='4',
                              BUMI_REVIEW_WORKERS='2', BUMI_ADAPTIVE='0')
        settings.start()
        self.addCleanup(settings.stop)

    def overlap(self, interrupt, fake=None):
        fake = fake or Overlap(interrupt)
        native = Native(fake.author, fake.reviewer)
        remember = self.store.remember

        def persist(k, key, result, receipt):
            remember(k, key, result, receipt)
            if receipt['output'] == fake.fifth_output:
                fake.fifth_saved.set()

        with patch.object(native, 'call', fake.call), patch.object(self.store, 'remember', persist):
            key = job(self.store, '五组重交', native, request='提醒管理', mode='create',
                      purpose='development', turns=5, limit=1)['id']
            if interrupt:
                with self.assertRaisesRegex(Unavailable, '第 2 组重交中断'):
                    Engine(self.store, native).run(key)
                self.assertEqual(self.store.get(key)['status'], 'paused')
                self.assertIn(fake.fifth_output, [r['output'] for r in self.store.receipts(key)])
            result = Engine(self.store, native).run(key)
        self.assertEqual(result['status'], 'passed', result.get('issues'))
        authors = [data for role, data in fake.calls if role == 'author']
        self.assertEqual(Counter(x['group'] for x in authors), {1:1, 2:2, 3:1, 4:1, 5:2})
        for data in authors:
            if 'rejection' in data:
                self.assertNotIn('slots', data)
                self.assertEqual(data['blueprint'], fake.locked[data['group']])
        self.assertCountEqual([(r['group'], r['attempt']) for r in result['author_returns']],
                              [(2, 1), (5, 1)])
        self.assertEqual([b['plan'] for b in result['blueprints']], [fake.locked[i] for i in range(1, 6)])
        for i, case in enumerate(result['doc']['cases'], 1):
            self.assertEqual(case['sample_id'], f'Session-{i:03d}')
            self.assertTrue(case['turns'][0]['text'].startswith(f'第{i}次咨询'))
        self.assertEqual(self.store.audit_calls(key, result['receipt_hashes']), len(fake.calls))
        retries = performance.summary(self.store, key)['resubmissions']
        self.assertCountEqual([(r['group'], r['attempt']) for r in retries], [(2, 2), (5, 2)])
        events = performance.records(self.store, key)
        starts = {e['id']: e['at'] for e in events if e['kind'] == 'start'}
        for retry in retries:
            attempts = [e for e in events if e['kind'] == 'request' and e['issued']
                        and e['role'] == 'author' and e['group'] == retry['group']]
            self.assertEqual([e['attempt'] for e in attempts[:2]], [1, 2])
            gap = starts[attempts[1]['id']] - attempts[0]['at']
            self.assertEqual(retry['gap_s'], round(max(0, gap), 4))

    def test_later_group_can_resubmit_before_earlier_retry_finishes(self):
        self.overlap(False)

    def test_interrupted_retry_reuses_later_group_receipt(self):
        self.overlap(True)

    def test_local_preflight_does_not_hold_the_only_author_slot(self):
        rendezvous = threading.Barrier(2, timeout=12)
        feedback = production.feedback

        class ThreeGroups(Fixture):
            def call(self, role, prompt, data):
                if role == 'author' and data['group'] == 3:
                    rendezvous.wait()
                result, receipt = super().call(role, prompt, data)
                if role == 'author':
                    turn = result['draft']['cases'][0]['turns'][0]
                    turn['text'] = f"第{data['group']}次咨询，" + turn['text']
                    receipt['output'] = digest(result)
                return result, receipt

        def preflight(doc, blueprint, *args, **kwargs):
            if len(blueprint) == 1 and doc['cases'][0]['turns'][0]['text'].startswith('第2次咨询'):
                rendezvous.wait()
            return feedback(doc, blueprint, *args, **kwargs)

        fake = ThreeGroups()
        native = Native(fake.author, fake.reviewer)
        with (patch.dict(os.environ, BUMI_WORKERS='2', BUMI_AUTHOR_WORKERS='1'),
              patch.object(native, 'call', fake.call), patch.object(production, 'feedback', preflight)):
            key = job(self.store, '本地预检让出请求名额', native, request='提醒管理', mode='create',
                      purpose='development', turns=3, limit=1)['id']
            state = Engine(self.store, native).run(key)
        self.assertEqual(state['status'], 'passed')
        self.assertEqual(state['frozen']['author_workers'], 1)
        self.assertLessEqual(performance.summary(self.store, key)['peak'], 2)
        self.assertEqual([d['group'] for role, d in fake.calls if role == 'author'], [1, 2, 3])

    def test_resuming_with_reordered_diagnostics_preserves_the_first_retry_payload(self):
        errors = ['遗漏工具授权依据', '回复分支缺失']
        checks = Counter()
        feedback = production.feedback
        retry_messages = {2: [], 5: []}

        class Reordered(Overlap):
            def call(self, role, prompt, data):
                if role == 'author' and 'rejection' in data:
                    retry_messages[data['group']].append(list(data['rejection']['errors']))
                return super().call(role, prompt, data)

        fake = Reordered(interrupt=True)

        def preflight(doc, blueprint, *args, **kwargs):
            if doc is not None:
                return feedback(doc, blueprint, *args, **kwargs)
            # Group 5 can complete independently. Only the interrupted group
            # needs to reconstruct its diagnostics on resume.
            group = next(i for i in (2, 5) if fake.locked.get(i) == blueprint)
            checks[group] += 1
            return list(errors) if fake.interrupt else list(reversed(errors))

        with patch.object(production, 'feedback', preflight):
            self.overlap(True, fake)
        self.assertEqual(checks, {2: 2, 5: 1})
        self.assertEqual(retry_messages, {2: [errors, errors], 5: [errors]})

    def test_later_group_stops_on_repeat_or_third_rejection(self):
        class Invalid(Fixture):
            def call(self, role, prompt, data):
                result, receipt = super().call(role, prompt, data)
                if role == 'author' and data['group'] == 2:
                    if 'slots' in data:
                        self.locked = result['blueprint']
                    attempt = data.get('rejection', {}).get('attempt', 0) + 1
                    result['draft']['unexpected'] = 1 if repeat else attempt
                    receipt['output'] = digest(result)
                return result, receipt

        for repeat, count in [(True, 2), (False, 3)]:
            with self.subTest(repeat=repeat):
                fake = Invalid()
                native = Native(fake.author, fake.reviewer)
                with patch.object(native, 'call', fake.call):
                    key = job(self.store, '重交次数', native, request='提醒管理', mode='create',
                              purpose='development', turns=2, limit=1)['id']
                    state = Engine(self.store, native).run(key)
                self.assertEqual(state['status'], 'author_rejected')
                self.assertFalse(state['doc'])
                self.assertEqual([(n['group'], n['attempt']) for n in state['author_returns']],
                                 [(2, n) for n in range(1, count + 1)])
                attempts = [d for r, d in fake.calls if r == 'author' and d['group'] == 2]
                self.assertEqual(len(attempts), count)
                self.assertIn('slots', attempts[0])
                for retry in attempts[1:]:
                    self.assertNotIn('slots', retry)
                    self.assertEqual(retry['blueprint'], fake.locked)
