"""Contrastive tests. Keep valid alternatives and test the failing branch independently."""
from pathlib import Path
import sys
import unittest
from copy import deepcopy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from dataset_io import read_json, make_grid
from bumi import check


def codes(d):
    found = []
    check(d, make_grid(d), found)
    return {i['code'] for i in found}


class Design(unittest.TestCase):
    def setUp(self):
        self.d = read_json(ROOT/'assets/example.json')
        self.r = read_json(ROOT/'assets/reminder-draft.json')
        self.case = self.r['cases'][0]
        self.t = self.case['turns'][0]
        self.calls = self.t['tool_policy']['calls']
        self.dev = self.d['cases'][3]['turns'][1]
        self.source = self.d['cases'][1]['turns'][0]
        self.mem = self.d['cases'][-1]['turns'][0]

    def test_conditions_and_optional_authorization(self):
        self.assertFalse(codes(self.r))
        self.t['text'] = '只查不改，不要修改任何提醒。'
        self.assertIn('AUTH-02', codes(self.r))
        self.calls[1]['optional'] = True
        self.assertIn('AUTH-02', codes(self.r))
        self.t['text'] = '仅排练一句台词，不要真的改动。'
        self.assertIn('AUTH-01', codes(self.r))

    def test_polarity_quantity_delays(self):
        self.calls[1]['condition']['when'] = 'conflict'
        self.assertIn('BR-08', codes(self.r))
        self.calls[1]['condition']['when'] = 'met'
        count = self.t['branches'][0]['predicate']['all'][1]
        count['value'] = 2
        self.assertIn('BR-08', codes(self.r))
        count['value'] = 1
        self.calls[1]['arguments']['delay_seconds'] = 300
        self.assertIn('TOOL-20', codes(self.r))
        self.calls[1]['arguments']['delay_seconds'] = 2700
        self.assertFalse(codes(self.r))

    def test_impossible_conjunction_and_outcome(self):
        self.case['completion']['required_branches'] = ['unique']
        self.assertIn('DONE-06', codes(self.r))
        other = deepcopy(self.t['branches'][0])
        other['id'] = 'many'
        other['predicate']['all'][1]['value'] = 2
        self.t['branches'].append(other)
        self.case['completion']['required_branches'].append('many')
        self.assertIn('DONE-05', codes(self.r))
        other['predicate']['all'][1]['source']['call'] = 1
        self.assertNotIn('DONE-05', codes(self.r))

    def test_paths_and_group_identity(self):
        self.t.update(normal=[0], difficulty='低')
        self.assertIn('DIFF-05', codes(self.r))
        self.t.update(normal=[0, 1, 2], difficulty='高')
        g = self.t['tool_score_groups']
        g[0]['calls'], g[2]['calls'] = [2], [0]
        self.assertIn('TOOL-22', codes(self.r))
        g[0]['calls'], g[2]['calls'] = [0], [2]
        self.assertFalse(codes(self.r))
        g.append(dict(g[0], id='another'))
        self.assertIn('TOOL-23', codes(self.r))

    def test_visible_evidence_and_result(self):
        pt = self.dev['points']['reply'][0]
        self.assertFalse(codes(self.d))
        pt['evidence'][0]['paths'] = ['does_not_exist']
        self.assertIn('SRC-03', codes(self.d))
        pt['evidence'][0]['turn'] = 1
        self.assertIn('SRC-02', codes(self.d))
        self.d['cases'][3]['completion']['required_branches'] = ['available1']
        self.assertIn('DONE-07', codes(self.d))

    def test_device_scope(self):
        for text in ['此时你的音量和北京时间分别是多少。', '我把声音拧小了，再读一遍音量，顺便报北京时间。',
                     '新测一次音量，顺便报北京时间。', '请查现在的音量和北京时间。别调用工具调整音量。']:
            self.dev['text'] = text
            self.assertFalse(codes(self.d), text)
        self.dev['text'] = '刚才报的音量是多少，顺便报一下现在的北京时间。'
        self.assertIn('REUSE-01', codes(self.d))
        self.dev['tool_policy']['calls'][1]['arguments']['timezone_name'] = 'Asia/Tokyo'
        self.assertIn('TOOL-24', codes(self.d))

    def test_optional_second_read_is_not_a_total_limit(self):
        self.dev['tool_policy']['calls'][0]['max_calls']=2
        for phrase in ('允许同范围复查一次','可以再查一次','按需回查一次','必要时补查一次'):
            self.dev['points']['tools'][0][0]='调用 get_robot_status，'+phrase+'。'
            self.assertNotIn('TOOL-26',codes(self.d),phrase)
        for phrase in ('只查一次','最多查询一次','仅调用一次','只能读取一遍','帮我查一次'):
            self.dev['text']=phrase+'当前音量，然后告诉我北京时间。'
            self.assertIn('TOOL-26',codes(self.d),phrase)
        self.dev['text']='查询现在的音量和时间。'
        self.dev['points']['tools'][0][0]='调用 get_robot_status，总共只查一次。'
        self.assertIn('TOOL-26',codes(self.d))

    def test_cardinality_and_cost(self):
        self.dev['text'] = '帮我查一次当前音量和电量。'
        calls = self.dev['tool_policy']['calls']
        calls[1] = deepcopy(calls[0])
        calls[0]['max_calls'] = 3
        self.assertTrue({'TOOL-26', 'REUSE-04'} <= codes(self.d))

    def test_memory_authority_and_short_answer(self):
        d = read_json(ROOT/'evals/memory-draft.json')
        source = d['cases'][0]['turns'][0]
        mem = d['cases'][-1]['turns'][-1]
        source['text'] = '我的小猫叫小北，请记住这个名字。'
        source['memory'][0]['text'] = '小北'
        mem.update(text='小猫叫什么。', reply='小北。')
        self.assertNotIn('MEM-28', codes(d))
        mem['text'] = '它叫小北吧。'
        self.assertIn('MEM-28', codes(d))
        source['text'] += '别保存这个名字。'
        self.assertIn('MEM-36', codes(d))
        source['text'] = '说错了，其实叫小白。'
        self.assertTrue({'MEM-12', 'MEM-13'} <= codes(d))
        mem['sources'] = ['Session-004/T01']
        self.assertIn('MEM-34', codes(d))

    def test_literal_math_and_punctuation(self):
        t = self.d['cases'][0]['turns'][0]
        t['text'] = '数学里 2 < 4 > 3 这两个比较都成立吗。'
        self.assertNotIn('LANG-01', codes(self.d))
        t['reply'] = '<姓名>'
        self.assertIn('LANG-01', codes(self.d))
        t['text'] = '用英文尖括号包住姓名二字。'
        self.assertNotIn('LANG-01', codes(self.d))
        t['points']['reply'][0]['no'] = t['points']['reply'][0]['yes'].rstrip('。')
        self.assertIn('POINT-03', codes(self.d))

    def test_coverage_and_repeated_task(self):
        t = self.d['cases'][0]['turns'][0]
        t['reply'] = '还有三本。'
        self.assertIn('POINT-10', codes(self.d))
        copy = deepcopy(t)
        copy['text'] = '布米，' + t['text']
        self.d['cases'][0]['turns'].append(copy)
        self.assertIn('ROW-02', codes(self.d))
        self.dev['points']['reply'][0]['no'] = '报错音量。'
        self.dev['points']['reply'][1]['no'] = '同上。'
        self.assertIn('POINT-09', codes(self.d))
        self.source['difficulty'] = self.source['basis']['reply'][0] = '高'
        self.assertIn('DIFF-06', codes(self.d))
