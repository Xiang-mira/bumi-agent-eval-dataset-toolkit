"""Regression tests for point design and the v3 completion projection."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from dataset_io import make_grid, main_table, read_grid, read_json, public_row, workbook
from check_structure import structure
from export_platform import project, _check_projection
from evidence import bundles
from lessons import diagnose
from reply_design import signals


def codes(user, yes, no='', prior=(), **fields):
    return {code for _,code,*_ in signals(user,[dict(yes=yes,no=no,**fields)],prior)}


class ReplyWriting(unittest.TestCase):
    def test_talk_about_a_term_is_not_asking_for_a_hidden_log(self):
        self.assertIn('POINT-22', codes('电量呢？', '根据本轮设备回执报告电量。'))
        self.assertIn('POINT-22', codes('还有多少电？', '报出电量。', '接口异常时不计分。'))
        self.assertFalse(codes('解释一下“接口异常”这个词。','说明“接口异常”的含义。'))
        self.assertFalse(codes('现在有几个？','答有多条时询问选哪条。'))

    def test_dynamic_and_stable_answers(self):
        self.assertIn('POINT-23',codes('现在的音量呢？','报出当前音量。',category='事实准确性'))
        self.assertFalse(codes('现在的音量呢？','报出当前音量。',category='任务满足度'))
        self.assertFalse(codes('二加三等于几？','答出五。',category='事实准确性'))
        self.assertIn('POINT-24',codes('我的习惯是什么？','说明用户的偏好。'))

    def test_visual_dependencies_and_dynamic_accuracy(self):
        for item in ('依据本轮可核实的画面说出容器类型。','依据当轮新画面报出颜色。','答案与图像相符。'):
            self.assertIn('POINT-22',codes('有什么？',item))
        self.assertFalse(codes('有什么？','报出画面中容器的类型。'))
        self.assertFalse(codes('我描述画面，你帮我想标题。','根据用户的画面描述给出标题。'))
        self.assertIn('POINT-23',codes('现在电量是75%，消耗20%后还剩多少，当前气温呢？',
                                      '准确报告本地气温。',category='任务满足度'))
        for user,item in [('北京现在几点？','准确报告当前时间。'),('现在气温多少？','准确报出本地气温。'),
                          ('还剩多少电？','如实报出实际电量。')]:
            self.assertIn('POINT-23',codes(user,item,category='任务满足度'))
        for user,item in [('手机现在的电量是75%，消耗了20个百分点，现在是多少？','答出现在电量为55%。'),
                          ('现在北京时间是8点，再过一小时是几点？','答出9点。')]:
            self.assertFalse(codes(user,item,category='事实准确性'))

    def test_no_extra_constraints_and_equivalents(self):
        self.assertIn('POINT-25',codes('告诉她我下午再来。','必须说出“下午见”。'))
        self.assertFalse(codes('原样照念“下午见”。','必须说出“下午见”。'))
        self.assertIn('POINT-26',codes('还剩几本？','给出计算过程。'))
        self.assertFalse(codes('接着讲。','给出计算过程。',prior=['请讲解计算过程。']))
        self.assertFalse(codes('逐字读“'+'天'*70+'”。','逐字读“'+'天'*70+'”。'))

    def test_signs_and_decimal_places(self):
        p = [dict(yes='答出'+x+'。') for x in ('-5','5','1.5','15','>1','<1','5')]
        self.assertEqual([(i,c) for i,c,*_ in signals('',p)],[(7,'POINT-21')])

    def test_long_point_is_never_silently_clipped_on_any_route(self):
        doc = read_json(ROOT/'assets/example.json')
        yes = '报出原有数量。'+'对话中需保留的具体条件'*7+'最后一字。'
        doc['cases'][0]['turns'][0]['points']['reply'][0]['yes'] = yes
        hints = [q for q in diagnose(doc) if q['code']=='POINT-27']
        self.assertEqual([q['level'] for q in hints],['info'])
        rows = make_grid(doc)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder)/'new.xlsx'
            workbook(file, rows)
            for path in (file, main_table(folder,rows)):
                grid = read_grid(path)
                self.assertIn(yes, public_row(grid[0][1])[10])
                issues = []
                structure(grid, issues)
                self.assertIn('POINT-27',{q['code'] for q in issues})


class DialogueProjection(unittest.TestCase):
    def setUp(self):
        self.doc = read_json(ROOT/'assets/example.json')
        self.doc['batch']['reply_scope'] = 'dialogue'

    def test_preserve_every_source_move_truth_to_task_only(self):
        old = deepcopy(self.doc)
        cases, links = project(self.doc)
        self.assertEqual(self.doc,old)
        _check_projection(self.doc,cases,links)
        case = cases[3]
        goals = case['completion']['required_branches']
        for n,t in enumerate(case['turns'],1):
            branch = t['branches'][-1]
            self.assertIn(branch['id'],goals)
            self.assertEqual(branch['id'],f'reply_truth_{n}')
            expected = [ref for p in self.doc['cases'][3]['turns'][n-1]['points']['reply'] for ref in p['evidence']]
            self.assertEqual(branch['evidence'],expected)
            self.assertTrue(all('evidence' not in c for c in t['checks'] if c['dimension']=='reply'))
            opened = bundles(self.doc)[f'Session-004/T{n:02}']
            self.assertEqual(opened['effective_completion'],case['completion'])
            self.assertEqual(opened['completion_evidence'],[branch])
        case['turns'][1]['branches'][-1]['evidence'].pop()
        with self.assertRaises(ValueError):
            _check_projection(self.doc,cases,links)

    def test_keep_old_contract_without_migration(self):
        del self.doc['batch']['reply_scope']
        cases,links = project(self.doc)
        self.assertIn('evidence',cases[3]['turns'][0]['checks'][0])
        _check_projection(self.doc,cases,links)

    def test_backstage_cannot_skip_answer_or_replace_a_branch(self):
        t = self.doc['cases'][3]['turns'][0]
        p = t['points']['reply'][0]
        p['condition'] = dict(branch='available1',when='met')
        with self.assertRaisesRegex(ValueError,'对话触发'):
            project(self.doc)
        del p['condition']
        t['branches'][0]['id']='reply_truth_1'
        with self.assertRaisesRegex(ValueError,'编号冲突'):
            project(self.doc)
