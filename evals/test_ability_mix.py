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
    def test_hints_never_become_access_or_score_requirements(self):
        for n in (10,13,25,30,38,50,97,100,121,500):
            for size in (1,3,5,8,10):
                with self.subTest(n=n,size=size):
                    parts=commission([[min(size,n-k)] for k in range(0,n,size)])
                    original=deepcopy(parts)
                    mix.assign(parts,{})
                    self.assertEqual(sum(p.pop('challenge_hint') for p in parts),(40*n+50)//100)
                    self.assertEqual(parts,original)
                    self.assertEqual(mix.preview(parts),{})

    def test_only_observable_independent_dimensions_count_in_any_scene(self):
        for scene in SCENES:
            for count in range(1,7):
                for memory in range(count+1):
                    part=dict(mix=dict(scenes={scene:dict(multi=[memory,memory],reply=[count,count])}))
                    rows=[dict(task=SCENES[scene][0],points=dict(reply=[1])) for _ in range(count)]
                    for t in rows[:memory]:
                        t['points']['context_memory']=[2]
                    self.assertFalse(mix.issues(part,[dict(turns=rows)],1))
                    if memory:
                        rows[0]['points']={'reply':[1,2],'intent':[3]}
                        self.assertIn(scene+'的多维',mix.issues(part,[dict(turns=rows)],1)[0])

    def test_joint_mix_reaches_author_prompt_without_changing_plan(self):
        from production import author_prompt
        scene='知识与学习'
        p=dict(turns=3,quality='integrated',session_lengths=[3],
               quotas=dict(scenes={scene:3},tasks={'知识问答':3,'实时查询':[0,0]}),
               coverage=dict(multi_min=2,memory_min={scene:2}),
               mix=dict(scenes={scene:dict(multi=[2,3],reply=[1,2])}))
        original=deepcopy(p)
        prompt=author_prompt(dict(part=p,parameter_catalog={}))
        for term in ('points.reply','part.coverage.memory_min','part.mix.scenes','独立','认知','执行'):
            self.assertIn(term,prompt)
        for obsolete in ('意图+回复','仅意图','意图理解','记忆检索','个性化记忆'):
            self.assertNotIn(obsolete,prompt)
        self.assertEqual(p,original)

    def test_preserves_explicit_axes_independently(self):
        parts=commission([[2],[4],[7],[8]])
        mix.assign(parts,{'dimensions':{DIM['tools']:0}})
        self.assertTrue(all('coverage' not in p and 'mix' not in p for p in parts))
        self.assertTrue(all('difficulty' not in p['quotas'] for p in parts))
        custom=commission([[2],[4],[7],[8]])
        for p in custom:
            p['quotas']['difficulty']={'低':p['turns']}
        snapshot=deepcopy(custom)
        mix.assign(custom,{'difficulty':{'低':21}})
        self.assertEqual(custom,snapshot)
        self.assertEqual(mix.preview(custom),{})
        for p in custom:
            mix.validate(p)

    def test_grouping_does_not_change_explicit_dialogue_peaks_or_batch_ranges(self):
        levels={'低':9,'中':11,'高':14}
        a=mix.assign_explicit(commission([[2],[3],[4],[7],[8],[5],[5]]),levels)
        b=mix.assign_explicit(commission([[2,3],[4,7],[8,5,5]]),levels)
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

    def test_explicit_scene_bands_independent_of_other_scenes(self):
        p=dict(mix=dict(scenes={s:dict(multi=[1,1],reply=[1,1]) for s in SCENES}))
        rows=[dict(task=SCENES[s][0],points={'context_memory':[1],'reply':[1]}) for s in SCENES]
        self.assertEqual(mix.issues(p,[dict(turns=rows)],1),[])
        for i,s in enumerate(SCENES):
            changed=deepcopy(rows)
            changed[i]['points'].pop('reply')
            errors=mix.issues(p,[dict(turns=changed)],1)
            self.assertEqual(len(errors),2)
            self.assertTrue(all(s in message for message in errors))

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
        p = mix.assign_explicit(commission([[2,3,6]]),{'低':3,'中':4,'高':4})[0]
        p['mix']['scenes']={s:dict(multi=[0,n],reply=[0,n]) for s,n in p['quotas']['scenes'].items()}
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
        self.assertIn('不强制',mix.guidance({}))
        self.assertFalse(mix.issues({},[],1))
        mix.validate({})
