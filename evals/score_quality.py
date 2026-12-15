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
            'threshold':target,'passed':(pct>=target if lower else pct<=target) if total else None}


def evaluate(key,eligible,predictions,links,fixes=None):
    """A link uses indices into the pre-existing human key and the frozen issue list.
    Each finding can explain at most one annotated defect. Unmatched issues stay false alarms.
    """
    byid={r['id']:r for r in key}
    if (len(byid)!=len(key) or len(eligible)!=len(set(eligible)) or
            not set(eligible)<=set(predictions) or not set(eligible)<=set(byid)):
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
            'false_alarm':count(len(false),len(valid),.03,False),
            'human':sum(predictions[k]['status'] in ('waiting','isolated') for k in eligible),
            'unmatched_findings':len(arms-set(matches.values()))}
    if fixes is not None:
        repaired=set()
        for item in fixes:
            which=(item['id'],item['label'])
            if which not in fixable or which in repaired or not item.get('basis'):
                raise ValueError('修正验收与事先固定的可修复范围不符')
            if all(item.get(k) is True for k in ['changed','correct','rechecked','no_new','automatic']):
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
    result=evaluate(read(a.key),split['eligible_ids'],read(a.predictions),read(a.links),
                    read(a.fixes) if a.fixes else None)
    result['sha256']={k:sha(path) for k,path in vars(a).items() if k!='out' and path}
    a.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
