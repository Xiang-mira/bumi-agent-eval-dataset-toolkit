"""Repair frozen predictions in isolated batches without reading the independent key."""
from pathlib import Path
from copy import deepcopy
import argparse
import os
import sys
import json
from independent import Acceptance, atomic, freeze
from dual import Store, Engine, REPAIR, read_json, flatten, digest
from batch_plan import classify
import contracts
import qa_contract as qa
from repair_policy import suggestions,bounded_change,context
import lessons


def repair(args):
    bench=Acceptance(args)
    pred=read_json(bench.out/'predictions.json')
    if set(pred)!=set(bench.docs):
        raise ValueError('预测未封存完整')
    store=Store(bench.out/'isolated','holdout')
    engine=Engine(store,bench.provider)
    work=[]
    table={}
    for i in sorted(pred):
        if pred[i]['status']!='repair':
            continue
        s=store.get(pred[i]['job'])
        if s['status']!='repair':
            continue
        t=flatten(s['doc'])
        cases={c['sample_id']:c for c in s['doc']['cases']}
        for key in s['eligible']:
            # Use an opaque transaction key to avoid collisions of local row IDs.
            row=digest([i,key])[:12]
            table[row]=(i,key)
            work.append((row,dict(key=row,turn=t[key],context=context(s['doc'],key,t,cases[key.split('/')[0]]),completion=cases[key.split('/')[0]].get('completion'),
                            requirements=s['seals'][key]['requirements'],coverage=s['review'][key]['coverage'],
                            contract=qa.contract(s['doc']['batch'],cases[key.split('/')[0]],t[key],s['frozen'].get('tool_contract')),
                            risks=[x for x in s['issues'] if x['key']==key],ruling=None)))
    for _,item in work:
        item['proposed']=suggestions(item['turn'],item['risks'])
    def edits(obj,count):
        if not isinstance(obj.get('edits'),list):
            raise ValueError('缺少修订项')
        mapped={}
        for x in obj['edits']:
            if x['key'] not in table or x['key'] in mapped or not isinstance(x.get('changes'),dict):
                raise ValueError('题号或修订内容无效')
            mapped[x['key']]=x
        if len(mapped)!=count:
            raise ValueError('响应未逐一给出操作')
        return list(mapped.values())
    print('Eligible repair rows',len(work),flush=True)
    prompt=REPAIR+contracts.REPAIR+' 输入中每个 key 是不同稿的独立编号。严格原样返回这些 key，每行都给出结果。不能修改时给该行 changes 空对象。'
    replies=bench.run_phase('repair',prompt,work,edits,12,34000)
    if set(x['key'] for x in replies.values())!=set(table):
        raise ValueError('改稿与原始任务键不匹配')
    changes={}
    for x in replies.values():
        if x['key'] not in replies:
            raise ValueError('无对应输入的修改')
        i,key=table[x['key']]
        changes.setdefault(i,{})[key]=x
    outputs=bench.out/'auto-revised'
    outputs.mkdir(exist_ok=True)
    for i,edits_by_id in changes.items():
        k=pred[i]['job']
        s=store.get(k)
        d=deepcopy(s['doc'])
        turns=flatten(d)
        cases={c['sample_id']:c for c in d['cases']}
        try:
            for key,edit in edits_by_id.items():
                original=deepcopy(turns[key])
                proposal=dict(original,**edit['changes'])
                narrowed=bounded_change(original,proposal,[x for x in s['issues'] if x['key']==key])
                if narrowed.get('difficulty')!=proposal.get('difficulty') and d['batch'].get('quotas'):
                    narrowed=original
                turns[key].update(narrowed)
                classify(original,turns[key],[x for x in s['issues'] if x['key']==key])
                extra=edit.get('case_changes',{})
                if set(extra)-{'completion','completion_review'}:
                    raise ValueError('不允许在此处改变原目标')
                cases[key.split('/')[0]].update(extra)
            # Exercise the same scope and permission guards on an isolated copy.
            if bench.record.get('paired'):
                s['auto_running']=True
            engine.apply(s,d,s['eligible'])
            if s['status']=='pending':
                atomic(outputs/(i+'.json'),s['doc'])
        except (TypeError,ValueError,KeyError,IndexError):
            continue
    if store.tips() or store.rules(False) or freeze()!=bench.fingerprint:
        raise ValueError('冻结或隔离失败')
    print('Drafts requiring reinspection',len(list(outputs.glob('*.json'))))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--items',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--author',required=True)
    p.add_argument('--reviewer',required=True)
    p.add_argument('--workers',type=int,choices=[1,2,3,4],default=2)
    p.add_argument('--split',type=Path)
    p.add_argument('--development',type=Path)
    p.add_argument('--tool-contract',type=Path)
    args=p.parse_args()
    os.environ['BUMI_LESSONS_DIR']=str(args.out.resolve()/'empty')
    repair(args)
