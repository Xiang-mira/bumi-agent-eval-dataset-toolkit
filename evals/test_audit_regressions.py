"""Local regression tests for job integrity and data-preserving transformations."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_dual import ROOT, Engine, Fixture, Store, Unavailable, deliver, job, read_json, snapshot
from batch_plan import merge
from dataset_io import make_grid, workbook, public_row
from fast_checks import check_plan
from sample_cases import sample
from review_queue import download
from openpyxl import load_workbook
import export_platform
import bumi
from inspector_work import Work
from dataset_io import read_grid_with_origin
import dual


class AuditRegressions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.st = Store(self.folder,'local')
        self.p = Fixture()
        self.doc = read_json(ROOT/'assets/reminder-draft.json')

    def test_partial_receipt_archive_prevents_approval(self):
        key = job(self.st,'test',self.p,self.doc)['id']
        state = Engine(self.st,self.p).run(key)
        self.assertTrue(snapshot(self.st,key)['exportable'])
        self.assertEqual(len(state['receipt_hashes']),3)
        with self.st.connect() as db:
            db.execute("DELETE FROM calls WHERE job=? AND json_extract(receipt,'$.role')='blind'",(key,))
        self.assertFalse(snapshot(self.st,key)['exportable'])
        with self.assertRaisesRegex(ValueError,'回执'):
            download(self.st,key,state['version'],'work',None)
        out = self.folder/'working'
        deliver(self.st,key,out)
        self.assertIn('quality_pending',read_json(out/'draft.json'))

    def test_changed_receipt_metadata_blocks_release(self):
        key=job(self.st,'test',self.p,self.doc)['id']
        Engine(self.st,self.p).run(key)
        with self.st.connect() as db:
            db.execute("UPDATE calls SET receipt=json_set(receipt,'$.model','incorrect') WHERE job=?",(key,))
        with self.assertRaisesRegex(ValueError,'回执'):
            deliver(self.st,key,self.folder/'out',verified=True)
        self.assertFalse((self.folder/'out').exists())

    def test_resume_updates_diagnostic_while_preserving_resume_target(self):
        key=job(self.st,'test',self.p,self.doc)['id']
        for reason in ('首次故障','第二次故障'):
            with patch.object(self.p,'call',side_effect=Unavailable(reason)):
                with self.assertRaises(Unavailable):
                    Engine(self.st,self.p).run(key)
            state=self.st.get(key)
            self.assertEqual((state['resume'],state['error']),('pending',reason))
        self.assertEqual(Engine(self.st,self.p).run(key)['status'],'passed')

    def test_mixed_task_and_scene_quotas_fail_before_model_call(self):
        parts=[dict(turns=5,quotas={'tasks':{'知识问答':5}})]
        with self.assertRaisesRegex(ValueError,'配额'):
            check_plan(parts,5,{'scenes':{'行动与办事':5}})
        check_plan(parts,5,{'scenes':{'知识与学习':5}})
        self.assertFalse(self.p.calls)

    def test_merge_round_trip_preserves_real_world_values(self):
        second=deepcopy(self.doc)
        t=second['cases'][0]['turns'][0]
        t.update(text='取件码是 Session-001。',reply='你说的是 Session-001。')
        t['tool_policy']['calls'][0]['arguments']={'reminder_id':'Session-001'}
        original=deepcopy(t)
        merged=merge([self.doc,second])
        updated=merged['cases'][1]['turns'][0]
        self.assertEqual(merged['cases'][1]['sample_id'],'Session-002')
        for field in ('text','reply','tool_policy','branches'):
            self.assertEqual(original.get(field),updated.get(field))
        self.assertEqual(t,original)
        self.assertEqual(updated['tool_score_groups'][0]['source']['row'],3)

    def test_sampling_retains_pending_state(self):
        source=dict(self.doc,quality_pending={'status':'waiting'})
        copy=sample(source,1)
        self.assertEqual(copy['quality_pending'],source['quality_pending'])
        with self.assertRaisesRegex(ValueError,'工作副本'):
            job(self.st,'test',self.p,copy)
        with self.assertRaisesRegex(ValueError,'工作副本'):
            export_platform.release(copy,self.folder,ROOT)

    def test_pending_workbook_stays_read_only_after_detaching_and_renaming(self):
        key=job(self.st,'test',self.p,self.doc,purpose='development')['id']
        dest=self.folder/'delivery'
        deliver(self.st,key,dest)
        file=dest/'dataset.xlsx'
        rows,origin=read_grid_with_origin(file)
        self.assertEqual([(n,public_row(r)) for n,r in rows],[(n,public_row(r)) for n,r in make_grid(self.doc)])
        self.assertEqual(origin,'pending')
        local=Work()
        local.load({'renamed.xlsx':file.read_bytes()})
        self.assertTrue(local.quality_pending)
        self.assertFalse(local.snapshot()['canEdit'] or local.snapshot()['canPreflight'])
        with self.assertRaisesRegex(ValueError,'只读'):
            local.attachment(dict(action='work'))

    def test_cli_preserves_readonly_on_extract_rebuild_and_sample(self):
        for kind in ('initial_report','pending','local_demo'):
            with self.subTest(kind=kind):
                file=self.folder/(kind+'.xlsx')
                workbook(file,make_grid(self.doc),pending={'kind':kind})
                book=load_workbook(file)
                try:
                    self.assertTrue(book.active.protection.sheet)
                finally:
                    book.close()
                dest=self.folder/kind
                args=bumi.parser().parse_args(['extract',str(file),'--out',str(dest)])
                bumi.run(args)
                self.assertEqual(read_json(dest/'draft.json')['quality_pending']['kind'],kind)
                source=self.folder/(kind+'.json')
                bumi.save(source,dict(self.doc,quality_pending={'kind':kind}))
                for op,options in [('build',[]),('sample',['--turns','1'])]:
                    folder=dest/op
                    args=bumi.parser().parse_args([op,str(source),'--out',str(folder),*options])
                    self.assertEqual(bumi.run(args),2)
                    self.assertEqual(read_grid_with_origin(folder/'dataset.xlsx')[1],kind)

    def test_readonly_workbook_cannot_be_published_with_a_separate_spec(self):
        original=ROOT/'assets/reminder-draft.json'
        file=self.folder/'input.xlsx'
        dest=self.folder/'published'
        workbook(file,make_grid(self.doc),pending={'kind':'initial_report'})
        args=bumi.parser().parse_args(['export',str(file),'--spec',str(original),'--out',str(dest)])
        with patch.object(bumi,'release') as publish:
            self.assertEqual(bumi.run(args),2)
            publish.assert_not_called()
        self.assertIn('只读工作簿',read_json(dest/'report.json')['issues'][0]['reason'])
        self.assertFalse((dest/'draft.json').exists())

    def test_legacy_initial_requires_both_layout_and_title_in_cli(self):
        file=self.folder/'old.xlsx'
        workbook(file,make_grid(self.doc))
        book=load_workbook(file)
        try:
            book.active.title='首审原稿'
            book.save(file)
            self.assertIsNone(read_grid_with_origin(file)[1])
            book.active.protection.sheet=True
            book.active.protection.autoFilter=False
            book.save(file)
            self.assertEqual(read_grid_with_origin(file)[1],'initial_report')
        finally:
            book.close()

    def test_regular_workbook_with_draft_remains_editable(self):
        file=self.folder/'regular.xlsx'
        workbook(file,make_grid(self.doc))
        local=Work()
        local.load({'regular.xlsx':file.read_bytes(),'draft.json':(ROOT/'assets/reminder-draft.json').read_bytes()})
        self.assertTrue(local.snapshot()['canEdit'])
        self.assertIsNone(read_grid_with_origin(file)[1])

    def test_filter_includes_all_physical_rows(self):
        out=self.folder/'rows.xlsx'
        row=make_grid(self.doc)[0][1]
        workbook(out,[(5,row)])
        book=load_workbook(out)
        try:
            self.assertEqual(book.active.auto_filter.ref,'A1:L5')
        finally:
            book.close()

    def test_fingerprint_covers_export_and_interface(self):
        root=self.folder/'test-skill'
        for name in ('scripts/frontend_check.mjs','scripts/review_report.py','scripts/inspector_work.py',
                     'assets/tool-parameters.json','assets/example.json','assets/reminder-draft.json',
                     'references/tools.md','references/scoring.md'):
            path=root/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text('v1',encoding='utf8')
        with patch.object(dual,'ROOT',root):
            for path in (root/'scripts').iterdir():
                before=dual.protocol()
                path.write_text('v2',encoding='utf8')
                self.assertNotEqual(dual.protocol(),before)
