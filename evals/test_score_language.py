"""Current and compact rows share one check for conflicting score instructions."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import bumi
from check_structure import structure
from dataset_io import make_grid, read_json, public_row, import_row
from production import feedback


class ScoreLanguage(unittest.TestCase):
    def setUp(self):
        self.doc = read_json(ROOT/'assets/example.json')
        self.turn = self.doc['cases'][0]['turns'][0]
        self.reply = self.turn['points']['reply'][0]

    def errors(self, compact=False):
        issues = []
        rows = make_grid(self.doc)
        if compact:
            structure([(n, import_row(public_row(r), 'current')) for n, r in rows], issues)
        else:
            bumi.check(self.doc, rows, issues)
        return [i for i in issues if i['level']=='error']

    def test_bad_atomic_grade_points_to_real_field(self):
        for instruction in ('部分正确给1分。', '部分满足：1分。', '本项仅允许0、1、2分。',
                            '本考点答对一半得1.0分。', '部分满足：１．０分。', '部分满足时算1分。',
                            '本考点只能给0分、1分、2分。', '部分满足时按50%处理。'):
            self.reply['yes'] = '明确答出还可以借两本，'+instruction
            for compact in (False, True):
                with self.subTest(instruction=instruction, compact=compact):
                    issues = [i for i in self.errors(compact) if i['code']=='POINT-11']
                    self.assertEqual([(i['row'],i['field'],i['actual']) for i in issues],
                                     [(2,'points.reply.1.yes',self.reply['yes'])])

    def test_hidden_tool_negative_is_checked_when_spec_is_supplied(self):
        self.turn['points']['tools'][0][1] = '发起任何工具请求或部分满足：1分。'
        self.assertEqual(self.errors(compact=True), [])
        rows = [(n,import_row(public_row(r),'current')) for n,r in make_grid(self.doc)]
        issues = []
        bumi.check(self.doc, rows, issues)
        self.assertEqual([i['field'] for i in issues if i['code']=='POINT-11'], ['points.tools.1.no'])

    def test_unverified_cannot_be_scored_as_failure(self):
        item = self.doc['cases'][4]['turns'][1]['points']['context_memory'][0]
        for threat in ('缺证判零分', '证据缺失时直接计0分', '必要日志缺失，判错', '证据不齐计零分'):
            with self.subTest(threat=threat):
                item[0] = '今天夹在书里，'+threat+'。'
                self.assertIn(('SCORE-03','points.context_memory.1.yes'),
                              [(i['code'],i['field']) for i in self.errors()])
        item[0] = '今天夹在书里，缺证时待判。'
        self.assertEqual(self.errors(), [])

    def test_other_dimensions_must_not_supply_the_grade(self):
        self.reply['yes'] = '仅在工具调用得2分时才核对是否答出还能借两本。'
        self.doc['cases'][4]['turns'][1]['points']['context_memory'][0][1] = '回复得2分即可通过。'
        self.assertEqual([i['field'] for i in self.errors() if i['code']=='POINT-14'],
                         ['points.reply.1.yes','points.context_memory.1.no'])

    def test_dimension_override_and_special_rules(self):
        self.reply['yes'] = '明确答出还可以借两本，未满足时本维度直接判零。'
        self.assertIn(('SCORE-02','points.reply.1.yes'), [(i['code'],i['field']) for i in self.errors()])
        self.reply['yes'] = '明确答出还可以借两本。'
        for code, rule in [('SCORE-02','核心项未通过时，回复质量整维为0分。'),
                           ('POINT-14','若工具调用满分，回复质量直接通过。')]:
            self.turn['special_rules'] = rule
            for compact in (False, True):
                self.assertIn((code,'特殊判定规则'), [(i['code'],i['field']) for i in self.errors(compact)])

    def test_business_facts_are_not_grade_instructions(self):
        self.turn['text'] = '比赛第一名得1分，其他人不得分。只告诉我第二名能得几分。不要查资料。'
        self.reply.update(yes='明确指出第二名为0分。', no='说第二名可得1分。')
        self.assertNotIn('POINT-11', [i['code'] for i in self.errors()])
        self.reply['no'] += '部分满足：1分。'
        self.assertIn('POINT-11', [i['code'] for i in self.errors()])

    def test_dimension_summaries_and_negated_instructions(self):
        for rule in ('该维度两项中只满足一项时得1分。','维度全对得2分，部分正确得1分，全错得0分。',
                     '本维度两个考点中只满足一个时得1分。', '本维度全部不满足时归零。',
                     '不依据工具调用得分判断本项。', '只用对话证据，不应获得一分。',
                     '限时为一分二十秒。', '1分钟不等于1小时。', '不得按缺失的回执补零。'):
            with self.subTest(rule=rule):
                self.turn['special_rules'] = rule
                self.assertEqual(self.errors(), [])

    def test_critical_is_boolean_in_author_preflight(self):
        plan = [dict(task=t['task']) for c in self.doc['cases'] for t in c['turns']]
        for value in ('false','true',1,0,None):
            with self.subTest(value=value):
                self.reply['critical'] = value
                self.assertIn(('POINT-16','points.reply.1.critical'),[(i['code'],i['field']) for i in self.errors()])
                self.assertIn('POINT-16',str(feedback(self.doc,plan,publishing=True)))
        self.reply['critical'] = False
        self.reply.pop('core_reason')
        self.assertNotIn('POINT-16', [i['code'] for i in self.errors()])
