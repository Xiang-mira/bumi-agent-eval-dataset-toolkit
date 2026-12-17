"""Offline, provider-independent tests of capability and difficulty allocation."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import ability_mix as mix
from dataset_io import DIM, LEVELS, SCENES


def commission(lengths):
    """Exercise many one-scene fragments as well as linked sessions."""
    parts = []
    offset = 0
    for sessions in lengths:
        n = sum(sessions)
        slots = [list(SCENES)[i % len(SCENES)] for i in range(offset,offset+n)]
        parts.append(dict(quality='integrated',turns=n,session_lengths=sessions,
                          quotas={'scenes':dict(Counter(slots))}))
        offset += n
    return parts


class AbilityMix(unittest.TestCase):
    def test_apportions_global_targets_and_keeps_a_no_tool_witness(self):
        for n in (10,13,25,30,38,50,97,100,121,500):
            for size in (1,3,5,8,10):
                with self.subTest(n=n,size=size):
                    parts = commission([[min(size,n-k)] for k in range(0,n,size)])
                    mix.assign(parts,{})
                    stats = mix.preview(parts)
                    self.assertEqual(sum(p['quotas']['difficulty']['高'][0] for p in parts),(33*n+50)//100)
                    self.assertEqual(sum(stats['session_peaks'].values()),len(parts))
                    if len(parts)>1:
                        self.assertGreater(stats['session_peaks']['中'],0)
                    normal = 0
                    for scene in SCENES:
                        count = sum(p['quotas']['scenes'].get(scene,0) for p in parts)
                        bands = stats['scene_bands'][scene]
                        if count>=4:
                            self.assertLess(bands['reply'][1],count)
                            self.assertGreater(bands['multi'][0],0)
                        if scene=='个性化记忆':
                            continue
                        normal += count
                        minimum = sum(p['coverage']['intent_min'].get(scene,0) for p in parts)
                        self.assertEqual(minimum, (count*(40 if scene=='行动与办事' else 70)+50)//100)
                    self.assertEqual(sum(p['coverage']['multi_min'] for p in parts),(55*normal+50)//100)
                    for p in parts:
                        mix.validate(p)
                        self.assertNotIn('tools',p['quotas'])
                        # No tool calls or extra memory labels are needed to meet
                        # either the per-scene bands or the original floors.
                        rows = []
                        for s,band in p['mix']['scenes'].items():
                            k = band['multi'][0]
                            d = 'context_memory' if s=='个性化记忆' else 'intent'
                            for i in range(p['quotas']['scenes'][s]):
                                points = {d:[['正确决策','错误决策']]}
                                if i<k:
                                    points['reply'] = [['按另一个格式交付','漏掉格式要求']]
                                rows.append(dict(task=SCENES[s][0],points=points))
                            self.assertLessEqual(p['coverage']['intent_min'].get(s,0),p['quotas']['scenes'][s])
                        self.assertFalse(mix.issues(p,[dict(turns=rows)],1))

    def test_text_mix_satisfies_joint_bounds_for_all_small_intervals(self):
        for n in range(1,7):
            pairs = [(a,b) for a in range(n+1) for b in range(a,n+1)]
            for floor in range(n+1):
                for a,b in pairs:
                    for c,d in pairs:
                        band = dict(multi=[a,b],reply=[c,d])
                        counts = mix._text_counts(n,band,floor,False)
                        possible = any(x>=a and x<=b and c<=y<=d and n+x-y>=floor
                                       for x,y in pairs)
                        self.assertEqual(counts is not None,possible,(n,band,floor))
                        if counts is not None:
                            self.assertEqual(sum(counts.values()),n)
                            self.assertGreaterEqual(min(counts.values()),0)
                            both = counts['意图+回复']
                            self.assertTrue(a<=both<=b)
                            self.assertTrue(c<=both+counts['仅回复']<=d)
                            self.assertGreaterEqual(both+counts['仅意图'],floor)
                        if floor:
                            continue
                        memory = mix._text_counts(n,band,0,True)
                        self.assertEqual(memory is not None,c<=b)
                        if memory:
                            self.assertEqual(sum(memory.values()),n)
                            self.assertGreaterEqual(min(memory.values()),0)
                            self.assertTrue(a<=n-memory['仅记忆']<=b)
                            self.assertTrue(c<=memory['记忆+回复']<=d)

    def test_joint_mix_reaches_author_prompt_without_changing_plan(self):
        from production import author_prompt
        scene = '知识与学习'
        p = dict(turns=3,quality='integrated',session_lengths=[3],
                 quotas=dict(scenes={scene:3},tasks={'知识问答':3,'实时查询':[0,0]}),
                 coverage=dict(multi_min=2,intent_min={scene:2}),
                 mix=dict(scenes={scene:dict(multi=[2,3],reply=[1,2])}))
        original = deepcopy(p)
        prompt = author_prompt(dict(part=p,parameter_catalog={}))
        self.assertIn('意图+回复2轮、仅意图1轮',prompt)
        self.assertIn('points.reply',prompt)
        self.assertEqual(p,original)
        constrained = author_prompt(dict(part=p,parameter_catalog={},
                                         quotas={'dimensions':{'回复质量':1}}))
        self.assertNotIn('意图+回复2轮',constrained)
        self.assertNotIn('意图+回复2轮',mix.guidance(p,{'tools':{'web_search':1}}))
        p['quotas']['dimensions'] = {'工具决策':1}
        self.assertNotIn('意图+回复2轮',mix.guidance(p))
        del p['quotas']['dimensions']
        p['quotas']['tasks'] = {'知识问答':2,'实时查询':1}
        self.assertNotIn('意图+回复2轮',mix.guidance(p))
        p['quotas'].pop('tasks')
        p['coverage']['multi_min'] = 3
        self.assertNotIn('意图+回复2轮',mix.guidance(p))

    def test_memory_and_tool_tasks_keep_their_own_contracts(self):
        p = dict(quotas=dict(scenes={'行动与办事':1,'个性化记忆':4}),
                 mix=dict(scenes={'行动与办事':dict(multi=[1,1],reply=[0,1]),
                                  '个性化记忆':dict(multi=[2,4],reply=[0,1])}))
        hint = mix.guidance(p)
        self.assertIn('记忆+回复1轮、记忆+意图1轮、仅记忆2轮',hint)
        self.assertNotIn('行动与办事可用',hint)

    def test_preserves_explicit_axes_independently(self):
        parts = commission([[2],[4],[7],[8]])
        mix.assign(parts,{'dimensions':{'意图理解':0}})
        self.assertTrue(all('coverage' not in p and 'scenes' not in p['mix'] for p in parts))
        self.assertTrue(all('difficulty' in p['quotas'] for p in parts))
        custom = commission([[2],[4],[7],[8]])
        for p in custom:
            p['quotas']['difficulty'] = {'低':p['turns']}
        mix.assign(custom,{'difficulty':{'低':21}})
        self.assertEqual(mix.preview(custom).keys(),{'scene_bands'})
        for p in custom:
            self.assertEqual(p['quotas']['difficulty'],{'低':p['turns']})
            mix.validate(p)
        locked = commission([[4],[5],[6]])
        snapshot = deepcopy(locked)
        mix.assign(locked,{'dimensions':dict.fromkeys([DIM['reply'],DIM['intent']],0)})
        self.assertEqual(locked,snapshot)
        mix.assign(locked,{'dimensions':{'上下文与记忆':3}})
        self.assertTrue(all('coverage' in p for p in locked))

    def test_grouping_does_not_change_dialogue_peaks_or_batch_ranges(self):
        a = mix.assign(commission([[2],[3],[4],[7],[8],[5],[5]]),{})
        b = mix.assign(commission([[2,3],[4,7],[8,5,5]]),{})
        self.assertEqual(mix.preview(a),mix.preview(b))
        self.assertEqual([h for p in a for h in p['mix']['peaks']],
                         [h for p in b for h in p['mix']['peaks']])
        self.assertTrue(all(mix.preview(b)['session_peaks'].values()))
        self.assertEqual(mix.preview(b)['high_target'],14)

    def test_difficulty_uses_actual_basis_and_peaks_in_session_order(self):
        p = dict(mix=dict(peaks=['低','中','高'],high_target=1))
        def case(*levels):
            return dict(turns=[dict(task='知识问答',difficulty=x,points={'reply':[['正','负']]}) for x in levels])
        cases = [case('低','低'),case('低','中'),case('中','高')]
        self.assertEqual(mix.issues(p,cases,1),[])
        self.assertEqual(len(mix.issues(p,cases[::-1],1)),2)
        cases[2]['turns'][1]['basis'] = {'reply':['中','只需要判断一个对象是否满足范围要求']}
        self.assertIn('会话3',mix.issues(p,cases,1)[0])

    def test_rejects_monocultures_in_their_own_scene(self):
        parts = mix.assign(commission([[5]]*8),{})
        errors = []
        for p in parts:
            rows = [dict(task=SCENES[s][0],points={'context_memory':[1]} if s=='个性化记忆'
                         else {'intent':[1],'reply':[1]}) for s in SCENES]
            errors.extend(mix.issues(p,[dict(turns=rows)],1))
        self.assertTrue(any('个性化记忆的多维' in x for x in errors))
        for s in list(SCENES)[:-1]:
            self.assertTrue(any(s+'的回复质量' in x for x in errors))

    def test_exact_inventory_preserves_levels_and_spreads_across_sessions(self):
        for lengths in ([[1,1],[2],[4],[3]], [[3],[8],[6],[6],[2]], [[5]]*7):
            total = sum(sum(x) for x in lengths)
            for low in range(total+1):
                for mid in range(total-low+1):
                    levels = dict(zip(LEVELS,[low,mid,total-low-mid]))
                    ps = commission(lengths)
                    mix.assign_explicit(ps,{k:v for k,v in levels.items() if v})
                    mix.assign(ps,{'difficulty':levels})
                    for p in ps:
                        mix.validate(p)
                        self.assertEqual(sum(p['quotas']['difficulty'].values()),p['turns'])
                    for k,v in levels.items():
                        self.assertEqual(sum(p['quotas']['difficulty'][k] for p in ps),v)
        ps = commission([[5]]*100)
        mix.assign_explicit(ps,{'低':130,'中':170,'高':200})
        self.assertTrue(all(sum(p['quotas']['difficulty']['高'] for p in ps[i:i+10])>0
                            for i in range(0,len(ps),10)))
        self.assertLess(mix.preview(ps)['session_peaks']['高'],len(ps))
        for bad in ({'高':1},{'低':-1,'高':501},{'中':True,'低':499},{'其他':500}):
            with self.assertRaises(ValueError):
                mix.assign_explicit(ps,bad)

    def test_malformed_and_impossible_mix_rejected(self):
        p = mix.assign(commission([[2,3,6]]),{})[0]
        for invalid in (None,{},dict(extra=1),dict(peaks=['低']),dict(high_target=2),
                        dict(peaks=['低']*3,high_target=0),dict(peaks=['高']*3,high_target=True),
                        dict(peaks=['未知']*3,high_target=3),dict(scenes={})):
            with self.assertRaises(ValueError):
                mix.validate(dict(p,mix=invalid))
        for interval in ([False,1],[1,0],[0,100],None,[0,0,1]):
            invalid = deepcopy(p)
            invalid['mix']['scenes']['知识与学习']['multi'] = interval
            with self.assertRaises(ValueError):
                mix.validate(invalid)
        self.assertIn('peaks',mix.guidance(p))
        self.assertIn('multi',mix.guidance(p))
        self.assertFalse(mix.preview([{}]))
        self.assertFalse(mix.guidance({}))
        self.assertFalse(mix.issues({},[],1))
        mix.validate({})
