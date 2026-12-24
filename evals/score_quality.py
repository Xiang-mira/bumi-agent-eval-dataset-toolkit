"""Score independently adjudicated, frozen predictions. No generation or tuning here."""
from pathlib import Path
import argparse
import hashlib
import json


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def count(hits,total,target,lower=True):
    pct=hits/total if total else None
    return {'hits':hits,'total':total,'percent':round(100*pct,2) if total else None,
            'threshold':target,'passed':(pct>=target if lower else pct<=target)
            if total and target is not None else None}


def verify_cohort(folder, split, predictions):
    """The eligible set and predictions must still match the original sealed jobs."""
    from verify_cycles import validate_predictions
    from review_state import digest
    frozen=read(folder/'frozen.json')
    eligible,excluded=split['eligible_ids'],split['excluded_ids']
    if (not eligible or len(set(excluded))!=len(excluded) or set(eligible)&set(excluded)
            or set(frozen['cases'])!=set(eligible) or len(eligible)!=len(set(eligible))
            or (frozen.get('split')!=digest(split) if 'split' in frozen else bool(excluded))
            or frozen.get('prior_digest')):
        raise ValueError('计分清单与首次封存的验收分组不一致')
    if validate_predictions(folder,frozen['cases'])!=predictions:
        raise ValueError('计分使用的预测与封存记录不符')


def verified_repairs(folder, predictions, *, trace=None):
    """Follow verify_cycles outputs. No credit for claims without a changed, rechecked draft."""
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
    from review_state import digest
    from verify_cycles import validate_predictions
    from dual import Store
    previous=predictions
    verified={}
    changed={}
    source=folder
    for cycle in range(1,4):
        target=folder/f'recheck-{cycle}'
        if not (target/'predictions.json').exists():
            break
        frozen=read(source/'frozen.json')
        after=read(target/'frozen.json')
        if (not after.get('prior_digest') or any(frozen.get(k)!=after.get(k)
              for k in ('implementation','author','reviewer','tool_contract'))):
            raise ValueError('复检实现、模型或工具声明与修订来源不符')
        edits=read(source/'repairs.json')
        if validate_predictions(source,frozen['cases'])!=previous:
            raise ValueError('检测记录与封存预测不一致')
        current=validate_predictions(target,after['cases'])
        store=Store(source/'isolated','holdout')
        prior={}
        if set(current)!=set(edits) or set(current)!=set(after['cases']):
            raise ValueError('复检题号与修订记录不一致')
        for k,doc in edits.items():
            if (previous[k]['status']!='repair' or digest(doc)!=after['cases'][k]
                    or doc!=read(source/'auto-revised'/(k+'.json'))
                    or digest(doc)==frozen['cases'][k]):
                raise ValueError('缺少有效的自动修订轨迹')
            state=store.get(previous[k]['job'])
            if (state['purpose']!='holdout' or state['status']!='pending' or state['doc']!=doc
                    or not state.get('revisions')):
                raise ValueError('未找到自动修订和复检对应的原始任务')
            revision=state['revisions'][-1]
            if digest(revision['prior'])!=frozen['cases'][k]:
                raise ValueError('自动修订基稿与冻结题稿不同')
            prior[k]=revision
            changed.setdefault(k,set()).update(c['key'] for c in revision['changes'] if c['before']!=c['after'])
            if trace is not None:
                trace.append((cycle,k,revision,current[k]))
            if current[k]['status']=='passed' and not current[k]['issues']:
                verified[k]=changed[k]
        if digest(prior)!=after['prior_digest']:
            raise ValueError('复检前的修订记录摘要不一致')
        previous=current
        source=target
    return verified


def evaluate(key,eligible,predictions,links,fixes=None,*,verified=None):
    """A link uses indices into the pre-existing human key and the frozen issue list.
    Each finding can explain at most one annotated defect. Unmatched issues stay false alarms.
    """
    byid={r['id']:r for r in key}
    if (len(byid)!=len(key) or len(eligible)!=len(set(eligible)) or
            not eligible or set(eligible)!=set(predictions) or not set(eligible)<=set(byid)):
        raise ValueError('题号重复、漏检执行或验收清单不匹配')
    matches={}
    for r in links:
        k=r['id']
        if k not in eligible:
            raise ValueError('包含未参与本次验收的标注')
        gi,pi=r['label'],r['finding']
        if not all(type(n)==int and n>=0 for n in (gi,pi)) or not str(r.get('basis','')).strip():
            raise ValueError('需要预期缺陷、实际命中与对应依据')
        ref=byid[k]['issues'][gi]
        found=predictions[k]['issues'][pi]
        if ref['turn']!=found['key'] and not r.get('dependency'):
            raise ValueError('位置不符，关联来源需要核对依赖')
        if (k,gi) in matches or (k,pi) in matches.values():
            raise ValueError('不能重复计入同一个告警或缺陷')
        matches[k,gi]=(k,pi)
    valid=set()
    all_labels=set()
    critical=set()
    fixable=set()
    arms=set()
    for k in eligible:
        item=byid[k]
        if not item['issues']:
            valid.add(k)
        for j,q in enumerate(item['issues']):
            if q['severity'] not in ('P0','P1'):
                raise ValueError('标注包含未定义的问题级别')
            all_labels.add((k,j))
            if q['severity']=='P0':
                critical.add((k,j))
            if q.get('fixable') is True:
                fixable.add((k,j))
        arms.update((k,x) for x in range(len(predictions[k]['issues'])))
    false=[k for k in valid if predictions[k]['issues'] or predictions[k]['status']!='passed']
    result={'samples':len(eligible),'families':len({byid[k]['family'] for k in eligible}),
            'p0':count(len(critical & matches.keys()),len(critical),.98),
            'overall':count(len(matches),len(all_labels),.95),
            'false_alarm':count(len(false),len(valid),.05,False),
            'human':sum(predictions[k]['status'] in ('waiting','isolated') for k in eligible),
            'unmatched_findings':len(arms-set(matches.values()))}
    if fixes is not None:
        repaired=set()
        reviewed=set()
        for item in fixes:
            which=(item['id'],item['label'])
            if (type(which[1]) is not int or which not in fixable or which in reviewed
                    or not isinstance(item.get('basis'),str) or not item['basis'].strip()):
                raise ValueError('修正验收与事先固定的可修复范围不符')
            reviewed.add(which)
            if all(item.get(k) is True for k in ['changed','correct','rechecked','no_new','automatic']):
                match=matches.get(which)
                if (not match or predictions[which[0]]['status']!='repair'
                        or predictions[match[0]]['issues'][match[1]].get('decision')!='repair'
                        or not (verified or {}).get(which[0])):
                    raise ValueError('自动修复缺少对应命中、自动修订或通过复检的证据')
                target=predictions[match[0]]['issues'][match[1]]['key']
                if not {target,target.split('/')[0]} & verified[which[0]]:
                    raise ValueError('自动修复缺少对应命中、自动修订或通过复检的证据')
                repaired.add(which)
        result['repair']=count(len(repaired),len(fixable),.90)
    else:
        result['repair']={'total':len(fixable),'passed':None}
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ('key','split','predictions','links','out'):
        cli.add_argument('--'+k,required=True,type=Path)
    cli.add_argument('--fixes',type=Path)
    a=cli.parse_args()
    split=read(a.split)
    if set(split['eligible_ids']) & set(split['excluded_ids']):
        cli.error('题族排除表有交叉')
    predictions=read(a.predictions)
    verify_cohort(a.predictions.parent,split,predictions)
    result=evaluate(read(a.key),split['eligible_ids'],predictions,read(a.links),
                    read(a.fixes) if a.fixes else None,
                    verified=verified_repairs(a.predictions.parent,predictions) if a.fixes else None)
    result['sha256']={k:sha(path) for k,path in vars(a).items() if k!='out' and path}
    a.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
