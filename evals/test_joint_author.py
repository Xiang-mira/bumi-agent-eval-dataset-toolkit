"""Offline contract and request-count tests. No native sessions are started."""
from copy import deepcopy
import os
import threading
import tempfile
import unittest
from unittest.mock import patch

from test_dual import Fixture, Engine, Store, job, Unavailable, digest, Native
from fast_checks import profile_job
from scale_quality import batch
import production


class JointAuthor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name, 'joint')

    def begin(self, provider, turns=1, **kwargs):
        return job(self.store, '测试', provider, request='按给定分组建集', mode='create',
                   purpose='development', turns=turns, **kwargs)['id']

    def test_seven_groups_fifty_turns(self):
        barrier=threading.Barrier(3,timeout=10)
        class Library(Fixture):
            def call(self, role, prompt, data):
                if role=='author' and data['group']>1:
                    barrier.wait()
                result, receipt = super().call(role, prompt, data)
                if role == 'author':
                    doc = batch(data['turns'])
                    doc['batch'].pop('protect')
                    doc['batch'].pop('execution')
                    for c, plan in zip(doc['cases'],result['blueprint'],strict=True):
                        t = c['turns'][0]
                        t['text'] = f"第{data['group']}区的" + t['text']
                        t['basis']['reply'] = ['中','计算剩余数量并满足仅回答数量的约束']
                        plan.update(task=t['task'],claim='计算借阅证的剩余额度',evidence='用户给出的上限和已借书量',
                                    shortcut='只说总额度而不扣除已借图书',alternative='只说数字也应接受',
                                    missing='没有额度信息时需要追问',completion='只报正确的剩余数量')
                    result.update(draft=doc,blueprint=result['blueprint'][::-1])
                    receipt['output'] = digest(result)
                return result,receipt
        provider = Library()
        parts = [dict(turns=n,quotas={'tasks':{'知识问答':n}}) for n in [5,5,10,8,10,6,6]]
        native=Native(provider.author,provider.reviewer)
        with patch.object(native,'call',provider.call),patch.dict(os.environ, BUMI_AUTHOR_WORKERS='3'):
            key = self.begin(native,50,parts=parts)
            result = Engine(self.store,native).run(key)
        self.assertEqual(result['status'],'passed',result.get('error',result['issues'][:2]))
        author = [data for role,data in provider.calls if role=='author']
        self.assertEqual(len(author),7)
        self.assertEqual([r for r,_ in provider.calls][:3],['author','blind','review'])
        self.assertEqual({x['group'] for x in author[1:4]},{2,3,4})
        self.assertEqual({x['group'] for x in author[4:]},{5,6,7})
        self.assertEqual(result['reused'],dict(blind=5,review=5))
        for phase in ('blind','review'):
            self.assertEqual(sum(len(rows) for role,rows in provider.calls if role==phase),50)
        self.assertEqual(len(result['plans']),50)
        self.assertEqual(len(result['seals']),50)
        self.assertEqual(len(result['review']),50)
        for sent,group in zip(sorted(author,key=lambda x:x['group']),result['blueprints'],strict=True):
            self.assertEqual([x['ref'] for x in sent['slots']],[x['ref'] for x in group['plan']])
        self.assertEqual(profile_job(self.store,key)['by_role'],dict(combined=7,blind=6,review=6))

    def test_invalid_design_not_locked_or_sent_to_review(self):
        for fault in ['count','anchor','stamp','evidence','quota']:
            class Fault(Fixture):
                def call(self,role,prompt,data):
                    result,receipt=super().call(role,prompt,data)
                    item=result['blueprint'][0]
                    if fault=='count':
                        result['blueprint']=[]
                    elif fault=='anchor':
                        item['anchors']=['未指定的硬性考点']
                    elif fault=='stamp':
                        item['stamp']='other-job'
                    elif fault=='quota':
                        item['task']='语言娱乐'
                    else:
                        item.pop('evidence')
                    receipt['output']=digest(result)
                    return result,receipt
            with self.subTest(fault=fault):
                provider=Fault()
                key=self.begin(provider,quotas={'tasks':{'提醒管理':1}})
                result=Engine(self.store,provider).run(key)
                self.assertEqual(result['status'],'author_rejected')
                self.assertEqual(result['blueprints'],[])
                self.assertEqual([r for r,_ in provider.calls],['author','author'])

    def test_recovery_after_design_lock_reuses_joint_receipt(self):
        provider=Fixture()
        key=self.begin(provider)
        with patch.object(production,'feedback',side_effect=Unavailable('中断')):
            with self.assertRaises(Unavailable):
                Engine(self.store,provider).run(key)
        paused=self.store.get(key)
        self.assertEqual(paused['status'],'paused')
        self.assertEqual(len(paused['blueprints']),1)
        result=Engine(self.store,provider).run(key)
        self.assertEqual(result['status'],'passed')
        self.assertEqual(result['blueprints'],paused['blueprints'])
        self.assertEqual([role for role,_ in provider.calls],['author','blind','review'])

    def test_cannot_change_design_on_retry(self):
        class Drift(Fixture):
            def call(self,role,prompt,data):
                result,receipt=super().call(role,prompt,data)
                if 'slots' in data:
                    result.pop('draft')
                else:
                    result['blueprint']=deepcopy(data['blueprint'])
                    result['blueprint'][0]['task']='知识问答'
                receipt['output']=digest(result)
                return result,receipt
        provider=Drift()
        key=self.begin(provider)
        result=Engine(self.store,provider).run(key)
        self.assertEqual(result['status'],'author_rejected')
        self.assertEqual(result['blueprints'][0]['plan'][0]['task'],'提醒管理')
        self.assertEqual(len(provider.calls),3)
        self.assertTrue(all(role=='author' for role,_ in provider.calls))
