"""First delivery timing, checked numbering and opt-in proposal attribution."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import benchmark_50
from test_review_queue import FirstGroup, FIRST, SECOND
import batch_plan
import dual
import performance
import review_queue


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.store = dual.Store(self.out, 'delivery')

    def batch(self):
        p = FirstGroup()
        p.interrupted = True
        k = dual.job(self.store, '分组', p, request='提醒管理', mode='create', turns=2, limit=1)['id']
        return p, dual.Engine(self.store, p).run(k)

    def test_first_group_problem_is_retained_without_second_review(self):
        p, s = self.batch()
        self.assertEqual(s['status'], 'reviewed')
        self.assertEqual(s['reused'], {'blind':1,'review':1})
        self.assertTrue(s['issues'])
        self.assertEqual(s['eligible'], [FIRST])
        for role in ('blind','review'):
            rows = [x for r,data in p.calls if r==role for x in data]
            self.assertEqual(len(rows),2)
            if role=='blind':
                self.assertFalse(any('numbering' in row for row in rows))
            else:
                self.assertEqual(rows[-1]['numbering']['local'], FIRST)
                self.assertEqual(rows[-1]['numbering']['global_key'], SECOND)
        for version,keys in [(s['version']-1,[FIRST]),(s['version'],[]),
                             (s['version'],[SECOND]),(s['version'],[FIRST,FIRST])]:
            with self.assertRaises(ValueError):
                dual.request_revision(self.store,s['id'],version,keys)

    def test_unrounded_time_and_missing_evidence(self):
        _,s = self.batch()
        k = s['id']
        for delay, good in ((600,True),(600.0001,False),(900,False)):
            with self.store.connect() as db:
                origin = db.execute('SELECT MIN(at) FROM events WHERE job=?',(k,)).fetchone()[0]
                db.execute("UPDATE perf SET at=? WHERE job=? AND kind='outcome'",(origin+delay,k))
            stats = performance.summary(self.store,k)
            self.assertIs(stats['within_10m'],good)
            self.assertNotIn('within_20m',stats)
        for attr in ('seals','review','initial_report'):
            bad = deepcopy(s)
            if attr=='initial_report':
                del bad[attr]
            else:
                del bad[attr][FIRST]
            self.assertFalse(performance.first_result(bad)['ready'])
        with self.store.connect() as db:
            db.execute("UPDATE initial_reports SET data=X'00' WHERE job=?",(k,))
        result,_ = benchmark_50.measure(self.store, k, self.out)
        self.assertFalse(result['qualified'])
        self.assertIn('报告可读取',result['failed_checks'])

    def test_numbering_checks_actual_text_and_source(self):
        def doc(text):
            return dict(batch={}, cases=[dict(sample_id='Session-001',turns=[
                dict(text=text),dict(text='那把钥匙在哪里',sources=[FIRST])])])
        parts = [doc('第一个会话'),doc('我把钥匙放进抽屉')]
        merged = batch_plan.merge(parts)
        mapping = batch_plan.numbering(parts, merged)
        self.assertEqual(mapping['Session-002/T02']['local_sources'],[FIRST])
        self.assertEqual(mapping['Session-002/T02']['sources'],[SECOND])
        for change in [dict(sources=[FIRST]),dict(sources=['Session-002/T03']),dict(text='另一道题')]:
            bad = deepcopy(merged)
            bad['cases'][1]['turns'][1].update(change)
            with self.assertRaises(ValueError):
                batch_plan.numbering(parts,bad)
        parts[1]['cases'][0]['sample_id']='Session-028'
        with self.assertRaises(ValueError):
            batch_plan.numbering(parts,merged)

    def test_shared_completion_is_not_an_edit_to_every_turn(self):
        doc = dict(batch={},cases=[dict(sample_id='Session-001',turns=[{},{}],completion='旧条件')])
        edited = deepcopy(doc)
        edited['cases'][0]['completion']='新条件'
        keys = [FIRST,'Session-001/T02']
        state = dict(doc=doc,rounds={},decisions={},issues=[dict(key=k,code='SEM-01',decision='repair') for k in keys])
        review_queue.prepare(Mock(),state,edited,keys,shared_basis={FIRST:'引用本轮已观察到的查询回执'})
        self.assertEqual(list(state['candidates']),[FIRST])
        self.assertEqual(state['issues'][1]['decision'],'human')
        self.assertIn('case_basis',state['candidates'][FIRST])
