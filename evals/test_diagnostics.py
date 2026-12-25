"""业务异常的正反对照，不需要访问原表、设备或线上服务。"""
import sys
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from bumi import check, extract
from dataset_io import make_grid, read_json


def inspect(doc, rows=None):
    issues = []
    check(doc, make_grid(doc) if rows is None else rows, issues)
    return issues


def locate(doc, code, level, rows=None):
    issues = inspect(doc, rows)
    findings = [x for x in issues if x["code"] == code]
    assert findings, (code, issues)
    for x in findings:
        assert x['level'] == level, x
        assert x['row'] and x['session'] and x['turn'] and x['field'] and x['fix'], x
    return findings[0]


class Diagnostics(unittest.TestCase):
    def setUp(self):
        self.doc = read_json(ROOT / "assets/example.json")
        self.dev = self.doc['cases'][3]['turns']
        self.memory = self.doc['cases'][-1]['turns']
        self.rem = read_json(ROOT / "assets/reminder-draft.json")
        self.case = self.rem['cases'][0]
        self.turn = self.case['turns'][0]
        self.calls = self.turn['tool_policy']['calls']

    def test_examples_stay_clean_and_unmodified(self):
        for doc in (self.doc, self.rem, read_json(ROOT / "evals/memory-draft.json")):
            before = deepcopy(doc)
            self.assertEqual(inspect(doc), [])
            self.assertEqual(doc, before)

    def test_extracted_draft_without_metadata_or_context(self):
        d = extract(make_grid(self.doc))
        del d['cases'][-1]['turns'][1]['context']
        self.assertEqual(locate(d, "CASE-01", "error")["row"], 2)
        locate(d, "MEM-01", "error")
        locate(d, "REVIEW-01", "pending")
        locate(d, "DONE-01", "error")

    def test_formal_guards_and_ambiguous_authorization(self):
        self.calls[1].pop('condition')
        locate(self.rem, "BR-02", "error")
        self.turn["text"] = "只有一条取件提醒了，改期吧。"
        locate(self.rem, "BR-02", "review")
        self.turn["text"] = "只查不改。我想请你帮我拟一句改提醒的指令。"
        locate(self.rem, "AUTH-01", "review")
        locate(self.rem, "AUTH-02", "review")

    def test_wrong_or_missing_same_branch_readback(self):
        self.calls[-1]['condition']['when'] = 'conflict'
        locate(self.rem, "BR-06", "error")
        self.calls[-1]['condition']['when'] = 'met'
        self.turn['normal'] = [0, 1]
        found = locate(self.rem, "BR-07", "error")
        self.assertEqual(found["actual"], [2])
        self.calls[-1]['optional'] = True
        self.turn['difficulty'] = '中'
        locate(self.rem, 'BR-09', 'review')
        self.turn['text'] = self.turn['text'].replace('不管改没改成都按原编号再查一遍', '按需复查')
        self.turn['points']['tools'][2] = ['按需按原编号复查。', '复查时查错编号。']
        self.turn['tool_score_groups'][2]['requirement'] = '按需按原编号复查'
        self.assertFalse(inspect(self.rem))

    def test_known_existing_reminder_may_skip_create(self):
        self.turn["text"] = "查一下我的取件提醒，有了就沿用，没有才新建。"
        self.calls[1] = {"name": "create_reminder", "arguments": {}}
        locate(self.rem, "BR-05", "review")
        self.calls[1]['condition'] = {"branch": "unique", "when": "conflict"}
        self.assertNotIn('BR-05', {x['code'] for x in inspect(self.rem)})

    def test_old_values_and_optional_reads(self):
        self.dev[0]['tool_policy']['calls'][0]['name'] = 'adjust_volume'
        self.dev[1]['text'] = "刚才调完音量是多少。"
        locate(self.doc, "REUSE-01", "review")
        self.dev[1]['text'] = "刚才碰了音量键，现在重新查音量。"
        self.assertNotIn('REUSE-01', {x['code'] for x in inspect(self.doc)})
        self.dev[1]['text'] = "刚才的音量是多少。"
        self.dev[1]['tool_policy']['calls'][0]['optional'] = True
        self.assertNotIn('REUSE-01', {x['code'] for x in inspect(self.doc)})
        self.turn['text'] = '刚才查到的提醒原来是什么时间。'
        locate(self.rem, 'REUSE-03', 'review')

    def test_web_order_is_different_from_output_order(self):
        t = self.dev[1]
        t['tool_policy']['calls'] = [dict(name=name, arguments={}) for name in ['capture_robot_camera', 'web_search']]
        t['text'] = '先看这张海报，再查展览的官方公告。'
        locate(self.doc, 'ORDER-02', 'review')
        t['rules'] = {'orderedTools': True}
        self.assertFalse({x['code'] for x in inspect(self.doc)} & {'ORDER-02', 'ORDER-01'})
        t['text'] = '拍一张现场照片，查一下美术馆几点关门。'
        locate(self.doc, 'ORDER-01', 'review')

    def test_recall_leak_and_unrelated_overlap(self):
        doc = read_json(ROOT / 'evals/memory-draft.json')
        turns = doc['cases'][-1]['turns']
        turns[-1]['text'] = '门卡是不是放在鞋柜顶上的藤篮里。'
        x = locate(doc, 'MEM-28', 'error')
        self.assertEqual(x['field'], 'memory')
        turns[-1]['text'] = '门卡平时放在什么地方。'
        self.assertEqual(inspect(doc), [])
        turns[-2]['reply'] = '明天记得把门卡放在鞋柜顶上的藤篮里。'
        locate(doc, 'MEM-27', 'error')

    def test_unmapped_group_and_wrong_tool(self):
        self.turn['tool_score_groups'][2]['source']['number'] = 2
        x = locate(self.rem, "TOOL-18", "pending")
        self.assertEqual(x['actual'], [3])
        self.turn['points']['tools'][1][0] = "调用 modify_reminder 修改时间。"
        locate(self.rem, 'TOOL-17', 'review')
        self.turn['tool_score_groups'][0]['source']['number'] = True
        locate(self.rem, "TOOL-11", "error")

    def test_completion_references_and_evidence(self):
        self.case['completion']['required_checks'] = ['lookup']
        locate(self.rem, 'DONE-03', 'error')
        self.case['completion']['verification_turns'] = [1]
        locate(self.rem, 'DONE-04', 'error')
        self.turn['points']['reply'][0]['evidence'][0]['turn'] = 2
        locate(self.rem, 'REF-06', 'error')
        self.turn['branches'][1]['id'] = 'unique'
        locate(self.rem, 'MAP-05', 'error')

    def test_semantic_fields_cannot_rescore_exact_arguments(self):
        self.turn['tool_semantics'] = [{'id': 'argument', 'fields': ['delay_seconds'],
                                        'tool': 'modify_reminder', 'expected_call': 1}]
        locate(self.rem, 'TOOL-16', 'error')
        locate(self.rem, 'TOOL-14', 'error')
        self.turn['tool_score_groups'][1]['semantic_ids'] = ['argument']
        self.turn['tool_policy']['calls'][1]['arguments'].pop('timezone_name')
        self.turn['tool_semantics'][0]['fields'] = ['timezone_name']
        self.assertNotIn('TOOL-16', {x['code'] for x in inspect(self.rem)})

    def test_invalid_inputs_are_located(self):
        for field, bad, code in [('tool_policy', None, 'TOOL-15'), ('tool_policy', {'calls': [None]}, 'TOOL-15'),
                                 ('branches', [None], 'MAP-02'), ('tool_semantics', {}, 'MAP-02'),
                                 ('tool_score_groups', None, 'MAP-02'), ('rules', [], 'MAP-02')]:
            d = deepcopy(self.rem)
            d['cases'][0]['turns'][0][field] = bad
            self.assertEqual(locate(d, code, 'error')['session'], 'Session-001')
        self.case['completion'] = {'required_checks': [None], 'required_branches': [], 'verification_turns': []}
        locate(self.rem, 'DONE-03', 'error')
        self.case['completion'] = None
        locate(self.rem, 'DONE-01', 'error')

    def test_readable_table_hints(self):
        rows = make_grid(self.rem)
        r = rows[0][1]
        r[7] = '1. 回复质量｜① 说清结果。② 说清结果。\n2. 工具调用｜① 正常路径 1 次。'
        r[8] = '1. 回复质量｜① 遗漏或改变用户要求。② 漏报结果。\n2. 工具调用｜① 读取顺序可变。'
        for code in ['POINT-05', 'POINT-06', 'POINT-07']:
            locate(None, code, 'review', rows)
        self.assertNotIn('DIFF-04', {x['code'] for x in inspect(None, rows)})
        r[7] = '1. 回复质量｜① 说明结果。\n2. 工具调用｜① 正常路径 3 次，若已确认取消则零次调用。'
        r[8] = '1. 回复质量｜① 漏报结果。\n2. 工具调用｜① 未取消却拒绝办理。'
        self.assertEqual([x['code'] for x in inspect(None, rows)], ['POINT-24','SCOPE-01'])

    def test_unrelated_tool_only_mentioned_as_prohibition(self):
        self.dev[0]['points']['tools'][0][0] = '查询当前音量，禁止调用 adjust_volume。'
        self.assertNotIn('TOOL-12', {x['code'] for x in inspect(self.doc)})

    def test_placeholder_review_and_basis(self):
        t = self.doc['cases'][1]['turns'][0]
        t['review'] = '已检查。'
        t['basis']['reply'][1] = '低难度'
        locate(self.doc, 'REVIEW-02', 'pending')
        locate(self.doc, 'DIFF-02', 'error')


if __name__ == '__main__':
    unittest.main()
