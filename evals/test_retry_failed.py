"""Explicit retries of rejected author groups. All provider responses are offline fixtures."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from test_group_pipeline import PipelineFixture
import dual
from inspector import Handler, Server
import launch
import performance


class RetryFailed(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.store=dual.Store(self.root,'retry')
        self.fake=PipelineFixture()
        self.provider=dual.Native(self.fake.author,self.fake.reviewer)
        self.enterContext(patch.object(dual.Native,'reply_trials',False))  # Retry transport fixture.
        self.enterContext(patch.object(dual.Native,'call',side_effect=self.fake.call))

    def reject(self,bad,n=3):
        self.fake.bad=bad
        self.k=dual.job(self.store,'补组测试',self.provider,mode='create',request='提醒管理',
                        turns=n,limit=1,purpose='development')['id']
        first=self.run_job()
        self.assertEqual(first['status'],'author_rejected')
        self.assertEqual(set(first['failed_groups']),set(map(str,bad)))
        self.assertFalse(dual.runnable(first))
        self.assertFalse(dual.snapshot(self.store,self.k)['exportable'])
        return first

    def run_job(self):
        return dual.Engine(self.store,self.provider).run(self.k)

    def test_only_rejected_groups_reissued_then_all_groups_reviewed(self):
        first=self.reject({1,3},4)
        start=len(self.fake.calls)
        self.assertEqual(first,self.run_job())
        self.assertEqual(len(self.fake.calls),start)
        self.fake.bad={1}
        queued=dual.retry_failed(self.store,self.k,first['version'])
        self.assertEqual(queued['group_revisions'],{'1':1,'3':1})
        self.assertEqual(queued['frozen'],first['frozen'])
        self.assertEqual(queued['group_blind'],first['group_blind'])
        self.assertEqual(queued['draft_groups'],first['draft_groups'])
        self.assertFalse(dual.snapshot(self.store,self.k)['exportable'])
        with self.assertRaisesRegex(ValueError,'更新'):
            dual.retry_failed(self.store,self.k,first['version'])
        again=self.run_job()
        self.assertEqual(set(again['failed_groups']),{'1'})
        self.assertEqual(again['draft_group_ids'],[2,3,4])
        self.assertEqual(again['author_returns'][:len(first['author_returns'])],first['author_returns'])
        self.assertEqual([(r['group'],r['revision'],r['attempt'])
                          for r in again['author_returns'][len(first['author_returns']):]],[(1,1,1),(1,1,2)])
        self.assertEqual(Counter(d['group'] for role,d in self.fake.calls[start:] if role=='author'),{1:2,3:1})
        self.assertFalse(performance.summary(self.store,self.k)['ready'])
        start=len(self.fake.calls)
        self.fake.bad=set()
        dual.retry_failed(self.store,self.k,again['version'])
        done=self.run_job()
        self.assertEqual(done['status'],'passed')
        self.assertEqual(done['group_revisions'],{'1':2,'3':1})
        self.assertEqual([role for role,_ in self.fake.calls[start:]],['author','blind']+['review']*4)
        self.assertEqual(self.fake.calls[start][1]['resubmission']['revision'],2)
        self.assertTrue(self.fake.calls[start][1]['resubmission']['previous_errors'])
        self.assertEqual(done['blueprints'][1],first['blueprints'][1])
        self.assertEqual(done['blueprints'][3],first['blueprints'][3])
        self.assertTrue(first['receipt_hashes'].items() <= done['receipt_hashes'].items())
        self.assertTrue(dual.receipts_complete(self.store,done))
        self.assertEqual(done['initial_report']['checked'],4)
        stats=performance.summary(self.store,self.k)
        self.assertTrue(stats['ready'])
        self.assertEqual(stats['checked'],4)
        self.assertEqual(stats['cache_hits'],0)
        with self.assertRaisesRegex(ValueError,'分组出题退回'):
            dual.retry_failed(self.store,self.k,done['version'])

    def test_transport_interruption_during_retry_keeps_revision_and_peer_calls(self):
        first=self.reject({2})
        self.fake.bad=set()
        self.fake.dropout='第2组'
        start=len(self.fake.calls)
        dual.retry_failed(self.store,self.k,first['version'])
        with self.assertRaisesRegex(dual.Unavailable,'中断'):
            self.run_job()
        paused=self.store.get(self.k)
        self.assertEqual(paused['status'],'paused')
        self.assertFalse(dual.can_retry_failed(paused))
        with self.assertRaises(ValueError):
            dual.retry_failed(self.store,self.k,paused['version'])
        done=self.run_job()
        self.assertEqual(done['status'],'passed')
        self.assertEqual(done['group_revisions'],{'2':1})
        self.assertEqual([d['group'] for role,d in self.fake.calls[start:] if role=='author'],[2])

    def test_mismatched_protocol_and_missing_peer_receipt_block_before_mutation(self):
        first=self.reject({1},2)
        with patch.object(dual,'protocol',return_value='old'),self.assertRaisesRegex(ValueError,'实现'):
            dual.retry_failed(self.store,self.k,first['version'])
        call=first['group_blind']['2']['proofs']['Session-001/T01']['call']
        with self.store.connect() as db:
            db.execute('DELETE FROM calls WHERE job=? AND key=?',(self.k,call))
        with self.assertRaisesRegex(ValueError,'回执'):
            dual.retry_failed(self.store,self.k,first['version'])
        self.assertEqual(self.store.get(self.k),first)

    def test_cli_queues_only_once_and_rejects_old_protocol(self):
        first=self.reject({1},1)
        prefix=['--config',str(self.root/'config.json')]
        launch.run(launch.parse(prefix+['setup','--root',str(self.root),'--project','retry']))
        args=launch.parse(prefix+['retry-failed',self.k,'--revision',str(first['version']),'--no-browser'])
        with patch.object(dual,'protocol',return_value='other'),self.assertRaisesRegex(ValueError,'协议不同'):
            launch.run(args)
        self.assertEqual(self.store.get(self.k),first)
        with patch.object(launch,'active',return_value={'job':self.k}),patch.object(launch,'signal') as signal,patch.object(launch,'show'):
            launch.run(args)
            self.assertEqual(signal.call_args.args[-1],'resume')
            with self.assertRaisesRegex(ValueError,'更新'):
                launch.run(args)
            signal.assert_called_once()
        pending=self.store.get(self.k)
        self.assertEqual(pending['group_revisions'],{'1':1})
        self.fake.bad=set()
        self.assertEqual(self.run_job()['status'],'passed')

    def test_inspector_rejects_readonly_stale_and_duplicate_retries(self):
        first=self.reject({1},2)
        handler=Handler.__new__(Handler)
        payload=dict(op='retry-failed',job=self.k,revision=first['version'])
        for view,native in ((True,True),(False,False)):
            with Server(0,quality=self.store,native=native,view_only=view) as server:
                handler.server=server
                with self.assertRaises(ValueError):
                    handler.quality_task(payload)
        self.assertEqual(self.store.get(self.k),first)
        with Server(0,quality=self.store,native=True) as server:
            handler.server=server
            with self.assertRaises(ValueError):
                handler.quality_task(dict(payload,revision=first['version']-1))
            self.fake.bad=set()
            handler.quality_task(payload)
            with self.assertRaises(ValueError):
                handler.quality_task(payload)
            until=time.monotonic()+30
            while self.k in server.running and time.monotonic()<until:
                time.sleep(.04)
            self.assertNotIn(self.k,server.running)
        self.assertEqual(self.store.get(self.k)['status'],'passed')
