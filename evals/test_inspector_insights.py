"""Inspector regression for speaker-aware reconciliation and the limited handoff."""
from copy import deepcopy
import json
from io import BytesIO
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import unittest

from test_dual import Fixture, ROOT, Store, Engine, job, read_json
from dataset_io import PUBLIC_HEAD, make_grid, public_row
from inspector import Server, Handler
from inspector_work import Work


class ResponseTransport(unittest.TestCase):
    def test_client_cancellation_during_asset_write_closes_only_the_connection(self):
        from unittest.mock import Mock
        handler = Mock(headers={})
        for exc in (ConnectionAbortedError,ConnectionResetError,BrokenPipeError):
            handler.close_connection=False
            handler.wfile.write.side_effect=exc()
            Handler.respond(handler,200,b'example','text/javascript')
            self.assertTrue(handler.close_connection)
        handler.wfile.write.side_effect=OSError('unrelated')
        with self.assertRaisesRegex(OSError,'unrelated'):
            Handler.respond(handler,200,b'example','text/javascript')


def encode(obj):
    return json.dumps(obj, ensure_ascii=False).encode('utf-8')


class InspectorInsights(unittest.TestCase):
    def setUp(self):
        self.doc = read_json(ROOT/'assets/preload-example.json')
        self.source = encode(self.doc)
        self.grid = [PUBLIC_HEAD, *[public_row(row) for _, row in make_grid(self.doc)]]

    def test_sheet_identity_diff_and_merge_keep_negative_rules(self):
        work = Work()
        self.grid[1][5] = 'A'
        self.grid[1][-1] = '请核实授权人和信息归属者。'
        work.load({'draft.json':self.source,'dataset.json':encode(self.grid)})
        snapshot = work.snapshot()
        self.assertTrue(snapshot['mismatch'])
        self.assertIsNone(snapshot['insights'])
        self.assertEqual({x['field'] for x in snapshot['report']['issues'] if x['code']=='SYNC-02'},
                         {'说话人','特殊判定规则'})
        with self.assertRaises(ValueError):
            work.attachment({'action':'preload'})
        merged, _, _ = work.candidate({'action':'use-sheet'})
        turn = merged['cases'][0]['turns'][0]
        self.assertEqual((turn['speaker'],turn['special_rules']),('A',self.grid[1][-1]))
        self.assertEqual(turn['points'],self.doc['cases'][0]['turns'][0]['points'])
        self.assertEqual(turn['security'],self.doc['cases'][0]['turns'][0]['security'])
        self.assertFalse(turn['review'])
        self.doc['batch']['protect'] = ['Session-001/T01']
        work.load({'draft.json':encode(self.doc),'dataset.json':encode(self.grid)})
        with self.assertRaisesRegex(ValueError,'保护'):
            work.candidate({'action':'use-sheet'})

    def test_standalone_sheet_cannot_claim_preload_or_full_rules(self):
        work = Work()
        work.load({'dataset.json':encode(self.grid)})
        snap = work.snapshot()
        self.assertEqual(snap['rowIdentity'][0][0],'B')
        self.assertFalse(snap['canEdit'] or snap['ready'] or snap['canPreflight'])
        self.assertTrue(snap['qualityPending'])
        self.assertEqual(snap['doc']['quality_pending']['source_rows'][0]['values'],self.grid[1])
        with self.assertRaises(ValueError):
            work.attachment({'action':'preload'})

    def test_local_confirmation_binds_preload_and_triggers_reinspection(self):
        work = Work()
        work.load({'draft.json':self.source})
        snap = work.snapshot()
        self.assertFalse(snap['insights']['memory']['confirmed'])
        version = snap['insights']['memory']['sha256']
        self.check_handoff(work.attachment({'action':'preload'}))
        self.assertEqual(work.snapshot()['version'],snap['version'])
        record = dict(sha256=version,receipt='模拟环境 A 已导入指定初始事实。')
        payload = dict(action='batch',identity={'preload_confirmation':record},value=self.doc['batch'])
        preview = work.change(deepcopy(payload))
        self.assertEqual(len(preview['changed']),self.doc['batch']['turns'])
        updated = work.change({**deepcopy(payload),'commit':True,'stamp':preview['stamp']})
        self.assertTrue(updated['insights']['memory']['confirmed'])
        record['sha256']='stale'
        with self.assertRaisesRegex(ValueError,'回执'):
            work.change(deepcopy(payload))
        with self.assertRaisesRegex(ValueError,'字段'):
            work.change(dict(payload,identity={'cases':[]}))

    def check_handoff(self, download):
        name, raw = download
        self.assertTrue(name.startswith('bumi-preload-'))
        with ZipFile(BytesIO(raw)) as bundle:
            self.assertEqual(set(bundle.namelist()),{'预置记忆.xlsx','memory_preload.json'})
            data=json.loads(bundle.read('memory_preload.json'))
            self.assertEqual(data,{'memory_preload':self.doc['memory_preload']})
            self.assertNotIn('Session-',str(data))

    def test_batch_preload_rechecks_version_status_and_evidence(self):
        store = Store(self.enterContext(TemporaryDirectory()), '本地验收')
        server = self.enterContext(Server(0,quality=store))
        handler = Handler.__new__(Handler)
        handler.server = server
        provider = Fixture()
        task = job(store,'预置交接',provider,self.doc)
        req=dict(op='download',job=task['id'],kind='preload',revision=task['version'])
        with self.assertRaises(ValueError):
            handler.quality_task(req)
        state = Engine(store,provider).run(task['id'])
        self.assertEqual(state['status'],'passed')
        with self.assertRaisesRegex(ValueError,'版本'):
            handler.quality_task(req)
        req['revision']=state['version']
        self.check_handoff(handler.quality_task(req))
        result=handler.quality_task(dict(req,kind='work'))
        with ZipFile(BytesIO(result[1])) as bundle:
            self.assertIn('准备材料/预置记忆.xlsx',bundle.namelist())
            self.assertIn('准备材料/memory_preload.json',bundle.namelist())
            self.assertNotIn('agent-001.json',bundle.namelist())
        reloaded=Work()
        reloaded.load({result[0]:result[1]})
        self.assertFalse(reloaded.snapshot()['mismatch'])
        self.check_handoff(reloaded.attachment({'action':'preload'}))


if __name__ == '__main__':
    unittest.main()
