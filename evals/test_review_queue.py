"""Confirmation, resumable generation and release invariants for the primary batch."""
import json
import tempfile
import unittest
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from test_dual import ROOT, Fixture, Store, job, Engine, digest, flatten, read_json, snapshot, Unavailable
from batch_plan import merge
from review_queue import mutate, download

FIRST = 'Session-001/T01'
SECOND = 'Session-002/T01'


def different(doc):
    return json.loads(json.dumps(doc, ensure_ascii=False).replace('去西门取件', '下班后买水果'))


class FirstGroup(Fixture):
    """Differentiate the first review from the subsequent complete batch."""
    interrupted = False
    flagged = False
    def call(self, role, prompt, data):
        if role == 'author' and isinstance(data, dict) and data['group'] == 2 and not self.interrupted:
            self.interrupted = True
            raise Unavailable('模拟第二组开始时被中断')
        result, receipt = super().call(role, prompt, data)
        if role == 'author' and isinstance(data, dict) and data['group'] == 2:
            result['draft'] = different(result['draft'])
        if role == 'review' and not self.flagged:
            self.flagged = True
            result['items'][0]['issues'].append(dict(category='defect', severity='P1', field='reply',
                reason='回复未说明多条时不能写入', example='多个目标时误写', fix='补充追问路径', decision='repair'))
        if role == 'repair':
            for src, edit in zip(data, result['edits']):
                edit['changes'].update(text=src['turn']['text'].replace('要是有好几条', '如果有好几条'),
                                       reply=src['turn']['reply']+'有多条时我会先问你。')
        receipt['output'] = digest(result)
        return result, receipt


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = Store(self.path, 'local')
        self.p = Fixture()
        self.engine = Engine(self.store, self.p)
        self.good = read_json(ROOT/'assets/reminder-draft.json')
        self.bad = deepcopy(self.good)
        flatten(self.bad)[FIRST]['branches'][0]['predicate']['all'][1]['value'] = 2

    def begin(self, doc, **kwargs):
        k = job(self.store, '批次', self.p, doc, **kwargs)['id']
        return self.engine.run(k)

    def test_repair_respects_read_only_material_and_tool_schema(self):
        import repair_policy
        before={'text':'十分钟后提醒我取件'}
        for change,expected in [
                ({'evidence_plan':{}},'evidence_plan'),
                ({'tool_policy':{'mode':'forbid','calls':[]}},'tool_policy.mode'),
                ({'tool_policy':{'mode':'required','calls':[{'name':'create_reminder'}]}},'arguments')]:
            with self.assertRaisesRegex(ValueError, FIRST+'.*'+expected):
                repair_policy.validate_structure(FIRST,before,dict(before,**change))
        repair_policy.validate_structure(FIRST,before,dict(before,tool_policy={'mode':'forbidden','calls':[]}))
        self.assertEqual(before,{'text':'十分钟后提醒我取件'})

    def test_first_group_issue_then_resume(self):
        p = FirstGroup()
        k = job(self.store, '分组', p, request='提醒管理', mode='create', turns=2, limit=1, report_first=False)['id']
        with self.assertRaisesRegex(Unavailable, '模拟第二组'):
            Engine(self.store, p).run(k)
        state = self.store.get(k)
        self.assertEqual(state['draft_group_ids'],[1])
        self.assertEqual(state['blind_groups_done'],[1])
        self.assertNotIn('review',[role for role,_ in p.calls])
        self.assertEqual(len(state['draft_groups']), 1)
        engine = Engine(Store(self.path, 'local'), p)
        state = engine.run(k)
        self.assertEqual(len(self.store.list_jobs()), 1)
        self.assertEqual([x['group'] for r,x in p.calls if r=='author' and isinstance(x,dict)], [1,2])
        self.assertEqual(list(flatten(state['doc'])), [FIRST, SECOND])
        self.assertEqual(state['status'], 'preview', state.get('error', state['issues']))
        self.assertEqual(state['reused'],dict(blind=2,review=0))
        self.assertEqual(len(state['review']), 2)
        self.assertEqual(state['candidates'][FIRST]['kind'], 'rewrite')
        self.assertEqual(state['source'], state['doc'])
        self.assertEqual(set(state['candidates']), {FIRST})
        self.assertFalse(snapshot(self.store, k)['exportable'])
        with self.assertRaises(ValueError):
            download(self.store, k, state['version'], 'work', None)
        pending = mutate(self.store, k, state['version'], 'apply', keys=[FIRST])
        self.assertEqual(flatten(pending['doc'])[FIRST], state['candidates'][FIRST]['after'])
        result = engine.run(k)
        self.assertEqual(result['status'], 'passed', result['issues'])
        self.assertEqual(len(result['seals']), 2)
        self.assertEqual(result['reused'],dict(blind=1,review=1))
        self.assertEqual(len([x for r,x in p.calls if r == 'blind']), 3)

    def test_partial_confirm_reopens_full_batch_and_rejects_old_page(self):
        state = self.begin(merge([self.bad, different(self.bad)]))
        k, version = state['id'], state['version']
        self.assertEqual(state['status'], 'preview')
        self.assertFalse(self.store.tips())
        self.assertEqual(set(state['candidates']), {FIRST, SECOND})
        self.assertEqual(state, self.engine.run(k))
        for invalid in ([], [FIRST,FIRST], ['missing']):
            with self.assertRaises(ValueError):
                mutate(self.store, k, version, 'apply', keys=invalid)
        n = len(self.p.calls)
        pending = mutate(self.store, k, version, 'apply', keys=[FIRST])
        self.assertEqual(len(self.p.calls), n)
        self.assertFalse(pending['seals'])
        self.assertFalse(pending.get('candidates'))
        self.assertEqual(flatten(pending['doc'])[FIRST], state['candidates'][FIRST]['after'])
        self.assertEqual(flatten(pending['doc'])[SECOND], state['candidates'][SECOND]['before'])
        with self.assertRaises(ValueError):
            mutate(self.store, k, version, 'apply', keys=[SECOND])
        again = self.engine.run(k)
        self.assertEqual(set(again['candidates']), {SECOND})
        self.assertEqual(set(again['seals']), {FIRST, SECOND})
        mutate(self.store, k, again['version'], 'apply', keys=[SECOND])
        self.assertEqual(self.engine.run(k)['status'], 'passed')

    def test_manual_edits_revoke_previews_and_preserve_scope(self):
        state = self.begin(merge([self.bad, different(self.bad)]))
        k, v = state['id'], state['version']
        manual = dict(state['candidates'][FIRST]['after'], reply='有多条时，我会先问清楚要改哪一条。')
        for patch in [dict(manual, text='改写原题'), dict(manual, task='知识问答'),
                      dict(manual, other='未定义字段'), dict(manual, points={})]:
            with self.assertRaises(ValueError):
                mutate(self.store,k,v,'edit',key=FIRST,turn=patch,reason='以唯一匹配条件为依据。')
        next_state = mutate(self.store,k,v,'edit',key=FIRST,turn=manual,reason='按本轮回复约束确认。')
        self.assertEqual(next_state['status'], 'pending')
        with self.assertRaisesRegex(ValueError, '已更新'):
            mutate(self.store,k,v,'apply',keys=[FIRST,SECOND])
        refreshed = self.engine.run(k)
        self.assertEqual(flatten(refreshed['doc'])[FIRST]['reply'], manual['reply'])
        self.assertEqual(set(refreshed['candidates']), {SECOND})

    def test_feedback_invalidates_release_and_retracts_tips(self):
        state = self.begin(self.bad)
        k = state['id']
        mutate(self.store,k,state['version'],'apply',keys=[FIRST])
        passed = self.engine.run(k)
        self.assertTrue(self.store.tips())
        self.assertTrue(snapshot(self.store,k)['exportable'])
        _, raw = download(self.store,k,passed['version'],'work',None)
        with ZipFile(BytesIO(raw)) as z:
            self.assertTrue({'draft.json','dataset.xlsx'} <= set(z.namelist()))
            self.assertFalse(any('history' in f for f in z.namelist()))
            self.assertEqual(json.loads(z.read('draft.json')),passed['doc'])
            self.assertEqual(set(z.namelist()),{'dataset.xlsx','draft.json','质检摘要.html','manifest.json'})
            local = json.loads(z.read('manifest.json'))
            from hashlib import sha256
            self.assertEqual(local['files'],{f:sha256(z.read(f)).hexdigest() for f in z.namelist() if f!='manifest.json'})
            self.assertIn('未做平台离线预检',local['checks'])
            self.assertEqual(local['turns'],len(passed['review']))
            self.assertIn('未做平台离线预检',z.read('质检摘要.html').decode())
        with self.assertRaises(ValueError):
            mutate(self.store,k,passed['version'],'flag',key=FIRST,reason='。')
        flagged = mutate(self.store,k,passed['version'],'flag',key=FIRST,reason='需要核对重复写入行为。')
        self.assertEqual(flagged['status'], 'repair')
        self.assertFalse(self.store.tips())
        self.assertFalse(snapshot(self.store,k)['exportable'])
        for v in (passed['version'],flagged['version']):
            with self.assertRaises(ValueError):
                download(self.store,k,v,'work',None)
        waiting = self.engine.run(k)
        self.assertEqual(waiting['status'], 'waiting')
        self.assertIn('需要核对重复写入行为', str(self.p.calls[-1]))
        self.assertFalse(self.store.tips())

    def test_unrelated_edit_cannot_resolve_a_dispute(self):
        self.p.dispute = True
        state = self.begin(merge([self.good, different(self.good)]))
        k = state['id']
        self.assertEqual(state['status'], 'waiting')
        changed = dict(flatten(state['doc'])[FIRST], reply='已经改好并复查过，提醒时间是四十五分钟后。')
        mutate(self.store,k,state['version'],'edit',key=FIRST,turn=changed,reason='对照回查结果调整示范措辞。')
        self.p.dispute = False
        latest = self.engine.run(k)
        self.assertEqual(latest['status'], 'waiting')
        # Editing a demonstration answer neither supplies the missing permission
        # on this row nor settles a dispute on the other one.
        self.assertEqual({i['key'] for i in latest['issues']}, {FIRST, SECOND})
        self.assertEqual({i['id'] for i in latest['issues']}, {i['id'] for i in state['issues']})
        self.assertFalse(snapshot(self.store,k)['exportable'])

    def test_feedback_becomes_a_preview_then_a_deidentified_tip(self):
        class Rewriter(Fixture):
            def call(self,role,prompt,data):
                result,receipt = super().call(role,prompt,data)
                if role == 'repair':
                    result['edits'][0]['changes']['reply'] = '已经改好并核对过了，四十五分钟后提醒你。'
                    receipt['output'] = digest(result)
                return result,receipt
        self.p = Rewriter()
        self.engine = Engine(self.store,self.p)
        state = self.begin(self.good)
        k = state['id']
        mutate(self.store,k,state['version'],'flag',key=FIRST,reason='回复应体现核对结果，测试标记仅限本批。')
        preview = self.engine.run(k)
        self.assertEqual(preview['status'], 'preview')
        self.assertEqual(state['doc'], preview['doc'])
        self.assertFalse(self.store.tips())
        mutate(self.store,k,preview['version'],'apply',keys=[FIRST])
        done = self.engine.run(k)
        self.assertEqual(done['status'],'passed')
        self.assertTrue(self.store.tips())
        self.assertNotIn('测试标记',str(self.store.tips()))
        from dual import adjudicate
        undo = adjudicate(self.store,k,done['version'],FIRST,'undo','恢复抽检发现问题时的原始题面。')
        self.assertIn(FIRST,undo['flags'])
        self.assertFalse(self.store.tips())
        self.assertFalse(snapshot(self.store,k)['exportable'])

    def test_protected_read_only_and_demo(self):
        protected = deepcopy(self.good)
        protected['batch']['protect'] = [FIRST]
        for state in (self.begin(protected), self.begin(self.good,mode='audit'), self.begin(self.good,purpose='holdout')):
            with self.assertRaises(ValueError):
                mutate(self.store,state['id'],state['version'],'flag',key=FIRST,reason='核对触发条件。')
        demo = self.begin(self.good,purpose='demo')
        with self.assertRaises(ValueError):
            download(self.store,demo['id'],demo['version'],'work',None)


if __name__ == '__main__':
    unittest.main()
