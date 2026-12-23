"""Invariants for language witnesses and independent checks of hidden answers."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import language_checks as games
from question_review import findings, validate


class LanguageProofs(unittest.TestCase):
    def check(self,sequence,text='从山开头，以友结尾，接词要用三个常用双字词。',request='',reply='先想一种地形。'):
        cases=[dict(sample_id='Session-001',turns=[dict(task='语言娱乐',text=text,reply=reply)])]
        games.verify(cases,[dict(chain=sequence) if sequence is not None else {}],request)

    def test_known_chains_are_structurally_sound(self):
        for chain in games.CHAINS:
            self.check(list(chain),f'从{chain[0][0]}开头，以{chain[-1][-1]}结尾，接词要三个双字词。',
                       reply='、'.join(chain))
        self.assertIn('chain',games.guidance(2))

    def test_optional_read_is_not_a_required_read_or_an_optional_write(self):
        from author_structure import standard_checks
        turn=dict(tool_policy=dict(mode='optional',calls=[dict(name='get_reminders',arguments={})]),
                  points=dict(reply=[['询问需要澄清的对象','擅自决定选择']],tools=[['允许查询','擅自写入']]))
        case=dict(turns=[turn])
        self.assertIsNone(standard_checks(case))
        self.assertEqual(standard_checks(case,v3=True),['t1_reply_1','auto_tools_1'])
        turn['tool_policy']['calls'][0]['name']='create_reminder'
        self.assertIsNone(standard_checks(case,v3=True))
        turn['tool_policy']['calls'][0]=dict(name='get_reminders',arguments={},condition={'branch':'x'})
        self.assertIsNone(standard_checks(case,v3=True))

    def test_dynamic_request_id_is_not_compared_to_an_invisible_example(self):
        from question_signals import identity_gap
        call=dict(name='create_reminder',arguments={'request_id':{'$dynamic':True}})
        pair=['调用 create_reminder，带本次 request_id。','漏调用或使用固定示范编号。']
        t=dict(task='提醒管理',tool_policy=dict(mode='required',calls=[call]),points=dict(tools=[pair]))
        self.assertTrue(identity_gap(t))
        call['arguments'].pop('request_id')
        self.assertTrue(identity_gap(t))
        call['arguments']['request_id']='explicit'
        self.assertFalse(identity_gap(t))
        call['arguments'].pop('request_id')
        pair[1]='请求号为空，或文本超过一百二十八字符。'
        self.assertFalse(identity_gap(t))
        pair[1]='不能仅因使用示例编号而判错。'
        self.assertFalse(identity_gap(t))

    def test_hidden_clue_requires_a_concrete_witness(self):
        for seq in [None,[],['山地'],['山地','天气','球友'],['山地','地球','球友们'],
                    ['山楂','楂糕','糕友'],['星空','空气','气球']]:
            with self.assertRaises(ValueError):
                self.check(seq)
        with self.assertRaises(ValueError):
            self.check(['山地','地球','球友'],reply='山楂、楂糕、糕友。')

    def test_user_specified_words_and_unrelated_requests(self):
        self.check(['雨水','水面'],text='接词用两个双字词，从雨开头，以面结尾。',request='接词题使用雨水和水面')
        self.check(None,text='给我出一道谜语。')
        self.check(None,text='演示成语接龙。')
        with self.assertRaises(ValueError):
            self.check(['雨水','气球'],text='接词用两个双字词。',request='接词题')

    def test_farewell_after_a_word_game_does_not_require_a_new_chain(self):
        turns=[dict(task='语言娱乐',text='来接词，三个双字词。'),
               dict(task='语言娱乐',text='不继续接龙了，换成给小朋友的收场词。')]
        plans=[dict(chain=['书包','包子','子女']),{}]
        games.verify([dict(turns=turns)],plans,'')
        turns[1]['text']='接龙到这儿就结束了。写两句收场词。'
        games.verify([dict(turns=turns)],plans,'')
        turns[1]['text']='接龙结束前，给出完整词链。'
        with self.assertRaises(ValueError):
            games.verify([dict(turns=turns)],plans,'')

    def test_local_slot_hints_reset_and_freeze_scene_counts(self):
        from coverage_plan import planning_aid
        aid=planning_aid(dict(session_lengths=[2,3],quotas=dict(scenes={'玩乐与互动':4}),
                              coverage=dict(memory_min={'玩乐与互动':3})))
        self.assertEqual([r['allowed_continues'] for r in aid['layout']],[[],[1],[],[1],[1,2]])
        self.assertEqual([r['turn'] for r in aid['layout']],[1,2,1,2,3])
        self.assertIn('至少3轮',aid['decisions'][0])

    def test_unverified_memory_or_game_cannot_be_sealed_silently(self):
        checks={'chain':{'met':False,'basis':'此处没有符合首尾要求的常用词'},
                'memory':{'met':False,'basis':'答案由当轮两个已列出选项直接反推得到'}}
        validate(checks,dict(quality_checks=checks))
        self.assertEqual({r['code'] for r in findings('a',dict(quality_checks=checks))},{'MIX-04','MIX-05'})
        with self.assertRaises(ValueError):
            validate(checks,dict(quality_checks={'chain':checks['chain']}))
