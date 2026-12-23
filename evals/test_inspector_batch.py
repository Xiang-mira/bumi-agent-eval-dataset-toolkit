"""Offline batch inspection. All author/reviewer replies are test fixtures."""
from contextlib import redirect_stdout
from email.message import Message
from copy import deepcopy
from io import BytesIO, StringIO
from zipfile import ZipFile
from openpyxl import load_workbook
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_dual import ROOT, Engine, Fixture, Store, job, read_json
from test_review_queue import FirstGroup, FIRST, SECOND
import dual
import launch
from inspector import ASSETS, Handler, Server
from inspector_batch import batch_view
from fast_checks import profile_job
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

    def test_parallel_groups_preserve_plan_numbers_and_keep_partial_blinds_read_only(self):
        parts = [dict(turns=1, request='提醒管理') for _ in range(4)]
        parts[3]['quotas'] = dict(scenes={'行动与办事':1})
        s = job(self.store,'部分完成',Fixture(),request='提醒管理',mode='create',
                parts=parts,turns=4,limit=10)
        key = s['id']
        s.update(draft_group_ids=[2,4],draft_groups=[self.doc,deepcopy(self.doc)],
                 failed_groups={'1':'未通过校验'},pending_designs={'2':{},'4':{}},
                 group_blind={'4':{'proofs':{FIRST:{}}}},blind_groups_done=[4],
                 author_returns=[dict(group=1,attempt=3,errors=['未通过校验'])])
        self.store.save(s,'第 2、4 组已保存，第 4 组完成盲审，第 1 组失败，第 3 组仍在出题')
        view = self.show(key)
        self.assertEqual((view['savedGroups'],view['savedTurns'],view['turns']),(2,2,0))
        self.assertEqual([g['saved'] for g in view['groups']],[False,True,False,True])
        self.assertEqual([g['blind'] for g in view['groups']],[False,False,False,True])
        self.assertEqual([g['locked'] for g in view['groups']],[False,True,False,True])
        self.assertEqual(view['groups'][0]['failure'],'未通过校验')
        self.assertEqual(view['partialNumbering'],{
            FIRST:dict(group=2,local=FIRST), SECOND:dict(group=4,local=FIRST)})
        self.assertEqual(list(view['partialRows']),[FIRST,SECOND])
        self.assertFalse(view['rows'] or view['editable'] or view['exportable'] or view['initial_report'])
        profile = profile_job(self.store,key)
        self.assertEqual((profile['saved'],profile['completed_calls'],profile['model_requests_sent']),(2,0,0))
        self.assertEqual(profile['estimated_blind_groups_for_saved_rows'],[1,1])
        for k, value in dict(draft_group_ids=[2,4],failed_groups=s['failed_groups'],
                             blind_groups_done=[4],blind_group_turns=1).items():
            self.assertEqual(view[k],value)
            self.assertEqual(profile[k],value)
        self.assertEqual(self.store.get(key),s)

        # A rejected batch with incompatible fragments still uses the real group IDs.
        s['draft_groups'][1]['batch']['identity'] = 'different'
        s.update(status='author_rejected',error='分组未通过',failed_groups={'1':'未通过校验','3':'材料不足'})
        self.store.save(s,'保留不相容的分组')
        view = self.show(key)
        self.assertEqual([g['group'] for g in view['separateGroups']],[2,4])
        self.assertEqual(view['separateGroups'][1]['quotas'],parts[3]['quotas'])
        self.assertFalse(view['partialRows'] or view['editable'] or view['exportable'])
        self.assertTrue(profile_job(self.store,key)['merge_error'])

    def test_partial_blind_receipts_are_visible_but_do_not_finish_groups(self):
        doc = read_json(ROOT/'assets/example.json')
        state = dict(mode='create', target=14, limit=10, parts=[dict(turns=7)]*2, frozen={}, status='paused',
                     draft_group_ids=[2], draft_groups=[doc],
                     blind_partial={'2':{FIRST:{'group':2}, SECOND:{'group':1}, 'invalid':{'group':2}},
                                    '1':{FIRST:{'group':1}}})
        before = deepcopy(state)
        view = batch_view(state)
        self.assertEqual(view['blindSavedTurns'], 1)
        self.assertEqual([g['blindTurns'] for g in view['groups']], [0, 1])
        self.assertFalse(view['groups'][1]['blind'])
        self.assertEqual(view['blind_groups_done'], [])
        self.assertEqual(view['blind_group_turns'], 0)
        self.assertEqual(state, before)
        state['failed_groups'] = {'2':'组内校验未通过'}
        self.assertEqual(batch_view(state)['blindSavedTurns'], 0)

    def test_merged_progress_counts_original_blind_groups_and_reused_rows(self):
        parts = [dict(turns=1,request='提醒管理') for _ in range(2)]
        key = job(self.store,'核验合并后进度',self.provider,request='提醒管理',
                  mode='create',parts=parts,turns=2,limit=10)['id']
        state = Engine(self.store,self.provider).run(key)
        self.assertTrue(state['doc'])
        self.assertNotIn('draft_groups',state)
        view = self.show(key)
        profile = profile_job(self.store,key)
        for record in (view,profile):
            self.assertEqual(record['draft_group_ids'],[1,2])
            self.assertEqual(record['blind_groups_done'],[1,2])
            self.assertEqual(record['blind_group_turns'],2)
            self.assertFalse(record['failed_groups'])
        self.assertFalse(view['partial'] or view['partialNumbering'])
        self.assertEqual((view['reused']['blind'],profile['reused_rows']['blind']),(2,2))
        self.assertEqual(profile['estimated_blind_groups_for_saved_rows'],[1,1])
        self.assertEqual(sum(profile['blind_batch_sizes']),2)
        self.assertEqual(profile['by_role']['blind'],2-profile['cross_group_blind_requests'])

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

    def test_related_rulings_match_direct_dependencies_in_preview(self):
        doc = read_json(ROOT/'assets/example.json')
        third = 'Session-003/T01'
        doc['cases'][2]['turns'][0]['sources'] = [FIRST]
        issues = [dict(key=key, decision='repair') for key in (FIRST, SECOND, third)]
        issues.append(dict(key=FIRST, decision='human'))
        state = dict(mode='create', doc=doc, target=7, limit=10, frozen={}, issues=issues, status='preview')
        self.assertEqual(batch_view(state)['rulingLinks'], {third: [FIRST]})
        state['candidates'] = {third: {}}
        self.assertEqual(batch_view(state)['rulingLinks'], {})
        issues.append(dict(key='', decision='human'))
        self.assertEqual(batch_view(state)['rulingLinks'], {SECOND: ['']})
        state['mode'] = 'audit'
        self.assertEqual(batch_view(state)['rulingLinks'], {})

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

    def test_detached_initial_workbook_and_report_remain_read_only(self):
        provider = self.provider
        key = job(self.store, '拆包只读', provider, mode='create', request='提醒管理', turns=2, limit=1)['id']
        first = Engine(self.store, provider).run(key)
        _, raw = self.handler.quality_task(dict(op='download', job=key, revision=first['version'], kind='initial'))
        with ZipFile(BytesIO(raw)) as archive:
            sheet, grid, report = (archive.read(name) for name in ('dataset.xlsx', 'dataset.json', 'report.json'))
        local = Work()
        for files in ({'改名.xlsx':sheet}, {'表.json':grid,'附录.json':report},
                      {'dataset.json':grid,'dataset.xlsx':sheet}):
            local.load(files)
            self.assertTrue(local.quality_pending)
            self.assertFalse(local.snapshot()['canEdit'])
            with self.assertRaisesRegex(ValueError, '只读'):
                local.change(dict(action='preflight'))
        book = load_workbook(BytesIO(sheet))
        try:
            def restore():
                buf = BytesIO()
                book.save(buf)
                local.load({'test.xlsx':buf.getvalue()})
                return local.snapshot()['doc']['quality_pending']['kind']
            book.properties.identifier = None
            self.assertEqual(restore(), 'initial_report')  # 旧版首审工作簿
            book.active.title = '普通原题'
            self.assertEqual(restore(), 'migration')   # 受保护的普通工作簿
            book.active.title = '首审原稿'
            book.active.protection.sheet = False
            self.assertEqual(restore(), 'migration')   # 同名普通分页
            book.properties.identifier = 'bumi-initial-report-v1'
            book.active.title = '已改名'
            self.assertEqual(restore(), 'initial_report')
        finally:
            book.close()
        unrelated = json.loads(report)
        unrelated['rows'][0]['text'] = '另一批数据'
        local.load({'表.json':grid,'附录.json':json.dumps(unrelated).encode()})
        self.assertEqual(local.snapshot()['doc']['quality_pending']['kind'], 'migration')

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

    def test_local_revision_requires_an_integer_before_mutating(self):
        sid, work = self.server.current(None, True)
        self.assertEqual(work.version, 1)
        handler = self.handler
        handler.path = '/api'
        handler.connection = Mock()
        for version, expected in ((True, 409), (1.0, 409), ('1', 409), (1, 200)):
            body = json.dumps(dict(action='recheck', sid=sid, version=version)).encode()
            handler.rfile = BytesIO(body)
            handler.headers = Message()
            handler.headers['Content-Type'] = 'application/json'
            handler.headers['Content-Length'] = str(len(body))
            handler.headers['X-Bumi'] = self.server.token
            with patch.object(handler, 'local', return_value=True), patch.object(handler, 'respond') as respond:
                handler.do_POST()
                self.assertEqual(respond.call_args.args[0], expected)
                self.assertEqual(work.version, 2 if expected == 200 else 1)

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
