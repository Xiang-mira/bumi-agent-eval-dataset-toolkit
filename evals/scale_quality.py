"""Scale, resume and delivery checks with scripted protocol responses, no live scoring."""
from copy import deepcopy
from pathlib import Path
import json
import argparse
import sys

from test_dual import ROOT,Fixture
from dual import Store,job,Engine,Unavailable,adjudicate,deliver,flatten,read_json
from dataset_io import REV,save,read_grid,make_grid,public_row
from review_state import digest
from lessons import diagnose


class LargeFixture(Fixture):
    def call(self,role,prompt,data):
        self.dispute=role=='review' and any(x['key']=='Session-001/T01' for x in data)
        if self.dispute:
            self.dispute=not any(x.get('ruling') for x in data)
        result,receipt=super().call(role,prompt,data)
        if self.dispute:
            for r in result['items'][1:]:
                r['issues']=[]
            receipt['output']=digest(result)
        return result,receipt


def batch(count):
    d=read_json(ROOT/'assets/example.json')
    d.pop('short_term_window', None)
    d['batch'].pop('quotas')
    d['batch'].update(turns=count,sessions=count,memory=False,protect=['Session-002'])
    template=d['cases'][0]
    d['cases']=[]
    for j in range(1,count+1):
        c=deepcopy(template)
        c['sample_id']=f'Session-{j:03d}'
        t=c['turns'][0]
        t['text']=f'图书馆分馆{j}的借阅证最多同时借{j+3}本，已借三本，我还能借几本？只说数量，别再查了。'
        t['reply']=f'还能借{j}本。'
        t['points']['reply'][0]['yes']=f'只说明剩余额度为{j}本。'
        t['review']=f'上限扣除三本后为{j}本，允许等义说法。'
        d['cases'].append(c)
    return d


def execute(root,count,repo):
    d=batch(count)
    issues=diagnose(d)
    if issues:raise ValueError(str(issues[:2]))
    store=Store(root,'test-scale')
    fixture=LargeFixture()
    fixture.crash='review'
    engine=Engine(store,fixture)
    s=job(store,'合成规模检查',fixture,d,limit=25)
    k=s['id']
    try:engine.run(k)
    except Unavailable:pass
    assert store.get(k)['status']=='paused'
    receipts=len(store.receipts(k))
    assert receipts==2*((count+24)//25)
    engine=Engine(Store(root,'test-scale'),fixture)
    s=engine.run(k)
    assert s['status']=='waiting' and len(s['issues'])==1
    bad=deepcopy(d)
    bad['cases'][1]['turns'][0]['reply']='非法修改'
    try:engine.apply(s,bad,['Session-002/T01'])
    except ValueError:pass
    else:raise AssertionError('保护范围')
    try:deliver(store,k,root/'blocked',repo)
    except ValueError:pass
    else:raise AssertionError('未裁决不可放行')
    assert not (root/'blocked').exists()
    adjudicate(store,k,s['version'],'Session-001/T01','supply','本题只有当次查询，无长期偏好授权。')
    s=engine.run(k)
    assert s['status']=='passed'
    output=root/'delivery'
    deliver(store,k,output,repo)
    full=output/'正式交付'
    meta=read_json(full/'manifest.json')
    assert meta['rows']==meta['sessions']==count
    grid=read_grid(full/'dataset.xlsx')
    assert [public_row(r) for _,r in grid]==[public_row(r) for _,r in make_grid(d)]
    ids=[c['sample_id'] for p in (full/'platform').glob('*.json') for c in read_json(p)['cases']]
    assert len(ids)==len(set(ids))==count
    assert set(ids)=={c['sample_id'] for c in d['cases']}
    assert len(s['review'])==len(s['seals'])==count
    result={'workflow':'isolated scripted responses, actual offline import check',
            'rows':len(grid),'cases':len(ids),'seals':len(s['seals']),'reviews':len(s['review']),
            'interrupted_after':receipts,'receipts':len(store.receipts(k)),'audit_events':len(store.history(k)),
            'protection':'blocked','pending_export':'blocked','platform_packages':len(meta['packages'])}
    save(root/'scale.json',result)
    print(result)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--count',type=int,default=1000)
    p.add_argument('--repo',type=Path,default=Path.home()/'.codex'/('bumi-platform-'+REV[:7]))
    opts=p.parse_args()
    execute(opts.out,opts.count,opts.repo)
