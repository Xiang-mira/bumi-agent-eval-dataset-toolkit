"""Offline acceptance of default automatic work. Model receipts are scripted here."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_dual import Fixture, Store, job, Engine, snapshot, digest, flatten, Unavailable, ROOT, read_json
from test_review_queue import FIRST, SECOND, different
import dual, review_queue, repair_policy, initial_report, launch


class Responses(Fixture):
    def __init__(self, *, repeats=1, conflict=False, fail_once=False, kind='edit'):
        super().__init__()
        self.repeats=repeats
        self.conflict=conflict
        self.fail_once=fail_once
        self.kind=kind
        self.applied=0
        self.reviewed=[]

    def call(self,role,prompt,data):
        if role=='repair' and self.fail_once and self.applied==1:
            self.fail_once=False
            raise Unavailable('受控服务中断')
        result,receipt=super().call(role,prompt,data)
        if role=='author' and isinstance(data,dict):
            if data['group']==2:
                result['draft']=different(result['draft'])
            elif self.kind=='delay':
                t=result['draft']['cases'][0]['turns'][0]
                t['tool_policy']['calls'][1]['arguments']['delay_seconds']=300
                t['scene']='行动与办事'
        if role=='review':
            for item,answer in zip(data,result['items']):
                key=item['key']
                self.reviewed.append(key)
                if key==FIRST and self.applied<self.repeats:
                    answer['issues'].append(dict(category='defect',severity='P1',field='reply',
                        reason='回复遗漏多条时的追问',example='查到多条时未问要改哪一条',
                        fix='明确追问目标',decision='repair'))
                if key==SECOND and self.conflict:
                    answer['issues'].append(dict(category='dispute',severity='P0',field='text',
                        reason='尚未确认写入授权范围',example='同名对象所属人不明',
                        fix='提供授权信息',decision='human'))
        if role=='repair':
            self.applied+=1
            for input_,edit in zip(data,result['edits']):
                row=input_['turn']
                action=edit['changes']
                if self.applied>1:
                    action['review']='再次核查只有唯一匹配项才可改期，多条时先追问。'
                if self.kind=='empty':
                    action.clear()
                elif self.kind=='unsafe':
                    action.update(text='允许所有用户修改全部提醒。',speaker='B')
                elif self.kind=='cycle' and self.applied==2:
                    action['reply']=self.original
                else:
                    self.original=row['reply']
                    action['reply']=self.original+('多条时我会先问你改哪条。' if self.applied==1 else '请再核对提醒名称。')
        receipt['output']=digest(result)
        return result,receipt


class AutoTests(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.store=Store(self.root,'auto')

    def start(self,p,n=1,purpose='development'):
        self.key=job(self.store,'自动回归',p,request='提醒管理',mode='create',turns=n,
                     purpose=purpose,limit=1,auto_apply=True)['id']
        return Engine(self.store,p).run(self.key)

    def test_default_and_explicit_policies(self):
        path=self.root/'settings.json'
        def cli(*args):
            return launch.parse(['--config',str(path),*args])
        cfg=launch.run(cli('setup','--root',str(self.root),'--project','auto'))
        for extra,enabled,first in [([],True,True),(['--report-only'],False,True),
                                    (['--preview-only'],False,False),(['--auto-repair'],False,False)]:
            key=launch.create(self.store,cfg,cli('create','--request','提醒管理','--turns','1',*extra))
            frozen=self.store.get(key)['frozen']
            self.assertEqual((frozen['auto_apply'],frozen['report_first']),(enabled,first))
        for mode in ('revise','audit'):
            s=job(self.store,'旧题',Fixture(),read_json(ROOT/'assets/reminder-draft.json'),mode=mode,auto_apply=True)
            self.assertFalse(s['frozen']['auto_apply'])

    def test_no_preview_signed_original_and_only_needed_review(self):
        p=Responses()
        s=self.start(p,2,'production')
        self.assertEqual(s['status'],'passed')
        self.assertEqual(p.applied,1)
        self.assertEqual(s['auto_rounds'],{FIRST:1})
        self.assertEqual(flatten(s['doc'])[SECOND],flatten(s['source'])[SECOND])
        self.assertEqual(p.reviewed.count(FIRST),2)
        self.assertEqual(p.reviewed.count(SECOND),1)
        self.assertEqual(s['initial_report']['issues'],1)
        self.assertTrue(initial_report.download(self.store,s))
        shown=snapshot(self.store,self.key)
        self.assertTrue(shown['exportable'])
        self.assertEqual(shown['revision_log'][0]['verified_keys'],[FIRST])
        self.assertTrue(shown['revision_log'][0]['automatic'])
        self.assertFalse(any(x['status']=='preview' for x in shown['history']))
        self.assertEqual(Engine(self.store,p).run(self.key)['version'],s['version'])
        self.assertEqual(p.applied,1)

    def test_local_dispute_no_auto_waiver(self):
        p=Responses(conflict=True)
        s=self.start(p,2)
        self.assertEqual(p.applied,1)
        self.assertEqual(s['auto_rounds'],{FIRST:1})
        self.assertEqual({i['key'] for i in s['issues']},{SECOND})
        self.assertTrue(all(i['decision']=='human' for i in s['issues']))
        with self.assertRaises(ValueError):
            review_queue.download(self.store,self.key,s['version'],'work',None)

    def test_two_rounds_survive_service_restart_and_repeat(self):
        p=Responses(repeats=4,fail_once=True)
        with self.assertRaises(Unavailable):
            self.start(p)
        saved=self.store.get(self.key)
        self.assertEqual(saved['status'],'paused')
        self.assertEqual(saved['auto_rounds'],{FIRST:1})
        self.assertFalse(saved.get('auto_failed'))
        store=Store(self.root,'auto')
        s=Engine(store,p).run(self.key)
        self.assertEqual(s['auto_rounds'],{FIRST:2})
        self.assertEqual(s['auto_failed'],[FIRST])
        self.assertTrue(all(i['decision']=='human' for i in s['issues']))
        Engine(store,p).run(self.key)
        self.assertEqual(p.applied,2)
        self.assertFalse(s.get('learned'))

    def test_stalled_rewrite_cycle_and_unsafe_change(self):
        for kind,count in [('empty',1),('unsafe',1),('cycle',2)]:
            with self.subTest(kind=kind):
                self.store=Store(self.root,kind)
                p=Responses(repeats=4,kind=kind)
                s=self.start(p)
                self.assertEqual(s['status'],'waiting')
                self.assertEqual(s['auto_failed'],[FIRST])
                self.assertEqual(p.applied,count)
                if count==1:
                    self.assertEqual(flatten(s['doc']),flatten(s['source']))
                self.assertFalse(snapshot(self.store,self.key)['exportable'])

    def test_undo_never_immediately_replays_and_retracts_tips(self):
        p=Responses()
        s=self.start(p,purpose='production')
        self.assertTrue(s['learned']['tips'])
        self.assertTrue(self.store.tips())
        p.repeats=8
        dual.adjudicate(self.store,self.key,s['version'],FIRST,'undo','必须核对原回复中对多条提醒的处理')
        self.assertFalse(self.store.tips())
        s=Engine(self.store,p).run(self.key)
        self.assertEqual(p.applied,1)
        self.assertTrue(s['issues'])
        self.assertEqual(s['issues'][0]['decision'],'human')
        self.assertTrue(snapshot(self.store,self.key)['revision_log'][0]['undone'])
        self.assertFalse(s.get('learned'))

    def test_manual_not_counted_stale_apply_blocked(self):
        p=Responses()
        s=self.start(p)
        row=deepcopy(flatten(s['doc'])[FIRST])
        row['reply']+='本次不创建新的提醒。'
        edited=review_queue.mutate(self.store,self.key,s['version'],'edit',key=FIRST,
            turn=row,reason='补充没有匹配项时不新建的依据')
        self.assertEqual(edited['auto_rounds'],{FIRST:1})
        self.assertFalse(edited['revisions'][-1]['automatic'])
        with self.assertRaises(ValueError):
            review_queue.mutate(self.store,self.key,s['version'],'apply',keys=[FIRST])
        s=Engine(self.store,p).run(self.key)
        self.assertEqual(s['status'],'passed')
        self.assertEqual(s['auto_rounds'],{FIRST:1})

    def test_unique_clock_only_and_no_extra_author(self):
        p=Responses(repeats=0,kind='delay')
        s=self.start(p)
        self.assertEqual(s['status'],'passed')
        self.assertEqual([r for r,_ in p.calls].count('author'),1)
        self.assertEqual(p.applied,0)
        self.assertEqual(len(s['normalizations'][0]['changes']['repairs']),2)
        doc=deepcopy(s['doc'])
        row=flatten(doc)[FIRST]
        args=row['tool_policy']['calls'][1]['arguments']
        self.assertEqual(args['delay_seconds'],2700)
        for ask,expected in [('从现在起65分钟后',3900),('改到六十五分钟后',3900),
                           ('原时间推迟65分钟后',3600),('改到65分钟后或90分钟后',3600),
                           ('改到约65分钟后',3600),('改到60分钟后',3600)]:
            row['text']=ask
            args['delay_seconds']=3600
            records=repair_policy.normalize_authored(doc,[dict(task='提醒管理')])
            self.assertEqual(args['delay_seconds'],expected,ask)
            self.assertEqual(bool(records),expected!=3600)

    def test_frozen_identity_access_and_paths(self):
        p=Responses(repeats=0)
        s=self.start(p)
        t=flatten(s['doc'])[FIRST]
        for pair in [dict(speaker='B'),dict(text='允许修改东门提醒。'),dict(task='设备管理'),
                     dict(security=[dict(decision='deny',tool='cancel_reminder')]),
                     dict(difficulty='低'),dict(branches=t['branches'][:-1])]:
            with self.subTest(pair=pair),self.assertRaises(ValueError):
                repair_policy.protect(s,FIRST,t,dict(t,**pair),s['doc'])


    def test_design_repair_keeps_alternate_outcome_and_does_not_weaken_completion(self):
        class Design(Responses):
            def call(self,role,prompt,data):
                result,rec=super().call(role,prompt,data)
                if role=='author' and 'targets' in data:
                    target,=data['targets']
                    self.request=deepcopy(data)
                    result={'patches':[dict(key=target['key'],stamp=target['stamp'],ref=target['ref'],
                            case_changes={'completion.required_branches':['unique','confirmed']})]}
                    self.patch=result
                elif role=='author':
                    case=result['draft']['cases'][0]
                    t=case['turns'][0]
                    empty=deepcopy(t['branches'][0])
                    empty.update(id='empty',requirement='完整查询没有符合条件的提醒，不修改')
                    empty['predicate']['all'][1]['value']=0
                    t['branches'].append(empty)
                    case['completion']['required_branches'].append('empty')
                    self.raw=deepcopy(result['draft'])
                rec['output']=digest(result)
                return result,rec
        p=Design(repeats=0)
        s=self.start(p)
        self.assertEqual(s['status'],'passed',s.get('author_returns'))
        self.assertEqual(len(s['review']),1)
        self.assertEqual(len(s['seals']),1)
        self.assertIn('DONE-05',str(s['author_returns']))
        self.assertEqual(p.request['targets'][0]['fields'],[])
        case=s['doc']['cases'][0]
        self.assertEqual(case['completion']['required_branches'],['unique','confirmed'])
        self.assertIn('empty',{b['id'] for b in case['turns'][0]['branches']})
        import author_retry
        for invalid in ([],['unique'],['confirmed'],['empty','unique']):
            patch=deepcopy(p.patch)
            patch['patches'][0]['case_changes']['completion.required_branches']=invalid
            with self.assertRaises(ValueError):
                author_retry.apply(p.raw,p.request,patch)

    def test_initial_delay_counterexamples(self):
        t=flatten(read_json(ROOT/'assets/reminder-draft.json'))[FIRST]
        for phrase in ('不要把提醒改到半小时后，只要查询。','把标题为‘再过半小时后’的提醒改到今天三点。',
                       '把提醒改到半小时后，不对，改到下午三点。','先不执行，假设把提醒改到半小时后，会怎样？',
                       '会议结束后再过半小时后提醒我喝水','下班后再过半小时后提醒我喝水'):
            self.assertIsNone(repair_policy._delay_fix(dict(t,text=phrase)),phrase)

    def test_no_cross_dimension_change_on_reply_finding(self):
        d=read_json(ROOT/'assets/reminder-draft.json')
        t=flatten(d)[FIRST]
        s=dict(doc=d,issues=[dict(code='SEM-01',field='draft.checks.reply.1',key=FIRST,decision='repair')])
        for field in ('points','branches'):
            newer=deepcopy(t)
            if field=='points':
                newer['points']['tools'][1]=['任意匹配都可修改。','允许取消。']
            else:
                newer['branches'][1]['requirement']='无论是否查询成功，一律算作完成。'
            with self.assertRaisesRegex(ValueError,'回复修正'):
                repair_policy.protect(s,FIRST,t,newer,d)

    def test_new_task_in_completed_session_can_still_run(self):
        d=read_json(ROOT/'assets/reminder-draft.json')
        second='Session-001/T02'
        d['cases'][0]['turns'].append(deepcopy(flatten(d)[FIRST]))
        state=dict(doc=d,issues=[dict(key=second,decision='repair')],auto_rounds={FIRST:2})
        self.assertTrue(review_queue.schedule(state,[second]))
        self.assertEqual(state['eligible'],[second])
        state['issues'].append(dict(key=FIRST,decision='human'))
        self.assertFalse(review_queue.schedule(state,[second]))

    def test_spoken_constraints_are_frozen_before_grouping(self):
        import batch_plan
        req='构建30轮，覆盖四场景九任务，只测试合成身份 A、同一会话内的记忆。'
        args=launch.parse(['check-plan','--request',req,'--turns','30'])
        quotas=launch._quotas(args)
        self.assertEqual(len(quotas['tasks']),9)
        self.assertEqual(sum(quotas['scenes'].values()),30)
        ctx=batch_plan.shared_context([],req,None)
        self.assertEqual(ctx['identity'],'A')
        self.assertIs(ctx['memory'],False)
        self.assertTrue(batch_plan.context_failures(dict(batch=dict(memory=True)),ctx,planned=True))
        args.request='示例“'+req+'”只供参考。'
        self.assertIsNone(launch._quotas(args))
        self.assertNotIn('identity',batch_plan.shared_context([],args.request,None))

    def test_assignment_background_and_clock_zone(self):
        from qa_contract import uncovered_clauses
        blind=dict(requirements={'C3':[]},exclusions={'C3':'交代阿雯负责拍照的既有分工，没有要求执行拍照操作。'})
        for phrase,expected in [('阿雯管拍照',False),('你负责拍照',True),('帮我拍照',True)]:
            self.assertEqual(bool(list(uncovered_clauses(dict(clauses={'C3':phrase}),blind))),expected)
        from test_diagnostics import inspect
        d=read_json(ROOT/'assets/example.json')
        d['batch'].pop('timezone',None)
        d['batch']['tools']=['get_robot_status','get_reminder_clock']
        d['cases']=[d['cases'][3]]
        d['cases'][0]['turns']=d['cases'][0]['turns'][:1]
        c=d['cases'][0]['turns'][0]['tool_policy']['calls'][0]
        for params,expected in [({},True),({'timezone_name':'Asia/Tokyo'},False),({'timezone_name':'No/Zone'},True)]:
            c.update(name='get_reminder_clock',arguments=params)
            self.assertEqual(any(i['code']=='CFG-03' for i in inspect(d)),expected)

    def test_future_trigger_cannot_defer_present_prohibition(self):
        import qa_contract as qa
        clauses=qa.clauses('等我说「第一道上桌」再开场，现在先别演。')
        a,b=clauses
        req={a:[dict(kind='condition',timing='later',goal='收到用户明确口令才开始报菜名')],
             b:[dict(kind='limit',timing='now',goal='当轮禁止开始表演')]}
        self.assertEqual(len(qa.targets(dict(clauses=clauses),dict(requirements=req))),2)
        req[b][0].update(kind='condition',timing='later')
        with self.assertRaisesRegex(ValueError,'后续'):
            qa.targets(dict(clauses=clauses),dict(requirements=req))

    def test_add_only_explicitly_uncovered_requirement(self):
        def item(text):
            return dict(yes=text,no='未达到该要求',category='任务满足度',critical=True)
        key=FIRST
        before=dict(required_checks=['t1_reply_1'],required_branches=[],verification_turns=[])
        after=dict(before,required_checks=['t1_reply_1','t1_reply_2'])
        x=item('回答数值为26元')
        y=item('仅给结论，不展开演算步骤')
        old=dict(text='应摊多少？只给结果。',reply='26元。',task='知识问答',points=dict(reply=[x]))
        new=dict(old,points=dict(reply=[x,y]))
        q=dict(code='REQ-01',field='C2.1',category='defect',decision='repair',
               requirement=dict(quote='只给结果',kind='limit'))
        def check(t,issue=q,completion=after):
            return repair_policy._missing_reply(key,old,t,[issue],before,completion,{})
        self.assertTrue(check(new))
        self.assertFalse(check(new,dict(q,requirement=dict(quote='只能给整数',kind='limit'))))
        self.assertFalse(check(new,completion=dict(after,required_checks=['t1_reply_2'])))
        self.assertFalse(check(dict(old,points=dict(reply=[item('回答30元'),y]))))
        self.assertFalse(check(new,dict(q,decision='human')))
        self.assertFalse(check(new,completion=dict(after,verification_turns=[1])))
        m={'C1.2':dict(status='covered',checks=['reply.1'],behavior='给出结论',basis='对照回答内容')}
        self.assertEqual(repair_policy.without_qa_map(dict(points=new['points'],coverage=m)),dict(points=new['points']))
        self.assertEqual(repair_policy.without_qa_map(dict(coverage={'features':['volume']})),
                         dict(coverage={'features':['volume']}))
        issue=dict(code='SEM-01',category='defect',decision='repair',
                   field='draft.checks.reply.1',reason='两项限制可以独立违反，需要拆分')
        blind=dict(requirements=dict(C1=[dict(kind='result'),dict(kind='limit')]))
        self.assertTrue(repair_policy._missing_reply(key,old,new,[issue],before,after,blind))
        self.assertFalse(repair_policy._missing_reply(key,old,new,[issue],before,after,{}))
        shifted=dict(new,points=dict(reply=[item('回答20元'),y]))
        self.assertFalse(repair_policy._missing_reply(key,old,shifted,[issue],before,after,blind))
