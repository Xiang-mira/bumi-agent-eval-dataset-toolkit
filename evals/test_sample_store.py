"""The inspector's draft counter must be independent of the task counter."""
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_dual import Engine, Fixture, ROOT, Store, job, read_json


class SampleTests(TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(TemporaryDirectory()), '抽检')
        p = Fixture()
        self.k = job(self.store, '草稿隔离', p, read_json(ROOT/'assets/reminder-draft.json'))['id']
        self.state = Engine(self.store, p).run(self.k)
        self.v = self.state['version']
        self.key = 'Session-001/T01'
        self.draft = dict(rows=[[self.key, 'target', 'todo', '待确认']], selected=self.key, filter='all')
        self.report = dict(job=self.k, version=self.v, rows=[dict(key=self.key)],
                           settings={}, distribution=[], inclusionCounts=dict(target=1))

    def save(self, token, request, report=None):
        return self.store.save_sample(self.k,self.v,token,request,self.draft,report)['token']

    def test_retry_does_not_duplicate_or_accept_a_different_change(self):
        token = self.save(None,'draw',self.report)
        self.assertEqual(self.save(None,'draw',self.report), token)
        self.draft['rows'][0][2] = 'issue'
        updated = self.save(token,'update')
        self.assertEqual(self.save(token,'update'),updated)
        self.draft['rows'][0][3] = '另一个页面'
        with self.assertRaisesRegex(ValueError,'其他窗口'):
            self.save(token,'update')
        self.store.check_sample(self.k,self.v,updated,self.key)
        restored = self.store.samples(self.k,self.v)
        self.assertEqual(restored['current']['draft']['rows'][0][3], '待确认')
        self.assertFalse(restored['history'])
        self.assertEqual(self.store.get(self.k), self.state)

    def test_replacement_and_batch_version_invalidate_feedback_but_not_archives(self):
        self.draft['rows'][0][2] = 'issue'
        old = self.save(None,'draw',self.report)
        original = deepcopy(self.draft)
        self.draft['rows'][0][1] = 'source'
        with self.assertRaisesRegex(ValueError,'来源'):
            self.save(old,'changed-origin')
        self.draft['rows'][0][1] = 'target'
        self.draft['rows'][0][3] = '重新抽取'
        new = self.save(old,'draw2',self.report)
        with self.assertRaisesRegex(ValueError,'旧反馈'):
            self.store.check_sample(self.k,self.v,old,self.key)
        self.store.save(self.state,'测试换版')
        with self.assertRaisesRegex(ValueError,'换版'):
            self.save(new,'stale')
        current = self.store.samples(self.k,self.v+1)
        self.assertIsNone(current['current'])
        self.assertEqual(len(current['history']),2)
        self.assertEqual(self.store.sample_report(self.k,old[0])['draft'],original)
        with self.assertRaisesRegex(ValueError,'本批次'):
            self.store.sample_report('其他批次',old[0])
