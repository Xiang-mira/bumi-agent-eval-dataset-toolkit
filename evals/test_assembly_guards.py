"""Offline boundaries for deterministic assembly of new author drafts."""
from copy import deepcopy
import unittest

from test_dual import ROOT, read_json
from dataset_io import iter_turns
from fast_checks import canonical_draft
from production import feedback


class AssemblyGuards(unittest.TestCase):
    def setUp(self):
        self.reminder = read_json(ROOT / 'assets/reminder-draft.json')

    def assemble(self, raw, *, valid):
        before = deepcopy(raw)
        doc, changes = canonical_draft(raw)
        self.assertEqual(raw, before)
        plan = [dict(task=t['task']) for _, _, t in iter_turns(raw)]
        problems = feedback(doc, plan)
        if valid:
            self.assertEqual(problems, [])
            self.assertEqual(canonical_draft(doc), (doc, {}))
        else:
            self.assertTrue(problems, 'An ambiguous or conflicting draft reached independent QA')
        return doc, changes

    def test_complete_examples_are_fixed_points(self):
        for doc in (self.reminder, read_json(ROOT / 'assets/example.json')):
            with self.subTest(sessions=len(doc['cases'])):
                self.assertEqual(self.assemble(doc, valid=True), (doc, {}))

    def test_single_turn_completion_moves_without_changing_the_evidence(self):
        raw = deepcopy(self.reminder)
        case = raw['cases'][0]
        case['turns'][0]['completion'] = case.pop('completion')
        doc, changes = self.assemble(raw, valid=True)
        self.assertEqual(doc, self.reminder)
        self.assertTrue(changes)

    def test_conflicting_completion_cannot_override_the_case(self):
        raw = deepcopy(self.reminder)
        case = raw['cases'][0]
        case['turns'][0]['completion'] = dict(case['completion'], required_checks=['reply', 'auto_tools_1'])
        doc, _ = self.assemble(raw, valid=False)
        self.assertEqual(doc['cases'][0], case)

    def test_multiturn_completion_is_not_inferred_from_a_single_turn(self):
        raw = read_json(ROOT / 'assets/example.json')
        case = raw['cases'][3]
        self.assertEqual(len(case['turns']), 2)
        case.pop('completion')
        case['turns'][0]['completion'] = dict(required_checks=['t1_reply_1'],
                                            required_branches=['available1'], verification_turns=[])
        doc, _ = self.assemble(raw, valid=False)
        self.assertNotEqual(doc['cases'][3].get('completion'), case['turns'][0]['completion'])

    def test_conditional_and_mutually_exclusive_branches_require_a_decision(self):
        for exclusive in (False, True):
            with self.subTest(exclusive=exclusive):
                raw = deepcopy(self.reminder)
                case = raw['cases'][0]
                case.pop('completion')
                case.pop('completion_review')
                if exclusive:
                    branches = case['turns'][0]['branches']
                    many = deepcopy(branches[0])
                    many.update(id='many', requirement='同一份首次查询中匹配两条提醒')
                    many['predicate']['all'][1]['value'] = 2
                    branches.append(many)
                doc, _ = self.assemble(raw, valid=False)
                case = doc['cases'][0]
                self.assertFalse(case.get('completion', {}).get('required_branches'))
                self.assertNotIn('completion_review', case)

    def test_joint_success_needs_actual_explanation(self):
        raw = deepcopy(self.reminder)
        raw['cases'][0].pop('completion_review')
        doc, _ = self.assemble(raw, valid=False)
        self.assertEqual(doc['cases'][0]['completion'], self.reminder['cases'][0]['completion'])
        self.assertNotIn('completion_review', doc['cases'][0])

    def test_source_row_is_computed_but_explicit_score_conflicts_survive(self):
        raw = deepcopy(self.reminder)
        raw['cases'][0]['turns'][0]['tool_score_groups'][0]['source']['row'] = 47
        doc, changes = self.assemble(raw, valid=True)
        self.assertEqual(doc, self.reminder)
        self.assertTrue(changes)
        for field, value in (('source', dict(row=2, number=4)), ('calls', [1]),
                             ('semantic_ids', ['missing']), ('requirement', '用 adjust_volume 设定音量。')):
            with self.subTest(field=field):
                raw = deepcopy(self.reminder)
                group = raw['cases'][0]['turns'][0]['tool_score_groups'][0]
                group[field] = value
                doc, _ = self.assemble(raw, valid=False)
                self.assertEqual(doc['cases'][0]['turns'][0]['tool_score_groups'][0], group)

    def test_unknown_tool_point_fields_are_not_silently_stripped(self):
        raw = deepcopy(self.reminder)
        points = raw['cases'][0]['turns'][0]['points']['tools']
        yes, no = points[0]
        points[0] = dict(yes=yes, no=no, skip_if_failed=True)
        doc, _ = self.assemble(raw, valid=False)
        self.assertEqual(doc['cases'][0]['turns'][0]['points']['tools'], points)

    def test_first_lookup_and_readback_cannot_be_matched_by_position(self):
        for partial in (False, True):
            with self.subTest(partial=partial):
                raw = deepcopy(self.reminder)
                turn = raw['cases'][0]['turns'][0]
                if partial:
                    for index in (0, 2):
                        turn['tool_score_groups'][index].pop('calls')
                else:
                    turn.pop('tool_score_groups')
                doc, _ = self.assemble(raw, valid=False)
                groups = doc['cases'][0]['turns'][0].get('tool_score_groups', [])
                self.assertFalse(any(i in (0, 2) for g in groups for i in g.get('calls', [])))
