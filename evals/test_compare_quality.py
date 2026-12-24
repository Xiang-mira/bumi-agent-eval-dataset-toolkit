"""Controlled regression only. Never report these fixtures as independent field data."""
from argparse import Namespace
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_dual import Fixture, ROOT, read_json
from dataset_io import save
from independent import Acceptance, verify_sources
from compare_quality import compare, metrics, sha
import verify_cycles


class PairedQuality(unittest.TestCase):
    def setUp(self):
        self.doc=read_json(ROOT/'assets/reminder-draft.json')
        self.doc['cases'][0]['turns'].append(deepcopy(self.doc['cases'][0]['turns'][0]))
        self.row='Session-001/T01'
        self.clean='Session-001/T02'
        self.split=dict(families={'a':'family'},disputed_ids=['reserved'])
        self.truth=dict(turn=self.row,core='唯一条件',severity='P0')
        self.key=[dict(id='a',family='family',issues=[self.truth,self.truth])]
        self.issue=dict(key=self.row,code='BR-08',field='branches',reason='数量错误',decision='repair',severity='P0')
        self.pred=dict(status='repair',issues=[self.issue])
        self.passed=dict(status='passed',issues=[])
        self.runs={k:dict(a=deepcopy(self.pred)) for k in ('old','new','r1','r2','r3')}
        self.link=dict(id='a',finding=0,core='唯一条件',basis='同一轮唯一匹配数量写错')
        self.fix=dict(id='a',turn=self.row,cycle=1,basis='查全且唯一才修改已重新核对',correct=True,no_new=True,critical=[])
        self.review=dict(links={'new':[self.link],'old':[self.link]},fixes=[self.fix],
                         operations_basis='已核实新旧版实际必须处理的事项')
        self.diff=dict(changes=[dict(key=self.row,before=0,after=1)],automatic=True)
        self.trace=[(1,'a',self.diff,self.passed)]

    def score(self):
        return metrics(self.key,self.split,{'a':self.doc},self.runs,self.review,self.trace)

    def test_seven_metrics_per_turn_and_duplicate_actions(self):
        op=dict(id='a',turn=self.row,stage='old',kind='confirm',basis='旧界面强制要求确认')
        self.review['operations']=[op,op,dict(op,stage='new',kind='sample'),dict(op,stage='new',kind='export')]
        score=self.score()
        self.assertEqual(score['disputed_ids'],['reserved'])
        self.assertEqual(score['old']['human']['percent'],50)
        self.assertEqual(score['new']['human']['percent'],0)
        self.assertTrue(score['burden_passed'])
        self.assertTrue(score['quality_passed'])
        self.assertEqual(score['new']['p0']['total'],1)
        self.assertEqual(score['new']['overall']['hits'],1)
        self.assertEqual(score['new']['false_alarm']['total'],1)
        self.assertEqual(score['agreement']['total'],2)
        self.assertEqual(score['repair']['percent'],100)
        self.assertTrue(score['critical_passed'])

    def test_false_alarm_and_missing_base(self):
        self.trace=[]
        self.review['fixes']=[]
        self.key[0]['issues']=[]
        self.runs['old']['a']=self.passed
        self.review['links']['old']=[]
        self.assertIsNone(self.score()['quality_passed'])
        self.assertIsNone(self.score()['critical_passed'])
        self.assertFalse(self.score()['burden_passed'])
        self.assertEqual(self.score()['new']['false_alarm']['percent'],50)
        self.runs['new']['a']=self.passed
        self.review['links']={}
        self.assertTrue(self.score()['burden_passed'])

    def test_same_severity_code_different_problem_and_decision(self):
        for change in (dict(severity='P1'),dict(decision='human'),dict(reason='操作对象错误')):
            self.runs['r2']['a']['issues']=[dict(self.issue,**change)]
            self.assertEqual(self.score()['agreement']['percent'],50)
            self.assertFalse(self.score()['quality_passed'])
        self.runs['r2']['a']['issues']=[dict(self.issue,reason='唯一数错了')]
        self.review['links'].update({k:[self.link] for k in ('r1','r2','r3')})
        self.assertEqual(self.score()['agreement']['percent'],100)

    def test_wrong_turn_and_lower_burden_by_missed_defect(self):
        self.trace=[]
        self.review['fixes']=[]
        self.runs['new']['a']['issues'][0]['key']=self.clean
        self.assertEqual(self.score()['new']['overall']['hits'],0)
        self.assertEqual(self.score()['new']['false_alarm']['hits'],1)
        self.runs['new']['a']=self.passed
        self.review['links']['new']=[]
        self.assertFalse(self.score()['burden_passed'])

    def test_independent_review_all_changes_and_intermediate_forbidden_changes(self):
        self.trace.append((2,'a',self.diff,self.passed))
        self.assertIsNone(self.score()['repair']['percent'])
        self.assertIsNone(self.score()['critical_passed'])
        self.review['fixes'].append(dict(self.fix,cycle=2))
        self.fix['critical']=['identity','permission']
        score=self.score()
        self.assertEqual(score['repair']['total'],1)
        self.assertEqual(score['repair']['hits'],0)
        self.assertEqual(len(score['critical_changes']),2)
        self.assertFalse(score['critical_passed'])
        self.review['fixes'].append(self.fix)
        with self.assertRaisesRegex(ValueError,'实际改稿'):
            self.score()

    def test_mistaken_edit_or_manual_hold_counts_once_on_clean_turn(self):
        self.diff['changes'].append(dict(key=self.clean,before='原始合格',after='新增错误'))
        self.review['fixes'].append(dict(self.fix,turn=self.clean,no_new=False))
        self.review['operations']=[dict(id='a',turn=self.clean,stage='new',kind='edit',basis='恢复原有合格答案')]
        score=self.score()
        self.assertEqual(score['new']['false_alarm']['hits'],1)
        self.assertEqual(score['new']['human']['hits'],1)
        self.assertEqual(score['repair']['percent'],50)
        self.assertFalse(score['quality_passed'])

    def test_no_silent_baseline_loss_or_unevidenced_repair(self):
        self.review['links']['old']=[]
        with self.assertRaisesRegex(ValueError,'每条告警'):
            self.score()
        self.review['links']['old']=[self.link]
        self.diff['automatic']=False
        with self.assertRaisesRegex(ValueError,'自动修正记录'):
            self.score()

    def test_unchanged_gold_and_related_development_families_excluded(self):
        split=dict(self.split,labels_sha256='a'*64,used_families=['family'],disputed_ids=[],history_basis='已核对经验来源和历史改写')
        with self.assertRaisesRegex(ValueError,'同源'):
            verify_sources(split,{'a':self.doc},[('x',self.doc)],[])
        split['used_families']=[]
        other=deepcopy(self.doc)
        for t in other['cases'][0]['turns']:
            t['text']=t['text'].replace('四十五分钟','40分钟')
            t['task']='另一个分类'
        with self.assertRaisesRegex(ValueError,'同源'):
            verify_sources(split,{'a':self.doc},[('x',other)],[])
        from openpyxl import load_workbook
        gold=load_workbook(ROOT/'assets/gold-500.xlsx',read_only=True)
        try:
            other['cases'][0]['turns'][0]['text']=gold.worksheets[0]['F2'].value
        finally:
            gold.close()
        with self.assertRaisesRegex(ValueError,'同源'):
            verify_sources(split,{'a':other},[('x',self.doc)],[])

    def test_mocked_end_to_end_and_fresh_receipt_integrity(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ),patch('independent.Native',return_value=Fixture()):
            folder=Path(temp)
            items=folder/'items'
            dev=folder/'dev'
            items.mkdir()
            dev.mkdir()
            draft=read_json(ROOT/'assets/reminder-draft.json')
            draft['cases'][0]['turns'][0]['branches'][0]['predicate']['all'][1]['value']=2
            save(items/'a.json',draft)
            save(dev/'dev.json',read_json(ROOT/'assets/example.json'))
            save(folder/'key.json',self.key)
            split=folder/'split.json'
            save(split,dict(eligible_ids=['a'],excluded_ids=[],families={'a':'family'},used_families=[],
                            labels_sha256=sha(folder/'key.json'),history_basis='已核实开发集和历史改写来源'))
            args=Namespace(items=items,development=dev,split=split,workers=1,static=False,
                           author=Fixture.author,reviewer=Fixture.reviewer)
            paths=[folder/x for x in self.runs]
            for i,p in enumerate(paths):
                args.out=p
                args.fresh=i>=2
                if i==0:
                    with patch('independent.freeze',return_value='prior'):
                        Acceptance(args).predict()
                elif i==1:
                    verify_cycles.run(args)
                else:
                    Acceptance(args).predict()
            with self.assertRaisesRegex(ValueError,'全新空目录'):
                Acceptance(args)
            save(folder/'review.json',self.review)
            config=Namespace(old=paths[0],new=paths[1],trials=paths[2:],split=split,
                             review=folder/'review.json',key=folder/'key.json')
            measured=compare(config)
            self.assertIsNone(measured['burden_passed'])
            self.assertIn('受控回放',measured['evidence'])
            self.assertEqual(measured['agreement']['hits'],1)
            self.assertEqual(measured['repair']['hits'],1)
            with self.assertRaisesRegex(ValueError,'会话重复'):
                compare(Namespace(**{**vars(config),'trials':[paths[2],paths[3],paths[2]]}))
            receipt=next((paths[-1]/'receipts').glob('*.json'))
            receipt.unlink()
            with self.assertRaisesRegex(ValueError,'回执缺失'):
                compare(config)
            save(config.key,[])
            with self.assertRaisesRegex(ValueError,'人工标签'):
                compare(config)
