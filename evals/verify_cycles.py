"""Run a sealed independent cohort through up to two automatic repair cycles, with no answer key."""
import argparse
import os
from pathlib import Path
from types import SimpleNamespace

from independent import Acceptance, atomic, read_json
from repair_independent import repair
from dual import Store


def carry_history(current, previous):
    """Restore counters before the next attempt, never reuse a model answer as a new review."""
    bench=Acceptance(current)
    prior=Store(previous/'isolated','holdout')
    store=Store(current.out/'isolated','holdout')
    before=read_json(previous/'predictions.json')
    after=read_json(current.out/'predictions.json')
    if not set(after)<=set(before):
        raise ValueError('存在来源不明的题目')
    for i,result in after.items():
        if result['status']!='repair':
            continue
        s=store.get(result['job'])
        old=prior.get(before[i]['job'])
        if old['doc']!=bench.docs[i] or old['purpose']!='holdout' or s['purpose']!='holdout':
            raise ValueError('复检材料与上轮不一致')
        if s['status']!='repair' or s['cycle']:
            continue
        for tag in ('seen','cycle','stalled','rounds','changed','source','revisions'):
            if tag in old:
                s[tag]=old[tag]
        s['eligible']=[key for key in s['eligible'] if key not in s.get('stalled',[]) and s['rounds'].get(key,0)<2]
        if not s['eligible']:
            s['status']='waiting'
        store.save(s,'保留历史修订次数和授权范围')


def validate_predictions(out,docs):
    sealed=read_json(out/'predictions.json')
    if set(sealed)!=set(docs):
        raise ValueError('预测与初始任务集合不一致')
    st=Store(out/'isolated','holdout')
    meta=read_json(out/'frozen.json')
    expected='全批复检' if meta.get('prior_state') else '对抗质检'
    for item,data in sealed.items():
        h=st.history(data['job'])
        matches=[x for x in h if x['action']==expected]
        if len(matches)!=1:
            raise ValueError('预测与审核记录不符，缺少唯一的'+expected)
        record=matches[0]
        if record['status']!=data['status'] or record['change']['issues']!=data['issues']:
            raise ValueError('预测与审核记录不符')
    return sealed


def run(args):
    current=args
    previous=None
    history=[]
    for cycle in range(3):
        os.environ['BUMI_LESSONS_DIR']=str(current.out.resolve()/'empty')
        bench=Acceptance(current)
        if not (current.out/'predictions.json').exists():
            bench.predict()
        prediction=validate_predictions(current.out,bench.docs)
        counts={s:sum(1 for q in prediction.values() if q['status']==s) for s in ['passed','repair','waiting']}
        history.append(dict(round=cycle,rows=len(prediction),**counts))
        atomic(args.out/'cycles.json',history)
        print('Sealed',history[-1],flush=True)
        if cycle>=2 or not counts['repair']:
            break
        if previous is not None:
            carry_history(current,previous)
        revised=current.out/'auto-revised'
        done=current.out/'repairs.json'
        if not done.exists():
            repair(current)
            atomic(done,{p.stem:read_json(p) for p in revised.glob('*.json')})
        verified=read_json(done)
        actual={p.stem:read_json(p) for p in revised.glob('*.json')}
        if verified!=actual or not set(actual)<=set(prediction):
            raise ValueError('修订稿与封存记录不符')
        st=Store(current.out/'isolated','holdout')
        for i,d in actual.items():
            s=st.get(prediction[i]['job'])
            if s['status']!='pending' or s['doc']!=d or not s['revisions']:
                raise ValueError('修订稿未经本次授权或缺少差异')
        if not actual:
            break
        previous=current.out
        current=SimpleNamespace(**{**vars(args),'items':revised,'out':args.out/f'recheck-{cycle+1}',
                                   'split':None,'development':None,'previous':previous})
    return history


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--items',type=Path,required=True)
    cli.add_argument('--out',type=Path,required=True)
    cli.add_argument('--author',required=True)
    cli.add_argument('--reviewer',required=True)
    cli.add_argument('--workers',type=int,choices=[1,2,3,4],default=2)
    cli.add_argument('--split',type=Path)
    cli.add_argument('--development',type=Path)
    cli.add_argument('--tool-contract',type=Path)
    cli.set_defaults(static=False)
    run(cli.parse_args())
