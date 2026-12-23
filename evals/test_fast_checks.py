"""Offline tests for deterministic normalization and isolated scheduling."""
import itertools
from copy import deepcopy
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from fast_checks import canonical_draft, check_plan, group_plan, group_progress, pack, profile_job, run_groups
from evidence import blind_groups
from test_dual import Fixture, Store, Engine, digest, job, read_json, ROOT
from tempfile import TemporaryDirectory


class FastChecks(unittest.TestCase):
    def test_projection_keeps_raw_and_rebinds_only_structural_fields(self):
        turn = dict(text='我想查电量', tool_policy=dict(mode='required', calls=[],
                    normal=[0], rules={'orderedTools': True}),
                    tool_score_groups=[dict(source=dict(row=1, number=2))])
        doc = dict(cases=[dict(sample_id='Session-005', turns=[turn]),
                          dict(sample_id='Session-007', turns=[dict(sources=['Session-005/T01'])])])
        original = deepcopy(doc)
        out, counts = canonical_draft(doc)
        self.assertEqual(doc, original)
        self.assertEqual(counts, dict(sessions=2, score_rows=1, field_location=2))
        self.assertEqual(out['cases'][1]['turns'][0]['sources'], ['Session-001/T01'])
        fixed = out['cases'][0]['turns'][0]
        self.assertEqual(fixed['normal'], [0])
        self.assertEqual(fixed['tool_score_groups'][0]['source'], dict(row=2, number=2))
        self.assertEqual(canonical_draft(out), (out, {}))

    def test_ambiguous_ids_unknown_refs_and_literal_text_stay_untouched(self):
        for ids, turn in [([5,5],{}), ([5,6],{'sources':['Session-001/T01']}),
                          ([5,6],{'text':'引用 Session-005'})]:
            doc = dict(cases=[dict(sample_id=f'Session-{v:03}',turns=[turn]) for v in ids])
            self.assertEqual(canonical_draft(doc), (doc, {}))

    def test_check_plan(self):
        check_plan([{'turns':2}], 2, {'difficulty':{'中':[0,3]},'tools':{'get_robot_status':3}})
        for bad in [dict(tasks={'知识问答':1}, scenes={'知识与学习':0}),
                    dict(scenes={'不存在':2}),dict(difficulty={'低':2,'高':1}),
                    dict(tools={'list_reminders':1})]:
            with self.assertRaises(ValueError):
                check_plan(None, 2, bad)
        with self.assertRaises(ValueError):
            check_plan([dict(turns=2, quotas={'difficulty':{'高':2}})], 2, {'difficulty':{'高':1}})
        with self.assertRaises(ValueError):
            check_plan([dict(turns=2,request='batch.tools=["list_reminders"]')],2,None)

    def test_group_progress_distinguishes_legacy_and_frozen_plans(self):
        legacy = dict(mode='create',target=21,limit=10,draft_groups=[{}],
                      first_check=dict(stage='blind'),status='author_rejected',
                      author_returns=[dict(group=2, errors=['退回'])])
        self.assertEqual([g['turns'] for g in group_plan(legacy)], [5,10,6])
        self.assertEqual(group_progress(legacy),dict(draft_group_ids=[1],failed_groups={'2':'退回'},
                                                     blind_groups_done=[1],blind_group_turns=5))
        state = dict(mode='create',target=21,limit=10,frozen=dict(plan=[dict(turns=v) for v in (8,7,6)]),
                     doc={'cases':[{}]},blind_groups_done=[1,2,3])
        self.assertEqual(group_progress(state),dict(draft_group_ids=[1,2,3],failed_groups={},
                                                    blind_groups_done=[1,2,3],blind_group_turns=21))
        state.update(doc=None,draft_group_ids=[2,3],draft_groups=[{},{}],failed_groups={'1':'退回'},
                     group_blind={'2':dict(proofs=dict.fromkeys(range(7))), '3':dict(proofs={})})
        self.assertEqual(group_progress(state),dict(draft_group_ids=[2,3],failed_groups={'1':'退回'},
                                                    blind_groups_done=[2],blind_group_turns=7))

    def test_old_blind_receipts_retain_sizes_without_cross_group_metadata(self):
        with TemporaryDirectory() as tmp:
            store = Store(tmp,'offline')
            state = job(store,'offline',Fixture(),mode='create',turns=3,request='按组生成',
                        parts=[dict(turns=1),dict(turns=2)])
            key = state['id']
            # Incompatible drafts still have individually valid blind layouts.
            one = read_json(ROOT/'assets/reminder-draft.json')
            two = deepcopy(one)
            two['batch'].update(identity='another',sessions=2,turns=2)
            two['cases'].append(dict(sample_id='Session-002',turns=[dict(text='第二个会话')]))
            state.update(draft_group_ids=[1,2],draft_groups=[one,two])
            store.save(state,'保留分组')
            for name,count in [('second',2),('first',1)]:
                raw = dict(items=[{} for _ in range(count)])
                receipt = dict(role='blind',status='completed',thread=name,output=digest(raw))
                store.remember(key,name,raw,receipt)
            result = profile_job(store,key)
            self.assertTrue(result['merge_error'])
            self.assertEqual(result['blind_batch_sizes'],[2,1])
            self.assertEqual(result['by_role'],{'blind':2})
            self.assertEqual(result['cross_group_blind_requests'],0)
            self.assertEqual(result['estimated_blind_groups_for_saved_rows'],[1,2])
            self.assertEqual(result['separate_blind_requests_for_saved_rows'],2)
            self.assertEqual(result['model_requests_sent'],0)

    def test_blind_batches_are_minimal_and_keep_related_rows_separate(self):
        for sizes in itertools.product(range(1,5), repeat=4):
            blocks = [[(n,i) for i in range(size)] for n,size in enumerate(sizes)]
            for cap in [1,3,10]:
                bins = pack(blocks,cap)
                self.assertEqual(len(bins),max(max(sizes),(sum(sizes)+cap-1)//cap))
                self.assertCountEqual(sum(bins,[]),sum(blocks,[]))
                for group in bins:
                    self.assertLessEqual(len(group),cap)
                    self.assertEqual(len(group),len({n for n,i in group}))

    def test_cognitive_conflict_can_outweigh_one_simple_request(self):
        from fast_checks import derived_tier
        turn=dict(points={'tools':[1]},primary='tools',tool_policy=dict(mode='required',calls=[{}]),
                  complexity=dict(cognitive=['高','结合撤回时点与对象区分两条互斥授权'],
                                  execution=['低','只需读取一个设备状态']))
        self.assertEqual(derived_tier(turn),'高')
        self.assertEqual(derived_tier(dict(turn,complexity={})),None)
        turn.pop('complexity')
        turn['basis']=dict(tools=['中','区分本人指令与他人的代述'])
        self.assertEqual(derived_tier(turn),'中')

    def test_source_and_future_turn_never_in_same_batch(self):
        doc = read_json(ROOT/'assets/example.json')
        doc['cases'][-1]['turns'][0]['sources']=['Session-002/T01']
        for group in blind_groups(doc,{},10):
            affected = [key for key,_ in group if key.startswith(('Session-002/','Session-005/'))]
            self.assertLessEqual(len(affected),1)

    def test_bounded_workers_and_failure_boundary(self):
        started = threading.Barrier(3,timeout=10)
        release = threading.Event()
        seen = []
        def task(n):
            seen.append(n)
            if n < 3:
                started.wait()
            if n in (0,2):
                self.assertTrue(release.wait(10))
            if n==3:
                release.set()
            return n
        self.assertCountEqual(list(run_groups(list(range(6)),task,3)),[(n,n) for n in range(6)])
        self.assertEqual(sorted(seen),list(range(6)))
        # With one slot no later task may start after an observed failure.
        seen.clear()
        def fail(n):
            seen.append(n)
            if n==1:
                raise ValueError('invalid receipt')
            return n
        with self.assertRaisesRegex(ValueError,'invalid receipt'):
            list(run_groups(list(range(6)),fail,1))
        self.assertEqual(seen,[0,1])

    def test_repair_preserves_linked_order(self):
        from dual import repair_width
        doc=dict(cases=[dict(sample_id='a',turns=[{},{}]),dict(sample_id='b',turns=[{}])])
        groups=[['a/T01','a/T02'],['b/T01']]
        self.assertEqual(repair_width(doc,groups,3),3)
        self.assertEqual(repair_width(doc,[['a/T01'],['a/T02']],3),1)
        doc['cases'][1]['turns'][0]['sources']=['a/T01']
        self.assertEqual(repair_width(doc,groups,3),1)

    def test_concurrent_review_still_verifies_each_receipt(self):
        with TemporaryDirectory() as tmp:
            store = Store(tmp,'offline')
            provider = Fixture()
            doc = read_json(ROOT/'assets/example.json')
            state = job(store,'offline',provider,doc,mode='audit',purpose='development',limit=2)
            engine = Engine(store,provider)
            engine.workers = 3
            result = engine.run(state['id'])
            self.assertEqual(len(result['seals']),7)
            self.assertEqual(len(result['review']),7)
            self.assertEqual(store.audit_calls(state['id']),len(provider.calls))
            roles = [role for role,_ in provider.calls]
            self.assertLess(max(i for i,r in enumerate(roles) if r=='blind'),roles.index('review'))
