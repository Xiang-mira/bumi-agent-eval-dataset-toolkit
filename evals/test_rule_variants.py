"""Paired regressions for wording variants from the 30-turn audit."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import bumi
from dataset_io import make_grid, read_json
from design_checks import _delays
from repair_policy import _delay_fix
from review_state import blockers


def issues(doc):
    found = []
    bumi.check(doc, make_grid(doc), found)
    return {i['code'] for i in blockers(found)}


def reminder(phrase, seconds):
    # Update public wording and reference together. Only the call can disagree.
    raw = (ROOT / 'assets/reminder-draft.json').read_text(encoding='utf-8')
    doc = json.loads(raw.replace('改到四十五分钟后', phrase))
    turn = doc['cases'][0]['turns'][0]
    turn['tool_policy']['calls'][1]['arguments']['delay_seconds'] = seconds
    return doc, turn


class RuleVariants(unittest.TestCase):
    def test_refusal_cannot_grant_durable_memory(self):
        doc = read_json(ROOT / 'evals/memory-draft.json')
        turn = doc['cases'][0]['turns'][0]
        for phrase in ('我拒绝你保存这个位置', '不可以保存这个位置', '不要擅自保存这个位置',
                       '我不同意你帮忙保存这个位置', '我没有授权你擅自保存这个位置',
                       '我不愿意你保存这个位置', '不允许系统保存这个位置', '你没有权限保存这个位置',
                       '不必保存这个位置', '别给我自动保存这个位置', '我没要求你保存这个位置',
                       '请记住这个位置，不过只在这段对话里用'):
            with self.subTest(phrase=phrase):
                turn['text'] = '门卡以后放鞋柜顶上的藤篮里，' + phrase + '。'
                self.assertIn('MEM-36', issues(doc))

    def test_explicit_grant_and_separate_refusal(self):
        doc = read_json(ROOT / 'evals/memory-draft.json')
        turn = doc['cases'][0]['turns'][0]
        for other in ('', '，但我拒绝你保存周末行程', '，但不要擅自记录周末安排'):
            with self.subTest(other=other):
                turn['text'] = '门卡以后放鞋柜顶上的藤篮里，请帮我保存这个位置' + other + '。'
                self.assertFalse(issues(doc))

    def test_minutes_and_fractional_hours_check_without_expanding_auto_repair(self):
        for phrase, seconds in [('调到一个小时零五分钟后', 3900), ('调整到1小时5分钟后', 3900),
                                ('改成1.5小时后', 5400), ('设置为1.05小时后', 3780),
                                ('调成1.25分钟后', 75), ('改成1小时0.5分钟后', 3630)]:
            with self.subTest(phrase=phrase):
                doc, turn = reminder(phrase, seconds)
                self.assertEqual(_delays(turn['text']), {seconds})
                self.assertNotIn('TOOL-20', issues(doc))
                turn['tool_policy']['calls'][1]['arguments']['delay_seconds'] = 3600
                self.assertIn('TOOL-20', issues(doc))
                self.assertIsNone(_delay_fix(turn))

    def test_ambiguous_or_subsecond_delay_is_not_rounded(self):
        for phrase in ('改成1小时0.2秒后', '改成1.5小时半后', '改成1.5小时又几分钟后'):
            with self.subTest(phrase=phrase):
                doc, turn = reminder(phrase, 3600)
                self.assertEqual(_delays(turn['text']), set())
                self.assertIn('TOOL-20', issues(doc))
                self.assertIsNone(_delay_fix(turn))

    def test_partial_scores_and_non_scoring_units(self):
        doc = read_json(ROOT / 'assets/reminder-draft.json')
        turn = doc['cases'][0]['turns'][0]
        for rule in ('部分答对拿一分。', '答对一项可拿到1分。', '部分正确可获半分。', '对一半拿50%的分数。'):
            with self.subTest(rule=rule):
                turn['special_rules'] = rule
                self.assertIn('POINT-11', issues(doc))
        for rule in ('拿一分钟准备。', '拿一分米长的纸条。', '拿一分钱。', '部分正确也不应获得一分。'):
            with self.subTest(rule=rule):
                turn['special_rules'] = rule
                self.assertNotIn('POINT-11', issues(doc))
