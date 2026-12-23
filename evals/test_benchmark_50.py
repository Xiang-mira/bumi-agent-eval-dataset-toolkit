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

    def test_unmerged_groups_and_blind_requests_are_visible_on_failure(self):
        self.status='paused'
        key=self.execute()['job']
        row=self.store.get(key)
        draft=dict(batch={},cases=[dict(sample_id=f'Session-{n:03}',turns=[{'text':str(n)}])
                                   for n in range(1,6)])
        row.update(status='author_rejected',draft_group_ids=[2],draft_groups=[draft],failed_groups={'1':'本组已退回'},
                   blind_groups_done=[2],group_blind={'2':dict(proofs=bench.flatten(draft))})
        window=bench.performance.Window(self.store,row)
        local=dict(row,_pipeline_group=(2,))
        bench.performance.milestone(self.store,row,'draft_ready')
        for n,(role,cached) in enumerate([('author',False),('blind',False),('blind',True)]):
            with window.request(local,role,str(n),{'data':{'group':2}},cached):
                pass
        bench.performance.milestone(self.store,row,'blind_ready')
        self.store.save(row,'分组未合并')
        result=self.execute()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(result['draft_group_ids'],[2])
        self.assertEqual(result['failed_groups'],{'1':'本组已退回'})
        self.assertEqual(result['blind_groups_done'],[2])
        self.assertEqual(result['blind_group_turns'],5)
        self.assertEqual(result['group_blind_requests'],1)
        self.assertEqual(result['sealed'],0)
        self.assertEqual(set(result['milestones']),{'draft_ready','blind_ready'})
        self.assertIsNone(result['within_8m'])
        self.assertFalse(result['qualified'])
        self.assertEqual(bench.read_json(self.root/'result.json')['result'],result)
        requests=bench.read_json(self.root/'requests.json')
        self.assertEqual([(r['group'],r['role'],r['group_blind']) for r in requests],
                         [(2,'author',False),(2,'blind',True)])

    def test_actual_blind_batch_sizes_and_cross_group_requests_exclude_failed_and_cached(self):
        self.status='paused'
        key=self.execute()['job']
        row=self.store.get(key)
        draft=dict(batch={},cases=[dict(sample_id=f'Session-{n:03}',turns=[{'text':str(n)}])
                                   for n in range(1,6)])
        row.update(draft_group_ids=[1,2],draft_groups=[draft,draft])
        self.store.save(row,'两个出题组已保存')
        raw=dict(items=[{} for _ in range(10)])
        receipt=dict(role='blind',thread='b',status='completed',output=bench.digest(raw))
        window=bench.performance.Window(self.store,row)
        local=dict(row,_pipeline_group=(1,2))
        request={'data':[{} for _ in range(10)]}
        with self.assertRaises(ValueError),window.request(local,'blind','a',request,False):
            raise ValueError('模拟失败')
        with window.request(local,'blind','b',request,False):
            self.store.remember(key,'b',raw,receipt)
        with window.request(local,'blind','b',request,True):
            pass
        report,requests=bench.measure(self.store,key,self.root)
        self.assertEqual(report['group_blind_requests'],2)
        self.assertEqual(report['blind_batch_sizes'],[10])
        self.assertEqual(report['cross_group_blind_requests'],1)
        self.assertEqual(report['separate_blind_requests_for_saved_rows'],2)
        self.assertEqual(report['by_role'],{'blind':1})
        self.assertEqual([r['group_ids'] for r in requests],[[1,2],[1,2]])
        self.assertEqual([r['batch_turns'] for r in requests],[10,10])
        self.assertEqual(report['sealed'],0)
        self.assertFalse(report['qualified'])

    def test_report_milestones_and_ten_minute_deadline(self):
        self.status='paused'
        key=self.execute()['job']
        row=self.store.get(key)
        # Exercise real stored events and scene counts while isolating the package verifier.
        tasks=[next(t for t,s in bench.PARENT.items() if s==scene)
               for scene,n in bench.QUOTAS.items() for _ in range(n)]
        doc=dict(batch={},cases=[dict(sample_id=f'Session-{i:03}',turns=[dict(task=t,text=str(i))])
                                 for i,t in enumerate(tasks,1)])
        row.update(status='passed',doc=doc,source=doc,seals=bench.flatten(doc),review=bench.flatten(doc),
                   initial_report=dict(turns=50,checked=50,status='passed',sha256='fixture',source=bench.digest(doc)),
                   blind_groups_done=list(range(1,8)))
        window=bench.performance.Window(self.store,row)
        with window.request(row,'review','0',{'data':[]},False):
            receipt=dict(role='review',thread='fixture',status='completed',output=bench.digest(row['review']))
            self.store.remember(key,'0',row['review'],receipt)
            row['receipt_hashes']={'0':bench.digest(receipt)}
        stages=['draft_ready','blind_ready','authored','draft','sealed','qa']
        for stage in stages:
            bench.performance.milestone(self.store,row,stage)
        self.store.save(row,'完成首审')
        for delay,reference,qualified in [(480,True,True),(600,False,True),(600.0001,False,False)]:
            with self.store.connect() as db:
                start=db.execute('SELECT MIN(at) FROM events WHERE job=?',(key,)).fetchone()[0]
                db.execute("UPDATE perf SET at=? WHERE job=? AND kind='outcome'",(start+delay,key))
            with patch.object(bench,'inspect_package',return_value=b'fixture'):
                result,requests=bench.measure(self.store,key,self.root)
            self.assertEqual(set(result['milestones']),set(stages+['report']))
            self.assertAlmostEqual(result['milestones']['report'],delay,places=4)
            self.assertEqual(result['blind_group_turns'],50)
            self.assertEqual(result['group_blind_requests'],0)
            self.assertFalse(requests[0]['group_blind'])
            self.assertIs(result['within_8m'],reference)
            self.assertIs(result['within_10m'],qualified)
            self.assertIs(result['qualified'],qualified)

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
