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
        parts = [dict(turns=n,quotas={'tasks':{'知识问答':n}}) for n in [5,5,10,8,10,6,6]]
        self._parallel_fifty(7,parts=parts)

    def test_auto_fifty_turns_fills_eight_slots_and_reuses_all_blinds(self):
        self._parallel_fifty(8,quotas={'tasks':{'知识问答':50}})

    def _parallel_fifty(self,groups,**plan):
        occupied=threading.Barrier(groups,timeout=25)
        ready=threading.Event()
        case=self
        class Library(Fixture):
            def call(self, role, prompt, data):
                if role=='author':
                    occupied.wait()
                    if data['group']!=groups:
                        case.assertTrue(ready.wait(25),'等待中的第 1 组不应阻塞其他组盲审')
                if role=='blind' and not ready.is_set():
                    case.assertTrue(all(x['user'].startswith(f'第{groups}区') for x in data))
                    ready.set()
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
        native=Native(provider.author,provider.reviewer)
        native.reply_trials = False  # Legacy, fixed-call transport fixture.
        with patch.object(native,'call',provider.call),patch.dict(os.environ, BUMI_WORKERS='8', BUMI_AUTHOR_WORKERS='8', BUMI_REVIEW_WORKERS='8', BUMI_ADAPTIVE='0'):
            key = self.begin(native,50,**plan)
            result = Engine(self.store,native).run(key)
        self.assertEqual(result['status'],'passed',result.get('error',result['issues'][:2]))
        author = [data for role,data in provider.calls if role=='author']
        self.assertEqual(len(author),groups)
        self.assertEqual(provider.calls[0][0],'author')
        self.assertEqual({x['group'] for x in author},set(range(1,groups+1)))
        self.assertTrue(all('previous' not in x and x['environment']==result['frozen']['shared_context'] for x in author))
        self.assertEqual(result['blind_groups_done'],list(range(1,groups+1)))
        self.assertEqual(result['blind_group_turns'],50)
        from performance import records
        events=records(self.store,key)
        first_blind=next(e for e in events if e['kind']=='queue' and e['role']=='blind')
        self.assertTrue(first_blind['group_blind'])
        self.assertEqual(first_blind['group'],groups)
        self.assertLess(events.index(first_blind),next(j for j,e in enumerate(events)
                        if e['kind']=='request' and e['role']=='author' and e['group']==1))
        self.assertLess(next(j for j,e in enumerate(events) if e['kind']=='milestone' and e['stage']=='sealed'),
                        next(j for j,e in enumerate(events) if e['kind']=='queue' and e['role']=='review'))
        self.assertEqual(len(result['receipt_hashes']),self.store.audit_calls(key,result['receipt_hashes']))
        from performance import summary
        stats=summary(self.store,key)
        self.assertTrue(stats['ready'])
        self.assertGreaterEqual(stats['peak'],groups)
        self.assertLessEqual(stats['peak'],8)
        self.assertEqual(stats['checked'],50)
        self.assertEqual(result['reused'],dict(blind=50,review=0))
        for phase in ('blind','review'):
            self.assertEqual(sum(len(rows) for role,rows in provider.calls if role==phase),50)
        self.assertEqual(len(result['plans']),50)
        self.assertEqual(len(result['seals']),50)
        self.assertEqual(len(result['review']),50)
        for sent,group in zip(sorted(author,key=lambda x:x['group']),result['blueprints'],strict=True):
            self.assertEqual([x['ref'] for x in sent['slots']],[x['ref'] for x in group['plan']])
        profile=profile_job(self.store,key)
        # The first 6 rows begin immediately. Only 5 more requests are needed
        # to cover the remaining 44 independent sessions at limit 10.
        self.assertEqual(profile['by_role'],dict(combined=groups,blind=6,review=5))
        self.assertEqual(profile['separate_blind_requests_for_saved_rows'],groups)
        self.assertGreater(profile['cross_group_blind_requests'],0)
        self.assertEqual(sum(profile['blind_batch_sizes']),50)
        self.assertLessEqual(max(profile['blind_batch_sizes']),10)
        self.assertEqual(first_blind['batch_turns'],6)

        if groups==8:
            self.assertEqual([p['turns'] for p in result['frozen']['plan']],[7,7]+[6]*6)
            return

        # Recheck only the changed item in a 50-session, no-finding control.
        import review_queue, initial_report, review_reuse
        self.assertTrue(any('$same' in str(rows) for role,rows in provider.calls if role=='review'))
        for role,rows in provider.calls:
            if role=='review':
                self.assertEqual(len(review_reuse.unpack(rows)),len(rows))
        first_zip=initial_report.download(self.store,result)
        t=deepcopy(result['doc']['cases'][0]['turns'][0])
        t['points']['reply'][0]['yes']+='接受同义的数量表达。'
        review_queue.mutate(self.store,key,result['version'],'edit',key='Session-001/T01',
                            turn=t,reason='核实同义表达不应失分，保持原数量。')
        prior_count=len(provider.calls)
        with patch.object(native,'call',provider.call):
            final=Engine(self.store,native).run(key)
        self.assertEqual(final['status'],'passed',final['issues'])
        self.assertEqual(final['reused'],dict(blind=50,review=49))
        self.assertEqual([(r,[row['key'] for row in rows]) for r,rows in provider.calls[prior_count:]],
                         [('review',['Session-001/T01'])])
        self.assertEqual(initial_report.download(self.store,final),first_zip)
        self.assertEqual(len(final['review']),50)

    def test_completed_timestamp_survives_process_exit_before_runner_returns(self):
        import performance
        provider=Fixture()
        key=self.begin(provider)
        with patch.object(performance,'finish',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                Engine(self.store,provider).run(key)
        first=performance.summary(self.store,key)
        self.assertTrue(first['ready'])
        self.assertEqual(first['checked'],1)
        with patch.object(performance,'time') as clock:
            clock.time.return_value=10**10
            self.assertEqual(performance.summary(self.store,key)['elapsed_s'],first['elapsed_s'])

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

    def test_binding_error_points_to_the_wrong_slot_but_never_repairs_it(self):
        from contracts import bind,order
        rows=bind([{'slot':i} for i in range(3)],'batch','author')
        draft=deepcopy(rows)
        draft[2]['stamp']=rows[1]['stamp']
        with self.assertRaisesRegex(ValueError,'第3项 stamp.*'+rows[2]['ref']):
            order(rows,draft)
        self.assertNotEqual(draft[2]['stamp'],rows[2]['stamp'])
        draft[2]['ref']=[]
        with self.assertRaisesRegex(ValueError,'第3项 ref'):
            order(rows,draft)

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
