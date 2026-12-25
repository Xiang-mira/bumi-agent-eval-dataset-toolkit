"""Exercise ownership and call obligations at the same entry points used for publication."""
from copy import deepcopy
import unittest

from test_dual import ROOT, read_json
from check_dependencies import tool_group_checks
from dataset_io import iter_turns
from export_platform import _verify_parameters
import lessons
import production


def group(number, calls=(), row=6, **values):
    return dict(id=f'group{number}', source=dict(number=number, row=row), calls=list(calls),
                semantic_ids=[], requirement='核对本项要求', **values)


def codes(turn, row=6, schema='v3'):
    issues = []
    tool_group_checks(turn, row, lambda code, *_, **kw: issues.append(code), schema=schema)
    return issues


class ToolGroupGuards(unittest.TestCase):
    def setUp(self):
        self.doc = read_json(ROOT/'assets/example.json')
        self.turn = self.doc['cases'][3]['turns'][1]
        self.groups = self.turn['tool_score_groups']

    def blocked(self, code):
        self.assertIn(code, [x['code'] for x in lessons.diagnose(self.doc) if x['level']=='error'])
        plan = [dict(task=t['task']) for _,_,t in iter_turns(self.doc)]
        self.assertIn(code, ' '.join(production.feedback(self.doc, plan, publishing=True)))
        with self.assertRaisesRegex(ValueError, code):
            _verify_parameters(self.doc, None, publishing=True)

    def test_reference_cannot_absorb_unauthorized_volume_change(self):
        ref = group(1, reference_only=True, forbidden_names=['adjust_volume'])
        self.groups.insert(0, ref)
        self.blocked('GROUP-06')
        self.groups[1]['forbidden_names'] = ['adjust_volume']
        self.assertEqual([], codes(self.turn))
        self.groups.reverse()
        self.assertEqual([], codes(self.turn))

    def test_reference_cannot_replace_requests(self):
        ref = deepcopy(self.groups[0])
        ref.update(id='more_info', reference_only=True)
        self.groups.append(ref)
        self.assertEqual([], codes(self.turn))
        self.groups.pop(0)
        self.assertIn('TOOL-14', codes(self.turn))
        ref['reference_only'] = 'false'
        self.assertIn('TOOL-14', codes(self.turn))

    def test_forbidden_one_unit_and_no_duplicate_empty_group(self):
        t = self.doc['cases'][0]['turns'][0]
        t['tool_score_groups'] = [group(1, row=2)]
        self.assertEqual([], codes(t, 2))
        t['tool_score_groups'].append(dict(group(1, row=2), id='duplicate'))
        self.blocked('GROUP-04')
        t['points']['tools'].append(['禁止设置音量', '擅自调音量'])
        t['tool_score_groups'][1]['source']['number'] = 2
        self.assertIn('GROUP-02', codes(t, 2))
        t['tool_score_groups'][0]['forbidden_names'] = ['set_tts_voice']
        t['tool_score_groups'][1]['forbidden_names'] = ['adjust_volume']
        self.assertEqual([], codes(t, 2))
        t['tool_score_groups'][1]['forbidden_names'] = ['set_tts_voice']
        self.assertIn('GROUP-06', codes(t, 2))

    def test_explicit_ownership_for_distinct_requests_but_not_retry_limits(self):
        t = self.turn
        del t['tool_score_groups']
        self.assertIn('GROUP-01', codes(t))
        self.assertNotIn('GROUP-01', codes(t, schema='v2'))
        t['points']['tools'] = [['核对两项请求', '漏查任一项']]
        self.assertIn('GROUP-01', codes(t))
        t['tool_score_groups'] = [group(1, [0,1])]
        self.assertEqual([], codes(t))
        del t['tool_score_groups']
        t['tool_policy']['calls'].pop()
        t['tool_policy']['calls'][0]['max_calls'] = 2
        self.assertNotIn('GROUP-01', codes(t))

    def test_render_cues_are_distinct_but_cannot_be_duplicated(self):
        turn = dict(tool_policy=dict(mode='required', calls=[dict(name='render_output')]),
                    points=dict(tools=[['结构', '结构错'], ['提示', '提示错']]),
                    tool_score_groups=[group(1,[0],render_cue='structure'),group(2,[0],render_cue=0)])
        self.assertEqual([], codes(turn))
        turn['tool_score_groups'][0]['render_cue'] = 1
        self.assertIn('GROUP-01', codes(turn))
        turn['tool_score_groups'][0]['render_cue'] = 'structure'
        turn['tool_score_groups'][1]['render_cue'] = 'structure'
        self.assertIn('GROUP-03', codes(turn))
        turn['tool_score_groups'][1].update(render_cue=0, source=dict(row=6, number=1))
        self.assertIn('GROUP-04', codes(turn))

    def test_optional_clock_contradicts_explicit_missed_call(self):
        self.turn['tool_policy']['calls'][1]['optional'] = True
        self.turn['difficulty'] = '低'
        self.blocked('TOOL-28')
        self.turn['points']['tools'][1] = ['可用已知北京时间或调用 get_reminder_clock。', '若调用则时区错误。']
        self.assertEqual([], codes(self.turn))
        self.turn['text'] = '这次请重新查一下北京时间。'
        self.assertIn('TOOL-28', codes(self.turn))
        self.turn['text'] = '不用重新查北京时间，刚才的就行。'
        self.assertEqual([], codes(self.turn))
        self.turn['text'] = '如果需要，重新查北京时间也可以。'
        self.assertEqual([], codes(self.turn))
        self.groups[1]['requirement'] = '必须调用 get_reminder_clock。'
        self.assertIn('TOOL-28', codes(self.turn))

    def test_shared_group_keeps_clock_obligation_local(self):
        self.turn['tool_policy']['calls'][1]['optional'] = True
        self.turn['difficulty'] = '低'
        self.groups.pop()
        self.groups[0]['calls'] = [0, 1]
        both = '必须调用 get_robot_status 和 get_reminder_clock 并获得设备状态和时钟。'
        status = '必须调用 get_robot_status，可选调用 get_reminder_clock。'
        for yes, no in [(both, '未查时钟或时区有误。'), (both, '时区错误。'),
                        (status, '未查时钟。'), (status, '未调用 get_reminder_clock。')]:
            with self.subTest(yes=yes, no=no):
                self.groups[0]['requirement'] = yes
                self.turn['points']['tools'] = [[yes, no]]
                self.blocked('TOOL-28')
        self.turn['points']['tools'] = [[status, '未查设备状态或时区错误。']]
        self.assertEqual([], codes(self.turn))
        self.groups[0]['requirement'] = both
        self.assertIn('TOOL-28', codes(self.turn))

    def test_mandatory_and_optional_each_respect_their_own_clause(self):
        t = dict(tool_policy=dict(mode='optional', calls=[dict(name='get_robot_status')]),
                 text='刚才的设备状态是什么？',
                 points=dict(tools=[['必须调用 get_robot_status。', '设备参数错误。']]))
        self.assertIn('TOOL-28', codes(t))
        t['points']['tools'] = [['可复用旧值。', '未查到却声称成功。']]
        self.assertEqual([], codes(t))
        t['tool_policy'] = dict(mode='required', calls=[dict(name='get_robot_status',
                                                            condition=dict(branch='valid',when='met'))])
        t['points']['tools'] = [['条件成立时必须调用 get_robot_status。', '未查。']]
        self.assertEqual([], codes(t))


if __name__ == '__main__':
    unittest.main()
