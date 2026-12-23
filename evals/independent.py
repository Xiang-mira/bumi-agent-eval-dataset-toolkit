"""Frozen, blind acceptance. Run 'predict' without any labels. Grade offline only afterwards."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from dataset_io import read_json,save
from dual import Engine, job, Store, Native
from review_state import digest,flatten,location,blockers
from assurance import severity
import evidence,lessons,contracts,qa_contract as qa,production
from dataset_io import revision_matches


def freeze():
    return digest({str(f.relative_to(ROOT)):hashlib.sha256(f.read_bytes()).hexdigest()
        for directory in ['scripts','references','assets'] for f in sorted((ROOT/directory).glob('*'))
        if f.is_file()})


def families(doc):
    """Group related decision templates. No reference answers in identity of the split."""
    clean=lambda t:re.sub(r'[\W_]|[0-9零一二三四五六七八九十百两]+','',t)
    return [digest([t['task'],clean(t['text']),[c['name'] for c in t.get('tool_policy',{}).get('calls',[])]])
            for t in flatten(doc).values()]


def verify_split(groups):
    seen={}
    for label,rows in groups.items():
        for family,obj in rows:
            for token in ['family/'+family,'draft/'+digest(obj),*families(obj)]:
                if seen.setdefault(token,label)!=label:
                    raise ValueError('开发资料与独立验收资料存在同源交叉，需隔离该题族')
    return digest(seen)


def batches(tasks,limit,budget):
    batch=[]
    size=0
    for entry in tasks:
        n=len(json.dumps(entry[-1],ensure_ascii=False))
        if batch and (len(batch)>=limit or size+n>budget):
            yield batch
            batch=[]
            size=0
        batch.append(entry)
        size+=n
    if batch:yield batch


def atomic(path,value):
    tmp=path.with_suffix('.'+uuid4().hex+'.tmp')
    save(tmp,value,compact=True)
    tmp.replace(path)


class Acceptance:
    def __init__(self,args):
        self.args=args
        self.out=args.out
        self.out.mkdir(parents=True,exist_ok=True)
        if self.out.resolve().is_relative_to(args.items.resolve()):
            raise ValueError('验证目录必须与输入分开')
        self.provider=Native(args.author,args.reviewer,timeout=360)
        self.fingerprint=freeze()
        self.record={'implementation':self.fingerprint,'author':args.author,'reviewer':args.reviewer}
        declaration=getattr(args,'tool_contract',None)
        self.contract=qa.profile(read_json(declaration)) if declaration else {}
        self.record['tool_contract']=digest(self.contract)
        self.docs={p.stem:read_json(p) for p in sorted(args.items.glob('*.json'))}
        if self.contract and any(not revision_matches(d['batch'].get('revision'),self.contract['revision']) for d in self.docs.values()):
            raise ValueError('工具声明与验收题稿版本不一致')
        if not self.docs:raise ValueError('没有题稿')
        self.prior={}
        previous=getattr(args,'previous',None)
        if previous:
            if args.items.resolve()!=(previous/'auto-revised').resolve():
                raise ValueError('复检来源不匹配')
            prior=Store(previous/'isolated','holdout')
            sealed=read_json(previous/'predictions.json')
            for i,d in self.docs.items():
                k=sealed[i]['job']
                prior.history(k)
                old=prior.get(k)
                if old['purpose']!='holdout' or old['doc']!=d or old['status']!='pending' or not old['revisions']:
                    raise ValueError('复检材料与上次授权修订不一致')
                self.prior[i]=old['revisions'][-1]
            self.record['prior_digest']=digest(self.prior)
        excluded=[]
        split=getattr(args,'split',None)
        if split is not None:
            split=read_json(split)
            ids=set(split['eligible_ids'])
            removed=set(split['excluded_ids'])
            if ids&removed or set(self.docs)!=ids|removed or not ids:
                raise ValueError('独立分组清单不完整或存在交叉')
            if len(ids)!=len(split['eligible_ids']) or len(removed)!=len(split['excluded_ids']):
                raise ValueError('分组清单中有重复编号')
            excluded=[(k,d) for k,d in self.docs.items() if k in removed]
            self.docs={k:d for k,d in self.docs.items() if k in ids}
            self.record['split']=digest(split)
        dev=getattr(args,'development',None)
        existing=[]
        if dev:
            existing=[(p.stem,read_json(p)) for p in dev.glob('*.json')]
            if not existing:
                raise ValueError('未提供历史回归资料')
        self.record['division']=verify_split({'development':existing+excluded,'independent':list(self.docs.items())})
        self.record['development_checked']=bool(existing)
        self.record['excluded_checked']=len(excluded)
        self.record['cases']={i:digest(d) for i,d in self.docs.items()}
        manifest=self.out/'frozen.json'
        if manifest.exists() and read_json(manifest)!=self.record:
            raise ValueError('实现、模型或题稿已改变。禁止重用旧验收。')
        atomic(manifest,self.record)
        self.cache=self.out/'receipts'
        self.cache.mkdir(exist_ok=True)

    def run_phase(self,role,prompt,entries,fn,limit,budget):
        work=list(batches(entries,limit,budget))
        prompt+=contracts.BIND
        if role=='review':
            prompt+=contracts.REVIEW
        processed=0
        responses={}
        def run(rows):
            payload=[v for k,v in rows]
            payload=contracts.bind(payload,[digest(self.record),digest([k for k,v in rows])],role)
            key=digest([self.record['implementation'],role,prompt,payload])
            p=self.cache/(key+'.json')
            if p.exists():
                data=read_json(p)
                output,receipt=data['response'],data['receipt']
                if digest(data['items'])!=data['checksum']:
                    raise ValueError('验收缓存不完整')
            else:
                output,receipt=self.provider.call(role,prompt,payload)
            from native_session import verify
            verify(receipt,dict(role=role,instructions=prompt,data=payload),
                   self.args.author if role=='repair' else self.args.reviewer)
            if receipt.get('output')!=digest(output):
                raise ValueError('回执与内容不一致')
            if role=='repair':
                ordered=contracts.order(payload,output['edits'])
                if any(x['key']!=z['key'] for x,z in zip(ordered,payload,strict=True)):
                    raise ValueError('修订行与原始任务不匹配')
                items=fn(dict(edits=ordered),len(rows))
                by_key={item['key']:item for item in items}
                if set(by_key)!={k for k,v in rows}:
                    raise ValueError('修订响应包含其他组或遗漏题号')
                items=[by_key[k] for k,v in rows]
            else:
                ordered=contracts.order(payload,output['items'])
                items=fn(dict(items=ordered),len(rows))
                if role=='blind':
                    for entry,a in zip(payload,items,strict=True):qa.targets(entry,a)
                if role=='review':
                    for entry,a in zip(payload,items,strict=True):
                        contracts.alignment(entry,a)
            if not p.exists():
                atomic(p,dict(receipt=receipt,items=items,checksum=digest(items),response=output))
            return dict(zip([k for k,v in rows],items,strict=True))
        with ThreadPoolExecutor(max_workers=self.args.workers) as pool:
            pending={pool.submit(run,rows):rows for rows in work}
            for task in as_completed(pending):
                try:
                    responses.update(task.result())
                except Exception as exc:
                    print('incomplete',role,type(exc).__name__,flush=True)
                processed+=1
                print(role,processed,'/',len(work),'validated',len(responses),flush=True)
        if len(responses)!=len(entries):
            raise ValueError('存在未验证的组，请核实后从冻结缓存继续')
        return responses

    def predict(self):
        levels=defaultdict(dict)
        maps={}
        unique={}
        records={}
        static={}
        for i,d in self.docs.items():
            static[i]=lessons.diagnose(d)
            production.extra_checks(d,self.contract,static[i])
            for depth,group in enumerate(evidence.blind_groups(d)):
                for key,view in group:
                    maps[i,key]=digest(view)
                    if digest(view) not in unique:
                        levels[depth][digest(view)]=view
                    unique[digest(view)]=view
        # A file identifier never enters a model request. Blind inputs contain only visible facts.
        print('frozen cases',len(self.docs),'views',len(maps),'unique views',len(unique),flush=True)
        atomic(self.out/'static.json',{i:[dict(turn=location(x),field=x['field'],code=x['code'],
            reason=x['reason'],severity=severity(x)) for x in blockers(v)] for i,v in static.items()})
        if self.args.static:
            return
        blind={}
        for items in levels.values():
            blind.update(self.run_phase('blind',evidence.BLIND,sorted(items.items()),
                         lambda x,n:evidence.validate_items(x,n,['expect','alternative','unknown']),12,35000))
        atomic(self.out/'seals.json',{k:digest([unique[k],v]) for k,v in blind.items()})
        from assurance import probes,contrast
        for i,d in self.docs.items():
            index=evidence.bundles(d,self.contract)
            position={k:n for n,k in enumerate(index)}
            for k,t in index.items():
                view=maps[i,k]
                row=t['turn']
                records[i,k]=dict(key=k,**qa.records(unique[view],blind[view],t),
                    brief=None,evidence_plan=None,sources={q:index[q]['turn']['text'] for q in row.get('sources',[]) if q in position and position[q]<position[k]},
                    risks=[a for a in blockers(static[i]) if location(a)==k],
                    probes=probes(row,int(k.rsplit('T',1)[1]))+list(contrast(row)),ruling=None,tips=[])
        checks=self.run_phase('review',evidence.REVIEW,sorted(records.items(),key=lambda x:digest(x[0])),
                                evidence.parse_review,8,50000)
        result={}
        store=Store(self.out/'isolated','holdout')
        engine=Engine(store,self.provider)
        for i,d in self.docs.items():
            s=job(store,digest(i),self.provider,d,mode='revise',purpose='holdout',tool_contract=self.contract or None)
            s['review']={k:checks[i,k] for k in flatten(d)}
            s['seals']={k:blind[maps[i,k]] for k in flatten(d)}
            s['probes']={k:records[i,k]['probes'] for k in flatten(d)}
            if i in self.prior:
                s['revisions']=[self.prior[i]]
            engine.resolve(s,static[i])
            result[i]=dict(status=s['status'],issues=s['issues'],advice=s.get('advice',[]),job=s['id'])
        if store.tips() or store.rules(False) or freeze()!=self.fingerprint:
            raise ValueError('冻结状态发生变化')
        atomic(self.out/'predictions.json',result)
        print('Complete. Gold labels were not loaded.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--items',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--author',required=True)
    p.add_argument('--reviewer',required=True)
    p.add_argument('--workers',type=int,choices=[1,2,3,4],default=2)
    p.add_argument('--static',action='store_true')
    p.add_argument('--tool-contract',type=Path,help='与正式质检相同版本的部署工具声明')
    p.add_argument('--split',type=Path,help='独立分组清单，只有 eligible_ids 和 excluded_ids')
    p.add_argument('--development',type=Path,help='开发对照目录，拒绝相同或数字变体跨组')
    args=p.parse_args()
    os.environ['BUMI_LESSONS_DIR']=str(args.out.resolve()/'empty')
    Acceptance(args).predict()
