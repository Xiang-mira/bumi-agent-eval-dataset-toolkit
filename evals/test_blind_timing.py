"""Local timing checks, including the boundaries seen in the 30-turn revision."""
import json
import tempfile
import unittest

from test_binding_recovery import Fault
from test_dual import Engine, ROOT, Store, job, read_json
import evidence
import qa_contract as qa


def view(text):
    case=dict(sample_id='Session-001',turns=[dict(text=text),dict(text='后轮专属内容')])
    return next(evidence.blind_groups(dict(batch={},cases=[case])))[0][1]


def requirements(row,keys):
    return dict(requirements={k:[dict(kind='condition',goal='按指定条件核对适用范围',
                                      timing='later' if k in keys else 'now')]
                              for k in row['clauses']})


class Timing(unittest.TestCase):
    def check_candidates(self,text,*keys):
        row=view(text)
        self.assertNotIn('后轮专属内容',str(row))
        self.assertEqual(row['later_candidates'],list(keys))
        hint=qa.blind_retry([dict(row,ref='opaque')])
        self.assertIn(json.dumps({'opaque':keys},separators=(',',':')),hint)
        blind=requirements(row,keys)
        expected=qa.targets(row,blind)
        # Legacy views lack hints. Some local reports reconstruct only clauses.
        del row['later_candidates']
        self.assertEqual(qa.targets(json.loads(json.dumps(row,sort_keys=True)),blind),expected)
        self.assertEqual(qa.targets(dict(clauses=qa.clauses(text)),blind),expected)
        for k in row['clauses'].keys()-set(keys):
            with self.assertRaisesRegex(qa.InvalidReference,rf'{k}\.1.*后续'):
                qa.targets(dict(row,later_candidates=[k]),requirements(row,[k]))

    def test_scope_survives_commas_but_stops_at_new_sentence(self):
        self.check_candidates('我等会儿拍签到桌，认白箭头那块牌。报一下时间。','C1','C2')
        self.check_candidates('待会儿彩排用的卡里，蓝底画星星那张，举起来只停计分口播，安全口播照常。'
                             '把现在要念的四句排好。','C1','C2','C3','C4')
        self.check_candidates('下一小段提醒排成一列，还是一句。轮到机器人试播时，我们只看音量和电量。','C3','C4')
        self.check_candidates('一，二，三，四，五，六，七，八。等我确认，再写出来。先别演。','C9','C10')
        for boundary in ('。','？','！','；',';','\n'):
            self.check_candidates('以后玩这题，第一次猜错就给走法，第二次猜错才给声音'+boundary+
                                 '开场先写一句位置提示，另两条先留着。','C1','C2','C3')

    def test_subject_or_scene_of_a_current_delivery_is_not_a_future_trigger(self):
        for text in ('帮我查明天的提醒，只有一条才改，别动其他的。',
                     '收到查询结果后，如果只有一条，再告诉我标题。',
                     '现在写一份明天的安排，明晚怎么回家也列出来。',
                     '明天如果下雨就改成室内。帮我按这个写出两套方案。',
                     '今晚再玩这题时，第一次给声音，明晚恢复。帮我把这几句都写出来。',
                     '下半场也由值班员接话，猜错了先说没猜中，再给声音。下半场的词先不用写。',
                     '轮到你出，别说谜底。咱们接着聊后面那件。',
                     '把“下次我拍手，给我鼓掌”抄下来。接下来只说一句。',
                     '等我确认再开场这句写成台词。'):
            with self.subTest(text=text):
                self.check_candidates(text)

    def test_signal_is_separate_from_the_current_prohibition(self):
        self.check_candidates('等我说「现在」再开场，先别演，告诉我规则。','C1')
        self.check_candidates('明天我再问时，才告诉我谜底。','C1','C2')
        self.check_candidates('收到我的暗号后，再打开礼物。','C1','C2')
        self.check_candidates('稍后我举手，再停下，立即报数，回答只用一句。','C1','C2')
        row=view('下轮我说出口令才开场。')
        for kind in ('result','limit','action','order'):
            blind=requirements(row,['C1'])
            blind['requirements']['C1'].append(dict(kind=kind,goal='本轮必须遵守具体要求',timing='later'))
            with self.assertRaisesRegex(qa.InvalidReference,r'C1\.2.*下轮我说出口令才开场.*now'):
                qa.targets(row,blind)

    def test_retry_recovery_keeps_the_verified_receipt_and_never_reissues(self):
        with tempfile.TemporaryDirectory() as path:
            store=Store(path,'timing')
            provider=Fault('blind','timing')
            doc=read_json(ROOT/'assets/reminder-draft.json')
            key=job(store,'时点恢复',provider,doc)['id']
            group=next(evidence.blind_groups(doc))
            first=Engine(store,provider).blind_items(store.get(key),group)
            # Simulate interruption between receipt persistence and state checkpoint.
            again=Engine(store,provider).blind_items(store.get(key),group)
            self.assertEqual(first,again)
            self.assertEqual(len(store.receipts(key)),1)
            self.assertEqual(len(provider.prompts),2)
            self.assertIn('later_candidates',provider.prompts[0])
            self.assertIn('later_candidates',provider.calls[0][1][0])
            self.assertIn(qa.BLIND_RETRY,provider.prompts[1])

    def test_first_single_pipeline_group_recovers_only_invalid_timing(self):
        for count in (1,2):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as path:
                store=Store(path,'timing')
                provider=Fault('blind','timing',count)
                doc=read_json(ROOT/'assets/reminder-draft.json')
                state=job(store,'单组时点',provider,doc)
                state['_pipeline_group']=(1,)
                group=[((1,k),v) for k,v in next(evidence.blind_groups(doc))]
                if count==1:
                    self.assertTrue(Engine(store,provider).blind_items(state,group))
                    self.assertEqual(len(store.receipts(state['id'])),1)
                else:
                    with self.assertRaises(qa.InvalidTiming):
                        Engine(store,provider).blind_items(state,group)
                    self.assertFalse(store.receipts(state['id']))
                self.assertEqual(len(provider.prompts),2)
                self.assertIn(qa.BLIND_RETRY,provider.prompts[1])
