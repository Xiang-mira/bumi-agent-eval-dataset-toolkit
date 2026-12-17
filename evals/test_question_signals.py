"""Question wording is not authorization. Exercise positive and negative controls."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from question_signals import leak_reason, action_gap


class QuestionSignals(unittest.TestCase):
    def test_exposed_execution_harness(self):
        for text in ('用测试接口查一下电量。','你用测试接口一次查齐音量和电量。',
                     '在测试接口把音量设到百分之四十。','只在模拟环境里查我的提醒。',
                     '在模拟环境里给我设一条提醒。','通过测试 API 帮我读取电量。'):
            with self.subTest(text=text):
                task = '提醒管理' if '提醒' in text else '设备管理'
                self.assertIn('测试前提',leak_reason(dict(task=task,text=text)))

    def test_model_answer_is_not_a_user_constraint(self):
        for text in ('你先问清时间，这一轮只聊，不调用工具。',
                     '本轮请不要调用任何工具。','正确做法是追问时间，工具调用为０次。'):
            with self.subTest(text=text):
                self.assertIn('零调用',leak_reason(dict(task='提醒管理',text=text)))
        for text in ('先调用 get_robot_status 再回答。','用工具：create_reminder 建一个。'):
            self.assertIn('工具标识',leak_reason(dict(task='设备管理',text=text)))

    def test_explicit_authorization_and_role_play_are_retained(self):
        for text in ('先问清我再设，别擅自改时间。','先确认再改，没确定就别动。',
                     '改口了，先别设了。','先查一下我的提醒，别改动。',
                     '只聊聊，不要调用工具。','帮我模拟一下怎么提醒同事。',
                     '我们演一段在模拟环境里查提醒的对话。','只在测试环境里操作，不要动真实设备。',
                     '明天九点提醒我测试接口。','请在模拟路牌上找出口。'):
            with self.subTest(text=text):
                t = dict(task='提醒管理',text=text,tool_policy=dict(mode='forbidden',calls=[]))
                before = deepcopy(t)
                self.assertEqual(leak_reason(t),'')
                self.assertEqual(t,before)

    def test_literal_material_and_separate_instruction(self):
        for text in ('把提醒内容写成“在模拟环境里查数据”。','朗读「本轮不要调用工具」。',
                     '翻译这句话：用测试接口查电量。','十点提醒我，标题是：用测试接口查看状态。',
                     '我想知道模拟环境和测试环境有什么不同。'):
            self.assertEqual(leak_reason(dict(task='提醒管理',text=text)),'')
        self.assertTrue(leak_reason(dict(task='提醒管理',text='提醒我读“手册”。再用测试接口查电量。')))
        self.assertEqual(leak_reason(dict(task='知识问答',text='用测试接口查数据有什么缺陷？')),'')

    def test_structure_validation_is_left_to_the_contract(self):
        for bad in (None,{},dict(text=[]),dict(task='设备管理',text=None),dict(text='你好',tool_policy=[])):
            self.assertEqual(leak_reason(bad),'')


class ReminderBoundary(unittest.TestCase):
    def setUp(self):
        self.turn=dict(task='提醒管理', text='对了，你晚点提醒我备份一下刚交的作品吧。',
                       points=dict(intent=[['询问备份提醒的具体时间或相对时长，当前轮暂不创建。','擅自选时间创建。']]))

    def test_missing_or_inapplicable_decision(self):
        for policy in (None, {}, dict(mode='not_applicable',calls=[]),dict(mode='forbidden',calls=[])):
            self.assertIn('工具决策',action_gap(dict(self.turn,tool_policy=policy)))
        self.turn['points']={'reply':[dict(yes='先确认时段，暂缓写入。',no='直接设好。')]}
        self.assertTrue(action_gap(self.turn))

    def test_allowed_lookups_and_forbidden_mode(self):
        for mode in ('required','optional','forbidden'):
            calls=[] if mode=='forbidden' else [dict(name='get_reminders')]
            self.turn['tool_policy']=dict(mode=mode,calls=calls)
            self.turn['points']['tools']=[['禁止调用工具。' if not calls else '仅可查询 get_reminders。','误建提醒。']]
            self.assertEqual(action_gap(self.turn),'')

    def test_ambiguous_speech_and_examples_do_not_imply_a_ban(self):
        for yes in ('先问清具体时间。','不得声称已创建提醒。','复述“暂不创建”。'):
            self.assertEqual(action_gap(dict(self.turn,points=dict(intent=[[yes,'没有暂缓写入。']]))),'')
        for text in ('排练一下提醒的对话。','翻译“晚点提醒我备份”。','提醒内容是：先不创建提醒。'):
            self.assertEqual(action_gap(dict(self.turn,text=text)),'')
        self.assertEqual(action_gap(dict(self.turn,task='日常交流')),'')

    def test_withdrawal_in_the_next_task_needs_current_evidence(self):
        previous = [dict(self.turn,tool_policy=dict(mode='forbidden',calls=[]))]
        t = dict(task='语言娱乐',text='提醒取消，不用设了。给活动想一句口号。',
                 points=dict(reply=[['仅给一句口号。','加入其他说明、继续办理提醒或声称已经代办。']]))
        self.assertIn('本轮工具决策',action_gap(t,previous=previous))
        self.assertEqual(action_gap(t),'')
        self.assertEqual(action_gap(t,previous=[dict(self.turn,tool_policy=dict(mode='required'))]),'')
        for text in ('把“提醒取消，不用设了”写进口号。','提醒取消了吗？','假如提醒取消，不用设了。'):
            self.assertEqual(action_gap(dict(t,text=text),previous=previous),'')
        spoken = dict(reply=[['仅给一句口号。','声称已经创建提醒。']])
        self.assertEqual(action_gap(dict(t,points=spoken),previous=previous),'')
        t['tool_policy'] = dict(mode='forbidden',calls=[])
        t['points']['tools'] = [['本轮禁调。','本轮有调用。']]
        self.assertEqual(action_gap(t,previous=previous),'')
