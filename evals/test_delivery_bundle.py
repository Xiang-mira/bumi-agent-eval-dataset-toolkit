"""Concentrate public package checks here, including multiparts and old paired format."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from dataset_io import read_json, save
from delivery_bundle import platform_archive
from inspector_io import load_inputs
from inspector_work import Work


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = self.root/'platform'
        folder.mkdir()
        self.meta = dict(packages=[],sessions=2,rows=2)
        self.payload = read_json(ROOT/'evals/reminder.json')
        for i in (1,2):
            obj = deepcopy(self.payload)
            obj['cases'][0]['sample_id'] = f'Session-{i:03}'
            path = folder/f'agent-{i:03}.json'
            save(path,obj)
            self.meta['packages'].append(dict(file=path.name,version=obj['schemaVersion'],cases=1,
                                              turns=1,sha256=sha256(path.read_bytes()).hexdigest()))
        save(self.root/'manifest.json',self.meta)
        (self.root/'report.json').write_text('internal')

    def test_recheck_each_original_part_without_concatenating_bytes(self):
        result = platform_archive(self.root)
        work = Work()
        with ZipFile(BytesIO(result)) as z:
            self.assertEqual(z.namelist(),['agent-001.json','agent-002.json'])
            expected = [z.read(f) for f in z.namelist()]
        work.load({'parts.zip':result})
        self.assertEqual(len(work.snapshot()['platform']['cases']),2)
        calls = []
        def verify(path,*_):
            calls.append(path.read_bytes())
            return dict(cases=1,turns=1)
        with patch('inspector_work.verify_file',side_effect=verify):
            snapshot = work.change({'action':'preflight'})
        self.assertEqual(calls,expected)
        self.assertEqual(snapshot['receipt']['turns'],2)
        self.assertFalse(snapshot['ready'])

    def test_integrity(self):
        folder = self.root/'platform'
        for field,value in [('rows',3),('sessions',3)]:
            save(self.root/'manifest.json',dict(self.meta,**{field:value}))
            with self.assertRaises(ValueError):
                platform_archive(self.root)
        save(self.root/'manifest.json',self.meta)
        save(folder/'agent-002.json',read_json(folder/'agent-001.json'))
        with self.assertRaisesRegex(ValueError,'内容不符'):
            platform_archive(self.root)
        self.meta['packages'][1]['sha256']=self.meta['packages'][0]['sha256']
        save(self.root/'manifest.json',self.meta)
        with self.assertRaisesRegex(ValueError,'重复会话'):
            platform_archive(self.root)
        save(folder/'agent-003.json',{})
        with self.assertRaisesRegex(ValueError,'编号'):
            platform_archive(self.root)

    def test_cleanup_does_not_disable_integrity_checks(self):
        from dataset_io import make_grid,workbook
        from delivery_bundle import work_archive
        from inspector_work import example
        doc=example(False)
        save(self.root/'draft.json',doc)
        workbook(self.root/'dataset.xlsx',make_grid(doc))
        save(self.root/'report.json',{'issues':[]})
        raw=work_archive(self.root,doc,{})
        work=Work()
        for omit in (True,False):
            data=BytesIO()
            with ZipFile(BytesIO(raw)) as src, ZipFile(data,'w') as dst:
                for name in src.namelist():
                    if name=='manifest.json' and omit:
                        continue
                    dst.writestr(name,b'altered' if name=='质检摘要.html' else src.read(name))
            work.load({'work.zip':data.getvalue()})
            self.assertTrue(work.snapshot()['mismatch'])
            self.assertIn('SYNC-04',work.snapshot()['report']['issue_counts'])
        with self.assertRaises(ValueError):
            work_archive(self.root,dict(doc,quality_pending={}),{})

    def test_reject_mixed_ambiguous_or_repeated_parts(self):
        for name,version in [('agent-003.json','v3'),('agent-002.json','v2'),('agent-002.json','v3')]:
            data = BytesIO()
            with ZipFile(data,'w') as z:
                z.writestr('agent-001.json',json.dumps(self.payload))
                z.writestr(name,json.dumps(dict(self.payload,schemaVersion='bumi-agent-dataset-'+version)))
            with self.assertRaises(ValueError):
                load_inputs({'parts.zip':data.getvalue()})
