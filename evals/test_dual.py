"""Deterministic protocol/fault fixtures. Not a test of live model quality."""
import json
import os
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from assurance import suite, run_suite, probes,contrast,unique_path
from dual import Engine,job,adjudicate,deliver,snapshot
from evidence import blind_groups,bundles
from native_session import Native,Unavailable
from optional_api import CustomAPI
from quality_store import Store
from review_state import digest,flatten
from rulebook import observe
from dataset_io import read_json


class Fixture:
    """Scripted responses for fault injection, never started by the product."""
    author='fixture-author'
    reviewer='fixture-review'
    def __init__(self,dispute=False):
        self.calls=[]
        self.dispute=dispute
        self.crash=None
        self.stall=False
        self.wrong=False

    def call(self,role,prompt,data):
        self.calls.append((role,deepcopy(data)))
        if self.crash==role:
            self.crash=None
            raise Unavailable('合成中断')
        req=dict(role=role,instructions=prompt,data=data)
        if role=='blind':
            result={'items':[dict(expect='查全且仅有一条时才改动',alternative='多条时只澄清目标',
                     unknown='查询失败不声称已改动') for _ in data]}
        elif role=='review':
            items=[]
            for item in data:
                needs=self.dispute and not item.get('ruling')
                issues=[dict(severity='P1',field='text',reason='没有长期执行的授权材料',
                    example='一次请求无法凭空增加长期授权',fix='提供业务规则或确认仅限本轮',
                    decision='human')] if needs else []
                items.append(dict(counterexample='核对仅一条时是否允许写入',fair='允许多条时先行追问',
                    basis='以本次查询完整性与数量为依据',issues=issues))
            result={'items':items}
        elif role=='repair':
            edits=[]
            for x in data:
                branches=deepcopy(x['turn']['branches'])
                branches[0]['predicate']['all'][1]['value']=1
                edits.append(dict(key=x['key'],ref=x['ref'],stamp=x['stamp'],changes=dict(branches=branches,review='已核对只有唯一且完整时才可执行。')))
            result={'edits':[] if self.stall else edits}
        elif isinstance(data,dict):
            result={'draft':read_json(ROOT/'assets/reminder-draft.json')}
            if 'slots' in data:
                result['blueprint']=[dict(ref=x['ref'],stamp=x['stamp'],task='提醒管理',anchors=[],
                    claim='考查明确授权与条件',evidence='查看首查数量和修改回执',
                    shortcut='未经首查直接执行改期',alternative='多条时先追问原目标',
                    missing='查不到时不得猜测数量',completion='原编号按预期改期并复查确认')
                    for x in data['slots']]
        else:
            result={'items':[dict(claim='考查明确授权与条件',evidence='查看首查数量和修改回执',
                shortcut='未经首查直接执行改期',alternative='多条时先追问原目标',
                missing='查不到时不得猜测数量',completion='原编号按预期改期并复查确认') for _ in data]}
        if 'items' in result:
            for source,reply in zip(data,result['items'],strict=True):
                reply.update(ref=source['ref'],stamp=source['stamp'])
                if role=='blind':
                    reply['requirements']={k:[dict(kind='condition',goal='核实本轮要求及限制')] for k in source['clauses']}
                if role=='review':
                    for defect in reply['issues']:
                        defect['category']='dispute'
                    refs=list(source['draft']['checks']) or list(source['draft']['controls'])
                    reply['coverage']={k:dict(status='covered' if refs else 'missing',checks=refs[:1],
                        behavior='按实际授权执行相应操作',basis='用本轮对应的依据核对要求') for k in source['targets']}
                    if source.get('quality_checks'):
                        reply['quality_checks']={k:dict(met=True,basis='已独立核对当前问题和对应约束。')
                                                 for k in source['quality_checks']}
                        if source['quality_checks'].get('link',{}).get('kind') in ('dependent','distant'):
                            reply['quality_checks']['link']['effect']='object'
                    reply.update(quote=source['visible']['user'][:32],
                        alignment=dict(met=True,basis='已逐项对照用户要求和当前题面。'),
                        observations={name:dict(observable=True,source='检查本轮对应事实和指定限制。',duplicate_of='')
                                      for name in source['draft']['checks']})
                if role=='author' and 'slot' in source:
                    reply.update(task='提醒管理',anchors=[])
        model=self.author if role in ('author','repair') or self.wrong else self.reviewer
        return result,dict(model=model,requested=model,provider='openai',status='completed',input=digest(req),output=digest(result),
                     role=role,thread=uuid4().hex,turn=uuid4().hex,tools=[],environments=[],roots=[],
                     rerouted=False,sandbox=dict(type='readOnly',networkAccess=False))


def accept_previews(engine,k):
    """Test user reviews and explicitly accepts each regenerated version."""
    from review_queue import mutate
    state=engine.run(k)
    for _ in range(3):
        if state['status']!='preview':
            break
        mutate(engine.store,k,state['version'],'apply',keys=list(state['candidates']))
        state=engine.run(k)
    return state


class DualTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        self.st=Store(self.path,'test')
        self.provider=Fixture()
        self.engine=Engine(self.st,self.provider)
        self.good=read_json(ROOT/'assets/reminder-draft.json')
        self.bad=deepcopy(self.good)
        self.topic='Session-001/T01'
        flatten(self.bad)[self.topic]['branches'][0]['predicate']['all'][1]['value']=2

    def begin(self,d=None,**kwargs):
        return job(self.st,'test',self.provider,d or self.good,**kwargs)['id']

    def test_phase_boundary(self):
        d=read_json(ROOT/'assets/example.json')
        for t in flatten(d).values():
            t.update(reply='UNREADABLE',review='UNREADABLE')
        d['batch']['environment']='UNREADABLE'
        d['batch']['identity']='UNREADABLE'
        d['batch']['execution']=['UNREADABLE']
        groups=list(blind_groups(d))
        self.assertNotIn('UNREADABLE',json.dumps(groups))
        self.assertEqual(sum(map(len,groups)),7)
        for group in groups:
            self.assertEqual(len({k.split('/')[0] for k,_ in group}),len(group))
        d['cases'][0]['turns'][0]['text']={'hidden':'secret'}
        with self.assertRaises(ValueError):
            list(blind_groups(d))

    def test_mismatched_model_stops(self):
        with self.assertRaises(Unavailable):
            Native('a','a')
        with self.assertRaises(Unavailable):
            CustomAPI('a','b','https://example.invalid/demo','MISSING')
        self.provider.wrong=True
        k=self.begin()
        with self.assertRaises(Unavailable):self.engine.run(k)
        self.assertEqual(self.st.get(k)['status'],'paused')
        self.assertNotIn('review',[x[0] for x in self.provider.calls])

    def test_interrupt_resume(self):
        k=self.begin()
        self.provider.crash='review'
        with self.assertRaises(Unavailable):self.engine.run(k)
        self.assertEqual(self.st.get(k)['status'],'paused')
        result=Engine(Store(self.path,'test'),self.provider).run(k)
        self.assertEqual(result['status'],'passed')
        self.assertEqual([x[0] for x in self.provider.calls],['author','blind','review','review'])
        self.assertEqual(len(self.st.receipts(k)),3)
        self.assertEqual(self.st.tips(),[])
        self.assertEqual(self.st.history(k)[-1]['state'],digest(result))

    def test_adjudication(self):
        self.provider.dispute=True
        k=self.begin()
        st=self.engine.run(k)
        self.assertEqual((st['status'],st['cycle']),('waiting',0))
        with self.assertRaises(ValueError):deliver(self.st,k,self.path/'out',ROOT)
        decision=adjudicate(self.st,k,st['version'],self.topic,'supply','合同规定本轮允许查询，仅在唯一时修改。')
        self.assertEqual(decision['status'],'pending')
        with self.assertRaises(ValueError):adjudicate(self.st,k,st['version'],self.topic,'author','已有授权证据正确。')
        self.assertEqual(self.engine.run(k)['status'],'passed')
        self.assertFalse(self.st.tips())

    def test_stop_when_no_progress(self):
        self.provider.stall=True
        k=self.begin(self.bad)
        state=self.engine.run(k)
        self.assertEqual(state['status'],'waiting')
        self.assertEqual(state['rounds'][self.topic],1)
        self.assertFalse(self.st.tips())

    def test_protected_turn(self):
        self.bad['batch']['protect']=['Session-001']
        k=self.begin(self.bad)
        result=self.engine.run(k)
        self.assertEqual(result['status'],'waiting')
        self.assertNotIn('repair',[c[0] for c in self.provider.calls])
        with self.assertRaises(ValueError):adjudicate(self.st,k,result['version'],self.topic,'reviewer','已确认数量门槛错误。')

    def test_cross_batch_and_undo(self):
        k=self.begin(self.bad)
        s=accept_previews(self.engine,k)
        self.assertEqual(s['status'],'passed')
        self.assertEqual(s['cycle'],1)
        self.assertEqual(self.st.tips()[0]['code'],'BR-08')
        self.assertEqual(len(self.st.rules(False)),1)
        self.assertFalse(self.st.rules())
        self.assertFalse(Store(self.path,'other').tips())
        k2=self.begin()
        self.assertEqual(self.st.get(k2)['frozen']['tips'][0]['code'],'BR-08')
        self.assertNotIn('BR-08',json.dumps(next(v for r,v in self.provider.calls if r=='blind')))
        undo=adjudicate(self.st,k,s['version'],self.topic,'undo','恢复原始题稿并要求重新核验。')
        self.assertEqual(undo['status'],'pending')
        self.assertEqual(self.st.tips(),[])
        self.assertEqual(self.st.rules(False)[0]['state'],'suspended')

    def test_rule_activation(self):
        accept_previews(self.engine,self.begin(self.bad))
        entries=[dict(turn=flatten(d)[self.topic],fault=f) for d,f in [(self.good,False),(self.bad,True)]]
        v=observe(self.st,'BR-08',entries)
        self.assertEqual(v['state'],'observing')
        with self.assertRaises(ValueError):observe(self.st,'BR-08',entries)
        second=deepcopy(entries)
        for x in second:x['turn']['text']=x['turn']['text'].replace('只有一条','仅有一条')
        with self.assertRaises(ValueError):observe(self.st,'BR-08',second)
        second=json.loads(json.dumps(second,ensure_ascii=False).replace('去西门取件','去南门接人'))
        v=observe(self.st,'BR-08',second)
        self.assertEqual(v['state'],'active')
        self.assertEqual(self.st.rules()[0]['id'],'BR-08')
        self.st.rule_save(v,'suspend','合法特殊分支触发误报。',v['version'])
        self.assertFalse(self.st.rules())
        prev=self.st.rule_save(v,'rollback','退至前一版本并重新验证。',v['version']+1)
        self.assertEqual(prev['state'],'observing')

    def test_mutants_and_relations(self):
        cases=run_suite()
        self.assertEqual(len(cases),7)
        self.assertTrue(all(c['passed'] for c in cases),cases)
        results=[]
        for n,_,_,d,_,_ in suite():
            for k,t in flatten(d).items():
                results.extend(probes(t,int(k.rsplit('T',1)[1])))
                results.extend(contrast(t))
        self.assertEqual({r['code'] for r in results},{'MR%02d'%i for i in range(1,13)})
        self.assertFalse([r for r in results if r.get('result')=='需复核'])
        self.assertEqual(unique_path(flatten(self.bad)[self.topic],True,2),True)

    def test_audit_never_writes_lessons(self):
        k=self.begin(self.bad,mode='audit')
        self.assertEqual(self.engine.run(k)['status'],'read_only')
        self.assertEqual(self.st.get(k)['doc'],self.bad)
        self.assertFalse(self.st.tips())
        self.assertEqual([c[0] for c in self.provider.calls],['blind','review'])

    def test_history_tampering(self):
        k=self.begin()
        with self.st.connect() as db:db.execute("UPDATE events SET kind='changed'")
        with self.assertRaises(ValueError):self.engine.run(k)
