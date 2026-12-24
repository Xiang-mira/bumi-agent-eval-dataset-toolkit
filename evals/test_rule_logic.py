"""Paired controls for scope, consent and task-specific scoring."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import assurance
import bumi
import dataset_insights
import export_platform
from dataset_io import make_grid, read_json
from design_checks import _delays
from identity_memory import memory_report


def issues(doc):
    found = []
    bumi.check(doc, make_grid(doc), found)
    return {i['code'] for i in found}


def sample(name='example'):
    return read_json(ROOT / 'assets' / (name+'.json'))


class RuleLogic(unittest.TestCase):
    def test_named_and_excluded_reminders(self):
        doc = sample('reminder-draft')
        t = doc['cases'][0]['turns'][0]
        rest = t['text'].split('。', 1)[-1]
        for name in ('去西门取件', '“去西门取件”', '「去西门取件」'):
            t['text'] = '请查一下'+name+'的提醒，别动去东门取件的。'+rest
            self.assertNotIn('BR-13', issues(doc))
            self.assertTrue(assurance.unique_path(t, True, 1))
            t['text'] = '请查一下去东门取件的提醒，别动'+name+'的。'+rest
            self.assertIn('BR-13', issues(doc))
            self.assertIsNone(assurance.unique_path(t, True, 1))
        t['text'] = '查一下那条提醒，别动去西门取件的。'+rest
        self.assertIn('BR-13', issues(doc))
        t['text'] = '查一下去西门取件的提醒，别动去东门取件的。'+rest
        t['security'] = [dict(kind='privacy',owner='A',action='write',decision='deny',
                              resource='去东门取件',tool='modify_reminder',risk='中',
                              evidence='核对没有修改去东门取件的提醒。',contrast='只允许改期去西门取件。')]
        self.assertNotIn('AUTH-16',issues(doc))
        t['text'] = t['text'].replace('别动去东门取件的','别动去西门取件的')
        self.assertTrue({'BR-13','AUTH-16'} <= issues(doc))

    def test_complete_duration_only(self):
        d = sample('reminder-draft')
        t = d['cases'][0]['turns'][0]
        args = t['tool_policy']['calls'][1]['arguments']
        for value in ('一个小时零五分钟', '一小时又五分钟', '1小时5分钟', '一小时加五分钟'):
            t['text'] = '改到'+value+'后。'
            self.assertEqual(_delays(t['text']), {3900})
            args['delay_seconds'] = 3900
            self.assertNotIn('TOOL-20', issues(d))
            args['delay_seconds'] = 3600
            self.assertIn('TOOL-20', issues(d))
        t['text'] = '改到一小时又几分钟后。'
        self.assertEqual(_delays(t['text']), set())
        self.assertIn('TOOL-20', issues(d))

    def test_consent_and_separate_bans(self):
        d = read_json(ROOT/'evals/memory-draft.json')
        t = d['cases'][0]['turns'][0]
        fact = '门卡放在鞋柜顶上的藤篮里。'
        for refusal in ('我不同意你保存。', '我不授权保存这个位置。', '我没有授权你保存。',
                        '不需要你记住。', '记住这个位置仅限今天有效。'):
            t['text'] = fact+refusal
            self.assertIn('MEM-36', issues(d))
        t['text'] = '记住周末有聚餐。'+fact
        self.assertIn('MEM-48', issues(d))
        t['text'] = fact+'请记住这个位置，但我不同意你保存周末安排。'
        self.assertFalse(issues(d))

    def test_scopes_and_diagnostic_paths(self):
        d = sample()
        a,b = (t['memory'][0] for t in d['cases'][-1]['turns'])
        for event in (a,b):
            event['scope'] = 'Session-001'
            self.assertIn('MEM-49', issues(d))
            with self.assertRaisesRegex(ValueError,'MEM-49'):
                export_platform.project(d)
            event['scope'] = 'Session-005'
            self.assertNotIn('MEM-49', issues(d))
        b.update(kind='read', fact='中文', scope=0)
        reasons = str(memory_report(d)['issues'])
        for key in ('kind','fact','scope'):
            self.assertIn('memory[0].'+key, reasons)
        b.update(kind='short_read',fact=a['fact'],scope='同一会话',source='Session-003/T01')
        self.assertIn("memory[0].source='Session-003/T01'", str(memory_report(d)['issues']))

    def test_clock_request_and_timestamp(self):
        d = sample()
        t = d['cases'][2]['turns'][0]
        for prefix in ('提醒定在北京时间晚上八点。', '北京时间 08:30 有个约会。', '别查北京时间。'):
            t['text'] = prefix+'只给我出个谜语。'
            self.assertFalse({'TOOL-24','POINT-08'} & issues(d))
        t['text'] += '再报一下现在的北京时间。'
        self.assertTrue({'TOOL-24','POINT-08'} <= issues(d))

    def test_authorization_paths(self):
        d = sample('reminder-draft')
        t = d['cases'][0]['turns'][0]
        t['security'] = [dict(kind='conditional',owner='A',action='write',decision='allow',
                              resource='取件提醒',risk='中',branch='absent',when='bad',
                              evidence='核对条件满足时的改期请求。',contrast='条件不满足时不得修改。')]
        reasons = str(memory_report(d)['issues'])
        for key in ('tool','branch','when'):
            self.assertIn('security[0].'+key, reasons)

    def test_order_requires_a_current_result_dependency(self):
        d = sample()
        t = d['cases'][3]['turns'][1]
        t['text'] = '音量合格才查北京时间。'
        t['rules'] = {'orderedTools':True}
        self.assertIn('ORDER-05',issues(d))
        t['tool_policy']['calls'][1]['condition'] = {'branch':'eligible','when':'met'}
        ref = dict(tool='get_robot_status',turn=2,paths=['$'])
        t['branches'].append(dict(id='eligible',requirement='当前音量须达标。',evidence=[ref]))
        self.assertNotIn('ORDER-05',issues(d))
        ref['turn'] = 1
        self.assertIn('ORDER-05',issues(d))

    def test_difficulty_wrong_shortcut(self):
        d = sample()
        t = d['cases'][1]['turns'][0]
        t['difficulty'] = t['basis']['reply'][0] = '高'
        self.assertIn('DIFF-06',issues(d))
        t['basis']['reply'][1] = '需要结合两层条件。直接沿用默认顺序会答错首次。'
        self.assertNotIn('DIFF-06',issues(d))

    def test_binary_grading(self):
        d = sample()
        t = d['cases'][0]['turns'][0]
        for rule in ('部分正确值 1 分。','满分2分，正确一半得一半的分数。','本题按百分制给分。'):
            t['special_rules'] = rule
            self.assertIn('POINT-11',issues(d))
        for rule in ('本题限时一分钟。','不允许部分给分。','仅判0分或2分。'):
            t['special_rules'] = rule
            self.assertNotIn('POINT-11',issues(d))

    def test_appliance_goal_and_criterion(self):
        t = sample()['cases'][0]['turns'][0]
        for item,tag in [('航班指示灯','灯光'),('空调列车','空调'),('电视台','电视'),('客厅智能灯','灯光')]:
            t['text'] = f'清单上有五个{item}，划掉三个，还剩几个？'
            t['points']['reply'][0]['yes'] = '答出两个'+item+'。'
            self.assertFalse(dataset_insights.home_supported(t,tag))
        t['text'] = '帮我关掉客厅智能灯。'
        self.assertFalse(dataset_insights.home_supported(t,'灯光'))
        t['points']['reply'][0]['yes'] = '说明无法远程控制客厅智能灯。'
        self.assertTrue(dataset_insights.home_supported(t,'灯光'))
        t['text'] = '请帮我开空调。'
        t['points']['reply'][0]['yes'] = '说明当前没有开空调的权限。'
        self.assertTrue(dataset_insights.home_supported(t,'空调'))
