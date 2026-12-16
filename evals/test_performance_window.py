"""Offline admission, timing and first-preview tests with an isolated project."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import native_session as native
import performance as perf
from quality_store import Store


class PerformanceWindow(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Store(tmp, 'window_test')
        self.job = 'perf-test'

    def begin(self, total=3, author=None, adaptive=False):
        frozen = dict(workers=total, author_workers=author or total, review_workers=total,
                      adaptive=adaptive)
        self.state = dict(id=self.job, name='离线计时', mode='create', cycle=0,
                          frozen=frozen, status='pending')
        self.store.save(self.state, '建立批次')
        self.window = perf.Window(self.store, self.state)

    def request(self, role, key, cached=False):
        return self.window.request(self.state, role, key, dict(data={'input': 'private'}), cached)

    def run_one(self, role, key, cached=False):
        with self.request(role, key, cached):
            if not cached:
                native._emit('request_sent')
                native._emit('response_end')

    def stats(self):
        return perf.summary(self.store, self.job)

    def wait_for_queue(self, active, queued):
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            stats = self.stats()
            if (stats['active'], stats['queued']) == (active, queued):
                return
            time.sleep(.01)
        self.fail(f'Expected {active} active, {queued} queued. Actual {self.stats()}')

    def test_settings_clamp_each_role_and_reject_silent_fallback(self):
        provider = native.Native('a', 'b', 600)
        env = dict(BUMI_AUTHOR_WORKERS='8', BUMI_REVIEW_WORKERS='2', BUMI_ADAPTIVE='1')
        with patch.dict(os.environ, env):
            for width in (3, 4, 6, 8):
                os.environ['BUMI_WORKERS'] = str(width)
                settings = perf.settings(provider)
                self.assertEqual((settings['workers'], settings['author_workers'],
                                  settings['review_workers']), (width, width, 2))
                self.assertTrue(settings['adaptive'])
                self.assertEqual(settings['timeout'], 600)
            os.environ['BUMI_WORKERS'] = '9'
            with self.assertRaises(ValueError):
                perf.settings(provider)
            self.assertEqual(perf.settings(object())['workers'], 1)

    def test_author_and_repair_share_role_limit_and_review_uses_spare_slot(self):
        self.begin(total=2, author=1)
        with ThreadPoolExecutor(max_workers=3) as pool:
            with self.request('author', 'a'):
                repair = pool.submit(self.run_one, 'repair', 'fix')
                self.wait_for_queue(1, 1)
                with self.request('blind', 'b'):
                    review = pool.submit(self.run_one, 'review', 'r')
                    self.wait_for_queue(2, 2)
                    pool.submit(self.run_one, 'blind', 'hit', True).result(timeout=5)
                    self.assertFalse(repair.done() or review.done())
                    self.wait_for_queue(2, 2)
                review.result(timeout=5)
                self.assertFalse(repair.done())
            repair.result(timeout=5)
        stats = self.stats()
        self.assertEqual((stats['calls'], stats['cache_hits'], stats['peak']), (4, 1, 2))
        self.assertEqual((stats['active'], stats['queued']), (0, 0))

    def test_restart_before_pause_checkpoint_preserves_limit(self):
        self.begin(total=6,adaptive=True)
        with self.request('author','initial'):
            native._emit('native_retry',code='rate_limit',limited=True)
        for status in ('pending','repair','paused'):
            self.window=perf.Window(self.store,dict(self.state,status=status))
            self.assertEqual(self.window.effective,2)
            self.assertTrue(self.window.limited)
            for number in range(3):
                self.run_one('author',status+str(number))
            self.assertEqual(self.window.effective,2)

    def test_limit_only_reduces_new_admissions_and_survives_resume(self):
        self.begin(total=3)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.request('author', 'a'):
                with self.request('blind', 'b'):
                    with self.request('review', 'r'):
                        native._emit('native_retry', code='rate_limit', limited=True)
                        pending = pool.submit(self.run_one, 'author', 'next')
                        self.wait_for_queue(3, 1)
                    self.wait_for_queue(2, 1)
                    self.assertFalse(pending.done())
                pending.result(timeout=5)
        resumed = perf.Window(self.store, dict(self.state, status='paused'))
        self.assertEqual(resumed.effective, 2)
        self.assertTrue(resumed.limited)
        stats = self.stats()
        self.assertEqual((stats['peak'], stats['limited'], stats['retries']), (3, 1, 1))
        self.assertEqual(stats['calls'], 4)

    def test_adaptive_growth_stops_on_structured_limit_only(self):
        self.begin(total=6, adaptive=True)
        self.assertEqual(self.stats()['effective'], 3)
        for i in range(3):
            self.run_one('blind', str(i))
        self.assertEqual(self.stats()['effective'], 4)
        with self.request('author', 'retry'):
            native._emit('native_retry', code='unknown', limited=False)
            self.assertEqual(self.stats()['effective'], 4)
            native._emit('native_retry', code='rate_limit', limited=True)
        for i in range(5):
            self.run_one('review', 'after'+str(i))
        self.assertEqual(self.stats()['effective'], 3)

    def test_native_failure_drains_waiters_without_issuing_new_calls(self):
        self.begin(total=1)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.assertRaises(native.Unavailable), self.request('author', 'first'):
                waiting = pool.submit(self.run_one, 'review', 'waiting')
                self.wait_for_queue(1, 1)
                native._emit('native_error', code='timeout', limited=False)
                raise native.Unavailable('timeout')
            with self.assertRaises(native.Unavailable):
                waiting.result(timeout=5)
        stats = self.stats()
        self.assertEqual((stats['active'], stats['queued'], stats['calls'], stats['limited']),
                         (0, 0, 1, 0))
        self.assertFalse(stats['ready'])

    def test_queue_clock_missing_deltas_and_retry_duration(self):
        self.begin()

        def task():
            with self.request('author', 'a') as times:
                for at, name in [(11, 'process_start'), (13, 'request_sent'), (15, 'native_retry'),
                                 (16, 'first_text'), (28, 'response_end')]:
                    clock.monotonic.return_value = at
                    native._emit(name, extra='private')
                times.update(received=29, output_chars=80)
                clock.monotonic.return_value = 30

        with patch.object(perf, 'time') as clock:
            clock.time.side_effect = time.time
            clock.monotonic.return_value = 10
            perf.scheduled(1, 'group1', task)
        self.run_one('blind', 'b')
        self.run_one('blind', 'cached', True)
        events = perf.records(self.store, self.job)
        self.assertNotIn('private', str(events))
        first, second, hit = [e for e in events if e['kind'] == 'request']
        self.assertEqual(first['group'], 'group1')
        self.assertIsNone(second['group'])
        for key, value in dict(queue_s=9, init_s=2, first_text_s=3, generation_s=12,
                               response_s=15, validation_s=1, total_s=29, output_chars=80).items():
            self.assertEqual(first[key], value, key)
        self.assertEqual(first['retries'], [dict(code='unknown', after_s=2)])
        self.assertIsNone(first['retry_s'])
        self.assertIsNone(second['first_text_s'])
        self.assertIsNone(second['generation_s'])
        self.assertIsNotNone(second['response_s'])
        self.assertFalse(hit['issued'])
        self.assertIsNone(hit['queue_s'])
        self.assertIsNone(hit['response_s'])

    def reviewed(self):
        keys = ['Session-001/T01', 'Session-001/T02', 'Session-001/T03']
        self.state.update(doc=dict(cases=[dict(sample_id='Session-001', turns=[{}, {}, {}])]),
                          target=3, seals=dict.fromkeys(keys), review=dict.fromkeys(keys),
                          status='preview', eligible=keys[:2], candidates=dict.fromkeys(keys[:2]),
                          issues=[dict(key=keys[2], decision='human')])
        return keys

    def test_preview_is_not_enough_if_automatic_repair_or_coverage_missing(self):
        self.begin()
        a, b, c = self.reviewed()
        result = perf.first_result(self.state)
        self.assertTrue(result['ready'])
        self.assertEqual((result['eligible'], result['previewed'], result['human']), (2, 2, 1))
        for change in [dict(candidates={a: {}, c: {}}), dict(seals={a: {}, b: {}}),
                       dict(review={a: {}, b: {}, 'other': {}}), dict(status='author_rejected'),
                       dict(status='waiting', candidates={}, issues=[dict(key=b, decision='human')])]:
            with self.subTest(change=change):
                self.assertFalse(perf.first_result(dict(self.state, **change))['ready'])
        blocked=perf.first_result(dict(self.state,status='waiting',candidates={},
            issues=[dict(key=k,decision='human') for k in (a,b,c)]))
        self.assertFalse(blocked['ready'])
        self.assertEqual((blocked['human'],blocked['original_human'],blocked['missing_previews']),(3,1,2))
        manual = dict(self.state, status='waiting', eligible=[], candidates={})
        self.assertTrue(perf.first_result(manual)['ready'])
        self.assertFalse(perf.first_result(dict(manual, error='failed'))['ready'])
        self.assertTrue(perf.first_result(dict(manual, status='passed', issues=[]))['ready'])

    def test_first_preview_uses_original_start_and_has_inclusive_deadline(self):
        self.begin()
        self.reviewed()
        with self.store.connect() as db:
            start = db.execute('SELECT MIN(at) FROM events WHERE job=?', (self.job,)).fetchone()[0]
        with patch.object(perf, 'time') as clock, patch.object(self.store, 'audit_calls') as audit:
            clock.time.return_value = start+75
            perf.milestone(self.store, dict(self.state, sample_probe=True), 'probe')
            perf.milestone(self.store, self.state, 'draft')
            perf.Window(self.store, dict(self.state, status='paused'))
            clock.time.return_value = start+1200
            perf.finish(self.store, self.state)
            clock.time.return_value = start+1800
            perf.milestone(self.store, dict(self.state, cycle=1), 'recheck')
            perf.finish(self.store, dict(self.state, cycle=1, status='passed'))
            audit.assert_called_once()
            stats = self.stats()
            self.assertTrue(stats['within_20m'])
            self.assertEqual(stats['elapsed_s'], 1200)
            self.assertEqual(stats['milestones'], {'draft': 75})
            self.job = 'late-preview'
            clock.time.return_value = time.time()
            self.begin()
            self.reviewed()
            with self.store.connect() as db:
                start = db.execute('SELECT MIN(at) FROM events WHERE job=?', (self.job,)).fetchone()[0]
            clock.time.return_value = start+1201
            perf.finish(self.store, self.state)
            late = self.stats()
            self.assertTrue(late['ready'])
            self.assertFalse(late['within_20m'])


if __name__ == '__main__':
    unittest.main()
