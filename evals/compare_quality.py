"""Offline paired acceptance. No model calls, label feedback or edits to a holdout."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from independent import Store, digest, flatten, reason_valid
from score_quality import count, read, sha, verified_repairs, verify_cohort

CRITICAL={'goal','permission','identity','difficulty','quota'}


def sealed(folder, split, sessions, *, baseline=False, trial=False, revised=None):
    """Bind jobs to raw calls. Legacy baselines predate the fresh-session switch."""
    meta=read(folder/'frozen.json')
    predictions=read(folder/'predictions.json')
    if revised is None:
        verify_cohort(folder,split,predictions)
        if (not meta.get('development_checked') or not baseline and not meta.get('gold')
                or trial and not meta.get('fresh')):
            raise ValueError('缺开发或历史金表核查，或三次复测未启用 --fresh')
    store=Store(folder/'isolated','holdout')
    docs={}
    hashes={}
    for k,item in predictions.items():
        state=store.get(item['job'])
        docs[k]=state['source'] if revised is None else revised[k]
        if (state['purpose']!='holdout' or state['name']!=digest(k)
                or digest(docs[k])!=meta['cases'][k] or state['decisions']):
            raise ValueError('首审题号、原始题稿或隔离状态不符')
        hashes[k]=state.get('acceptance_proof')
    calls={}
    roles=Counter()
    for p in (folder/'receipts').glob('*.json'):
        raw=read(p)
        r=raw['receipt']
        role=r['role']
        thread=r.get('thread')
        model=meta['author' if role=='repair' else 'reviewer']
        if (not thread or thread in sessions or not r.get('turn') or r.get('status')!='completed'
                or r.get('model')!=model or r.get('provider')!='openai'
                or digest(raw['items'])!=raw['checksum'] or digest(raw['response'])!=r.get('output')):
            raise ValueError('原生会话重复或回执与封存结果不符')
        sessions.add(thread)
        roles[role]+=len(raw['items'])
        if role in ('blind','review'):
            calls[p.name]=digest(raw)
    stamp=digest([meta,calls])
    if (not roles['blind'] or roles['review']!=sum(len(flatten(d)) for d in docs.values())
            or any(v!=stamp for v in hashes.values() if v or not baseline)):
        raise ValueError('首审或无缓存复测回执缺失，不能计为一致')
    if (baseline or trial) and roles['repair']:
        raise ValueError('旧版首审或三次独立质检不能混入修订记录')
    if (folder/'repairs.json').exists() and read(folder/'repairs.json') and not roles['repair']:
        raise ValueError('缺少修订回执')
    return meta,docs,predictions


def signatures(predictions,rows,links):
    """Independent reviewer maps paraphrased defects. No free credit for a matching code."""
    aligned={}
    for link in links:
        k,n=link['id'],link['finding']
        if (k not in predictions or type(n)!=int or not 0<=n<len(predictions[k]['issues'])
                or (k,n) in aligned or not reason_valid(link['basis'])
                or not isinstance(link['core'],str) or not link['core'].strip()):
            raise ValueError('缺陷归类必须绑定唯一的实际告警、实质问题和复核依据')
        aligned[k,n]=link['core'].strip()
    out={r:set() for r in rows}
    for k,p in predictions.items():
        if (p['status']=='passed')==bool(p['issues']):
            raise ValueError('封存状态与告警不一致')
        for n,q in enumerate(p['issues']):
            row=k,q['key']
            if row not in out or not q['severity'] or not q['decision']:
                raise ValueError('缺少原始题号或风险与处理结论，请先核清批次级告警对应的轮次')
            core=aligned.get((k,n))
            if not core:
                # Unmapped findings can never hit a human label. Compare exact reasons only.
                core=(q['code'],q['field'],q['reason'])
            out[row].add((core,q['severity'],q['decision']))
    return out


def metrics(key,split,docs,runs,review,trace):
    rows={(k,t) for k,d in docs.items() for t in flatten(d)}
    if not rows or {item['id'] for item in key}!=set(docs) or len(key)!=len(docs):
        raise ValueError('冻结标注与验收题目不一致')
    labels={}
    for item in key:
        k=item['id']
        if split['families'][k]!=item['family']:
            raise ValueError('题族与冻结标注不一致')
        for q in item['issues']:
            row=k,q['turn']
            core=q['core'].strip()
            if row not in rows or not core or q['severity'] not in ('P0','P1'):
                raise ValueError('标注缺少有效题号、缺陷类别或风险')
            if labels.setdefault((row,core),q['severity'])!=q['severity']:
                raise ValueError('同轮同类真问题的风险标注冲突')
    clean=rows-{r for r,c in labels}
    high={x for x,v in labels.items() if v=='P0'}
    results={}
    alarms={}
    hits={}
    for name,predictions in runs.items():
        if set(predictions)!=set(docs):
            raise ValueError('首审或复测漏题')
        links=review['links'].get(name,[])
        if name in ('old','new') and len(links)!=sum(len(p['issues']) for p in predictions.values()):
            raise ValueError('请独立归类新旧版首审的每条告警，未命中标注的告警也需注明原因')
        alarms[name]=signatures(predictions,rows,links)
        hits[name]=set(labels)&{(r,c) for r,alerts in alarms[name].items() for c,*_ in alerts}
    final=dict(runs['new'])
    changes=set()
    for cycle,k,revision,now in trace:
        if cycle>2 or revision.get('automatic') is not True:
            raise ValueError('只能统计两轮以内的独立自动修正记录')
        final[k]=now
        for diff in revision['changes']:
            target=(k,diff['key'])
            if diff['before']==diff['after']:
                continue
            if target in rows:
                changes.add((target,cycle))
            else:
                # A shared completion edit belongs to the originally affected turns.
                affected={(k,t) for t in revision.get('keys',[]) if t.startswith(diff['key']+'/')}
                if not affected or not affected<=rows:
                    raise ValueError('整例修改缺少可追溯的原始题号')
                changes.update((r,cycle) for r in affected)
    changed={r for r,c in changes}
    residual=signatures(final,rows,[])
    human={'old':{r for r in rows if alarms['old'][r]},'new':{r for r in rows if residual[r]}}
    for rec in review.get('operations',[]):
        r=rec['id'],rec['turn']
        if r not in rows or rec['stage'] not in human or not reason_valid(rec['basis']):
            raise ValueError('人工介入缺少题号、版本或操作依据')
        if rec['kind'] in ('confirm','decide','edit'):
            human[rec['stage']].add(r)
        elif rec['kind'] not in ('sample','export'):
            raise ValueError('未定义的人工处理类型')
    for name in ('old','new'):
        flagged={r for r in rows if alarms[name][r]}|human[name]
        if name=='new':
            flagged|=changed
        results[name]=dict(p0=count(len(high&hits[name]),len(high),.98),
            overall=count(len(hits[name]),len(labels),.95),
            false_alarm=count(len(clean&flagged),len(clean),.05,False),
            human=count(len(human[name]),len(rows),None))
    agreed=sum(alarms['r1'][r]==alarms['r2'][r]==alarms['r3'][r] for r in rows)
    results['agreement']=count(agreed,len(rows),.95)
    audited={}
    for fix in review['fixes']:
        idx=(fix['id'],fix['turn']),fix['cycle']
        if (idx not in changes or idx in audited or type(idx[1])!=int or not reason_valid(fix['basis'])
                or type(fix['correct'])!=bool or type(fix['no_new'])!=bool
                or not isinstance(fix['critical'],list) or not set(fix['critical'])<=CRITICAL):
            raise ValueError('独立复核必须逐次对应实际改稿和题号，并明确关键误改')
        audited[idx]=fix
    reviewed={r for r in changed if all(x in audited for x in changes if x[0]==r)}
    critical=[(r,c,kind) for (r,c),f in audited.items() for kind in sorted(set(f['critical']))]
    good=set()
    for r in reviewed:
        history=[audited[r,c] for row,c in sorted(changes) if row==r]
        if (history[-1]['correct'] and all(h['no_new'] and not h['critical'] for h in history)
                and not residual[r] and r not in human['new']):
            good.add(r)
    results['repair']=count(len(good),len(reviewed),None)
    results['critical_changes']=sorted(critical)
    results['unreviewed_changes']=sorted(changes-set(audited))
    results['lost_detections']=sorted(hits['old']-hits['new'])
    results['disputed_ids']=split.get('disputed_ids',[])
    results['human_rows']={stage:sorted(v) for stage,v in human.items()}
    results['disagreements']=sorted(r for r in rows if not alarms['r1'][r]==alarms['r2'][r]==alarms['r3'][r])
    tests=[results['new'][k]['passed'] for k in ('p0','overall','false_alarm')]+[results['agreement']['passed']]
    results['quality_passed']=None if None in tests else all(tests)
    old,new=map(len,(human['old'],human['new']))
    reduced=new<old or new==old==0
    results['burden_passed']=bool(reduced and not results['lost_detections'] and not critical)
    if not reason_valid(review.get('operations_basis')) or results['unreviewed_changes']:
        results['burden_passed']=None
    results['critical_passed']=False if critical else (True if reviewed==changed and changed else None)
    return results


def compare(a):
    split=read(a.split)
    if sha(a.key)!=split['labels_sha256']:
        raise ValueError('不得事后更换人工标签')
    sessions=set()
    meta,docs,first=sealed(a.new,split,sessions)
    runs={'new':first}
    native=meta.get('native') is True
    variants={'old':a.old,**dict(zip(('r1','r2','r3'),a.trials,strict=True))}
    fresh=set()
    for name,folder in variants.items():
        old=name=='old'
        ref,_,predictions=sealed(folder,split,sessions,baseline=old,trial=not old)
        native=native and ref.get('native',old) is True
        if (any(meta[k]!=ref[k] for k in ('cases','author','reviewer','division','tool_contract'))
                or (meta['implementation']==ref['implementation'])==old
                or not old and (ref['fresh'] in fresh or ref['gold']!=meta['gold'])):
            raise ValueError('新旧版本须不同，样本与模型须相同，三次复测须各自从新版重新运行')
        if not old:
            fresh.add(ref['fresh'])
        runs[name]=predictions
    trace=[]
    verified_repairs(a.new,first,trace=trace)
    source=a.new
    for cycle in sorted({c for c,*_ in trace}):
        target=a.new/f'recheck-{cycle}'
        ref,_,_=sealed(target,split,sessions,revised=read(source/'repairs.json'))
        native=native and ref.get('native') is True
        source=target
    if ((source/'repairs.json').exists() and read(source/'repairs.json')
            or any((source/'auto-revised').glob('*.json'))):
        raise ValueError('修订稿缺失对应复检记录')
    result=metrics(read(a.key),split,docs,runs,read(a.review),trace)
    result['evidence']='原生模型封存记录' if native else '受控回放，不能用于真实效果验收'
    if not native:
        result.update(quality_passed=None,burden_passed=None,critical_passed=None)
    result['sha256']={k:sha(getattr(a,k)) for k in ('key','split','review')}
    result['predictions']={k:digest(p) for k,p in runs.items()}
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ('old','new','key','split','review','out'):
        cli.add_argument('--'+k,required=True,type=Path)
    cli.add_argument('--trials',nargs=3,required=True,type=Path)
    args=cli.parse_args()
    report=json.dumps(compare(args),ensure_ascii=False,indent=2)
    with args.out.open('x',encoding='utf8') as stream:
        stream.write(report+'\n')
    print(report)
