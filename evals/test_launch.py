"""Local launch smoke tests. No real model request or external server."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))

import launch
from dataset_io import read_json, save
from inspector import Handler
from native_session import Unavailable
from quality_store import Store


class LaunchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg_path = self.root/'设置 1.json'
        self.prefix = ['--config', str(self.cfg_path)]
        self.setup = ['setup', '--root', str(self.root/'项目 1'), '--project', '布米甲']
        self.create = ['create', '--turns', '1', '--request', '建一轮提醒管理题。']

    def args(self, *args):
        return launch.parse(self.prefix+list(args))

    def setup_project(self):
        self.cfg = launch.run(self.args(*self.setup))
        self.store = Store(self.cfg['root'],self.cfg['project'])

    def test_config_is_local_and_invalid_update_preserves_it(self):
        with self.assertRaisesRegex(ValueError, 'setup'):
            launch.run(self.args('list'))
        self.setup_project()
        initial = self.cfg_path.read_bytes()
        self.assertEqual(self.cfg['author'], 'gpt-6.2-sol')
        self.assertEqual(self.cfg['reviewer'], 'gpt-6.3-astra')
        self.assertEqual(self.cfg['timeout'], 900)
        with self.assertRaises(Unavailable):
            launch.run(self.args(*self.setup, '--author', 'same', '--reviewer', 'SAME'))
        bad = self.root/'bad.json'
        save(bad, {'version': 'invalid'})
        with self.assertRaises(ValueError):
            launch.run(self.args(*self.setup, '--tool-contract', str(bad)))
        self.assertEqual(self.cfg_path.read_bytes(),initial)
        self.assertEqual(launch.run(self.args('list')), [])

    def test_foreground_create_selects_its_own_job_and_uses_saved_timeout(self):
        self.setup_project()
        first = launch.create(self.store, self.cfg, self.args(*self.create))
        started = []
        class Stub(launch.Server):
            def start_job(host,key,version):
                started.append((host.default_job,key,version,host.native_timeout,host.auto_run,host.native))
            def handle_request(host):
                raise KeyboardInterrupt
        with patch.object(launch,'Server',Stub), patch.object(launch.webbrowser,'open',return_value=True) as browser:
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                launch.run(self.args(*self.create,'--foreground','--name','测试任务'))
        info=json.loads(stream.getvalue())
        browser.assert_called_once_with(info['url'])
        self.assertNotEqual(info['job'],first)
        self.assertTrue(info['url'].endswith('/?job='+info['job']))
        state = self.store.get(info['job'])
        self.assertEqual(started,[(info['job'],info['job'],state['version'],900,True,True)])
        self.assertEqual(state['request'],'建一轮提醒管理题。')
        self.assertEqual(state['name'],'测试任务')
        self.assertEqual(state['target'],1)
        self.assertEqual(state['mode'],'create')
        self.assertIsNone(launch.active(self.store, info['job']))

    def test_bad_request_does_not_start_a_job(self):
        self.setup_project()
        plan=self.root/'bad-plan.json'
        save(plan,[dict(turns=2)])
        with self.assertRaises(ValueError):
            launch.run(self.args(*self.create,'--plan',str(plan)))
        self.assertFalse(self.store.list_jobs())

    def test_check_plan_previews_exact_auto_split_without_submitting(self):
        self.setup_project()
        quotas = self.root / 'global.json'
        save(quotas, {'scenes':{'知识与学习':50}})
        opts = ('--turns','50','--workers','8','--quotas',str(quotas),'--request','知识问答')
        with patch.dict(os.environ, BUMI_AUTHOR_WORKERS='8', BUMI_WORKERS='2'):
            preview = launch.run(self.args('check-plan', *opts))
            self.assertEqual(preview['model_requests_sent'],0)
            self.assertFalse(self.store.list_jobs())
            self.assertEqual(preview['author_workers'],8)
            self.assertEqual(os.environ['BUMI_WORKERS'],'2')
            self.assertEqual([p['turns'] for p in preview['plan']], [7,7]+[6]*6)
            self.assertEqual([p['quotas']['scenes']['知识与学习'] for p in preview['plan']], [7,7]+[6]*6)
            key = launch.create(self.store, self.cfg, self.args('create', *opts))
            self.assertEqual(self.store.get(key)['frozen']['plan'],preview['plan'])

    def test_worker_limits_are_creation_only(self):
        with contextlib.redirect_stderr(io.StringIO()):
            for value in ('0', '9', '1.5'):
                with self.subTest(workers=value), self.assertRaises(SystemExit):
                    self.args(*self.create, '--workers', value)
            for option in (['--workers','4'], ['--adaptive']):
                with self.subTest(option=option), self.assertRaises(SystemExit):
                    self.args('resume', 'original', *option)

    def test_workers_frozen_without_leaking_cli_overrides(self):
        self.setup_project()
        with patch.dict(os.environ, BUMI_WORKERS='1', BUMI_ADAPTIVE='0'):
            for width in (3, 4, 6, 8):
                options = ['--workers', str(width)] + (['--adaptive'] if width == 8 else [])
                key = launch.create(self.store, self.cfg, self.args(*self.create, *options))
                frozen = self.store.get(key)['frozen']
                self.assertEqual((frozen['workers'], frozen['adaptive']), (width, width == 8))
                self.assertEqual(frozen['timeout'], self.cfg['timeout'])
            with self.assertRaises(ValueError):
                launch.create(self.store, self.cfg, self.args(*self.create, '--workers', '6', '--adaptive', '--turns', '0'))
            self.assertEqual((os.environ['BUMI_WORKERS'], os.environ['BUMI_ADAPTIVE']), ('1', '0'))
            inherited = launch.create(self.store, self.cfg, self.args(*self.create))
            self.assertEqual(self.store.get(inherited)['frozen']['workers'], 1)
            del os.environ['BUMI_WORKERS'], os.environ['BUMI_ADAPTIVE']
            default = launch.create(self.store, self.cfg, self.args(*self.create))
            self.assertEqual(self.store.get(default)['frozen']['workers'], 8)
            self.assertFalse(self.store.get(default)['frozen']['adaptive'])

    def test_reused_inspector_uses_each_jobs_timeout_and_rejects_old_protocol(self):
        self.setup_project()
        with launch.Server(0, quality=self.store, native=True) as server, patch.object(launch.dual, 'Engine') as engine:
            server.native_timeout = 60
            for timeout in (900, 45):
                key = launch.create(self.store, dict(self.cfg, timeout=timeout), self.args(*self.create))
                state = self.store.get(key)
                started = Event()
                engine.return_value.run.side_effect = lambda *a, **kw: started.set()
                server.start_job(key, state['version'])
                self.assertTrue(started.wait(5))
                self.assertEqual(engine.call_args.args[1].timeout, timeout)
            other = launch.create(self.store, self.cfg, self.args(*self.create))
            prior = self.store.get(other)
            with patch.object(launch.dual, 'protocol', return_value='another-version'), self.assertRaisesRegex(ValueError, '程序版本'):
                server.start_job(other, prior['version'])
            self.assertEqual(prior, self.store.get(other))
            self.assertEqual(engine.call_count, 2)

    def test_pre_upgrade_job_requires_the_original_launcher(self):
        self.setup_project()
        old = '4de19fa29cd00b60e7e9e0eb82bbeb574aa2dccb924856b96d2e049f7e0226ab'
        with patch.object(launch.dual, 'protocol', return_value=old):
            key = launch.create(self.store, self.cfg, self.args(*self.create))
        original = self.store.get(key)
        with patch.dict(os.environ, CODEX_HOME=str(self.root)), patch.object(launch.subprocess, 'call', return_value=0) as archived:
            args = self.args('resume', key, '--no-browser')
            with self.assertRaisesRegex(ValueError, '冻结版本'):
                launch.run(args)
            archived.assert_not_called()
            path = launch.default_config().parent/'versions'/old[:16]/'scripts'/'launch.py'
            path.parent.mkdir(parents=True)
            path.touch()
            with self.assertRaisesRegex(ValueError, '冻结版本'):
                launch.run(args)
            archived.assert_not_called()
            root = path.parent.parent
            for name in ('assets/example.json','assets/tool-parameters.json','assets/reminder-draft.json',
                         'references/tools.md','references/scoring.md','inspector/quality.js','scripts/dual.py'):
                target=root/name
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text('fixture',encoding='utf8')
            signature=launch.archived_versions.runtime_digest(root)
            with patch.dict(launch.archived_versions.ARCHIVES,{old:signature}):
                launch.run(args)
                self.assertEqual(archived.call_args.args[0][4], str(path))
                self.assertIn(key, archived.call_args.args[0])
                launch.run(self.args('revise',key,'--revision','1','--keys','Session-001/T01','--no-browser'))
                self.assertEqual(archived.call_args.args[0][-4:],['--revision','1','--keys','Session-001/T01'])
                for name in ('scripts/launch.py','scripts/dual.py','inspector/quality.js','references/tools.md'):
                    target = root/name
                    previous = target.read_bytes()
                    target.write_bytes(b'changed')
                    with self.assertRaisesRegex(ValueError, '冻结版本'):
                        launch.run(args)
                    target.write_bytes(previous)
                self.assertEqual(archived.call_count,2)
        self.assertEqual(original, self.store.get(key))

    def test_read_commands_never_create_or_migrate_databases(self):
        cfg = launch.run(self.args(*self.setup))
        db = launch.project_root(cfg['root'],cfg['project'])/'quality.sqlite3'
        self.assertEqual(launch.run(self.args('list')),[])
        self.assertFalse(db.exists())
        self.setup_project()
        key = launch.create(self.store,self.cfg,self.args(*self.create))
        with self.store.connect() as conn:
            conn.execute('DROP TABLE perf')
            conn.execute('DROP TABLE progress')
        before = db.read_bytes()
        self.assertEqual(launch.run(self.args('list'))[0]['id'],key)
        self.assertEqual(launch.run(self.args('profile',key,'--requests'))['requests'],[])
        with self.assertRaisesRegex(ValueError,'首审报告'):
            launch.run(self.args('report',key,'--out',str(self.root/'missing.zip')))
        self.assertEqual(db.read_bytes(),before)

    def test_profile_and_inspector_read_live_metrics_without_modifying_job(self):
        self.setup_project()
        key = launch.create(self.store, self.cfg, self.args(*self.create, '--workers', '6', '--adaptive'))
        before = self.store.get(key)
        stats = dict(elapsed_s=73.25, active=2, queued=1, peak=4, limit=6, effective=3,
                     retries=1, limited=1, reason='已降至 3 路', ready=False, eligible=0, previewed=0, human=0)
        with launch.Server(0, quality=self.store) as server, patch('performance.summary', return_value=stats):
            handler = Handler.__new__(Handler)
            handler.server = server
            profile = launch.run(self.args('profile', key))
            current = handler.quality_task(dict(op='show', job=key))['current']
            self.assertNotIn('requests', profile)
            self.assertEqual(profile['performance'], stats)
            self.assertEqual(profile['model_requests_sent'], 0)
            self.assertEqual(current['performance'], stats)
            self.assertTrue(current['adaptive'])
            self.assertEqual(current['timeout'], self.cfg['timeout'])
            update = handler.quality_task(dict(op='poll', job=key))
            self.assertEqual(update['performance'], stats)
            self.assertNotIn('rows', update)
            self.assertNotIn('requests', update)
            records = [dict(kind='run'), dict(kind='request', ok=False, first_text_s=None),
                       dict(kind='notice'), dict(kind='request', ok=True, cached=True)]
            with patch('performance.records', return_value=records):
                details = launch.run(self.args('profile', key, '--requests'))
                self.assertEqual(details['requests'], [records[1], records[3]])
        self.assertEqual(self.store.get(key), before)
        self.assertEqual(self.store.receipts(key), [])

    def test_ready_for_review_opens_without_another_model_request(self):
        self.setup_project()
        key = launch.create(self.store,self.cfg,self.args(*self.create))
        s=self.store.get(key)
        s.update(status='preview')
        self.store.save(s,'受控候选稿')
        def stop(info):
            self.assertEqual(info['job'],key)
            launch.signal(self.store,key,info,'stop')
        with patch.object(launch.Server,'start_job',create=True) as starter:
            launch.serve(self.cfg,key,0,stop)
            starter.assert_not_called()

    def test_stop_marker_can_disappear_before_the_lock_is_released(self):
        self.setup_project()
        with patch.object(self.store, 'executing', side_effect=[ValueError('locked'), contextlib.nullcontext()]):
            self.assertIsNone(launch.active(self.store, '0'*32))

    def test_background_reopen_uses_existing_server_and_stop_cleans_up(self):
        self.setup_project()
        key = launch.create(self.store,self.cfg,self.args(*self.create))
        state=self.store.get(key)
        # Non-runnable state: the detached test never sends anything to a provider.
        state.update(status='waiting')
        self.store.save(state,'受控等待')
        args=[sys.executable,'-B','-X','utf8',str(ROOT/'scripts/launch.py'),*self.prefix]
        def command(*cmd):
            run=subprocess.run([*args,*cmd],capture_output=True,encoding='utf8',timeout=35)
            self.assertEqual(run.returncode,0,run.stderr)
            return json.loads(run.stdout)
        try:
            first=command('resume',key,'--no-browser')
            self.assertEqual(first,command('resume',key,'--no-browser'))
            self.assertTrue(first['url'].startswith('http://127.0.0.1:'))
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(first['url'],timeout=5) as response:
                self.assertEqual(response.status,200)
                self.assertIn(b'quality.js',response.read())
            self.assertEqual(self.store.receipts(key),[])
        finally:
            command('stop',key)
            end=time.monotonic()+8
            while launch.active(self.store,key) and time.monotonic()<end:
                time.sleep(.1)
        self.assertIsNone(launch.active(self.store,key))

    def test_background_job_outlives_parent_and_resumes_after_pause(self):
        self.setup_project()
        # Only this isolated test entry imports scripted replies. A barrier proves the
        # launcher has exited before a worker reads its first authoring response.
        shim = self.root/'controlled.py'
        shim.write_text('''from pathlib import Path
import runpy,sys,time
root = Path('''+repr(str(ROOT))+''')
sys.path[:0] = [str(root/'scripts'),str(root/'evals')]
import launch
from native_session import Native,Unavailable
from test_dual import Fixture
temp = Path(__file__).parent
def call(self,role,prompt,data):
    deadline = time.monotonic()+20
    while not (temp/'parent-exited').exists():
        if time.monotonic()>=deadline:
            raise Unavailable('未收到启动确认')
        time.sleep(.05)
    if role=='blind' and not (temp/'continue').exists():
        raise Unavailable('受控中断')
    fake = Fixture()
    fake.author,fake.reviewer = self.author,self.reviewer
    return fake.call(role,prompt,data)
Native.call = call
Native.reply_trials = False  # Minimal transport for the process-lifecycle test.
if sys.argv[1:]==['_serve']:
    runpy.run_path(str(root/'scripts/launch.py'), run_name='__main__')
else:
    launch.__file__ = __file__
    launch.run(launch.parse())
''', encoding='utf8')
        def run(*args):
            proc = subprocess.run([sys.executable,'-B','-X','utf8',str(shim),*self.prefix,*args,'--no-browser'],
                                  capture_output=True,encoding='utf8',timeout=35)
            self.assertEqual(proc.returncode,0,proc.stderr)
            return json.loads(proc.stdout)
        info = run(*self.create, '--workers', '4', '--adaptive')
        key = info['job']
        def wait_for(status):
            deadline = time.monotonic()+20
            while time.monotonic()<deadline:
                state = self.store.get(key)
                if state['status']==status:
                    return
                time.sleep(.1)
            self.fail((state['status'],state.get('error'),state.get('issues')))
        try:
            (self.root/'parent-exited').touch()
            wait_for('paused')
            self.assertIn('受控中断', self.store.get(key)['error'])
            (self.root/'continue').touch()
            self.assertEqual(run('resume',key),info)
            wait_for('passed')
            self.assertEqual([r['role'] for r in self.store.receipts(key)],['author','blind','review'])
        finally:
            launch.run(self.args('stop',key))
            end=time.monotonic()+8
            while launch.active(self.store,key) and time.monotonic()<end:
                time.sleep(.1)
        report = launch.run(self.args('profile', key, '--requests'))
        self.assertEqual(report['performance']['limit'], 4)
        self.assertTrue(report['performance']['ready'])
        self.assertIsNotNone(report['performance']['elapsed_s'])
        self.assertEqual([(r['role'], r['ok']) for r in report['requests'] if r['issued']],
                         [('author', True), ('blind', False), ('blind', True), ('review', True)])

    def test_catalog_requires_codex(self):
        with patch.object(launch.shutil,'which',return_value=None),self.assertRaises(Unavailable):
            launch.run(self.args('models'))

    def test_catalog_is_paginated_and_does_not_start_turns(self):
        received=[]
        class Pipe(io.BytesIO):
            def write(self,data):
                received.append(json.loads(data))
                return super().write(data)
        class Catalog:
            stdout=io.BytesIO(b'{"id":1,"result":{}}\n{"id":2,"result":{"data":[{"model":"a"}],"nextCursor":"more"}}\n'
                              b'{"id":2,"result":{"data":[{"model":"b"}]}}\n')
            stdin=Pipe()
            def wait(self,timeout):
                return 0
        with patch.object(launch.shutil,'which',return_value='codex'),patch.object(
                launch.subprocess,'Popen',return_value=Catalog()):
            self.assertEqual(launch.models(),['a','b'])
        self.assertEqual([entry['method'] for entry in received],['initialize','initialized','model/list','model/list'])
        self.assertEqual(received[-1]['params']['cursor'],'more')


if __name__=='__main__':
    unittest.main()
