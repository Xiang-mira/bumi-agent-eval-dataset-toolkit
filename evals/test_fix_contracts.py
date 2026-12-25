"""Contrasts for authoring, export, sheet migration, rule promotion and acceptance."""
import json
import sys
import unittest
from argparse import Namespace
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'), str(ROOT/'evals')]
import assurance
import bumi
import evidence
import export_platform
import production
import question_review
import topic_history
from dataset_io import make_grid, read_json, save, import_row, display_row, revision_matches, REV
from design_checks import _delays
from independent import Acceptance
from rulebook import observe, CATALOG
from score_quality import evaluate,verified_repairs,verify_cohort
from test_dual import Fixture, Store, job, flatten


def sample(name='example'):
    return read_json(ROOT/'assets'/(name+'.json'))


def issues(doc):
    found=[]
    bumi.check(doc,make_grid(doc),found)
    return {x['code'] for x in found}


class Authoring(unittest.TestCase):
    def setUp(self):
        self.doc=sample('reminder-draft')
        self.turn=self.doc['cases'][0]['turns'][0]
        self.branch=self.turn['branches'][0]

    def test_count_and_boolean_guards(self):
        b=self.branch
        terms=b['predicate']['all']
        for pred in [terms[1],{'not':{'not':terms[1]}},{'all':terms}]:
            b['predicate']=pred
            self.assertFalse(issues(self.doc))
        b['predicate']={'any':terms}
        self.assertIn('BR-13',issues(self.doc))
        self.assertEqual(next(x for x in assurance.probes(self.turn,1) if x['code']=='MR04')['result'],'需复核')
        b['predicate']={'any':[terms[1],dict(terms[1],value=23)]}
        self.assertIn('BR-13',issues(self.doc))

    def test_matching_resource_and_call(self):
        c=self.branch['predicate']['all'][1]
        c['where']={'text':'去东门取件'}
        self.assertIn('BR-13',issues(self.doc))
        self.assertIsNone(assurance.unique_path(self.turn,True,1))
        c['where']={'text':'去西门取件'}
        c['source']['call']=1
        self.assertIn('BR-13',issues(self.doc))

    def test_unique_requires_same_named_list_as_user_requested(self):
        for field in ('branches','tool_policy'):
            encoded = json.dumps(self.turn[field],ensure_ascii=False)
            self.turn[field] = json.loads(encoded.replace('去西门取件','去东门取件'))
        self.assertIn('BR-13',issues(self.doc))
        self.assertIsNone(assurance.unique_path(self.turn,True,1))
        self.turn['text'] = self.turn['text'].replace('去西门取件','去东门取件')
        self.assertNotIn('BR-13',issues(self.doc))
        self.turn['tool_policy']['calls'][0]['arguments']={'reminder_id':'1234'}
        self.assertIn('BR-13',issues(self.doc))
        self.assertIsNone(assurance.unique_path(self.turn,True,1))

    def test_readback_and_answer_conditions(self):
        for reply in self.turn['points']['reply']:
            reply['condition']=dict(branch='unique',when='met')
        self.assertIn('BR-12',issues(self.doc))
        for reply in self.turn['points']['reply']:
            del reply['condition']
        self.turn['tool_policy']['calls'][2]['arguments']['reminder_id']['$tool_state']['where']['text']='去东门取件'
        self.assertIn('ARG-08',issues(self.doc))

    def test_unique_guards_use_text_and_branch(self):
        initial = self.turn['text']
        pred = self.branch['predicate']
        pred['any'] = pred.pop('all')
        for wording in ('只找到一条','恰好匹配一条','查询结果唯一','符合此前约定'):
            self.turn['text'] = initial.replace('只有一条', wording)
            self.assertIn('BR-13', issues(self.doc))
            probe = next(x for x in assurance.probes(self.turn,1) if x['code']=='MR04')
            self.assertEqual(probe['result'],'需复核')

    def test_spoken_durations(self):
        for word,seconds in [('三刻钟',2700),('半个小时',1800),('一个半小时',5400),
                             ('半分钟',30),('1小时30分钟',5400),('一小时半',5400)]:
            self.assertEqual(_delays('改到'+word+'后'),{seconds})
        self.turn['text']=self.turn['text'].replace('四十五分钟','半小时')
        self.turn['tool_policy']['calls'][1]['arguments']['delay_seconds']=300
        self.assertTrue({'TOOL-20','TIME-02'}<=issues(self.doc))

    def test_fields_are_projected_before_comparison(self):
        t=sample()['cases'][3]['turns'][1]
        def read():
            return next(i['result'] for i in assurance.probes(t,2) if i['code']=='MR05')
        self.assertEqual(read(),'符合')
        for fields in (['battery'],['other']):
            t['points']['reply'][0]['evidence'][0]['paths']=fields
            self.assertEqual(read(),'需复核')

    def test_projection_also_checks_memory(self):
        d=sample('preload-example')
        p=d['cases'][-1]['turns'][-1]['points']['context_memory'][0]
        for scope in ('session','both'):
            p['contextScope']=scope
            with self.assertRaisesRegex(ValueError,'MEM-'):
                export_platform.project(d)

    def test_special_rules_and_binary_points(self):
        d=sample()
        t=d['cases'][0]['turns'][0]
        t['special_rules']='本题一分钟内完成。'
        self.assertFalse(issues(d))
        t['special_rules']='只有数量正确按 1 分处理。'
        self.assertIn('POINT-11',issues(d))
        t['special_rules']='只有完整复述才可得分。'
        self.assertIn('POINT-17',issues(d))
        t['special_rules']='数值以当时题面为准。'
        t['points']['tools'][0][1]='没有按回执准确回答音量，也判本工具条款失败。'
        self.assertIn('POINT-14',issues(d))

    def test_cli_release_has_shared_checks(self):
        doc=sample()
        doc['cases'][0]['turns'][0]['points']['reply'][0].pop('category')
        found=[]
        production.extra_checks(doc,None,found,publishing=True)
        self.assertIn('POINT-15',{i['code'] for i in found})
        with self.assertRaisesRegex(ValueError,'分类'):
            export_platform._verify_parameters(doc,None,publishing=True)
        self.assertTrue(revision_matches(REV[:7],REV))
        self.assertFalse(revision_matches('a6f88c3',REV))
        self.assertFalse(revision_matches('a6f88c3','51139b7'))
        self.assertFalse(revision_matches('a6f88c3','a6f88c3-other'))
        wrong={'revision':'51139b7','tools':{}}
        with self.assertRaisesRegex(ValueError,'版本'):
            export_platform._verify_parameters(sample(),wrong)

    def test_historical_field_visible_only_after_blind(self):
        row=display_row(make_grid(sample())[0][1],'gold')
        row[7]='原表独有的对照意图'
        d=bumi.extract([(2,import_row(row,'gold'))])
        self.assertNotIn(row[7],str(evidence.blind_groups(d)))
        self.assertEqual(next(iter(evidence.bundles(d).values()))['legacy_intent'],row[7])
        self.assertIn('quality_pending',d)

    def test_public_sheet_coordinates_and_numbering(self):
        row=display_row(make_grid(sample())[0][1],'current')
        row[6:8]=['{{指令}}','{{答复}}']
        row[10]='未编号的条款'
        found=[]
        bumi.check(None,[(2,import_row(row,'current'))],found)
        self.assertEqual({x['field'] for x in found if x['code']=='LANG-01'},{'G','H'})
        self.assertIn('POINT-06',{x['code'] for x in found})


class AcceptanceGates(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=Store(self.root,'demo')

    def test_rule_cannot_reuse_a_family(self):
        code='TOOL-20'
        self.store.rule_save(dict(id=code,spec=CATALOG[code]),'propose','验证时间换算错误。',0)
        _,_,k,base,bad,_=next(assurance.suite())
        rows=[dict(turn=flatten(doc)[k],fault=flag) for doc,flag in [(base,False),(bad,True)]]
        self.assertEqual(observe(self.store,code,rows)['state'],'observing')
        for revised in [rows[::-1],rows+[deepcopy(rows[0])],rows[:1]]:
            with self.assertRaises(ValueError):
                observe(self.store,code,revised)

    def test_split_filters_content_even_without_development_folder(self):
        items=self.root/'items'
        items.mkdir()
        for name in ('new','old'):
            save(items/(name+'.json'),sample())
        split=self.root/'split.json'
        save(split,dict(eligible_ids=['new'],excluded_ids=['old']))
        with patch('independent.Native',return_value=Fixture()), self.assertRaisesRegex(ValueError,'同源'):
            Acceptance(Namespace(items=items,out=self.root/'out',author='a',reviewer='b',split=split))

    def test_acceptance_applies_production_argument_checks(self):
        items = self.root/'items'
        items.mkdir()
        d = sample('reminder-draft')
        t = d['cases'][0]['turns'][0]
        t['tool_policy']['calls'] = [dict(name='perform_robot_action',arguments=dict(action='say_hello'))]
        d['batch']['tools'] = ['perform_robot_action']
        save(items/'action.json',d)
        args = Namespace(items=items,out=self.root/'out',author='a',reviewer='b',static=True)
        with patch('independent.Native',return_value=Fixture()):
            Acceptance(args).predict()
        self.assertIn('ARG-01',{x['code'] for x in read_json(args.out/'static.json')['action']})

    def test_specialist_batch_uses_history(self):
        d=sample('reminder-draft')
        plans={k:{} for k in flatten(d)}
        with patch.object(topic_history,'_reports',return_value=iter([('one',d,plans,True)])):
            s=job(self.store,'scope',Fixture(),mode='create',turns=1,request='设计提醒管理题。')
        self.assertTrue(s['frozen']['topic_history']['rows'])
        s.update(doc=d,blueprints=[dict(plan=list(plans.values()))])
        self.assertIn('history_exact',next(iter(question_review.checks_by_key(s).values())))

    def test_automatic_repair_replayed_against_original_task(self):
        import os
        from verify_cycles import run
        args=Namespace(items=self.root/'items',out=self.root/'cycle',author='fixture-author',
                       reviewer='fixture-review',workers=1,static=False,split=None,development=None)
        args.items.mkdir()
        d=sample('reminder-draft')
        d['cases'][0]['turns'][0]['branches'][0]['predicate']['all'][1]['value']=2
        save(args.items/'reminder.json',d)
        with patch.dict(os.environ), patch('independent.Native',return_value=Fixture()):
            cycles=run(args)
        self.assertEqual([r['repair'] for r in cycles],[1,0])
        prediction=read_json(args.out/'predictions.json')
        split=dict(eligible_ids=['reminder'],excluded_ids=[])
        verify_cohort(args.out,split,prediction)
        with self.assertRaisesRegex(ValueError,'分组'):
            verify_cohort(args.out,dict(split,excluded_ids=['another']),prediction)
        with self.assertRaisesRegex(ValueError,'分组'):
            verify_cohort(args.out/'recheck-1',split,prediction)
        self.assertEqual(verified_repairs(args.out,prediction),{'reminder':{'Session-001/T01'}})
        save(args.out/'auto-revised/reminder.json',d)
        with self.assertRaisesRegex(ValueError,'轨迹'):
            verified_repairs(args.out,prediction)

    def test_repair_requires_matched_evidence_and_unique_label(self):
        labels=[dict(id='a',family='reminder',issues=[dict(turn='t',severity='P0',fixable=True)])]
        pred={'a':dict(status='repair',issues=[dict(key='t',decision='repair')])}
        link=[dict(id='a',label=0,finding=0,basis='同一个时间参数错误')]
        ok=dict(id='a',label=0,basis='参数已纠正且通过复检',automatic=True,changed=True,correct=True,no_new=True,rechecked=True)
        fail=dict(ok,correct=False)
        trace={'a':{'t'}}
        with self.assertRaisesRegex(ValueError,'清单'):
            evaluate(labels,['a'],dict(pred,b=pred['a']),link)
        for rows in [[ok,fail],[fail,ok]]:
            with self.assertRaises(ValueError):
                evaluate(labels,['a'],pred,link,rows,verified=trace)
        with self.assertRaises(ValueError):
            evaluate(labels,['a'],pred,link,[ok])
        with self.assertRaises(ValueError):
            evaluate(labels,['a'],pred,[],[ok],verified=trace)
        with self.assertRaises(ValueError):
            evaluate(labels,['a'],pred,link,[ok],verified={'a':{'unrelated'}})
        score=evaluate(labels,['a'],pred,link,[ok],verified=trace)
        self.assertEqual(score['repair']['hits'],1)
