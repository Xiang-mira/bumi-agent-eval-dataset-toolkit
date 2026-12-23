"""Release invariants across planning, drafting and subsequent edits."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import author_retry
import batch_plan
from dataset_io import SCENES
from fast_checks import check_plan
from scale_quality import batch


class Planning(unittest.TestCase):
    def test_exact_and_bounded_dimensions_cover_ordinary_slots_first(self):
        q = dict(scenes=dict(zip(SCENES,[8,8,7,7])),
                 dimensions={'回复质量':24,'上下文与记忆':6,'工具调用':[0,1]})
        parts = batch_plan.plan(30,10,None,workers=8,quotas=q)
        check_plan(parts,30,q,workers=8)
        for p in parts:
            self.assertEqual(p['quotas']['dimensions']['回复质量'],
                             p['turns']-p['quotas']['dimensions']['上下文与记忆'])
        # Keeping the batch totals identical cannot make two unscored slots legal.
        dest = next(p for p in parts if p['quotas']['dimensions']['上下文与记忆']>=1)
        dest['quotas']['dimensions']['回复质量'] += 2
        origin=next(p for p in parts if p is not dest and p['quotas']['dimensions']['回复质量']>=2)
        origin['quotas']['dimensions']['回复质量'] -= 2
        with self.assertRaises(ValueError):
            check_plan(parts,30,q,workers=8)

    def test_open_task_range_keeps_room_for_both_siblings(self):
        for total, cap in [(10,10),(30,10),(50,8)]:
            for lower,upper in [(0,total//5),(1,total//5),(0,1)]:
                q = dict(scenes={s:total//4+(i<total%4) for i,s in enumerate(SCENES)},tasks={'日常交流':[lower,upper]})
                parts = batch_plan.plan(total,cap,None,workers=8,quotas=q)
                check_plan(parts,total,q,limit=cap,workers=8)
                limits = [p['quotas']['tasks']['日常交流'] for p in parts]
                pairs = [(v,v) if type(v) is int else v for v in limits]
                self.assertEqual([sum(nums) for nums in zip(*pairs)],[lower,upper])
                self.assertTrue(any(not r['task'] and r['scene']=='闲聊与陪伴'
                                    for p in parts for r in p['outline']))

    def test_replay_checks_frozen_task_slots(self):
        q = dict(scenes={'知识与学习':4,'闲聊与陪伴':4,'玩乐与互动':4})
        parts = batch_plan.plan(12,10,None,workers=8,quotas=q)
        for p in parts:
            for row in p['outline']:
                row['task'] = SCENES[row['scene']][0]
        check_plan(parts,12,q,workers=8)
        with self.assertRaisesRegex(ValueError,'知识问答'):
            check_plan(parts,12,dict(q,tasks={'知识问答':0}),workers=8)

    def test_replay_checks_scene_bands_and_session_peaks(self):
        q = dict(scenes={'知识与学习':4,'闲聊与陪伴':4,'玩乐与互动':4})
        parts = batch_plan.plan(12,10,None,workers=8,quotas=q)
        import ability_mix
        ability_mix.assign_explicit(parts,{'低':3,'中':5,'高':4})
        for p in parts:
            p['mix']['scenes']={s:dict(multi=[0,n],reply=[1,n]) for s,n in p['quotas']['scenes'].items() if n}
        for extra in [dict(dimensions={'回复质量':0}),dict(difficulty={'高':0})]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                check_plan(parts,12,dict(q,**extra),workers=8)


class Changes(unittest.TestCase):
    def test_chain_is_checked_again_after_edit_of_later_session(self):
        parts = [dict(turns=1),dict(turns=1,quality='integrated',session_lengths=[1])]
        doc = batch(2)
        t = doc['cases'][1]['turns'][0]
        t.update(task='语言娱乐',text='从山开头，以友结尾，接三个双字词接龙。',reply='山地、地球、球友。')
        designs = [{},dict(chain=['山地','地球','球友'])]
        self.assertFalse(batch_plan.group_failures(doc,parts,designs=designs))
        t['text'] = t['text'].replace('山','雪')
        self.assertIn('指定首尾',''.join(batch_plan.group_failures(doc,parts,designs=designs)))
        self.assertTrue(batch_plan.group_failures(doc,parts,designs=designs[:1]))

    def test_reminder_retry_does_not_claim_historical_uniqueness(self):
        self.assertNotIn('唯一非空',author_retry.PROMPT)
        self.assertIn('1 至 128',author_retry.PROMPT)
        self.assertIn('只凭单次记录不能判断历史复用',author_retry.PROMPT)
