"""Preflight of ordered sessions and non-memory scoring coverage, without a model."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from fast_checks import check_plan


def group(*lengths, **quotas):
    return dict(turns=sum(lengths), session_lengths=list(lengths), quotas=quotas)


def preflight(parts, request='', **quotas):
    return check_plan(parts, sum(p['turns'] for p in parts), quotas, request=request)


class SessionLimits(unittest.TestCase):
    def test_source_capacity_for_each_kind_of_memory(self):
        for lengths, name in [((1,1),'同一会话'), ((2,),'跨会话记忆')]:
            with self.subTest(lengths=lengths):
                with self.assertRaises(ValueError):
                    preflight([group(*lengths, context={name:1})])
                with self.assertRaises(ValueError):
                    preflight([group(*lengths)], context={name:1})
        preflight([group(1,1)], context={'跨会话记忆':1})
        preflight([group(2)], context={'同一会话':1})

    def test_memory_tail_depends_on_order_not_just_capacity(self):
        same = {'同一会话':1, '跨会话记忆':0}
        preflight([group(1,2)], context=same)
        with self.assertRaisesRegex(ValueError,'MEM-04'):
            preflight([group(2,1)], context=same)
        with self.assertRaises(ValueError):
            preflight([group(2,1,2)], context={'同一会话':2}, request='batch.memory=false')
        # The final singleton may retrieve a fact from the first session.
        preflight([group(2,1)], context={'同一会话':1,'跨会话记忆':1})
        preflight([group(2,1)], context={'同一会话':1})

    def test_later_groups_must_supply_their_own_source_in_their_first_session(self):
        first = group(2, tasks={'记忆检索':1})
        with self.assertRaisesRegex(ValueError,'MEM-04'):
            preflight([first,group(1,2)])
        with self.assertRaises(ValueError):
            preflight([first,group(2,2)], dimensions={'上下文与记忆':2})
        # A source, a memory target and ordinary follow-ups may share a session.
        preflight([first,group(4,2)], context={'同一会话':3,'跨会话记忆':0})
        preflight([first,group(3,1)], context={'同一会话':2,'跨会话记忆':1})

    def test_global_counts_are_jointly_reachable_with_flexible_and_fixed_groups(self):
        parts = [dict(turns=3),group(2,1)]
        before = deepcopy(parts)
        with self.assertRaises(ValueError):
            preflight(parts, scenes={'个性化记忆':2}, context={'跨会话记忆':0})
        preflight(parts, scenes={'个性化记忆':2}, context={'跨会话记忆':[0,1]})
        preflight(parts, tasks={'记忆检索':3}, context={'同一会话':2,'跨会话记忆':1})
        self.assertEqual(parts,before)

    def test_no_memory_required_for_ordinary_followups(self):
        preflight([group(1,2,1), group(3)], request='batch.memory=false',
                  dimensions={'上下文与记忆':0}, tasks={'知识问答':7})
        preflight([dict(turns=3)], context={'同一会话':2})


class DimensionLimits(unittest.TestCase):
    def test_intent_requires_enough_turns_in_each_scene_and_in_total(self):
        part = dict(group(3), coverage=dict(intent_min={'知识与学习':1,'闲聊与陪伴':1},multi_min=1))
        for q in [dict(scenes={'知识与学习':0}),dict(tasks={'日常交流':0,'交互控制':0}),
                  dict(dimensions={'意图理解':1}),dict(scenes={'个性化记忆':2})]:
            with self.subTest(quotas=q):
                with self.assertRaises(ValueError):
                    preflight([dict(part,quotas=q)])
                with self.assertRaises(ValueError):
                    preflight([part], **q)
        with self.assertRaises(ValueError):
            preflight([part,part], dimensions={'意图理解':3})
        preflight([part], dimensions={'意图理解':2,'回复质量':2,'工具决策':0})

    def test_memory_turns_and_repeated_labels_cannot_fill_multi_floor(self):
        part = dict(group(4), coverage=dict(intent_min={},multi_min=2))
        with self.assertRaises(ValueError):
            preflight([part], scenes={'个性化记忆':3})
        # Enough labels in total, but the only second dimension appears once.
        with self.assertRaises(ValueError):
            preflight([part], scenes={'个性化记忆':2},
                      dimensions={'意图理解':1,'工具决策':0,'回复质量':4})
        # All four ordinary turns require at least one scored dimension.
        with self.assertRaises(ValueError):
            preflight([part], scenes={'个性化记忆':0},
                      dimensions={'意图理解':2,'工具决策':1,'回复质量':2})
        preflight([part], scenes={'个性化记忆':2},
                  dimensions={'意图理解':0,'工具决策':2,'回复质量':2})

    def test_intent_and_multi_floors_can_share_ordinary_turns(self):
        part = dict(group(2), coverage=dict(intent_min={'行动与办事':2},multi_min=2))
        preflight([part], scenes={'行动与办事':2},
                  dimensions={'意图理解':2,'工具决策':2,'回复质量':0})
        with self.assertRaises(ValueError):
            preflight([part, part], dimensions={'意图理解':4,'工具决策':1,'回复质量':2})


if __name__ == '__main__':
    unittest.main()
