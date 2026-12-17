"""Cross-batch checks use isolated temporary projects and scripted review only."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_topic_review import area, candidates, dialogue
from test_coverage_plan import Dialogue
from test_dual import Engine, Store, job
from review_state import flatten
import topic_history


def memory(*docs):
    records = [(str(i), doc, {}, i==0) for i, doc in enumerate(docs)]
    with patch.object(topic_history, '_reports', return_value=iter(records)):
        return topic_history.snapshot(None, 'development')


class TopicHistory(unittest.TestCase):
    def test_larger_cluster_still_compared(self):
        items = [[area(item)] for item in ('菜地', '地毯', '花园', '球场', '院子', '地板')]
        for n in (2,3,4,6):
            others = [[dict(task='语言娱乐', text=f'玩游戏{i}')] for i in range(10-n)]
            doc = dialogue(*items[:n], *others)
            result = candidates(doc,{})
            self.assertEqual(len(result), n)
            for key, peers in result.items():
                self.assertLessEqual(len(peers), 2)
                self.assertTrue(all(key in result[p] for p in peers))
        # The frequency fallback also works without a recognized subject.
        item = dict(task='知识问答', text='两包糖果价格相等，数量肯定相等吗？',
                    reply='单价可能不同，无法推出数量相等。',
                    points={'reply':[['比较单价与数量。','误以为价格相等就能保证数量一致。']]})
        large = dialogue(*[[dict(item,text=str(n)+item['text'])] for n in range(100)])
        self.assertEqual(len(candidates(large,{})),100)

    def test_crowded_subject_compares_representatives_not_followups(self):
        a,b,c = [dict(task='知识问答', text=t) for t in
                 ('水杯上的水珠是哪里来的？','解释凝结。','窗子上凝露怎么擦？')]
        self.assertFalse(candidates(dialogue([a,b,c]),{}))
        self.assertEqual(candidates(dialogue([a,b],[c]),{}), {
            'Session-001/T01':['Session-002/T01'], 'Session-002/T01':['Session-001/T01']})

    def test_exact_match_uses_sources_and_nonexact_is_a_hint_only(self):
        doc = dialogue([area('菜地'),area('停车场')])
        prior = memory(doc)
        original = deepcopy(prior)
        self.assertEqual(prior,json.loads(json.dumps(prior)))
        self.assertEqual(len(topic_history.matches(doc,{},prior)), 2)
        changed = dialogue([area('地毯'),area('停车场')])
        matches = topic_history.matches(changed,{},prior)
        self.assertEqual(set(matches),set(flatten(changed)))
        self.assertFalse(any(v['exact'] for v in matches.values()))
        self.assertEqual(matches['Session-001/T01']['topic'], '周长与面积')
        different = dialogue([dict(text='菜地的周长怎么算？', task='知识问答')])
        self.assertFalse(topic_history.matches(different,{},prior))
        self.assertEqual(original,prior)

    def test_no_user_text_tool_or_identifiers_in_frozen_snapshot_or_prompts(self):
        private = '测试姓名-秘密项目编号12345，调用create_reminder。'
        doc = dialogue([dict(area('菜地'), text=private+'周长相等，面积就相等吗？')])
        prior = memory(doc)
        hint = topic_history.avoidance(prior)
        review = topic_history.matches(doc,{},prior)
        self.assertTrue(review['Session-001/T01']['exact'])
        self.assertIn('周长与面积',hint)
        for item in ('秘密项目编号','12345','测试姓名','create_reminder'):
            self.assertNotIn(item, str((prior, hint, review)))
        self.assertNotIn(prior['rows'][0][0],str((hint,review)))
        self.assertNotIn(prior['rows'][0][-1],str((hint,review)))
        self.assertEqual(topic_history.avoidance({'topics':[private]}),'')
        self.assertEqual(topic_history.avoidance({}), '')
        self.assertFalse(topic_history.matches(doc,{},None))

    def test_unmatched_common_task_and_capped_sampling(self):
        def query(text, result):
            return dict(task='设备管理', text=text, reply=result, points={'tools':[
                ['调用 get_robot_status 查当前状态。','没有调用 get_robot_status。']]})
        a = query('告诉我还剩多少电量。','电池还有百分之八十。')
        b = query('查查当前的音量。','当前音量为百分之二十。')
        self.assertFalse(topic_history.matches(dialogue([b]),{},memory(dialogue([a]))))
        docs = [dialogue(*[[area(str(n))] for n in range(200)]) for _ in range(3)]
        prior = memory(*docs)
        self.assertEqual(len(prior['rows']),150)
        self.assertLess(len(json.dumps(prior,ensure_ascii=False).encode()),30000)
        self.assertEqual(memory(*docs),prior)

    def test_previous_batch_is_not_every_sampled_batch(self):
        first,other=dialogue([area('菜地')]),dialogue([area('地毯')])
        history=memory(first,other)
        key='Session-001/T01'
        self.assertTrue(topic_history.matches(first,{},history)[key]['latest'])
        match=topic_history.matches(other,{},history)[key]
        self.assertTrue(match['exact'])
        self.assertFalse(match['latest'])
        self.assertFalse(topic_history.matches(first,{},dict(history,latest=[]))[key]['latest'])

    def test_project_purpose_and_archive_integrity(self):
        with TemporaryDirectory() as root:
            store = Store(root,'project')
            self.assertEqual(topic_history.snapshot(store,'development'),{})
            provider = Dialogue()
            current = job(store,'首审',provider,request='知识问答',mode='create',turns=2,
                          purpose='development',parts=[dict(quality='integrated',turns=2,session_lengths=[2])])
            self.assertEqual(topic_history.snapshot(store,'development'),{})
            state = Engine(store,provider).run(current['id'])
            self.assertIn(state['status'],('reviewed','passed'))
            history = topic_history.snapshot(store,'development')
            self.assertEqual(history['batches'],1)
            self.assertEqual(len(history['rows']),2)
            self.assertEqual(history,topic_history.snapshot(store,'development'))
            self.assertEqual(store.get(state['id']),state)
            self.assertEqual(topic_history.snapshot(Store(root,'neighbor'),'development'),{})
            for purpose in ('production','holdout','demo'):
                self.assertEqual(topic_history.snapshot(store,purpose),{})
            with store.connect() as db:
                db.execute("UPDATE initial_reports SET data=? WHERE job=?",(b'broken',state['id']))
            self.assertEqual(topic_history.snapshot(store,'development'),{})
            self.assertEqual(len(topic_history.matches(state['source'],state['plans'],history)),2)
