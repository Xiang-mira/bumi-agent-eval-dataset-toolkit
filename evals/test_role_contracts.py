"""Turn binding, evidence, author contracts, and shared project learning."""
from copy import deepcopy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from test_dual import accept_previews, Fixture, ROOT
import contracts
import evidence
from dual import Engine, Store, job, adjudicate
from dataset_io import read_json
from review_state import digest, flatten
from semantic_memory import merge_findings


class RoleContracts(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp=Path(tmp.name)
        self.st=Store(self.tmp,'local')
        self.provider=Fixture()
        self.rem=read_json(ROOT/'assets/reminder-draft.json')
        self.ex=read_json(ROOT/'assets/example.json')
        self.key='Session-001/T01'

    def issue(self,provider=None):
        provider=provider or self.provider
        draft=deepcopy(self.rem)
        flatten(draft)[self.key]['branches'][0]['predicate']['all'][1]['value']=2
        k=job(self.st,'fix',provider,draft)['id']
        result=accept_previews(Engine(self.st,provider),k)
        self.assertEqual(result['status'],'passed')
        return result

    def undo(self,s):
        return adjudicate(self.st,s['id'],s['version'],self.key,'undo','只撤销当前任务最后一次修订。')

    def test_shared_origin_undo_both_orders_restart(self):
        a,b=self.issue(),self.issue()
        self.assertEqual(self.st.tips()[0]['batches'],1)
        self.undo(b)
        self.st=Store(self.tmp,'local')
        self.assertEqual(self.st.tips()[0]['code'],'BR-08')
        self.assertEqual(self.st.rules(False)[0]['state'],'observing')
        c=self.issue()
        self.undo(a)
        self.assertEqual(len(self.st.tips()),1)
        self.assertEqual(self.st.rules(False)[0]['state'],'observing')
        self.undo(c)
        self.assertEqual(self.st.tips(),[])
        self.assertEqual(self.st.rules(False)[0]['state'],'suspended')

    def test_old_project_ownership_upgrade(self):
        a,b=self.issue(),self.issue()
        with self.st.connect() as db:
            db.execute('DROP TABLE tip_refs')
            db.execute('DROP TABLE metadata')
        self.st=Store(self.tmp,'local')
        self.undo(a)
        self.assertTrue(self.st.tips())
        self.undo(b)
        self.assertFalse(self.st.tips())

    def test_failed_undo_rolls_back_references(self):
        s=self.issue()
        with self.st.connect() as db:
            db.execute("CREATE TRIGGER stop_undo BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'stop'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.undo(s)
        self.assertEqual(self.st.get(s['id'])['status'],'passed')
        self.assertEqual(len(self.st.tips()),1)
        self.assertEqual(self.st.rules(False)[0]['state'],'observing')

    def test_deduplicate_same_root_not_different_fields(self):
        base=dict(key=self.key,severity='P1',decision='repair',code='BR-08',field='condition')
        also=dict(base,code='SEM-01',field='draft.turn.branches[0].predicate.all[1].value',
                  reason='唯一条件的匹配数与授权冲突。',severity='P0',decision='human')
        other=dict(also,field='reply',reason='没有如实报告修改失败。')
        merged=merge_findings([also,base,other])
        self.assertEqual(len(merged),2)
        self.assertEqual(merged[0]['corroboration'],[also])
        self.assertEqual(merged[0]['severity'],'P0')
        self.assertEqual(merged[0]['decision'],'human')

    def test_filter_before_author_and_after_blind(self):
        self.issue()
        self.assertFalse(contracts.select_tips(self.st.tips(),contracts.scope('知识问答，直接回答问题')))
        self.assertTrue(contracts.select_tips(self.st.tips(),contracts.scope('查提醒，按条件改期')))
        self.assertEqual(contracts.select_tips(self.st.tips(),set()),[])
        self.assertEqual(contracts.select_tips(self.st.tips(),{'提醒管理'},'只查询提醒，不改动'),[])
        self.assertTrue(contracts.select_tips(self.st.tips(),{'提醒管理'},'先查询，只有一条才改期'))
        self.assertEqual(contracts.select_tips([{'task':'通用'}],set()),[{'task':'通用'}])

    def test_joint_submission_freezes_plan_before_validation_and_only_open_review_gets_brief(self):
        p=self.provider
        special='提醒管理，唯一匹配才修改。'
        args=[dict(request='按原编号核对修改结果。',turns=1)]
        s=job(self.st,'design',p,mode='create',request=special,turns=1,parts=args)
        result=Engine(self.st,p).run(s['id'])
        self.assertEqual(result['status'],'passed')
        make,blind,review=[data for role,data in p.calls]
        self.assertEqual(make['request'],special)
        self.assertNotIn('blueprint',make)
        self.assertEqual(make['slots'][0]['ref'],review[0]['evidence_plan']['ref'])
        locked=result['blueprints'][0]
        self.assertEqual(locked['plan'][0],review[0]['evidence_plan'])
        self.assertEqual(locked['receipt'],self.st.receipts(s['id'])[0]['output'])
        self.assertEqual(review[0]['brief']['part'],args[0])
        self.assertNotIn(special,str(blind))
        self.assertNotIn('brief',blind[0])
        h=[i['action'] for i in self.st.history(s['id'])]
        self.assertLess(h.index('联合交稿后锁定能力与证据'),h.index('分组原稿已保存'))
        self.assertLess(h.index('盲审封存'),h.index('对抗质检'))
        tampered=deepcopy(result)
        tampered['request']='不再保留原编号。'
        self.assertNotEqual(contracts.version(tampered),result['checkedVersion'])

    def test_wrong_brief_is_not_repaired_by_relaxing_it(self):
        class Drift(Fixture):
            def call(self,role,prompt,data):
                out,r=super().call(role,prompt,data)
                if role=='review':
                    out['items'][0]['alignment']=dict(met=False,basis='用户指定的业务情境未得到保留。')
                    r['output']=digest(out)
                return out,r
        for report_first,status in [(True,'reviewed'),(False,'waiting')]:
            p=Drift()
            k=job(self.st,'wrong',p,mode='create',request='提醒管理',turns=1,report_first=report_first)['id']
            result=Engine(self.st,p).run(k)
            self.assertEqual(result['status'],status)
            self.assertEqual('initial_report' in result,report_first)
            self.assertFalse(result['eligible'])
            self.assertIn('BRIEF-01',[x['code'] for x in result['issues']])
            self.assertNotIn('repair',[r for r,x in p.calls])

    def test_order_refs_stamps_and_foreign_scope(self):
        rows=contracts.bind([{'user':t['text']} for t in flatten(self.ex).values()][:2],'a','blind')
        self.assertEqual(contracts.order(rows,rows[::-1]),rows)
        for invalid in (rows[:1],[rows[0],rows[0]], [dict(rows[0],stamp=rows[1]['stamp']),rows[1]],
                        contracts.bind(rows,'b','blind'),[{},{}]):
            with self.assertRaises(ValueError):
                contracts.order(rows,invalid)

    def test_content_reference_and_observability(self):
        k=self.key
        row={'visible':{'user':flatten(self.ex)[k]['text']},'draft':evidence.bundles(self.ex)[k]}
        review={'quote':row['visible']['user'],'alignment':dict(met=True,basis='原话和题目条件一致。'),
                'observations':{name:dict(observable=True,duplicate_of='',source='核对对应的可见限制。')
                                for name in row['draft']['checks']},'basis':'按本题数量判断剩余额度。'}
        contracts.alignment(row,review)
        for bad in (dict(review,quote='这不是本题的要求'),dict(review,observations={}),
                    dict(review,basis='十七减六等于十一，数值无误。')):
            with self.assertRaises(ValueError):contracts.alignment(row,bad)
        names=list(review['observations'])
        review['observations'][names[0]].update(observable=False)
        review['observations'][names[1]].update(duplicate_of=names[0])
        issues=list(contracts.issues(k,flatten(self.ex)[k],review,None,{}))
        self.assertEqual({i['code'] for i in issues},{'OBS-01','OBS-02'})

    def test_wrong_stamp_cannot_be_saved_as_accepted_review(self):
        class WrongStamp(Fixture):
            def call(self,role,prompt,data):
                out,r=super().call(role,prompt,data)
                if role=='review':
                    out['items'][0]['stamp']='expired'
                    r['output']=digest(out)
                return out,r
        p=WrongStamp()
        k=job(self.st,'bad',p,self.rem)['id']
        with self.assertRaises(ValueError):Engine(self.st,p).run(k)
        self.assertEqual(self.st.get(k)['status'],'paused')
        self.assertNotIn('review',[c['role'] for c in self.st.receipts(k)])
