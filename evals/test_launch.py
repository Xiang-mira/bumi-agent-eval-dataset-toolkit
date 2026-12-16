"""Local launch smoke tests. No real model request or external server."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))

import launch
from dataset_io import read_json, save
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
        info = run(*self.create)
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
            self.assertEqual([r['role'] for r in self.store.receipts(key)],['author','author','blind','review'])
        finally:
            launch.run(self.args('stop',key))
            end=time.monotonic()+8
            while launch.active(self.store,key) and time.monotonic()<end:
                time.sleep(.1)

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
