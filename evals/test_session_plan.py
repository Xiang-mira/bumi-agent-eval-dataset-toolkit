"""Commission invariants. No model requests or project fixtures are needed."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
from random import Random
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import batch_plan
import coverage_plan
import session_plan
from dataset_io import PARENT, SCENES, CTX, LEVELS
from fast_checks import check_plan


def inventory(n):
    return coverage_plan.task_quotas(n, None, list(PARENT))


def plan(n, q, cap=10, offset=0, workers=8):
    answer = batch_plan.plan(n,cap,None,workers=workers,quotas=q,offset=offset)
    check_plan(answer,n,q,workers=workers,limit=cap)
    return answer


class Commission(unittest.TestCase):
    def test_content_is_independent_of_workers_and_keeps_dialogues_intact(self):
        for n in (15, 23, 25, 31, 42, 50, 61, 100, 170, 500):
            q=inventory(n)
            p=plan(n,q)
            self.assertEqual(p,plan(n,q,workers=1))
            self.assertEqual(p,plan(n,q,workers=4))
            self.assertTrue(all(x['session_lengths']==[x['turns']] for x in p))
            c=coverage_plan.preview(p)
            self.assertEqual(c['planned_turns'],n)
            self.assertEqual(c['scoped_tasks'],q['tasks'])
            self.assertEqual(sum(c['dependencies'].values()),n)
            self.assertGreater(c['mixed_dialogues'],0)
            if n>=20:
                self.assertGreater(c['dependencies']['distant'],0)
                self.assertGreaterEqual(c['mixed_dialogues']*2,c['ordinary_dialogues'])
                self.assertGreater(c['long_dialogues'],0)
                self.assertGreaterEqual(len(c['challenge_types']),4)
                self.assertNotIn('session_peaks',c)
                self.assertTrue(any(x.get('challenge_hint') for x in p))
            self.assertNotIn('tools',q)

    def test_distinct_decisions_and_failures_in_large_commissions(self):
        for tasks in (list(PARENT), ['知识问答','设备管理','日常交流','提醒管理','语言娱乐']):
            q=coverage_plan.task_quotas(500,None,tasks)
            ps=plan(500,q)
            combinations=[(r['topic'],r['task'],r['skill'],r['trap']) for p in ps for r in p['outline']]
            self.assertEqual(len(set(combinations)),len(combinations))
            self.assertTrue(all(r['topic'] and r['skill']!=r['trap'] for p in ps for r in p['outline']))

    def test_direct_request_preserves_multiple_sessions_and_task_order(self):
        q=inventory(27)
        p,=plan(27,q,32)
        self.assertGreater(len(p['session_lengths']),3)
        self.assertGreater(coverage_plan.preview([p])['mixed_dialogues'],0)
        self.assertEqual(Counter(r['task'] for r in p['outline']), q['tasks'])
        self.assertEqual(p,plan(27,q,32,workers=1)[0])
        b=deepcopy(p)
        b['outline'][0]['task']='虚构任务'
        with self.assertRaises(ValueError):
            check_plan([b],27,q)

    def test_full_task_inventory_and_equivalent_context_intervals(self):
        q=inventory(53)
        m=9
        base=plan(53,q)
        for a,b in ((m,0),([0,m],0),(m,[0,m]),([m,m],0)):
            self.assertEqual(coverage_plan.preview(plan(53,dict(q,context={CTX[0]:a,CTX[1]:b})))['scoped_tasks'],q['tasks'])
        self.assertEqual(base,plan(53,dict(tasks=q['tasks'])))
        intervals={s:[n,n] for s,n in q['scenes'].items()}
        self.assertEqual(coverage_plan.task_quotas(53,dict(scenes=intervals),list(PARENT)),q)
        with self.assertRaises(ValueError):
            check_plan(None,53,dict(q,context={CTX[1]:1}),request='batch.memory=false')

    def test_history_shift_changes_topics_and_preserves_counts(self):
        q=inventory(49)
        a,b=plan(49,q),plan(49,q,offset=937)
        self.assertNotEqual(a[0]['outline'][0]['topic'],b[0]['outline'][0]['topic'])
        for k in ('scoped_tasks','sessions','session_lengths','multi_min','high_min','memory_min'):
            self.assertEqual(coverage_plan.preview(a)[k],coverage_plan.preview(b)[k])

    def test_wrong_sequence_and_weak_long_distance_rejected_before_lock(self):
        p=plan(55, inventory(55))
        part=next(part for part in p if any(r['link']=='distant' for r in part['outline']))
        rows=[dict(task=r['task'],**({'continues':1} if i else {}))
              for i,r in enumerate(part['outline'])]
        coverage_plan.check_design(rows,part,part['quotas'])
        rows[-1]['continues']=len(rows)-1
        with self.assertRaisesRegex(ValueError,'三轮'):
            coverage_plan.check_design(rows,part,part['quotas'])
        rows[-1]['continues']=1
        rows[0]['task']='知识问答' if rows[0]['task']!='知识问答' else '日常交流'
        with self.assertRaisesRegex(ValueError,'会话顺序'):
            coverage_plan.check_design(rows,part,part['quotas'])
        self.assertTrue(session_plan.submitted(part,[dict(turns=rows)],1))

    def test_author_source_suggestions_respect_local_layout_and_frozen_contract(self):
        for n,cap in ((27,32),(73,10),(500,10)):
            parts=plan(n,dict(inventory(n),context={CTX[0]:1}),cap)
            original=deepcopy(parts)
            kinds=Counter()
            for p in parts:
                rows=coverage_plan.planning_aid(p)['layout']
                for r,aid in zip(p['outline'],rows,strict=True):
                    kinds[r['link']]+=1
                    end={'memory':1,'distant':aid['turn']-2}.get(r['link'],aid['turn'])
                    self.assertEqual(aid['allowed_continues'],list(range(1,end)))
                    self.assertEqual('contrast' in aid, r.get('challenge',False))
                    if r['link'] not in ('dependent','distant'):
                        self.assertNotIn('bridge',aid)
                        continue
                    bridge=aid['bridge']
                    self.assertIn('→',bridge['effect'])
                    self.assertIn(bridge['source'],aid['allowed_continues'])
                    local=aid['slot']-aid['turn']+bridge['source']-1
                    self.assertEqual(rows[local]['session'],aid['session'])
                    self.assertNotEqual(p['outline'][local]['link'],'memory')
                    if r['link']=='distant':
                        self.assertGreaterEqual(aid['turn']-bridge['source'],3)
            self.assertTrue(all(kinds[k] for k in ('dependent','memory')))
            if n>27:
                self.assertGreater(kinds['distant'],0)
            self.assertEqual(original,parts)

    def test_author_hints_cover_cross_scene_and_vary_with_actual_task(self):
        part=dict(session_lengths=[3,2],outline=[
            dict(scene='知识与学习',task='知识问答',link='start'),
            dict(scene='行动与办事',task='设备管理',link='dependent'),
            dict(scene='知识与学习',task='知识问答',link='dependent',challenge=True,skill='条件分支'),
            dict(scene='玩乐与互动',task='语言娱乐',link='start'),
            dict(scene='行动与办事',task='提醒管理',link='dependent',challenge=True,skill='时点与有效期')])
        aids=coverage_plan.planning_aid(part)['layout']
        self.assertEqual(aids[1]['bridge']['source'],1)
        self.assertEqual(aids[2]['bridge']['source'],1)
        self.assertEqual(aids[4]['bridge']['source'],1)
        self.assertNotEqual(aids[1]['bridge']['effect'],aids[4]['bridge']['effect'])
        self.assertNotEqual(aids[2]['contrast'],aids[4]['contrast'])
        self.assertEqual(set(name for name,_ in session_plan._HARD),set(session_plan._CONTRASTS))
        legacy=dict(session_lengths=[2])
        layout=coverage_plan.planning_aid(legacy)['layout']
        self.assertTrue(all('bridge' not in a and 'contrast' not in a for a in layout))

    def test_skewed_memory_dependencies_sources_and_accurate_tiers(self):
        random=Random(710)
        for cap in (2,3,5,8,10,17,32):
            for iteration in range(12):
                n=random.randrange(14,92)
                counts=[1]*len(SCENES)
                for _ in range(n-len(SCENES)):
                    counts[random.randrange(len(SCENES))]+=1
                m=n//5
                cross=random.randint(0,min(m,max(0,min(n,cap)-11)))
                low,t=random.sample(range(n),2)
                low,t=sorted([low,t])
                difficulty=dict(zip(LEVELS,[low,t-low,n-t]))
                q=dict(scenes=dict(zip(SCENES,counts)),difficulty=difficulty,
                       context=dict(zip(CTX,[m-cross,cross])))
                parts=plan(n,q,cap,offset=iteration)
                self.assertTrue(all(p['turns']<=cap for p in parts))
                self.assertEqual(sum(p['quotas']['context'][CTX[1]] for p in parts),cross)
                self.assertEqual(coverage_plan.preview(parts)['high_min'],n-t)
                for p in parts:
                    links=coverage_plan.planning_aid(p)['layout']
                    rows=[]
                    for src,aid in zip(p['outline'],links,strict=True):
                        row=dict(task=src['task'] or SCENES[src['scene']][0])
                        if aid['allowed_continues']:
                            row['continues']=aid['allowed_continues'][0]
                        rows.append(row)
                    coverage_plan.check_design(rows,p,p['quotas'])
