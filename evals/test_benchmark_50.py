"""Offline contract for one batch with a shared clock and no automatic repeats."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO

import benchmark_50 as bench


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.spec=dict(request='七组测试',turns=50,mode='create',quotas={'scenes':bench.QUOTAS},
                       parts=[{'turns':v} for v in (5,5,10,8,10,6,6)])
        self.cfg=dict(author='fixture-a',reviewer='fixture-b',timeout=50)
        self.calls=[]
        self.probe={'transport':bench.native_transport.mode(),'probes':[
            dict(role=r,model=self.cfg['author' if r=='author' else 'reviewer'],chars=n,verified=True,
                 first_s=9,events=[dict(event=name) for name in ('process_start','request_sent','first_text','response_end')])
            for r,n in bench.transport_check.SIZES.items()]}
        self.status='passed'

    def fake(self,key,expected_version=None):
        self.calls.append(key)
        row=self.store.get(key)
        self.assertEqual(expected_version,row['version'])
        self.assertEqual(row['frozen']['workers'],8)
        row['status']=self.status
        self.store.save(row,'offline')

    def execute(self,resume=False):
        self.store=bench.launch.Store(self.root,'benchmark')
        with patch.object(bench.dual.Engine,'run',side_effect=self.fake),patch.object(
                bench,'client_version',return_value='fixture'),redirect_stdout(StringIO()):
            return bench.run(self.spec,self.cfg,self.root,not resume,probe=self.probe,resume=resume)

    def test_runs_once_even_on_failure(self):
        result=self.execute()
        self.assertFalse(result['qualified'])
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.execute()['job'],result['job'])
        self.assertEqual(self.execute(True)['job'],result['job'])
        self.assertEqual(len(self.calls),1)
        self.cfg['timeout']=100
        with self.assertRaises(ValueError):
            self.execute()

    def test_resume_never_creates_batch_or_resets_clock(self):
        with self.assertRaises(ValueError):
            self.execute(True)
        self.status='paused'
        first=self.execute()
        self.execute()
        self.assertEqual(len(self.calls),1)
        with self.store.connect() as db:
            start=db.execute('SELECT MIN(at) FROM events').fetchone()[0]
        self.status='passed'
        last=self.execute(True)
        self.assertEqual(self.calls,[first['job'],last['job']])
        self.assertEqual(len(self.store.list_jobs()),1)
        with self.store.connect() as db:
            self.assertEqual(start,db.execute('SELECT MIN(at) FROM events').fetchone()[0])

    def test_probe_gate(self):
        for change in [dict(first_s=None),dict(first_s=114),dict(verified=False),dict(model='wrong')]:
            with patch.dict(self.probe['probes'][0],change),self.assertRaises(ValueError):
                self.execute()
        for event in [dict(event='native_retry',limited=True),dict(event='transport_fallback')]:
            self.probe['probes'][0]['events'].append(event)
            with self.assertRaises(ValueError):
                self.execute()
            self.probe['probes'][0]['events'].pop()
        self.assertFalse(self.calls)

    def test_preview_only(self):
        with patch.object(bench.dual.Engine,'run',side_effect=AssertionError),redirect_stdout(StringIO()) as buf:
            bench.run(self.spec,self.cfg,self.root,probe=self.probe)
        plan=json.loads(buf.getvalue())
        self.assertEqual([plan[k] for k in ['batches','turns','workers','model_requests_sent']],[1,50,8,0])
        self.assertFalse(list(self.root.iterdir()))
