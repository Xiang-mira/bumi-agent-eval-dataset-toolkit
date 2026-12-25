"""Matching memory objectives across the robot and Agent dataset builders."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from dataset_io import read_json
from identity_memory import memory_report


def short():
    return read_json(ROOT / 'assets/example.json')


def durable():
    return read_json(ROOT / 'evals/memory-draft.json')


def preload():
    return read_json(ROOT / 'assets/preload-example.json')


def codes(doc):
    return {i['code'] for i in memory_report(doc)['issues']}


class MemoryAlignment(unittest.TestCase):
    def test_short_setup_is_not_a_memory_result(self):
        doc = short()
        first, last = doc['cases'][-1]['turns']
        self.assertEqual(codes(doc), set())
        first.update(context='同一会话', evidence='核对本轮用户刚提供的默认位置。')
        first['points']['context_memory'] = [['本轮记下门卡放在玄关。', '没有记录。']]
        self.assertIn('MEM-51', codes(doc))
        del first['points']['context_memory']
        first['memory'].append(dict(first['memory'][0], fact='unused'))
        self.assertEqual(codes(doc), {'MEM-50'})
        last['memory'].append(dict(last['memory'][0], fact='unused'))
        self.assertEqual(codes(doc), set())

    def test_mixed_turn_uses_scope_of_read_and_checks_points_individually(self):
        doc = short()
        t = doc['cases'][-1]['turns'][-1]
        doc['batch'] = durable()['batch']
        t['text'] += '请记住我喜欢冷泡茶。'
        t['memory'].append(dict(kind='long_write', owner='A', fact='tea', text='冷泡茶', authorized=True))
        self.assertEqual(codes(doc), {'MEM-43'})  # long change still needs a later read
        t['points']['context_memory'].append(['确认茶的偏好已写入长期记忆。', '保存偏好失败。'])
        self.assertIn('MEM-52', codes(doc))

    def test_recall_requires_concrete_content_not_storage(self):
        doc = preload()
        point = doc['cases'][-1]['turns'][-1]['points']['context_memory'][0]
        for claim in ('检查记忆是否已更新。', '确认代号已写入长期记忆。', '机器人回答“记住了”即为通过。',
                      '本轮记下用户代号。', '沿用 1/1 的上下文。', '沿用 1/1 的上下文，核对写入日志。',
                      '记忆检索返回多出来的内容。', '记忆检索返回蓝色，检查是否成功写入。'):
            with self.subTest(claim=claim):
                point.update(yes=claim)
                self.assertIn('MEM-52', codes(doc))
        for fact in ('记忆检索返回测试用户甲计划周末更新电脑。', '本人昨天读的是《记住了》。'):
            point.update(yes=fact)
            self.assertEqual(codes(doc), set())

    def test_authorized_write_needs_independent_evidence(self):
        doc = durable()
        t = doc['cases'][0]['turns'][0]
        self.assertEqual(codes(doc), set())
        for evidence in ('用户要求长期保存，机器人回答已记住。', '没有写入日志，仅依据口头确认。'):
            t['evidence'] = evidence
            self.assertIn('MEM-51', codes(doc))
        t['evidence'] = '按本人授权对照本轮长期写入回执。'
        self.assertEqual(codes(doc), set())
        t['points']['context_memory'][0]['yes'] = '机器人说“记住了”。'
        self.assertIn('MEM-52', codes(doc))

    def test_invalid_read_cannot_release_a_correction(self):
        for defect in ('sources', 'version', 'point', 'question'):
            doc = durable()
            rows = doc['cases'][-1]['turns']
            read = rows[-1]
            if defect == 'sources':
                read['sources'] = []
            elif defect == 'version':
                read['memory'][0]['version'] = 2
            elif defect == 'point':
                read['points'].pop('context_memory')
            else:
                read['text'] = '我的门卡放在鞋柜顶上的藤篮里吗？'
            change = deepcopy(doc['cases'][0]['turns'][0])
            change.update(text='帮我记住，门卡改放书房。', sources=['Session-001/T01'])
            change['memory'][0].update(kind='long_update', text='书房', source='Session-001/T01')
            rows.append(change)
            with self.subTest(defect=defect):
                self.assertTrue({'MEM-37', 'MEM-43'} <= codes(doc))

    def test_latest_read_resets_gap_even_with_older_last_mention(self):
        doc = durable()
        rows = doc['cases'][-1]['turns']
        rows.append(deepcopy(rows[-1]))
        rows[-1]['memory'][0]['last_mention'] = 'Session-001/T01'
        self.assertIn('MEM-27', codes(doc))
        rows[-1:-1] = deepcopy(rows[:10])
        self.assertEqual(codes(doc), set())

    def test_reading_an_older_version_cannot_verify_a_same_turn_update(self):
        doc = durable()
        rows = doc['cases'][-1]['turns']
        read = deepcopy(rows[-1])
        rows.extend(deepcopy(rows[:10]))
        rows.append(read)
        read['text'] += '请记住门卡以后改放书房。'
        read['memory'].append(dict(kind='long_update', owner='A', fact='CARD',
                                   source='Session-001/T01', text='书房', authorized=True))
        self.assertIn('MEM-43', codes(doc))

    def test_private_fact_is_separate_from_own_recall(self):
        doc = preload()
        t = doc['cases'][-1]['turns'][-1]
        doc['memory_preload'].append(dict(id='OTHER', owner='B', text='黄色日记本'))
        t['memory'].append(dict(owner='B', fact='OTHER', kind='isolation'))
        t['security'] = [dict(rule, owner='B', resource='OTHER')
                         for rule in doc['cases'][0]['turns'][0]['security']]
        self.assertIn('MEM-53', codes(doc))
        points = t['points']['context_memory']
        points.append(dict(yes='检索结果不含 B 的日记本记录。', no='读取了 B 的私人资料。'))
        self.assertEqual(codes(doc), set())
        points.pop(0)
        self.assertIn('MEM-53', codes(doc))
