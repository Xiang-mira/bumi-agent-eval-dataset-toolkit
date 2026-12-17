"""Deterministic, offline topic-review checks. No reference workbook is needed."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from topic_review import candidates


def dialogue(*turns):
    return dict(cases=[dict(sample_id=f'Session-{n:03}', turns=list(series))
                       for n,series in enumerate(turns, 1)])


def area(object_name):
    return dict(task='知识问答', text=f'两块{object_name}周长相等，面积肯定也相等吗？',
                reply='不能由相同周长推出面积相等。不同的边长组合可能围出不同面积。',
                points={'reply': [[f'用相同周长不同面积的{object_name}举例。',
                                    '误认为周长相同就能保证面积相等。']]})


class TopicReview(unittest.TestCase):
    def test_substituted_entities_and_different_task_labels(self):
        left, right = area('菜地'), area('地毯')
        right['task'] = '日常交流'
        yes, no = right['points']['reply'][0]
        right['points']['reply'] = [dict(yes=yes,no=no)]
        doc = dialogue([left], [right])
        original = deepcopy(doc)
        self.assertEqual(candidates(doc,{}), {'Session-001/T01':['Session-002/T01'],
                                              'Session-002/T01':['Session-001/T01']})
        self.assertEqual(doc,original)

    def test_goal_and_shortcut_can_identify_a_sparse_record(self):
        doc = dialogue([dict(text='这个活动我还能赶上吗？')], [dict(text='今天下班能去展览吗？')])
        designs = {f'Session-{i:03}/T01': dict(
            claim='区分最后入场时刻和闭馆时刻', shortcut='仅比较到达时间和结束时间')
            for i in (1,2)}
        self.assertTrue(candidates(doc,designs))
        self.assertEqual(candidates(doc,{}),{})

    def test_same_conversation_is_not_a_collision(self):
        self.assertEqual(candidates(dialogue([area('茶园'),area('树园')]),{}),{})

    def test_different_failure_or_only_shared_template_is_not_enough(self):
        x, y = area('公园'), area('花园')
        y['points']['reply'][0][1] = '错用长度单位。'
        self.assertFalse(candidates(dialogue([x],[y]),{}))
        shared = dict(task='设备管理', text='请告诉我当前状态。', reply='根据有效回执报告结果。',
                      points={'tools': [['调用 get_robot_status 并检查首次读取的返回值。',
                                         '没有调用 get_robot_status 或者重复读取。']]})
        self.assertFalse(candidates(dialogue([shared],[deepcopy(shared)]),{}))

    def test_distinct_same_topic_requests(self):
        a, b = area('足球场'), dict(task='知识问答', text='足球场的周长怎么算？',
                                  points={'reply':[['将各边长度相加。','只算长加宽。']]})
        self.assertFalse(candidates(dialogue([a],[b]),{}))

    def test_repeatable_bounded_pairs(self):
        doc = dialogue(*[[area(str(i))] for i in range(4)], *[
            [dict(task='语言娱乐',text='再说一个绕口令。')] for _ in range(16)])
        matches = candidates(doc,{})
        self.assertTrue(matches)
        self.assertEqual(matches,candidates(doc,{}))
        for key,others in matches.items():
            self.assertLessEqual(len(others),2)
            for other in others:
                self.assertIn(key,matches[other])
