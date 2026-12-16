"""Offline batch inspection. All author/reviewer replies are test fixtures."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_dual import ROOT, Engine, Fixture, Store, job, read_json
from test_review_queue import FirstGroup, FIRST, SECOND
import dual
import launch
from inspector import ASSETS, Handler, Server
from inspector_batch import batch_view
from inspector_work import Work, impact_guard
from review_queue import mutate
from review_report import coverage
from dataset_io import make_grid


class BatchInspection(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(self.root, '批次 A')
        self.server = self.enterContext(Server(0, quality=self.store))
        self.handler = Handler.__new__(Handler)
        self.handler.server = self.server
        self.doc = read_json(ROOT/'assets/reminder-draft.json')
        self.provider = FirstGroup()
        self.provider.interrupted = True

    def show(self, key):
        return self.handler.quality_task(dict(op='show', job=key))['current']

    def test_empty_configured_project_and_pure_local_mode(self):
        result = self.handler.quality_task(dict(op='show'))
        self.assertEqual((result['configured'],result['jobs'],result['current']), (True,[],None))
        self.server.quality = None
        local = self.handler.quality_task(dict(op='show'))
        self.assertEqual((local['configured'],local['jobs'],local['current']), (False,[],None))
        self.assertEqual(ASSETS['/styles.css'][1],'text/css')
        self.assertEqual(ASSETS['/quality.js'][1],'text/javascript')

    def test_rejected_batch_distinguishes_saved_prefix_and_finalized_turns(self):
        quotas = dict(scenes={'行动与办事':3})
        parts = [dict(turns=1,request='提醒管理',quotas=dict(scenes={'行动与办事':1})) for _ in range(3)]
        s = job(self.store,'退回样本',Fixture(),request='提醒管理',mode='create',
                parts=parts,quotas=quotas,turns=3,limit=1)
        key = s['id']
        self.assertEqual(self.show(key)['analytics'],{})
        # Two locally numbered groups and one rejected group. No synthetic
        # approved rows, exported original or suggested edits may be introduced.
        s.update(status='author_rejected', draft_groups=[self.doc,deepcopy(self.doc)],
                 author_returns=[dict(group=3,attempt=1,errors=['需保留判据'])],
                 error='第三组未通过', blueprints=[{},{}],pending_designs={'3':{}})
        self.store.save(s,'模拟分组退回')
        with patch.object(dual,'protocol',return_value='new'),patch.object(self.server,'start_job') as launch:
            view = self.show(key)
            launch.assert_not_called()
        self.assertFalse(view['protocolCurrent'])
        self.assertTrue(view['partial'])
        self.assertEqual((view['savedGroups'],view['savedTurns'],view['turns']), (2,2,0))
        self.assertEqual(view['analytics']['sessions'],2)
        self.assertEqual(view['analytics']['turns'],2)
        self.assertEqual(view['quotas'],quotas)
        self.assertEqual([g['returns'] for g in view['groups']],[0,0,1])
        self.assertEqual([g['saved'] for g in view['groups']],[True,True,False])
        self.assertTrue(view['groups'][-1]['locked'])
        self.assertEqual(list(view['partialRows']), [FIRST,SECOND])
        self.assertEqual(view['partialScope'][SECOND],'行动与办事')
        self.assertFalse(view['rows'] or view['editable'] or view['exportable'] or view['initial_report'])
        self.assertEqual(self.store.get(key),s)

    def test_mismatched_group_does_not_hide_rejection_or_duplicate_ids(self):
        second = deepcopy(self.doc)
        second['batch']['identity']='different'
        s = job(self.store,'分组前提冲突',Fixture(),request='提醒管理',mode='create',turns=2,limit=1)
        s.update(status='author_rejected',draft_groups=[self.doc,second],error='合并失败')
        self.store.save(s,'合并失败')
        view = self.show(s['id'])
        self.assertTrue(view['partialError'])
        self.assertEqual(view['savedTurns'],2)
        self.assertEqual(view['error'],'合并失败')
        self.assertFalse(view['partialRows'] or view['analytics'] or view['editable'])
        self.assertEqual([x['group'] for x in view['separateGroups']],[1,2])
        for group in view['separateGroups']:
            self.assertEqual(list(group['rows']),[FIRST])
            self.assertEqual(group['analytics']['turns'],1)
        self.assertFalse(view['exportable'])

    def test_analytics_uses_current_rows_and_revision_diffs_survive_review(self):
        p = self.provider
        k = job(self.store,'带问题的首审',p,mode='create',request='提醒管理',turns=2,limit=1)['id']
        first = Engine(self.store,p).run(k)
        view = self.show(k)
        self.assertEqual(view['analytics'],coverage(make_grid(first['doc']),first['doc']))
        self.assertEqual(view['numbering'][SECOND]['local'], FIRST)
        self.assertEqual((view['savedTurns'],view['savedGroups']), (2,2))
        self.assertEqual(view['status'],'reviewed')
        with self.assertRaises(ValueError):
            self.handler.quality_task(dict(op='revise',job=k,keys=None,revision=first['version']))
        self.assertEqual(self.store.get(k),first)
        dual.request_revision(self.store,k,first['version'],[FIRST])
        proposed = Engine(self.store,p).run(k)
        self.assertFalse(self.show(k)['revisions'])
        mutate(self.store,k,proposed['version'],'apply',keys=[FIRST])
        after = Engine(self.store,p).run(k)
        view = self.show(k)
        self.assertEqual(view['analytics'],coverage(make_grid(after['doc']),after['doc']))
        diff = view['revisions'][0]['changes'][0]
        self.assertIn(diff,[d for h in view['history'] for d in h['change'].get('diff',[])])
        self.assertNotEqual(diff['before'],diff['after'])
        self.assertNotIn('prior',view['revisions'][0])

    def test_related_sessions_skip_independent_interleaved_sessions(self):
        doc = read_json(ROOT/'assets/example.json')
        cases = doc['cases'][:3]
        cases[2]['turns'][0]['sources'] = [FIRST]
        third='Session-003/T01'
        view=batch_view(dict(mode='create',doc=doc,target=7,limit=10,frozen={},
                             status='reviewed',eligible=[FIRST,SECOND,third]))
        self.assertEqual(view['revisionGroups'],[[FIRST,third]])

    def test_audit_sheet_does_not_infer_tool_counts_or_allow_mutations(self):
        s=job(self.store,'主表只读',Fixture(),self.doc,mode='audit',sheet_issues=[])
        view=self.show(s['id'])
        self.assertEqual(view['analytics'],coverage(make_grid(self.doc)))
        self.assertIsNone(view['analytics']['tools'])
        self.assertFalse(view['editable'] or view['exportable'])
        self.assertEqual(view['groups'],[])

    def test_old_protocol_still_downloads_verified_archive_but_never_promotes_it(self):
        p=self.provider
        key=job(self.store,'旧批次',p,mode='create',request='提醒管理',turns=2,limit=1)['id']
        first=Engine(self.store,p).run(key)
        before=len(p.calls)
        payload=dict(op='download',job=key,revision=first['version'])
        with patch.object(dual,'protocol',return_value='new'):
            view=self.show(key)
            self.assertFalse(view['protocolCurrent'] or view['editable'] or view['exportable'])
            _,raw=self.handler.quality_task(dict(payload,kind='initial'))
            for kind in ('work','formal'):
                with self.assertRaises(ValueError):
                    self.handler.quality_task(dict(payload,kind=kind))
        self.assertEqual(len(p.calls),before)
        self.assertEqual(first,self.store.get(key))
        local=Work()
        local.load({'first.zip':raw})
        snapshot=local.snapshot()
        self.assertTrue(snapshot['qualityPending'])
        self.assertFalse(snapshot['canEdit'] or snapshot['canPreflight'] or snapshot['ready'])
        self.assertEqual(snapshot['report']['coverage']['turns'],2)
        for action in ('return','turn','batch','review','preflight','remember'):
            with self.assertRaisesRegex(ValueError,'只读'):
                local.change(dict(action=action))
        for action in ('formal','work','handoff'):
            with self.assertRaisesRegex(ValueError,'只读'):
                local.attachment(dict(action=action))
        self.assertIn('quality_pending',json.loads(local.attachment(dict(action='draft'))[1]))

    def test_return_and_lesson_guard_preserves_origin_restrictions(self):
        sealed = dict(self.doc,quality_pending={'status':'reviewed'})
        for source, target in ((sealed,self.doc),(self.doc,sealed)):
            with self.assertRaisesRegex(ValueError,'只读副本'):
                impact_guard(source,deepcopy(target))

    def test_catalog_uses_the_same_child_only_transport_without_request_credentials(self):
        import launch
        import os
        with patch.dict(os.environ,OPENAI_API_KEY='fixture',CODEX_THREAD_ID='test',
                        BUMI_TRANSPORT='inherit'), patch.object(launch.shutil,'which',return_value='fake'), \
                patch.object(launch.native_transport,'apply',wraps=launch.native_transport.apply) as route, \
                patch.object(launch.subprocess,'Popen',side_effect=OSError('stop')):
            with self.assertRaisesRegex(OSError,'stop'):
                launch.models()
            route.assert_called_once()
            child=route.call_args.args[0]
            self.assertFalse({'OPENAI_API_KEY','CODEX_THREAD_ID','BUMI_TRANSPORT'}.intersection(child))
            self.assertEqual(child.get('HTTPS_PROXY'),os.environ.get('HTTPS_PROXY'))
            self.assertEqual(os.environ['CODEX_THREAD_ID'],'test')

    def test_project_guard_precedes_side_effects_and_rejects_boolean_revision(self):
        other=Store(self.root,'批次 B')
        key=job(other,'其他项目',Fixture(),self.doc)['id']
        with self.assertRaises(ValueError):
            self.show(key)
        with patch.object(self.store,'rule_save') as save, patch.object(self.store,'rules',return_value=[{'id':'x'}]):
            with self.assertRaises(ValueError):
                self.handler.quality_task(dict(op='rule',job=key,revision=1,rule='x',choice='suspend',reason='规则冲突'))
            save.assert_not_called()
        self.server.native=True
        local=job(self.store,'本项目',Fixture(),self.doc)['id']
        with patch.object(dual,'Engine') as engine,self.assertRaises(ValueError):
            self.server.start_job(local,True)
        engine.assert_not_called()

    def test_view_disallows_all_mutations_but_preserves_approved_downloads(self):
        p=Fixture()
        k=job(self.store,'只读核验',p,mode='create',request='提醒管理',turns=1)['id']
        result=Engine(self.store,p).run(k)
        self.assertEqual(result['status'],'passed')
        reader=launch.ViewStore(self.root,'批次 A')
        with reader.connect() as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('UPDATE jobs SET version=0')
        with Server(0,quality=reader,native=True,view_only=True) as server:
            self.handler.server=server
            view=self.handler.quality_task(dict(job=k,op='show'))
            self.assertTrue(view['viewOnly'] and view['current']['exportable'])
            self.assertFalse(view['native'] or view['autoRun'] or view['current']['editable'])
            self.assertTrue(self.handler.quality_task(dict(job=k,op='poll'))['viewOnly'])
            for op in ['apply','edit','decide','flag','rule','resume','revise','unknown']:
                with self.subTest(op=op),self.assertRaisesRegex(ValueError,'只读窗口'):
                    self.handler.quality_task(dict(job=k,op=op,revision=result['version']))
            with self.assertRaisesRegex(ValueError,'未启用'):
                server.start_job(k,result['version'])
            for kind in ('initial','work'):
                payload=dict(job=k,op='download',kind=kind,revision=result['version'])
                _,raw=self.handler.quality_task(payload)
                self.assertTrue(raw.startswith(b'PK'))
                with self.assertRaises(ValueError):
                    self.handler.quality_task(dict(payload,revision=result['version']-1))
        self.assertEqual(self.store.get(k),result)

    def test_view_of_archived_pending_job_never_resumes_or_migrates(self):
        config=self.root/'launcher.json'
        launch.run(launch.parse(['--config',str(config),'setup','--root',str(self.root),'--project','批次 A']))
        with patch.object(dual,'protocol',return_value='previous'):
            s=job(self.store,'旧版未完成批次',Fixture(),mode='create',request='提醒管理',turns=1)
        with self.store.connect() as db:
            db.execute('DROP TABLE perf')
            db.execute('DROP TABLE progress')
        initial=self.store.db.read_bytes()
        class ViewTestServer(Server):
            def start_job(self,*args):
                raise AssertionError('只读查看触发了模型任务')
            def handle_request(host):
                self.assertEqual(host.default_job,s['id'])
                self.assertTrue(host.view_only)
                self.handler.server=host
                shown=self.handler.quality_task(dict(op='show'))
                self.assertFalse(shown['current']['protocolCurrent'])
                self.assertTrue(shown['viewOnly'])
                raise KeyboardInterrupt
        args=launch.parse(['--config',str(config),'view',s['id'],'--port','0','--foreground','--no-browser'])
        with patch.object(launch,'Server',ViewTestServer),patch.object(launch.webbrowser,'open') as browser:
            with redirect_stdout(StringIO()) as output:
                launch.run(args)
            info=json.loads(output.getvalue())
            self.assertTrue(info['url'].endswith('/?job='+s['id']))
            self.assertEqual(info['model_requests_sent'],0)
            self.assertTrue(info['viewOnly'])
            browser.assert_not_called()
        self.assertEqual(self.store.db.read_bytes(),initial)
        self.assertIsNone(launch.active(self.store,s['id'],view=True))

    def test_background_view_uses_a_different_service_and_stop_target(self):
        config=self.root/'launcher.json'
        launch.run(launch.parse(['--config',str(config),'setup','--root',str(self.root),'--project','批次 A']))
        s=job(self.store,'已停止的批次',Fixture(),mode='create',request='提醒管理',turns=1)
        s['status']='author_rejected'
        self.store.save(s,'测试退回')
        key=s['id']
        args=[sys.executable,'-B','-X','utf8',str(ROOT/'scripts/launch.py'),'--config',str(config)]
        def command(*cmd):
            result=subprocess.run([*args,*cmd],capture_output=True,encoding='utf8',timeout=35)
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout)
        def stop(view):
            command('stop',key,*(['--view'] if view else []))
            deadline=time.monotonic()+8
            while launch.active(self.store,key,view=view) and time.monotonic()<deadline:
                time.sleep(.05)
            self.assertIsNone(launch.active(self.store,key,view=view))
        try:
            original=command('resume',key,'--no-browser')
            viewer=command('view',key,'--no-browser')
            self.assertTrue(viewer['viewOnly'])
            self.assertNotEqual(viewer['url'],original['url'])
            self.assertNotEqual(viewer['pid'],original['pid'])
            self.assertEqual(viewer,command('view',key,'--no-browser'))
            stop(True)
            self.assertEqual(launch.active(self.store,key)['pid'],original['pid'])
            self.assertEqual(self.store.get(key),s)
            self.assertFalse(self.store.receipts(key))
        finally:
            for view in (True,False):
                if launch.active(self.store,key,view=view):
                    stop(view)
