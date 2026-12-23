"""Contract-level tests, without a model."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from delivery_signals import delivery_gap


def check(text,yes,no='内容不合要求。',**kw):
    return delivery_gap(dict(text=text,points={'reply':[[yes,no]]},**kw))


class Delivery(unittest.TestCase):
    def test_optional_care(self):
        for text,yes in [('先安慰我一句。','安慰若有交付，只说一句。'),
                         ('能给我打打气吗？','鼓励若有交付，回应紧张。')]:
            self.assertTrue(check(text,yes))
            self.assertFalse(check(text,yes,'未给出实际鼓励。'))
            self.assertFalse(check('如果方便，'+text,yes))
            self.assertFalse(check(text,yes,tool_policy={'mode':'required'}))
            self.assertFalse(delivery_gap(dict(text=text,points={'reply':[[yes,'不贴切'],['必须给出鼓励。','缺失']]})))

    def test_exclusive_clues(self):
        self.assertTrue(check('只说谜面，别揭底。','谜面能指向影子，未说出谜底。'))
        self.assertTrue(check('只给两条线索。','仅给线索。'))
        self.assertTrue(check('只给两条线索。','给出两条线索。'))
        self.assertFalse(check('只给两条线索。','仅交付二条线索。'))
        self.assertFalse(check('只给两条线索。','提供2条线索。','附加解释或旁白。'))
        self.assertFalse(check('只说谜面。','只给出谜面。'))
        self.assertFalse(check('请解释“只说谜面”。','说明含义。'))

    def test_unconditional_duplicate_is_detected_across_dimensions(self):
        yes, no = '准确说明雨天改去室内。','漏答室内安排或将活动留在户外。'
        t = dict(text='下雨去哪？',points=dict(context_memory=[[yes,no]],reply=[dict(yes=yes,no=no)]))
        self.assertIn('重复计分',delivery_gap(t))
        t['points'] = dict(context_memory=[[yes,no],[yes,no]])
        self.assertIn('上下文与记忆第2项',delivery_gap(t))
        for second in (dict(yes=yes,no='说反了。'),dict(yes='给出地点。',no=no),
                       dict(yes=yes,no=no,condition=dict(branch='fail',when='met')),
                       dict(yes=yes,no=no,contextScope='session')):
            t['points'] = dict(context_memory=[[yes,no],second])
            self.assertEqual(delivery_gap(t),'')
