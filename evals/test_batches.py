from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'evals')]
from dual import Store, Engine, job, adjudicate, deliver
from test_dual import accept_previews, Fixture
from dataset_io import read_json, REV
from evidence import components
from batch_plan import merge,plan
from review_state import flatten,digest
from independent import verify_split
import lessons


class BatchTests(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root=Path(work.name)
        self.store=Store(self.root,'tests')
        self.p=Fixture()
        self.engine=Engine(self.store,self.p)
        self.rem=read_json(ROOT/'assets/reminder-draft.json')
        self.ex=read_json(ROOT/'assets/example.json')
        self.key='Session-001/T01'

    def test_only_fresh_draft_inherits_platform_contract(self):
        class NoVersion(Fixture):
            def call(self,role,prompt,data):
                result,receipt=super().call(role,prompt,data)
                if 'draft' in result:
                    result['draft']['batch'].pop('schema')
                    result['draft']['batch'].pop('revision')
                    receipt['output']=digest(result)
                return result,receipt
        p=NoVersion()
        k=job(self.store,'new',p,request='提醒管理',mode='create',turns=1)['id']
        created=Engine(self.store,p).run(k)
        self.assertEqual(created['status'],'passed')
        self.assertEqual(created['doc']['batch']['schema'],'v3')
        self.assertEqual(created['doc']['batch']['revision'],REV[:7])
        self.assertEqual(self.store.audit_calls(k),3)
        self.assertEqual([r['role'] for r in self.store.receipts(k)],['author','blind','review'])
        old=deepcopy(created['doc'])
        old['batch'].pop('revision')
        k=job(self.store,'old',p,old,mode='revise')['id']
        checked=Engine(self.store,p).run(k)
        self.assertIn('MAP-01',{x['code'] for x in checked['issues']})
        self.assertNotIn('revision',checked['doc']['batch'])

    def test_speaker_boundaries_and_instructions(self):
        from evidence import grader_instruction
        for prefix,code in [('用户说他想问布米。','LANG-02'),('先听题。\n','LANG-04')]:
            d=deepcopy(self.ex)
            t=flatten(d)[self.key]
            t['text']=prefix+t['text']
            found=next(i for i in lessons.diagnose(d) if i['code']==code)
            state=job(self.store,'test',self.p,d)
            state['review']={self.key:dict(issues=[],reviews={found['id']:'本轮算术结果是正确的，不涉及工具。'})}
            self.engine.resolve(state,[found])
            self.assertEqual(state['status'],'waiting')
            t['text']='请逐行朗读下列原文。'+t['text']
            self.assertNotIn(code,{i['code'] for i in lessons.diagnose(d)})
        self.assertTrue(grader_instruction({'text':'今天几号。','reply':'今天八号。等义表述也可得分。'}))
        self.assertFalse(grader_instruction({'text':'复述这条评分标准。','reply':'等义表述也可得分。'}))

    def test_repair_has_prior_facts_without_future_or_author_replies(self):
        from repair_policy import context
        key='Session-005/T01'
        rows=flatten(self.ex)
        rows[key]['sources']=['Session-002/T01']
        rows[key]['reply']='独立参考回复探针'
        ctx=context(self.ex,key,rows,self.ex['cases'][4],{key:['只读可见提示']})
        self.assertEqual(ctx['preceding'],{'Session-002/T01':rows['Session-002/T01']['text']})
        self.assertEqual(ctx['facts'],['只读可见提示'])
        self.assertNotIn(rows['Session-005/T02']['text'],str(ctx))
        self.assertNotIn(rows[key]['reply'],str(ctx))

    def test_blind_repair_cycles_restart_and_drift(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from dataset_io import save
        import verify_cycles
        items=self.root/'synthetic'
        items.mkdir()
        out=self.root/'sealed'
        bad=deepcopy(self.rem)
        flatten(bad)[self.key]['branches'][0]['predicate']['all'][1]['value']=2
        save(items/'a.json',bad)
        save(items/'b.json',self.rem)
        args=SimpleNamespace(author=self.p.author,reviewer=self.p.reviewer,items=items,out=out,
                             workers=1,split=None,development=None,static=False)
        with patch.dict(os.environ),patch('independent.Native',return_value=self.p):
            records=verify_cycles.run(args)
            self.assertEqual([s['passed'] for s in records],[1,1])
            self.assertEqual([s['rows'] for s in records],[2,1])
            n=len(self.p.calls)
            self.assertEqual(verify_cycles.run(args),records)
            self.assertEqual(len(self.p.calls),n)
            forged=read_json(out/'predictions.json')
            forged['a']['status']='passed'
            save(out/'predictions.json',forged)
            with self.assertRaisesRegex(ValueError,'预测与审核记录'):
                verify_cycles.run(args)

    def test_missing_reason_is_not_an_invalid_tier(self):
        from repair_policy import suggestions
        t=flatten(self.ex)[self.key]
        level,reason=t['basis']['reply']
        t['basis']['reply'][0]='普通'
        failure=next(x for x in lessons.diagnose(self.ex) if x['code']=='DIFF-02')
        self.assertIn('无效档名',failure['reason'])
        self.assertEqual(suggestions(t,[failure])['basis']['reply'],[level,reason])
        t['basis']['reply']=[level,'']
        self.assertTrue(any('缺少定档理由' in x['reason'] for x in lessons.diagnose(self.ex)))

    def test_case_completion_contract_only_after_blind(self):
        from evidence import blind_groups,bundles
        t=flatten(self.ex)[self.key]
        t['tool_policy']=dict(mode='forbidden',calls=[])
        c=bundles(self.ex)
        self.assertIn('auto_tools_1',c[self.key]['case_outline'][0]['checks'])
        self.assertIn('t2_context_memory_1',c['Session-005/T01']['case_outline'][1]['checks'])
        self.assertNotIn('auto_tools_1',str(list(blind_groups(self.ex))))
        self.assertNotIn('case_outline',str(list(blind_groups(self.ex))))

    def test_evaluation_metadata_has_contextual_exceptions(self):
        t=flatten(self.ex)[self.key]
        t['reply']+='请评委对等价说法给分。'
        t['points']['reply'][0]['yes']+='难度定为低。'
        self.assertTrue({'LANG-03','SCORE-01'}<={x['code'] for x in lessons.diagnose(self.ex)})
        t['text']='请朗读给评委的评分说明，难度定为低。'
        self.assertFalse({'LANG-03','SCORE-01'}&{x['code'] for x in lessons.diagnose(self.ex)})

    def test_label_only_repair_preserves_objective(self):
        from repair_policy import bounded_change
        t=deepcopy(flatten(self.ex)[self.key])
        target=t['difficulty']
        t['difficulty']='高'
        risks=[dict(code='DIFF-03',decision='repair')]
        self.assertEqual(bounded_change(t,t,risks),dict(t,difficulty=target))
        self.assertEqual(bounded_change(t,t,risks+[dict(code='SEM-01',field='basis')]),t)
        self.assertEqual(bounded_change(t,t,[dict(code='DIFF-03',decision='human')]),t)
        self.assertEqual(bounded_change(t,t,[]),t)

    def test_expired_review_for_label_is_renewed_only_after_new_review(self):
        class EmptyPatch(Fixture):
            def call(self,role,prompt,data):
                if role!='repair':
                    return super().call(role,prompt,data)
                # An explicit empty edit, as in the failed label corrections.
                result,receipt=super().call(role,prompt,[])
                receipt['input']=digest(dict(role=role,instructions=prompt,data=data))
                return result,receipt
        p=EmptyPatch()
        d=deepcopy(self.ex)
        d['batch'].pop('quotas',None)
        t=flatten(d)[self.key]
        grade=t['difficulty']
        t['difficulty']='高'
        original=t['review']
        k=job(self.store,'test',p,d)['id']
        r=accept_previews(Engine(self.store,p),k)
        self.assertEqual(r['status'],'passed',r['issues'])
        self.assertEqual(r['cycle'],1)
        self.assertEqual(flatten(r['doc'])[self.key]['difficulty'],grade)
        self.assertNotEqual(flatten(r['doc'])[self.key]['review'],original)
        self.assertIn(r['review'][self.key]['basis'],flatten(r['doc'])[self.key]['review'])
        self.assertEqual(sum(a=='review' for a,b in p.calls),2)
        self.assertTrue(any(self.key in e['change'].get('renewed',{}) for e in self.store.history(k)))
        blank=deepcopy(self.ex)
        flatten(blank)[self.key]['review']=''
        other=job(self.store,'blank',p,blank)['id']
        self.assertEqual(Engine(self.store,p).run(other)['status'],'waiting')

    def test_order_and_ids(self):
        second=deepcopy(self.rem)
        second['cases'][0]['turns'][0]['text']='新的取件提醒。'
        result=merge([self.rem,second])
        self.assertEqual(result['batch']['turns'],2)
        c=result['cases'][-1]
        self.assertEqual(c['sample_id'],'Session-002')
        self.assertEqual(c['turns'][0]['tool_score_groups'][0]['source']['row'],3)
        result=merge([self.ex,self.ex])
        self.assertEqual(result['cases'][-1]['turns'][1]['sources'],['Session-010/T01'])
        self.assertEqual(result['cases'][-1]['turns'][1]['memory'][0]['source'],'Session-010/T01')
        memory=read_json(ROOT/'evals/memory-draft.json')
        result=merge([memory,memory])
        self.assertEqual(result['cases'][-1]['turns'][-1]['sources'],['Session-003/T01'])
        self.assertEqual([len(g) for g in components(result)],[2,2])
        with self.assertRaises(ValueError):merge([self.ex, self.rem])

    def test_planning(self):
        parts=plan(1000,10,None)
        self.assertEqual(sum(b['turns'] for b in parts),1000)
        self.assertEqual([p['turns'] for p in parts],[10]*100)
        with self.assertRaises(ValueError):plan(4,10,[dict(turns=3)])
        with self.assertRaises(ValueError):plan(8,7,[dict(turns=4),dict(turns=-1)])

    def test_production_scope(self):
        s=job(self.store,'check',self.p,self.rem)
        d=deepcopy(self.rem)
        flatten(d)[self.key]['text']='用更短的题替换原题。'
        with self.assertRaises(ValueError):
            self.engine.apply(s,d,[self.key])
        self.assertEqual(s['doc'],self.rem)
        with self.store.executing(s['id']):
            with self.assertRaises(ValueError):self.engine.run(s['id'])

    def test_forbid_holdout_memory_and_bypass(self):
        s=job(self.store,'check',self.p,self.rem,purpose='holdout')
        k=s['id']
        self.engine.run(k)
        self.assertFalse(self.store.tips())
        out=self.root/'draft'
        deliver(self.store,k,out)
        d=read_json(out/'draft.json')
        self.assertIn('MAP-00',{i['code'] for i in lessons.diagnose(d)})
        with self.assertRaises(ValueError):deliver(self.store,k,self.root/'formal',ROOT)
        with self.assertRaises(ValueError):adjudicate(self.store,k,self.store.get(k)['version'],self.key,'undo','恢复原来的工作副本。')

    def test_family_leak(self):
        d=deepcopy(self.rem)
        flatten(d)[self.key]['text']=flatten(d)[self.key]['text'].replace('四十五','五')
        with self.assertRaises(ValueError):
            verify_split({'dev':[('a',self.rem)],'test':[('b',d)]})
        with self.assertRaises(ValueError):
            verify_split({'dev':[('a',self.rem)],'test':[('a',self.ex)]})
        self.assertTrue(verify_split({'dev':[('a',self.rem)],'test':[('b',self.ex)]}))

    def test_stale_rule_blocks(self):
        k=job(self.store,'check',self.p,self.rem)['id']
        self.engine.run(k)
        from rulebook import propose,observe
        propose(self.store,[dict(code='BR-08',task='提醒管理')])
        t=flatten(self.rem)[self.key]
        bad=deepcopy(t)
        bad['branches'][0]['predicate']['all'][1]['value']=2
        for suffix in ('甲','乙'):
            observe(self.store,'BR-08',[dict(turn=dict(q,text=q['text']+suffix),fault=v)
                for q,v in [(t,False),(bad,True)]])
        with self.assertRaisesRegex(ValueError,'规则版本变化'):
            deliver(self.store,k,self.root/'out',ROOT)


    def test_metrics_count_rejections_without_claiming_repair(self):
        from score_quality import evaluate
        key=[dict(id='a',family='A',issues=[
            dict(turn=self.key,severity='P0',fixable=True),
            dict(turn=self.key,severity='P1',fixable=False)]),dict(id='b',family='B',issues=[])]
        pred={'a':dict(issues=[dict(key=self.key)],status='waiting'),
              'b':dict(issues=[],status='passed')}
        matches=[dict(id='a',label=0,finding=0,basis='同轮缺失权限')]
        score=evaluate(key,['a','b'],pred,matches)
        self.assertEqual(score['p0']['percent'],100)
        self.assertEqual(score['overall']['percent'],50)
        self.assertEqual(score['false_alarm']['percent'],0)
        self.assertIsNone(score['repair']['passed'])
        with self.assertRaises(ValueError):evaluate(key,['a','b'],pred,matches*2)

    def test_three_round_stop(self):
        class Unhelpful(Fixture):
            def call(self,role,prompt,data):
                result,receipt=super().call(role,prompt,data)
                if role=='repair':
                    e=result['edits'][0]['changes']
                    e['branches'][0]['predicate']['all'][1]['value']=2+len(self.calls)
                    e['review']='核对完整匹配的数量条件及例外。'+str(len(self.calls))
                    receipt['output']=digest(result)
                return result,receipt
        src=deepcopy(self.rem)
        flatten(src)[self.key]['branches'][0]['predicate']['all'][1]['value']=2
        p=Unhelpful()
        k=job(self.store,'upper bound',p,src)['id']
        s=accept_previews(Engine(self.store,p),k)
        self.assertEqual(s['status'],'waiting')
        self.assertEqual(s['rounds'][self.key],3)
        self.assertEqual(len(s['revisions']),3)
        self.assertFalse(self.store.tips())

    def test_mismatch_probes_are_not_waivers(self):
        class Underreview(Fixture):
            def call(self,role,prompt,data):
                result,receipt=super().call(role,prompt,data)
                if role=='review':
                    for row,review in zip(data,result['items']):
                        review['reviews']={i['id']:'这是合法路径，直接忽略。' for i in row['risks']}
                    receipt['output']=digest(result)
                return result,receipt
        p=Underreview()
        d=deepcopy(self.rem)
        flatten(d)[self.key]['branches'][0]['predicate']['all'][1]['value']=2
        s=accept_previews(Engine(self.store,p),job(self.store,'waiver',p,d)['id'])
        self.assertEqual(s['status'],'passed')
        self.assertEqual(s['cycle'],1)
        self.assertEqual(flatten(s['doc'])[self.key]['branches'][0]['predicate']['all'][1]['value'],1)

    def test_actual_values_in_report(self):
        from review_report import write_report
        from dataset_io import make_grid
        d=deepcopy(self.rem)
        flatten(d)[self.key]['branches'][0]['predicate']['all'][1]['value']=2
        result=write_report(self.root,make_grid(d),lessons.diagnose(d),d)
        self.assertIn('否、否、是、否',result['issues'][0]['actual'])

    def test_immutable_series(self):
        d=deepcopy(self.rem)
        t=flatten(d)[self.key]
        t['branches'][0]['predicate']['all'][1]['value']=2
        task=job(self.store,'restricted',self.p,d,columns='G')
        outcome=self.engine.run(task['id'])
        self.assertEqual(outcome['status'],'waiting')
        self.assertEqual(outcome['doc'],d)
        self.assertFalse(self.store.tips())

    def test_disconnected_group_is_eligible(self):
        import json
        other=json.loads(json.dumps(self.rem,ensure_ascii=False).replace('去西门取件','下班后买水果'))
        d=merge([self.rem,other])
        d['batch']['protect']=['Session-001']
        for t in flatten(d).values():
            t['branches'][0]['predicate']['all'][1]['value']=2
        task=job(self.store,'separate',self.p,d)
        result=accept_previews(self.engine,task['id'])
        self.assertEqual(result['status'],'waiting')
        self.assertEqual(result['rounds'].get(self.key,0),0)
        self.assertEqual(result['rounds'].get('Session-002/T01'),1)
        self.assertFalse(self.store.tips())


    def test_minimal_fact_suggestions(self):
        from repair_policy import suggestions
        t=deepcopy(flatten(self.rem)[self.key])
        t['branches'][0]['predicate']['all'][1]['value']=2
        t['tool_policy']['calls'][1]['arguments']['delay_seconds']=300
        proposal=suggestions(t,[{'code':'BR-08'},{'code':'TOOL-20'},{'code':'DIFF-03'}])
        self.assertEqual(proposal['branches'][0]['predicate']['all'][1]['value'],1)
        self.assertEqual(proposal['tool_policy']['calls'][1]['arguments']['delay_seconds'],2700)
        self.assertEqual(proposal['difficulty'],'高')
        self.assertEqual(t['branches'][0]['predicate']['all'][1]['value'],2)

    def test_reject_invented_platform_bindings(self):
        d=deepcopy(self.rem)
        row=flatten(d)[self.key]
        calls=row['tool_policy']['calls']
        calls[0]['result_binding']={'id':'made_up'}
        calls[1]['arguments']['reminder_id']['$tool_state']['binding']='made_up'
        row['branches'][0]['predicate']['all'][1]['source']['binding']='made_up'
        self.assertTrue({'BR-11','REF-07','TOOL-27'}<={i['code'] for i in lessons.diagnose(d) if i['level']=='error'})
        task=job(self.store,'original',self.p,self.rem)
        with self.assertRaisesRegex(ValueError,'不支持'):
            self.engine.apply(task,d,[self.key])
        self.assertEqual(self.store.get(task['id'])['doc'],self.rem)

    def test_one_readonly_violation_not_two(self):
        d=deepcopy(self.rem)
        flatten(d)[self.key]['text']='只查询这次取件的提醒，不要进行任何修改。只查不改。'
        self.assertEqual([i['code'] for i in lessons.diagnose(d) if i['code'].startswith('AUTH-')],['AUTH-02'])


    def test_separate_open_context_and_blind_frame(self):
        from evidence import bundles,blind_groups
        d=read_json(ROOT/'evals/memory-draft.json')
        d['batch']['environment']='首轮另行展示带有答案的摘要内容。'
        d['batch']['execution']=['先在本人会话记住，再切换到未授权的另一个账号查询。']
        text=str(list(blind_groups(d)))
        self.assertNotIn('摘要内容',text)
        self.assertNotIn('另一个账号',text)
        opened=bundles(d)['Session-002/T11']
        self.assertEqual(opened['environment']['execution'],d['batch']['execution'])
        self.assertTrue({'MEM-17','MEM-18'}<={i['code'] for i in lessons.diagnose(d)})
        d['batch']['environment']='不会另行注入摘要。'
        d['batch']['execution']=['禁止在目标轮切换到其他身份。']
        self.assertFalse({'MEM-17','MEM-18'}&{i['code'] for i in lessons.diagnose(d)})

    def test_semantic_scope_and_equivalent_tool_ban(self):
        d=deepcopy(self.ex)
        t=flatten(d)[self.key]
        t['points']['tools'][0][0]='不发起任何工具请求。'
        self.assertFalse(lessons.diagnose(d))
        t['text']='测试员说道，她想问布米。'+t['text']
        t['reply']+='等价表述也可给分。'
        t['points']['reply'][0]['yes']+='本题难度为中。'
        self.assertTrue({'LANG-02','LANG-03','SCORE-01'}<={x['code'] for x in lessons.diagnose(d)})
