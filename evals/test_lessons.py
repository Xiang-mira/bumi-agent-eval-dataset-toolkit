"""No network, external platform or actual user history is used."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))

import lessons
from dataset_io import read_json, save
from inspector_work import Work
from feedback import run


class FeedbackLoop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, BUMI_LESSONS_DIR=str(self.dir/'history'))
        env.start()
        self.addCleanup(env.stop)
        self.good = read_json(ROOT/'assets/reminder-draft.json')
        self.bad = deepcopy(self.good)
        self.turn = self.bad['cases'][0]['turns'][0]
        self.turn['difficulty'] = '低'
        self.good['cases'][0]['turns'][0]['review'] = '唯一时需要三步，多条时应追问而不改动。'
        save(self.dir/'bad.json', self.bad)
        save(self.dir/'good.json', self.good)

    def cli(self, *args):
        return subprocess.run([sys.executable, '-B', '-X', 'utf8', *args], cwd=ROOT, check=True,
                              capture_output=True, encoding='utf8').stdout

    def test_new_batch_uses_verified_correction(self):
        self.cli('scripts/bumi.py', 'audit', self.dir/'good.json', '--out', self.dir/'audit')
        self.assertFalse(lessons.path().exists())
        args = ('scripts/lessons.py', 'confirm', self.dir/'bad.json', self.dir/'good.json')
        self.assertEqual(json.loads(self.cli(*args))['new'], 1)
        self.assertEqual(json.loads(self.cli(*args))['new'], 0)
        items = json.loads(self.cli('scripts/lessons.py', 'list', '--task', '提醒管理'))
        self.assertEqual(items[0]['code'], 'DIFF-03')
        self.assertEqual(lessons.checklist(['设备管理']), [])
        self.cli('scripts/bumi.py', 'build', self.dir/'good.json', '--out', self.dir/'built')
        self.assertEqual(read_json(self.dir/'built/author-checklist.json'), items)
        self.assertNotIn('西门取件'.encode(), lessons.path().read_bytes())
        self.assertNotIn('Session-001'.encode(), lessons.path().read_bytes())

    def test_only_confirmed_and_rechecked(self):
        w = Work()
        self.assertFalse(w.snapshot()['lessonCandidates'])
        w.load({'x.json': (self.dir/'bad.json').read_bytes()})
        with self.assertRaises(ValueError):
            w.change(dict(action='remember', confirmed=True))
        action = dict(action='turn', ci=0, ti=0, value=self.good['cases'][0]['turns'][0])
        p = w.change(action)
        state = w.change(dict(action, stamp=p['stamp'], commit=True))
        self.assertEqual(state['lessonCandidates'][0]['code'], 'DIFF-03')
        self.assertFalse(lessons.path().exists())
        with self.assertRaises(ValueError):
            w.change(dict(action='remember'))
        result = w.change(dict(action='remember', confirmed=True))
        self.assertEqual(result['learnedCount'], 1)
        self.assertFalse(result['lessonCandidates'])
        self.assertTrue(w.change(dict(action='undo'))['blocked'])

    def test_order_return_is_not_confirmation(self):
        w = Work()
        w.load({'x.json': (self.dir/'bad.json').read_bytes()})
        name, raw = w.attachment(dict(action='handoff'))
        (self.dir/name).write_bytes(raw)
        run('return', self.dir/name, self.dir/'response', self.dir/'good.json')
        feedback = read_json(self.dir/'response/修订副本/history/feedback.json')
        self.assertEqual(feedback['changed'], ['Session-001/T01'])
        self.assertEqual(feedback['cleared'], [dict(turn='Session-001/T01', code='DIFF-03')])
        self.assertTrue(feedback['ready'])
        self.assertFalse(lessons.path().exists())

    def test_scope_unresolved_and_waiver_are_not_lessons(self):
        with self.assertRaises(ValueError):
            lessons.confirm(self.good, self.bad)
        protected = deepcopy(self.bad)
        protected['batch']['protect'] = ['Session-001']
        with self.assertRaises(ValueError):
            lessons.confirm(protected, self.good)
        item = deepcopy(self.good)
        item['cases'][0]['turns'][0]['text'] += '只查不改。'
        issue, = lessons.diagnose(item)
        reviewed = deepcopy(item)
        reviewed['batch']['resolutions'] = {issue['id']: '确认引号内为原话，不属于本轮授权。'}
        self.assertEqual(lessons.confirm(item, reviewed)['new'], 0)
        self.assertFalse(lessons.path().exists())

    def test_custom_semantic_lesson(self):
        changed = deepcopy(self.good)
        changed['cases'][0]['turns'][0]['reply'] = '我已核对，四十五分钟后提醒你去西门取件。'
        changed['cases'][0]['turns'][0]['review'] = '必须核实目标，不能暗示未证实的时间。'
        note = dict(turn='Session-001/T01', cause='起算点含混。', prevent='逐项核对时间基准。', allowed='允许不同说法。')
        with self.assertRaises(ValueError):
            lessons.confirm(self.good, changed, dict(note, prevent=self.turn['text']))
        result = lessons.confirm(self.good, changed, note)
        self.assertEqual(result['new'], 1)
        self.assertEqual(lessons.checklist()[0]['cause'], note['cause'])

    def test_retired_tips_and_rule_versions_never_return_to_production(self):
        from quality_store import Store, dump
        from rulebook import CATALOG
        project = Store(self.dir, 'versioned-rules')
        valid = dict(code='BR-08', task='提醒管理', prevent='检查唯一性。', allowed='不改时允许读取。')
        stale = [dict(valid, prevent=text) for text in (
            '记忆题必须放在表尾。', '预置记忆可跳过间隔。', '只看调用次数定档。', '意图理解单列。')]
        stale.extend([dict(valid, task='记忆检索'), dict(valid, code='MEM-04')])
        lessons.store(self.good, [*stale, valid])
        self.assertEqual(lessons.checklist(), [dict(valid, batches=1)])
        previous = dict(spec=dict(CATALOG['BR-08'], expected=[False]*4))
        with project.connect() as db:
            project._reference(db, 'batch', [*stale, valid], 'corrected', 1)
            db.execute('INSERT INTO rules VALUES(?,?,?,?)', ('BR-08', 1, 'active', dump(previous)))
            self.assertEqual(project._propose(db, stale), [])
        summary = project.knowledge()
        self.assertEqual(summary['tips'], [dict(valid,batches=1)])
        self.assertEqual(len(summary['retired']), len(stale)+1)
        self.assertFalse(project.rules())
        self.assertEqual(project.rules(False)[0]['state'], 'retired')
        self.assertEqual(project.all_versions()[0]['state'], 'active')
        self.assertEqual(set(summary['layers']), {'业务规则', '历史经验', '例外条件', '候选规则', '正式规则'})
        self.assertEqual(summary['layers']['例外条件'][0]['allowed'], valid['allowed'])
        with project.connect() as db:
            project._propose(db, [valid])
        candidate, = project.knowledge()['layers']['候选规则']
        self.assertEqual(candidate['version'], 2)
        self.assertFalse(project.rules())
        with self.assertRaisesRegex(ValueError,'退役'):
            project.rule_save(candidate,'rollback','尝试退至第一版。',2)

    def test_quality_checks_generalize(self):
        for text in ['改成从现在起四十五分钟后', '调整为 45 分钟后']:
            row = deepcopy(self.good)
            t = row['cases'][0]['turns'][0]
            t['text'] = t['text'].replace('改到四十五分钟后', text)
            self.assertFalse(lessons.diagnose(row))
            t['tool_policy']['calls'][1]['arguments']['delay_seconds'] = 300
            self.assertIn('TOOL-20', {i['code'] for i in lessons.diagnose(row)})
        self.turn['text'] = '只想知道有几条，安排一律照旧，别动它们。'
        self.assertIn('AUTH-02', {i['code'] for i in lessons.diagnose(self.bad)})
        doc = read_json(ROOT/'assets/example.json')
        doc['cases'][0]['turns'][0]['reply'] = '还有九十九本。'
        mem = read_json(ROOT/'evals/memory-draft.json')
        mem['cases'][0]['turns'][0]['text'] += '这件事到这次聊天为止，以后不准留档。'
        self.assertIn('MEM-36', {i['code'] for i in lessons.diagnose(mem)})
        t = doc['cases'][3]['turns'][1]
        status, clock = [v['evidence'][0] for v in t['points']['reply']]
        t['points']['reply'][0]['evidence'] = [clock]
        t['points']['reply'][1]['evidence'] = [status]
        self.assertTrue({'POINT-10', 'SRC-04'} <= {i['code'] for i in lessons.diagnose(doc)})
        t['points']['reply'][0]['evidence'] = [status]
        t['points']['reply'][1]['evidence'] = [clock]
        self.assertNotIn('SRC-04', {i['code'] for i in lessons.diagnose(doc)})
