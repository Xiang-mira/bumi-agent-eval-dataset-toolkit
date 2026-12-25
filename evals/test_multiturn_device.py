"""Device read, independent write outcome and measured readback in one conversation."""
from copy import deepcopy
import unittest

from test_device_contract import check
from dataset_io import REV
from fast_checks import canonical_draft
import author_payload


def conversation(*, three_calls=False):
    raw = author_payload._status_examples(True)
    raw['batch'].update(schema='v3', revision=REV[:7])
    case, change = raw['cases']
    first, second = case['turns'][0], change['turns'][0]
    case.update(task_goal='查询音量，按后续授权调节并核实结果。', completion=change['completion'],
                completion_review='先查到原音量，随后调节成功，再次读到目标音量。')
    case['turns'].append(second)
    raw['cases'] = [case]
    first['branches'] = [dict(id='initial', requirement='首轮成功取得当前音量。',
                              evidence=deepcopy(first['points']['reply'][0]['evidence']))]
    case['completion']['required_branches'].append('initial')
    for turn in case['turns']:
        turn['review'] = '可用口语报告百分数，不能用目标值冒充实测读数。'
    for entry in second['points']['reply'] + second['branches']:
        entry['evidence'][0]['turn'] = 2
    second['points']['reply'][0]['yes'] = '按设置回执说明音量调整是否成功。'
    if three_calls:
        second.update(text='我又动过了。先查一下原音量，再调到百分之二十五。成不成都再查一下音量，两项都告诉我。',
                      difficulty='高', tool_score_groups=[dict(calls=[i]) for i in range(3)])
        second['tool_policy']['calls'].insert(0, deepcopy(second['tool_policy']['calls'][-1]))
        second['points']['tools'].insert(0, ['先用 get_robot_status 核实原音量。', '未查原音量。'])
        for entry in (second['points']['reply'][1], second['branches'][1]):
            entry['evidence'][0]['call'] = 1
    doc, _ = canonical_draft(raw)
    return doc, doc['cases'][0]['turns'][1]


class DeviceConversation(unittest.TestCase):
    def test_distinct_outcomes(self):
        doc, turn = conversation()
        self.assertEqual(check(doc), [])
        self.assertEqual(doc['cases'][0]['completion']['required_checks'],
                         ['t1_reply_1', 'auto_tools_1', 't2_reply_1', 't2_reply_2', 'auto_tools_2'])
        turn['points']['reply'][0]['yes'] = '根据本轮调节回执报告音量设置成功或失败。'
        self.assertEqual(check(doc), [])
        doc['cases'][0]['completion']['required_branches'].remove('initial')
        self.assertIn('T01 DONE-07', str(check(doc)))

    def test_combined_claims_and_readings_still_require_status(self):
        doc, turn = conversation()
        for text in ['按设置回执说明音量调整是否成功，并报出实际读数。', '告知当前音量。',
                     '说明音量调整是否成功及电量。', '说明音量设置是否成功，当前音量为百分之二十五。']:
            with self.subTest(text=text):
                turn['points']['reply'][0]['yes'] = text
                self.assertIn('T02 SRC-04', str(check(doc)))

    def test_require_independent_current_results(self):
        for index, changes in [(0, dict(kind='definition')), (0, dict(turn=1)),
                               (1, dict(turn=1)), (1, dict(tool='adjust_volume'))]:
            with self.subTest(index=index, changes=changes):
                doc, turn = conversation()
                turn['points']['reply'][index]['evidence'][0].update(changes)
                self.assertIn('T02 SRC-04', str(check(doc)))
        doc, turn = conversation()
        turn['points']['reply'].pop()
        self.assertIn('T02 SRC-02', str(check(doc)))

    def test_first_read_cannot_prove_the_last_read(self):
        for call in (1, 'last'):
            doc, turn = conversation(three_calls=True)
            for entry in (turn['points']['reply'][1], turn['branches'][1]):
                entry['evidence'][0]['call'] = call
            turn['points']['reply'].append(dict(yes='报告首查得到的实际音量。', no='漏报原音量。',
                evidence=[dict(turn=2, tool='get_robot_status', call=0, paths=['$'])]))
            doc['cases'][0]['completion']['required_checks'].append('t2_reply_3')
            turn['reply'] = '原音量是百分之三十，已调好，查到当前音量是百分之二十五。'
            self.assertEqual(check(doc), [])
        doc, turn = conversation(three_calls=True)
        turn['points']['reply'][0]['yes'] = '按设置回执报告结果，未知时说明无法确认。'
        turn['points']['reply'][1]['evidence'][0]['call'] = 0
        self.assertIn('回复第 2 项未绑定写后读数', str(check(doc)))
        turn['points']['reply'][1]['yes'] = '说明现在的实际音量。'
        self.assertIn('回复第 2 项未绑定写后读数', str(check(doc)))
        doc, turn = conversation(three_calls=True)
        for change in (dict(call=0), dict(call='last', before='adjust_volume')):
            turn['branches'][1]['evidence'][0].update(change)
            self.assertIn('T02 DONE-07', str(check(doc)))

    def test_write_confirmation_can_also_limit_spoken_scope(self):
        doc,t=conversation()
        p=t['points']['reply'][0]
        p['yes']='分别按设置回执说明成功、明确失败或无法确认，回复仅限设置结果和当前音量两项。'
        self.assertEqual(check(doc),[])
        p['yes']='分别按设置回执说明成功、明确失败或无法确认，另报告当前音量。'
        self.assertIn('T02 SRC-04',str(check(doc)))

    def test_combined_reading_must_still_bind_last_result(self):
        doc, t = conversation(three_calls=True)
        t['points']['reply'][0]['yes'] = '按设置回执报告结果，未知时说明无法确认。'
        item = t['points']['reply'][1]
        item['yes'] = '报告初始音量及设置后回查的音量。'
        item['evidence'][0]['call'] = 0
        self.assertIn('回复第 2 项未绑定写后读数',str(check(doc)))
        item.pop('evidence')
        self.assertIn('回复第 2 项未绑定写后读数',str(check(doc)))

    def test_each_predicate_alternative_must_use_the_readback(self):
        doc, turn = conversation(three_calls=True)
        branch = turn['branches'][1]
        branch.pop('evidence')
        reads = [dict(op='usable', source=dict(turn=2, tool='get_robot_status', path='volume', call=i))
                 for i in (0, 1)]
        branch['predicate'] = {'any': reads}
        self.assertIn('T02 DONE-07', str(check(doc)))
        branch['predicate'] = {'all': reads}
        self.assertEqual(check(doc), [])
