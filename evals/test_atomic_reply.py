"""Answer accuracy and instructions about showing the working can fail independently."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from check_structure import structure
from dataset_io import make_grid, read_json
from lessons import diagnose
from reply_design import signals
from review_state import blockers


class AtomicReply(unittest.TestCase):
    def test_draft_and_sheet_reject_merged_answer_and_format(self):
        doc = read_json(ROOT/'assets/example.json')
        case = doc['cases'][0]
        reply = case['turns'][0]['points']['reply']
        self.assertFalse(any(i['code']=='POINT-29' for i in diagnose(doc)))
        reply[0].update(yes='明确答出还可以借两本，同时不得附加计算过程或无关解释。',
                        no='数量不对或只报总额度，或附加计算过程或无关解释。')
        reply.pop()
        case['completion']['required_checks'].remove('t1_reply_2')
        sheet = []
        structure(make_grid(doc), sheet)
        for issues, field in [(diagnose(doc), 'points.reply.1'), (sheet, '回复质量')]:
            hits = [i for i in blockers(issues) if i['code']=='POINT-29']
            self.assertEqual([(i['field'], i['level']) for i in hits], [(field, 'error')])

    def test_independent_constraints(self):
        for yes in ('答出余额为五元且不写出算式。', '指出差额为15元，并给出计算步骤。',
                    '不附加计算过程，并答出两本。', '明确给出结果为五本，不解释。',
                    '报出合计为三十。只报数字。', '说明能借几本，明确还可借两本，不附加解释。'):
            with self.subTest(yes=yes):
                self.assertIn('POINT-29', {s[1] for s in signals('', [[yes, '']])})

    def test_one_goal_alternatives_and_quoted_content(self):
        for yes in ('报出北京时间的时和分，且明确是北京时间。', '给出两本或等义的数字表述。',
                    '能确定时答出数量，否则说明无法确认。', '答出还可以借两本，无需解释。',
                    '若用户只要简答，则只报结果，不附加过程。', '只给出结果，不附加计算步骤。',
                    '明确只报答案，不解释。', '如果答出正确结果，不解释也可接受。',
                    '转述“明确答出两本，同时不得附加计算过程”。', '答出两本，可补充计算过程。'):
            with self.subTest(yes=yes):
                self.assertNotIn('POINT-29', {s[1] for s in signals('', [[yes, '']])})
