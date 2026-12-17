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
