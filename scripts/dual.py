"""Durable two-model authoring and adversarial review. No actual Agent execution."""
import argparse
from collections import defaultdict
import hashlib
import os
import threading
from fast_checks import canonical_draft, check_plan, run_groups, local_label_fix
from copy import deepcopy
import json
from pathlib import Path
import sys
from uuid import uuid4

import assurance
import production
import contracts
import qa_contract as qa
import batch_plan
import sqlite3
import bumi
import evidence
import lessons
import semantic_memory
import repair_policy
import review_queue
from dataset_io import make_grid, read_json, save, workbook, PARENT
from inspector_work import impact_guard
from native_session import Native, Unavailable, verify
from quality_store import Store
from review_state import (reason_valid, digest, flatten, location, blockers, affected,
                          expire_reviews, mark_followups, signature)

ROOT=Path(__file__).resolve().parents[1]
CREATE="""你是出题模型 A。先确定能力和必要证据，再按用户需求生成布米 Agent 能力评测题。严格模仿提供的 JSON 契约，不要额外字段。以完整会话为单位。场景采用 task 对应的二级任务。每轮给实质 review，包括一个合法替代和一个反例。按本轮关键能力定档，允许只评回复质量。回复必须自然可说，不写判题说明。正负条款成对，completion 的 ID 对应实际条款。不得照搬例题，不引入不必要的调用。纯意图题无工具要求时不写 tool_policy 和 tools 判据。示范中的 batch 配额或授权不自动继承。"""
REPAIR="""你是出题模型 A，按反馈只修订受影响的轮次，保持用户意图、原题ID、考点、上下文依赖和定档依据。只返回 {"edits":[{"key":"完整题号","changes":{"需要替换的轮级字段":"完整新值","review":"具体更新的复核说明和合法替代"}}]}。字段只列有改动的顶层键，数组或对象要完整替换，不能省略同级已有内容。必要时可对当前会话额外给 case_changes，仅允许 completion、completion_review。不得删题、降低考点要求、改用户原话迁就错误或添加虚假依据。DIFF-03 的已有各维度依据一致且有效时，只纠正误填的难度标签，允许向上或向下恢复原定档位。修订后必须补充新的具体 review。引用仅允许平台已有字段。工具请求只支持 name、arguments、result、optional、condition、max_calls、stable_arguments、readback_after。predicate.source 只支持 turn、tool、path、call、before。$tool_state 只支持 turn、where、field、origin、fallback_where。禁止自造 binding、select、result_binding 等字段。只改已证实的缺陷，不推测产品支持分页聚合。如有 proposed 字段，先核对其是否符合真实目标与依据。数学与分支明确时优先只替换必要字段，禁止编造额外功能或改写本来合法的分支。只在题面、授权、明确评分契约有依据时扩充判据。不要擅自改变难度和已正确的依据。context 中的原始题号、前文、身份授权与目标只作为核对材料，不能据此改变其他题或扩大授权。reply 应直接对用户说话，不能夹带阅卷指令。记忆从实际来源还原，不得自行补长期授权。auto_tools_N 为第 N 轮工具策略检查，可以写入 required_checks，禁止调用时也可以作为检查；不要与工具评分分组混淆。无法表达则返回空 edits。"""
BLOCKED={'preview','author_rejected','waiting','isolated','read_only','passed'}


def chunks(data,n):
    for start in range(0,len(data),n):
        yield data[start:start+n]


def author_workers(provider):
    value=os.environ.get('BUMI_AUTHOR_WORKERS','3')
    return int(value) if type(provider) is Native and value in ('1','2','3') else 1


def job(store,name,provider,doc=None,request='',mode='revise',columns=None,visible=None,
        purpose='production',limit=10,turns=None,parts=None,quotas=None,tool_contract=None,sheet_issues=None):
    if purpose not in ('production','development','holdout','demo') or mode not in ('create','revise','audit'):
        raise ValueError('任务用途或模式无效')
    if mode=='audit' and columns:
        raise ValueError('只读核验不可请求改列')
    if columns and set(columns)-set('ABCDEFGHIJKLMNOP'):
        raise ValueError('请按主表列字母指定修改范围')
    if type(limit)!=int or not 1<=limit<=32:
        raise ValueError('每次模型请求限 1 到 32 轮')
    if doc is None and (not isinstance(request,str) or not request.strip() or mode!='create'):
        raise ValueError('缺少题稿或出题需求')
    if mode=='create' and doc is not None:
        raise ValueError('已有题库请使用 revise 或 audit，不能通过 create 绕过原题保护')
    if mode=='create' and doc is None and (type(turns)!=int or turns<1):
        raise ValueError('新建请指定正整数目标轮数')
    if (parts is not None or quotas is not None) and mode!='create':
        raise ValueError('增补和修订须沿用已核准的配额')
    if parts is not None:
        batch_plan.plan(turns,limit,parts)
    if mode == 'create':
        check_plan(parts, turns, quotas)
    if doc is not None:
        if 'quality_pending' in doc:
            raise ValueError('未通过的工作副本须先在原生任务内解决')
        if visible and not set(visible)<=set(flatten(doc)):
            raise ValueError('可见事实包含不存在的题号')
        make_grid(doc)
        if len(flatten(doc))!=sum(len(c['turns']) for c in doc['cases']):
            raise ValueError('原始编号不唯一，请先核对题稿')
    if sheet_issues is not None and mode!='audit':
        raise ValueError('Excel 直接导入仅支持只读审校')
    custom=qa.profile(tool_contract)
    if custom and doc and doc['batch'].get('revision') not in (qa.REV,qa.REV[:7]):
        raise ValueError('题稿版本和工具契约版本无法对齐')
    frozen=dict(tool_contract=custom,sheet_issues=sheet_issues,provider='custom' if getattr(provider,'external',False) else 'native',
                rules=store.rules() if purpose=='production' else [],tips=store.tips() if purpose=='production' else [],
                author=provider.author,reviewer=provider.reviewer,
                author_workers=author_workers(provider),protocol=protocol())
    state=dict(id=uuid4().hex,name=name,status='pending',mode=mode,source=deepcopy(doc),doc=doc,
        request=request,parts=parts,quotas=quotas,columns=columns,visible=visible or {},purpose=purpose,limit=limit,
        target=turns if turns is not None else (len(flatten(doc)) if doc else None),
        frozen=frozen,cycle=0,issues=[],seals={},review={},plans={},decisions={},rounds={},
        changed=[],revisions=[],seen=[],attempt=0,briefs={},blueprints=[])
    return store.save(state,'建立批次',dict(frozen=digest(frozen)))


def protocol():
    resources=['assets/tool-parameters.json','assets/example.json','assets/reminder-draft.json',
               'references/tools.md','references/scoring.md']
    # Include the importer, inspector and report generator as well as the core engine.
    resources.extend(sorted('scripts/'+p.name for p in (ROOT/'scripts').iterdir()
                            if p.is_file() and p.suffix in ('.py','.mjs')))
    return digest({k:hashlib.sha256((ROOT/k).read_bytes().replace(b'\r\n',b'\n')).hexdigest() for k in resources})


class Engine:
    def __init__(self,store,provider):
        self.store=store
        self.provider=provider
        self.receipt_lock=threading.Lock()
        self.workers=1
        if type(provider) is Native and os.environ.get('BUMI_REVIEW_WORKERS', '3') in ('2','3'):
            self.workers=int(os.environ.get('BUMI_REVIEW_WORKERS','3'))

    def invoke(self,s,role,prompt,data,validate,*,trace=None):
        author=s['frozen']['author']
        reviewer=s['frozen']['reviewer']
        if (s['frozen'].get('provider','native')=='custom') != bool(getattr(self.provider,'external',False)):
            raise Unavailable('原生与自定义服务不可互换')
        if (self.provider.author,self.provider.reviewer)!=(author,reviewer):
            raise Unavailable('当前模型配置与批次冻结版本不符')
        request=dict(role=role,instructions=prompt,data=data)
        key=digest([s['id'],s['cycle'],s.get('sample_probe',False),s['frozen'],request])
        cache=self.store.recall(s['id'],key)
        if not cache and key in s.get('receipt_hashes',{}):
            raise Unavailable('已保存的请求缺少原始回执，暂停以免重复调用')
        result,receipt=cache or self.provider.call(role,prompt,data)
        model=author if role in ('author','repair') else reviewer
        if getattr(self.provider,'external',False):
            self.provider.verify(receipt,request,model)
        else:
            verify(receipt,request,model)
        if receipt.get('output')!=digest(result):
            raise Unavailable('输出与原生回执不符')
        if receipt.get('role')!=role:
            raise Unavailable('回执角色与本次请求不一致')
        parsed=validate(result)
        with self.receipt_lock:
            ledger=s.setdefault('receipt_hashes',{})
            stamp=digest(receipt)
            if key in ledger and ledger[key]!=stamp:
                raise Unavailable('本次回执与已保存的版本不一致')
            if not cache:
                if receipt['thread'] in {r['thread'] for r in self.store.receipts(s['id'])}:
                    raise Unavailable('禁止重用会话')
                self.store.remember(s['id'],key,result,receipt)
            ledger[key]=stamp
        if trace is not None:
            trace.update(call=key,receipt=digest(receipt))
        return parsed

    def items(self,s,role,prompt,data,parse,*,keys=None):
        scope=[s['id'],s['cycle'],digest(data)]
        rows=contracts.bind(data,scope,role)
        def validate(obj):
            ordered=contracts.order(rows,obj['items'])
            result=parse({'items':ordered},len(rows))
            if role=='blind':
                for r,a in zip(rows,result,strict=True):
                    qa.targets(r,a)
            if role=='review':
                for r,a in zip(rows,result,strict=True):
                    contracts.alignment(r,a)
            return result
        trace={} if s.get('sample_probe') and keys is not None else None
        answers=self.invoke(s,role,prompt+contracts.BIND,rows,validate,trace=trace)
        if trace is not None:
            with self.receipt_lock:
                proofs=s.setdefault('probe_proofs',{}).setdefault(role,{})
                for k,row,answer in zip(keys,data,answers,strict=True):
                    proofs[k]=dict(trace,input=digest(row),output=digest(answer),ref=answer['ref'])
        return answers

    def reuse_probe(self,s,role,rows):
        """Reuse only verified, unchanged items within the initial creation cycle."""
        if (s['mode']!='create' or s['cycle'] or s.get('sample_probe') or
                s.get('revisions') or s.get('decisions') or s.get('flags')):
            return {}
        proofs=s.get('probe_proofs',{}).get(role,{})
        if not proofs:
            return {}
        blocked={i['key'] for i in s.get('first_check',{}).get('issues',[])}
        reused={}
        calls={}
        for k,proof in proofs.items():
            if k not in rows or proof['input']!=digest(rows[k]):
                continue
            if role=='review' and (k in blocked or '' in blocked):
                continue
            call=proof['call']
            if call not in calls:
                cached=self.store.recall(s['id'],call)
                if cached is None:
                    continue
                raw,receipt=cached
                if receipt.get('role')!=role or receipt.get('model')!=s['frozen']['reviewer']:
                    raise Unavailable('首组质检角色或型号不一致')
                calls[call]=(digest(receipt),{a['ref']:a for a in raw['items']})
            stamp,results=calls[call]
            item=results.get(proof['ref'])
            if stamp!=proof['receipt'] or digest(item)!=proof['output']:
                raise Unavailable('首组质检回执或逐题结论已变化')
            reused[k]=item
        return reused

    def checkpoint(self,s,label,detail):
        if not s.get('sample_probe'):
            self.store.save(s,label,detail)

    def progress(self,s,label,done,total):
        if not s.get('sample_probe'):
            self.store.progress(s['id'],label,done,total)

    def submit_group(self,s,plan,index,context,previous,examples):
        # Workers persist only validated receipts. The main thread commits in plan order.
        part=plan[index-1]
        volume=part['turns']
        brief=contracts.brief(s,part,index)
        requested=contracts.scope(part.get('request','')) or contracts.scope(s['request'])
        selected=contracts.select_tips(s['frozen']['tips'],requested,part.get('request') or s['request'])
        slots=contracts.bind([dict(slot=n+1) for n in range(volume)],
                             [s['id'],s['cycle'],digest(brief)],'author')
        instructions=dict(request=s['request'],part=part,group=index,groups=len(plan),turns=volume,
             slots=slots,quotas=s.get('quotas'),
             environment=context,previous=previous,
             examples=examples,tasks=PARENT,tips=selected,tools=evidence.tool_contract(),deployment=s['frozen'].get('tool_contract'),baseline=qa.FACTS)
        instructions.update(production.guide())
        raw=self.invoke(s,'author',CREATE+production.AUTHOR+contracts.JOINT,instructions,lambda obj:obj)
        return instructions,raw

    def create(self,s):
        examples=[read_json(ROOT/'assets'/name) for name in ('example.json','reminder-draft.json')]
        if not any(k in s['request'] for k in ('提醒','改期')):
            examples=examples[:1]
        from check_dependencies import REV
        plan=batch_plan.plan(s['target'],s['limit'],s.get('parts'))
        parts=[]
        saved=s.setdefault('draft_groups',[])
        designs=[]
        briefs=[]
        wave_results={}
        for index,part in enumerate(plan,1):
            self.progress(s,'分组出题',index-1,len(plan))
            volume=part['turns']
            context={k:v for k,v in parts[0]['batch'].items() if k not in (
                'sessions','turns','quotas','purpose','execution','notes')} if parts else {}
            brief=contracts.brief(s,part,index)
            planned=s['blueprints']
            if index <= len(planned) and planned[index-1]['brief'] != brief:
                raise ValueError('分组目标与已冻结的原始任务不一致')
            if index <= len(saved):
                frozen = planned[index-1]
                designs.extend(frozen['plan'])
                briefs.extend([brief]*volume)
                parts.append(saved[index-1])
                if index==1 and len(plan)>1 and 'first_check' not in s:
                    self.probe_first(s,parts[0],frozen)
                continue
            if index not in wave_results:
                # Keep the same input prefix if recovery starts partway through a wave.
                width=s['frozen']['author_workers']
                start=1 if index==1 else 2+((index-2)//width)*width
                stop=2 if index==1 else min(start+width,len(plan)+1)
                previous=[t['text'] for x in parts[:start-1][-2:] for t in flatten(x).values()][-16:]
                def submit(number):
                    return self.submit_group(s,plan,number,context,previous,examples)
                wave_results.update(run_groups(list(range(index,stop)),submit,width))
            instructions,first_result=wave_results.pop(index)
            slots=instructions['slots']
            # Reconstruct identical requests on resume, including rejected responses.
            # invoke verifies and reuses each saved raw receipt before any normalization.
            rejected=s.setdefault('author_returns',[])
            blueprint=None
            for attempt in range(3):
                joint=blueprint is None
                prompt=CREATE+production.AUTHOR+(contracts.JOINT if joint else contracts.DRAFT_ONLY)
                raw=(first_result if attempt==0 else
                     self.invoke(s,'author',prompt,instructions,lambda obj:obj))
                failures=[]
                if joint:
                    try:
                        quotas=s.get('quotas') if len(plan)==1 and s.get('quotas') else part.get('quotas')
                        blueprint=contracts.validate_design(slots,raw,brief,quotas)
                    except (ValueError,TypeError,AttributeError) as exc:
                        failures.append('考点设计未通过，请重新提交本组设计和题稿。'+str(exc))
                    else:
                        frozen=dict(brief=deepcopy(brief),plan=deepcopy(blueprint),receipt=digest(raw))
                        if len(planned)<index:
                            planned.append(frozen)
                            self.store.save(s,'联合交稿后锁定能力与证据',
                                            dict(group=index,contract=digest(frozen)))
                        elif planned[index-1]!=frozen:
                            raise ValueError('已锁定设计与原始回执不一致')
                elif not isinstance(raw,dict) or 'blueprint' in raw:
                    failures.append('设计已锁定，返修只提交 draft。')
                output=deepcopy(raw.get('draft')) if isinstance(raw,dict) else None
                if isinstance(output,dict) and isinstance(output.get('batch'),dict):
                    cfg=output['batch']
                    cfg.setdefault('schema',context.get('schema','v3'))
                    cfg.setdefault('revision',context.get('revision',REV[:7]))
                    if part.get('quotas'):
                        cfg['quotas']=part['quotas']
                    if len(plan)==1 and s.get('quotas'):
                        cfg['quotas']=s['quotas']
                before=digest(output)
                output,normalized=canonical_draft(output)
                if not failures:
                    failures=production.feedback(output,blueprint,s['frozen'].get('tool_contract'))
                if parts and not failures:
                    try:
                        batch_plan.merge([parts[0],output])
                    except ValueError as exc:
                        failures.append('请对照首组 environment 核对共享配置。'+str(exc))
                if normalized:
                    record=dict(group=index,attempt=attempt+1,changes=normalized,
                                before=before,after=digest(output))
                    if record not in s.setdefault('normalizations',[]):
                        s['normalizations'].append(record)
                        self.store.save(s,'按主表顺序整理首稿结构',record)
                if not failures:
                    break
                # Compare drafts without the first response's design envelope.
                note=dict(group=index,attempt=attempt+1,errors=failures,draft_hash=digest(raw),
                          repeat_hash=digest(output if blueprint is not None and output is not None else raw))
                if note not in rejected:
                    rejected.append(note)
                    self.store.save(s,'首稿退回出题角色',note)
                if attempt==2 or any(r['group']==index and r['attempt']<attempt+1 and
                                     r['repeat_hash']==note['repeat_hash'] for r in rejected):
                    s.update(status='author_rejected',error='首稿未通过，已停止重复出题。'+failures[0])
                    self.store.save(s,'停止无效出题，未进入盲审',note)
                    return
                instructions=dict(instructions,rejection=note,previous_draft=output)
                if blueprint is not None:
                    instructions.pop('slots',None)
                    instructions['blueprint']=blueprint
            designs.extend(blueprint)
            briefs.extend([brief]*volume)
            parts.append(output)
            saved.append(output)
            self.store.save(s,'分组原稿已保存',dict(group=index,turns=volume,content=signature(output)))
            if index==1 and len(plan)>1:
                self.probe_first(s,output,frozen)
        self.progress(s,'核对合并后的题号与依赖',len(parts),len(plan))
        try:
            d=batch_plan.merge(parts,s.get('quotas')) if len(parts)>1 else parts[0]
        except ValueError as exc:
            s.update(status='author_rejected',error='无法合并全部分组。'+str(exc))
            self.store.save(s,'分组前提冲突，保留各组原稿',dict(reason=str(exc)))
            return
        if s.get('quotas'):
            d['batch']['quotas']=s['quotas']
        if len(parts)>1:
            failures=production.feedback(d,designs,s['frozen'].get('tool_contract'))
            if failures:
                s.update(status='author_rejected',error='合并后未通过。'+failures[0])
                self.store.save(s,'分组整体条件不一致',dict(errors=failures))
                return
        s.pop('draft_groups',None)
        s.update(source=deepcopy(d),doc=d,
                 plans=dict(zip(flatten(d),designs,strict=True)),briefs=dict(zip(flatten(d),briefs,strict=True)))
        self.store.save(s,'出题完成',dict(content=signature(d)))

    def probe_first(self,s,output,frozen):
        """Diagnose the first group without making it a second deliverable or applying edits."""
        self.progress(s,'首组独立质检',0,1)
        first=deepcopy(s)
        keys=flatten(output)
        first.update(doc=deepcopy(output),source=output,target=len(keys),sample_probe=True,
                     blueprints=[deepcopy(frozen)],briefs=dict.fromkeys(keys,frozen['brief']),
                     visible={k:v for k,v in (s.get('visible') or {}).items() if k in keys})
        self.inspect(first)
        s['receipt_hashes']=first['receipt_hashes']
        s['probe_proofs']=first.get('probe_proofs',{})
        s['first_check']=dict(turns=len(keys),issues=first['issues'],source=signature(output))
        self.store.save(s,'首组检查完成，局部问题留待整批确认',s['first_check'])

    def inspect(self,s):
        d=s['doc']
        details=evidence.bundles(d,s['frozen'].get('tool_contract'))
        limit=s['limit']
        keys=list(details)
        position={k:n for n,k in enumerate(keys)}
        if len(keys)!=s['target']:
            raise ValueError('实际数量与目标数量不一致')
        plans={}
        if s['mode']=='create':
            frozen=[entry for group in s['blueprints'] for entry in group['plan']]
            plans=dict(zip(keys,frozen,strict=True))
            original=[group['brief'] for group in s['blueprints'] for _ in group['plan']]
            if s['briefs']!=dict(zip(keys,original,strict=True)) or any(b['request']!=s['request'] for b in original):
                raise ValueError('原始要求或分组映射在生成后改变')
        elif s['mode']!='audit' and s['purpose']!='holdout':
            for group in chunks(keys,limit):
                data=[dict(key=k,request=s['request'],**details[k]) for k in group]
                ordered=self.items(s,'author',evidence.DESIGN,data,
                        lambda obj,n:evidence.validate_items(obj,n,evidence.LABELS))
                plans.update(zip(group,ordered,strict=True))
        s['plans']=plans
        if s.get('visible') and not set(s['visible'])<=set(keys):
            raise ValueError('存在无法对应当前题号的可见事实')
        self.checkpoint(s,'能力与证据映射' if plans else '准备盲审',dict(turns=len(keys)))
        batches=list(evidence.blind_groups(d,s['visible'],limit))
        views={k:v for group in batches for k,v in group}
        prior=self.reuse_probe(s,'blind',views)
        seals={k:dict(value=item,input=digest(views[k]),seal=digest([views[k],item]))
               for k,item in prior.items()}
        def blind(group):
            batch=[v for k,v in group]
            return self.items(s,'blind',evidence.BLIND,batch,
                lambda r,n:evidence.validate_items(r,n,['expect','alternative','unknown']),
                keys=[k for k,v in group])
        self.progress(s,'独立盲审',len(seals),len(keys))
        if prior:
            batches=list(evidence.blind_groups(d,s['visible'],limit,skip=set(prior)))
        for group,output in run_groups(batches,blind,self.workers):
            for (k,v),item in zip(group,output):
                views[k]=v
                seals[k]=dict(value=item,input=digest(v),seal=digest([v,item]))
            self.progress(s,'独立盲审',len(seals),len(keys))
        if set(seals)!=set(keys):
            raise Unavailable('盲审回执没有覆盖所有轮次')
        s['seals']=seals
        self.checkpoint(s,'盲审封存',dict(hash=digest(seals),reused=len(prior)))
        static=s['frozen'].get('sheet_issues')
        if static is None:
            static=lessons.diagnose(d)
            production.extra_checks(d,s['frozen'].get('tool_contract'),static)
        facts=defaultdict(list)
        for issue in blockers(static):
            facts[location(issue)].append(issue)
        outstanding=s.get('unresolved',[]) if s['cycle'] else s.get('first_check',{}).get('issues',[])
        for issue in outstanding:
            if issue['key'] and not any(x['id']==issue['id'] for x in facts[issue['key']]):
                facts[issue['key']].append(dict(issue,origin='先前待核对问题'))
        probes={}
        for k,x in details.items():
            t=x['turn']
            probes[k]=assurance.probes(t,int(k.rsplit('T',1)[1]))+list(assurance.contrast(t))
        def review_input(k):
            t=details[k]['turn']
            return dict(key=k,**qa.records(views[k],seals[k]['value'],details[k]),
                brief=s['briefs'].get(k) or ({'request':s['request']} if s['request'] else None),
                evidence_plan=plans.get(k),sources={q:details[q]['turn']['text'] for q in t.get('sources',[]) if q in position and position[q]<position[k]},
                risks=facts[k],probes=probes[k],ruling=s['decisions'].get(k),
                tips=contracts.select_tips(s['frozen']['tips'],{t['task']},t['text']))
        checks=self.reuse_probe(s,'review',{k:review_input(k) for k in prior})
        if not s.get('sample_probe'):
            s['reused']=dict(blind=len(prior),review=len(checks))
        def review_group(group):
            data=[review_input(k) for k in group]
            return self.items(s,'review',evidence.REVIEW+contracts.REVIEW,data,evidence.parse_review,keys=group)
        self.progress(s,'开卷核验',len(checks),len(keys))
        pending=[k for k in keys if k not in checks]
        for group,result in run_groups(list(chunks(pending,limit)),review_group,self.workers):
            checks.update(zip(group,result,strict=True))
            self.progress(s,'开卷核验',len(checks),len(keys))
        s.update(review={k:checks[k] for k in keys},probes=probes)
        self.resolve(s,static)

    def resolve(self,s,static):
        # Never restore an expired review. Only a fresh independent check of a
        # label-only correction can supply the missing note; first drafts stay blocked.
        renewed={}
        if s.get('revisions') and s['mode']!='audit' and not s.get('columns'):
            turns=flatten(s['doc'])
            by_turn=defaultdict(set)
            for finding in blockers(static):
                by_turn[location(finding)].add(finding['code'])
            pending={key for key,codes in by_turn.items() if codes=={'REVIEW-01'}}
            for diff in s['revisions'][-1]['changes']:
                k=diff['key']
                if k not in pending or k not in s['seals'] or k not in turns:
                    continue
                old,t=diff['before'],turns[k]
                if t!=diff['after'] or t.get('review') or not reason_valid(old.get('review')):
                    continue
                fields={f for f in set(t)|set(old) if t.get(f)!=old.get(f)}
                if fields!={'difficulty','review'}:
                    continue
                review=s['review'].get(k,{})
                if (any(q['category']!='advice' for q in review.get('issues',[])) or
                    not all(reason_valid(review.get(f)) for f in ('basis','fair','counterexample'))):
                    continue
                note='。'.join(review[f].rstrip('。') for f in ('basis','fair','counterexample'))+'。'
                t['review']=note
                renewed[k]=note
            if renewed:
                static=lessons.diagnose(s['doc'])
                production.extra_checks(s['doc'],s['frozen'].get('tool_contract'),static)

        d=s['doc']
        issues=[]
        turns=flatten(d)
        for i in blockers(static):
            key=location(i)
            review=s['review'].get(key,{})
            reason=review.get('reviews',{}).get(i['id'])
            # A correct answer alone cannot clear a speaker or format violation.
            constrained=i['code'] in {'LANG-02','LANG-04','OBS-01'} or (
                    i['code']=='LANG-03' and evidence.grader_instruction(turns.get(key,{})))
            ruling=s['decisions'].get(key,{})
            explained=constrained and ruling.get('action') in ('supply','author') and ruling.get('base')==digest(s['doc'])
            if ((not constrained or explained) and s['mode']!='audit' and i['level']=='review' and reason_valid(reason)
                    and not any(p.get('result')=='需复核' and p['code'] in ('MR01','MR02','MR04')
                                for p in s['probes'].get(key,[]))
                    and not any(q.get('category')!='advice' for q in review.get('issues',[]))):
                d['batch'].setdefault('resolutions',{})[i['id']]=reason
                continue
            issues.append(dict(key=key,code=i['code'],severity=assurance.severity(i),field=i['field'],
                   reason=i['reason'],fix=i['fix'],id=i['id'],example=i.get('actual',''),
                   impact=assurance.RISK.get(i['code'].split('-')[0],'影响交付完整性或判据可用性'),
                   decision='human' if not key or i['code'] in ('LANG-02','LANG-04') or
                            i['code'].startswith(('PROTECT-','CFG-','QUOTA-')) else 'repair'))
        for k,review in s['review'].items():
            for q in review['issues']:
                if any(p['key']==k and p['field']==q['field'] and p['reason']==q['reason'] for p in issues):
                    continue
                issues.append(dict(q,key=k,code='SEM-01',id=digest([k,q])[:24],impact=q['reason']))
        catalog=evidence.bundles(d,s['frozen'].get('tool_contract'))
        for k,review in s['review'].items():
            if k not in s['seals']:
                issues.append(qa.finding(k,'REQ-03','requirements','缺少盲审封存，无法核对要求。',
                                         '本轮没有独立要求清单','完成独立盲审并重新核验。','missing'))
                continue
            seal=s['seals'][k]
            initial=seal.get('value',seal)
            view=dict(user=turns[k]['text'],clauses=qa.clauses(turns[k]['text']))
            issues.extend(qa.gaps(k,view,initial,review,catalog[k]))
        recorded={(q['key'],q['code'],q['field']) for q in issues}
        for k,t in turns.items():
            checks=contracts.issues(k,t,s['review'].get(k,{}),s.get('briefs',{}).get(k) or s['request'],
                                    s['plans'].get(k,{}))
            issues.extend(q for q in checks if (q['key'],q['code'],q['field']) not in recorded)
        for k,relations in s.get('probes',{}).items():
            for p in relations:
                if p.get('result')!='需复核' or p['code'] not in ('MR01','MR02','MR04'):
                    continue
                known={'MR01':'TOOL-20','MR02':'TOOL-20','MR04':'BR-08'}[p['code']]
                if any(x['key']==k and x['code']==known for x in issues):
                    continue
                issues.append(dict(key=k,code=p['code'],id=digest([k,p])[:24],field='tool_policy',
                        severity='P1',decision='human',reason='成对条件变换后出现意外差异',
                        fix='核对该变化是否适用于本题，确认触发条件。',example=p['evidence'],impact=p['invariant']))
        from rulebook import check_rules
        issues+=check_rules(s['doc'],s['frozen']['rules'])
        if s['frozen'].get('sheet_issues') is not None:
            for q in issues:
                if q['code']=='DIFF-02':
                    q['contract_note']='仅按 Skill 定档规则提示。请对照题库自身评分准则，不能直接认定题目错误。'
        issues,s['advice']=qa.route(issues,s['review'],catalog,{v['id']:v['level'] for v in blockers(static)})
        issues=semantic_memory.merge_findings(issues)
        # An early finding stays open unless the full review explicitly answers it.
        outstanding=s.get('unresolved',[]) if s['cycle'] else s.get('first_check',{}).get('issues',[])
        for i in outstanding:
            answered=s['review'].get(i['key'],{}).get('reviews',{}).get(i['id'])
            if not reason_valid(answered) and not any(
                    (x['key'],x['code'],x['field'])==(i['key'],i['code'],i['field']) for x in issues):
                issues.append(dict(i,origin='先前待核对问题'))
        issues.extend(deepcopy(list(s.get('flags',{}).values())))
        # A semantic correction is not a style waiver. Do not silently repair facts the author cannot know.
        protected=set(d['batch'].get('protect',[]))
        for isolated in s.get('isolated',[]):
            if not any(i['key']==isolated for i in issues):
                issues.append(dict(key=isolated,code='C2-01',category='dispute',id=digest(['isolated',isolated])[:24],
                    reason='尚未解除人工隔离',example='',decision='human',severity='P1',field='本次裁决',
                    fix='补充依据并重新核对。',impact='未处理的人工隔离不得自动发放'))
        for i in issues:
            k=i['key']
            if s.get('decisions',{}).get(k,{}).get('action')=='author' and i['decision']=='repair':
                i['decision']='human'
            if (k in s.get('isolated',[]) or k in protected or k.split('/')[0] in protected or
                s['rounds'].get(k,0)>=3 or k in s.get('stalled',[])):
                i['decision']='human'
        s['issues']=issues
        s['static']=static
        if s['mode']=='audit':
            s['status']='read_only'
        elif not issues:
            if blockers(lessons.diagnose(d)):
                raise ValueError('复检后仍有未解决的结构问题')
            s['status']='passed'
        else:
            human={i['key'] for i in issues if i['decision']=='human'}
            eligible=set(i['key'] for i in issues)-human
            for comp in evidence.components(d):
                ids={c['sample_id'] for c in comp}
                if any(k.split('/')[0] in ids for k in human):
                    eligible={k for k in eligible if k.split('/')[0] not in ids}
            s['eligible']=sorted(eligible) if '' not in human else []
            s['status']='repair' if s['eligible'] else 'waiting'
        s['checkedVersion']=contracts.version(s)
        self.checkpoint(s,'全批复检' if s['cycle'] else '对抗质检',dict(issues=issues,review=digest(s['review']),renewed=renewed))

    def capture(self,s):
        if s['purpose']!='production' or not s['changed'] or s['mode']=='audit' or s.get('learned'):
            return
        tips=lessons.candidates(s['source'],s['doc'])
        semantic,deferred=semantic_memory.distill(s,tips)
        tips+=semantic
        s.pop('error',None)
        s['learned']=dict(tips=tips,rules=[],deferred=deferred)
        self.store.save(s,'保存已复检经验',s['learned'],record_tips=True)

    def repair(self,s):
        d=s['doc']
        keys=s['eligible']
        change=deepcopy(d)
        idx=flatten(change)
        cases={c['sample_id']:c for c in change['cases']}
        local=[]
        pending=[]
        for k in keys:
            risks=[i for i in s['issues'] if i['key']==k]
            proposal=local_label_fix(idx[k],risks)
            if (proposal and not s['decisions'].get(k) and not d['batch'].get('quotas')
                    and not s.get('columns') and not s.get('rounds',{}).get(k)):
                idx[k].update(proposal)
                local.append(k)
            else:
                pending.append(k)
        s['local_previews']=local
        for offset,group in enumerate(chunks(pending,s['limit'])):
            self.progress(s,'出题角色准备修订稿',len(local)+offset*s['limit'],len(keys))
            data=[dict(key=k,turn=idx[k],completion=cases[k.split('/')[0]].get('completion'),
                       risks=[i for i in s['issues'] if i['key']==k],ruling=s['decisions'].get(k)) for k in group]
            for item in data:
                k=item['key']
                item['brief']=s.get('briefs',{}).get(k) or s['request']
                item['evidence_plan']=s['plans'].get(k)
                item['contract']=qa.contract(d['batch'],cases[k.split('/')[0]],idx[k],s['frozen'].get('tool_contract'))
                item['coverage']=s['review'].get(k,{}).get('coverage',{})
                item['requirements']=s['seals'].get(k,{}).get('value',{}).get('requirements',{})
                item['context']=repair_policy.context(d,k,idx,cases[k.split('/')[0]],s.get('visible'))
                item['proposed']=repair_policy.suggestions(item['turn'],item['risks'])
            data=contracts.bind(data,[s['id'],s['cycle'],digest(data)],'repair')
            def validate(r):
                edits=contracts.order(data,r['edits'],partial=True)
                if not isinstance(edits,list) or len(set(x['key'] for x in edits))!=len(edits):
                    raise ValueError('修订结果必须按题号列出')
                for e in edits:
                    if (not any(x['key']==e['key'] and x['ref']==e['ref'] for x in data)
                            or not isinstance(e['changes'],dict)):
                        raise ValueError('返稿超出授权题号')
                return edits
            prompt=REPAIR+contracts.REPAIR+contracts.BIND
            if s['mode']=='create':
                prompt+=' 新建题若需大改，可在原意、授权和考点不变时重写题面。请直接给出可预览应用的完整改动，不只给建议。'
            if any(x['ruling'] and x['ruling']['action']=='regenerate' for x in data):
                prompt+=' 对指定重出的题可更改原话。按原考点、难度、需求和覆盖补题，保留题号并重新核验。'
            edits=self.invoke(s,'repair',prompt,data,validate)
            missing=set(group)-{edit['key'] for edit in edits}
            edits=edits+[dict(key=k,changes={}) for k in sorted(missing) if not s['decisions'].get(k)]
            for e in edits:
                k=e['key']
                original=idx[k]
                proposal=dict(original,**e['changes'])
                narrowed=repair_policy.bounded_change(original,proposal,[i for i in s['issues'] if i['key']==k])
                if narrowed.get('difficulty')!=proposal.get('difficulty') and (s['decisions'].get(k) or d['batch'].get('quotas')):
                    narrowed=original
                original.update(narrowed)
                meta=e.get('case_changes',{})
                if set(meta)-{'completion','completion_review'}:
                    raise ValueError('禁止改变用例目标')
                cases[k.split('/')[0]].update(meta)
        try:
            review_queue.prepare(self,s,change,keys)
        except (ValueError,KeyError,TypeError,IndexError) as exc:
            if self.store.get(s['id'])['version']!=s['version']:
                raise
            for issue in s['issues']:
                if issue['key'] in keys:
                    issue.update(decision='human',impact='修订未应用。'+str(exc)[:220])
            s.update(status='waiting',error='修订稿未通过，已保留原版。'+str(exc)[:250])
            self.store.save(s,'修订越界或保护冲突',dict(reason=str(exc)[:220]))


    def validate_patch(self,s,edited,keys,manual=False):
        from check_dependencies import TURN_FIELDS
        before=s['doc']
        if edited['batch']!=before['batch']:
            raise ValueError('修订不得更改批次条件')
        impact_guard(before,edited)
        old,new=flatten(before),flatten(edited)
        expire_reviews(before,edited)
        selected=set(keys)
        for key in selected:
            if set(new[key])-TURN_FIELDS or set(old[key])-set(new[key]):
                raise ValueError('请保留完整轮次，不能添加未定义字段或删除原有字段')
            problems=[x for x in s['issues'] if x['key']==key]
            if manual:
                problems.append(dict(code='DIFF-03',field='difficulty'))
            reference=old[key]
            if s['mode']=='create':
                reference=dict(reference,text=new[key].get('text'))
            batch_plan.classify(reference,new[key],problems)
        contract={'REF-07','TOOL-27','BR-11'}
        diagnostics=lessons.diagnose(edited)
        if any(i['code'] in contract and location(i) in selected for i in diagnostics):
            raise ValueError('修订稿出现不支持的工具或分支字段。保留上版，请核实契约。')
        if s['mode']=='revise':
            existing={(location(i),i['code'],i['field']) for i in lessons.diagnose(before)
                      if i['level'] in ('error','pending')}
            for i in diagnostics:
                if i['level'] in ('error','pending') and i['code']!='REVIEW-01' and (location(i),i['code'],i['field']) not in existing:
                    raise ValueError(i['code']+' '+i['reason'])
        if any(old[k]!=t and k not in selected for k,t in new.items()):
            raise ValueError('改动超出修订单范围')
        issues=[]
        bumi.changes_from(before,edited,issues,'revise',None,s['columns'])
        if any(i['code']=='PROTECT-01' for i in issues):
            raise ValueError('保护范围冲突，请通过裁决处理')
        if s['mode']=='create':
            failures=production.feedback(edited,[p for group in s['blueprints'] for p in group['plan']],
                                         s['frozen'].get('tool_contract'),recheck=True)
            if failures:
                raise ValueError(failures[0])

    def apply(self,s,edited,keys,manual=False):
        self.validate_patch(s,edited,keys,manual)
        before=s['doc']
        old,new=flatten(before),flatten(edited)
        changed,linked=mark_followups(before,edited)
        def content_stamp(doc,turns):
            return digest([{k:{f:v for f,v in t.items() if f!='review'} for k,t in turns.items()},
                           [c.get('completion') for c in doc['cases']]])
        stamp=content_stamp(before,old)
        after=content_stamp(edited,new)
        stalled=set(s.get('stalled',[]))
        for k in keys:
            s['rounds'][k]=s['rounds'].get(k,0)+1
            if (k not in changed or after in s['seen'] or
                (stamp==after and not any(i['key']==k and i['code'].startswith(('REVIEW-','LINK-','DONE-')) for i in s['issues']))):
                stalled.add(k)
        if not changed or (after in s['seen'] and not manual):
            review_queue.clear(s)
            for item in s['issues']:
                if item['key'] in keys:
                    item['decision']='human'
            s.update(status='waiting',stalled=sorted(stalled))
            return self.store.save(s,'无实质进展，转人工',dict(affected=keys))
        s['seen'].append(stamp)
        changes=[dict(key=k,before=old[k],after=new[k]) for k in sorted(changed)]
        for a,b in zip(before['cases'],edited['cases']):
            prev,updated=({x:y for x,y in c.items() if x!='turns'} for c in (a,b))
            if prev!=updated:
                changes.append(dict(key=a['sample_id'],before=prev,after=updated))
        s['revisions'].append(dict(changes=changes,prior=before,reasons=s['issues'],linked=sorted(linked)))
        review_queue.hold_unresolved(s,keys)
        review_queue.clear(s)
        retract=bool(s.get('learned'))
        for k in keys:
            s.get('flags',{}).pop(k,None)
        s.update(learned=None,changed=sorted(set(s['changed'])|changed),doc=edited,cycle=s['cycle']+1,
                 status='pending',stalled=sorted(stalled),seals={},review={},issues=[],advice=[],plans={})
        return self.store.save(s,'手动修订并撤销过期复核' if manual else '确认修订并撤销过期复核',
                               dict(diff=changes,linked=sorted(linked)),retract=retract)

    def run(self,k,expected_version=None):
        with self.store.executing(k):
            if expected_version is not None and self.store.get(k)['version']!=expected_version:
                raise ValueError('任务已更新，请刷新后重新确认')
            return self._run(k)

    def _run(self,k):
        self.store.history(k)
        s=self.store.get(k)
        if s['frozen']['protocol']!=protocol():
            raise Unavailable('当前实现与批次冻结版本不同，保留原任务并以新版本重新建批')
        if s['status']=='paused':
            s['status']=s['resume']
            s.pop('error',None)
        try:
            if not s['doc'] and s['status'] not in BLOCKED:
                self.create(s)
            while s['status'] not in BLOCKED:
                if s['status']=='repair':
                    self.repair(s)
                else:
                    self.inspect(s)
            if s['status']=='passed':
                self.capture(s)
            return s
        except (Unavailable,ValueError,KeyError,TypeError,IndexError,AttributeError,OverflowError,OSError,sqlite3.Error) as error:
            s=self.store.get(k)
            if s['status']=='passed':
                s['error']='题稿已通过，经验写入待重试。'+str(error)[:180]
                self.store.save(s,'经验写入未完成')
                raise
            if s['status']!='paused' or s.get('error')!=str(error)[:500]:
                resume=s['resume'] if s['status']=='paused' else s['status']
                s.update(resume=resume,status='paused',error=str(error)[:500])
                self.store.save(s,'技术暂停',dict(reason=s['error']))
            raise



def adjudicate(store,k,version,key,action,reason):
    with store.executing(k):
        return _adjudicate(store,k,version,key,action,reason)


def _adjudicate(store,k,version,key,action,reason):
    store.history(k)
    s=store.get(k)
    if s['version']!=version or not review_queue.editable(s) or s['frozen']['protocol']!=protocol():
        raise ValueError('任务版本已更新或为只读，不能裁决')
    if not reason_valid(reason) or len(reason)>1500:
        raise ValueError('请写明事实依据及应保留的处理路径')
    if action=='undo':
        if not s['revisions']:
            raise ValueError('没有可撤销的修订')
        review_queue.clear(s)
        revision=s['revisions'].pop()
        retract=bool(s.get('learned'))
        s['unresolved']=[i for i in revision['reasons'] if i['code']=='SEM-01']
        for issue in revision['reasons']:
            if issue.get('reported'):
                s.setdefault('flags',{})[issue['key']]=issue
        restored=revision['prior']
        remaining={k for k,t in flatten(restored).items() if t!=flatten(s['source'])[k]}
        s.update(doc=restored,status='pending',cycle=s['cycle']+1,changed=sorted(remaining),
                 issues=[],advice=[],seals={},review={},learned=None,decisions={},plans={})
        return store.save(s,'撤销并撤回相关经验',dict(reason=reason),retract=retract)
    if s['status'] not in ('waiting','isolated','preview') or action not in (
            'author','reviewer','custom','regenerate','isolate','supply'):
        raise ValueError('当前状态不允许该处理')
    targets=[i for i in s['issues'] if i['key']==key]
    if not targets:
        raise ValueError('题号或争议已变化')
    review_queue.hold_unresolved(s,[key] if action in ('supply','author') else [])
    review_queue.clear(s)
    if action in ('author','supply'):
        s.get('flags',{}).pop(key,None)
    decision=dict(action=action,reason=reason,scope=key,base=digest(s['doc']),version=version)
    s['decisions'][key]=decision
    s['cycle']+=1
    if action!='isolate':
        s['isolated']=[x for x in s.get('isolated',[]) if x!=key]
    if action=='isolate':
        s['status']='isolated'
        s['isolated']=sorted(set(s.get('isolated',[]))|{key})
    elif action=='regenerate' and not key:
        raise ValueError('需要选择一个具体题号')
    elif action in ('reviewer','regenerate','custom') and key:
        if action=='regenerate' and s['mode']!='create':
            raise ValueError('已有题库禁止以补题代替修订')
        if key in s['doc']['batch'].get('protect',[]) or key.split('/')[0] in s['doc']['batch'].get('protect',[]):
            raise ValueError('当前授权保护了原题，请保留隔离')
        s.update(eligible=[key],status='repair')
    else:
        s.update(status='pending')
    return store.save(s,'裁决已记录，尚未复检',decision)


def receipts_complete(store,s):
    try:
        return bool(store.audit_calls(s['id'],s.get('receipt_hashes') or {}))
    except (ValueError,TypeError):
        return False


def snapshot(store,k,*,state=None):
    s=state or store.get(k)
    h=store.history(k)
    idx=flatten(s['doc']) if s['doc'] else {}
    current_protocol=s['frozen']['protocol']==protocol()
    mapping=defaultdict(int)
    for t in idx.values():
        mapping[t['task']]+=1
    return dict(id=k,version=s['version'],title=s['name'],status=s['status'],mode=s['mode'],
                purpose=s['purpose'],cycle=s['cycle'],history=h,issues=s['issues'],
                summary=batch_plan.summary(s['doc'],s['issues'],s['changed']) if s['doc'] else {},
                first_check=s.get('first_check'),progress=store.poll(k)['progress'],
                candidates=s.get('candidates',{}),editable=current_protocol and review_queue.editable(s),
                exportable=bool(current_protocol and s['status']=='passed' and not s['issues']
                                and s['purpose']=='production' and s['frozen']['provider']=='native'
                                and len(idx)==s['target'] and s['frozen']['rules']==store.rules()
                                and s.get('checkedVersion')==contracts.version(s)
                                and receipts_complete(store,s)),
                sample=s.get('sample'),coverage=mapping,target=s['target'],turns=len(idx),changed=s['changed'],
                author_returns=s.get('author_returns',[]),advice=s.get('advice',[]),categories=qa.CATEGORIES,
                requirement_map={k:qa.targets(dict(clauses=qa.clauses(idx[k]['text'])),seal.get('value',seal))
                                 for k,seal in s['seals'].items() if current_protocol and k in idx
                                 and 'requirements' in seal.get('value',seal)},
                contracts={key:item['contract'] for key,item in evidence.bundles(s['doc'],s['frozen'].get('tool_contract')).items()} if s['doc'] and current_protocol else {},
                rows=idx,blind=s['seals'],plans=s['plans'],briefs=s.get('briefs',{}),request=s['request'],review=s['review'],decisions=s['decisions'],
                receipts=store.receipts(k),probes=s.get('probes',{}),error=s.get('error',''),
                models=[s['frozen']['author'],s['frozen']['reviewer']],undo=bool(s['revisions']))


def deliver(store,k,out,repo=None,*,verified=False):
    from review_report import write_report
    from export_platform import release
    from rulebook import check_rules
    s=store.get(k)
    store.history(k)
    d=s['doc']
    if not d:
        raise ValueError('当前批次没有可交付的题稿')
    rows=make_grid(d)
    issues=lessons.diagnose(d)
    if repo or verified:
        if s['frozen']['protocol']!=protocol():
            raise ValueError('实现已变化，请在新批次重新核验')
        if s['frozen'].get('provider')=='custom':
            raise ValueError('自定义模型工作包需另行核实，不能当作原生双模型验收')
        production.extra_checks(d,s['frozen'].get('tool_contract'),issues)
        if s['status']!='passed' or s['purpose']!='production' or s['issues'] or blockers(issues):
            raise ValueError('当前版本尚未满足正式交付要求')
        if s['mode']=='create':
            failures=production.feedback(d,[p for group in s['blueprints'] for p in group['plan']],
                                         s['frozen'].get('tool_contract'),recheck=True)
            if failures:
                raise ValueError(failures[0])
        if len(rows)!=s['target'] or set(s['review'])!=set(flatten(d)) or set(s['seals'])!=set(s['review']):
            raise ValueError('缺少逐轮复检或题量不符')
        if s.get('checkedVersion')!=contracts.version(s):
            raise ValueError('当前稿或独立结论与审核摘要不一致')
        store.audit_calls(k,s.get('receipt_hashes') or {})
        if any(not reason_valid(r.get('basis')) for r in s['review'].values()):
            raise ValueError('逐轮审查依据不完整')
        if any(entry.get('seal')!=digest([view,entry.get('value')])
               for group in evidence.blind_groups(d,s['visible'],s['limit']) for key,view in group
               for entry in [s['seals'][key]]):
            raise ValueError('当前版本与盲审材料不符')
        active=store.rules()
        if active!=s['frozen']['rules'] or check_rules(d,active):
            raise ValueError('规则版本变化或存在本地阻断项，请按最新规则重新审核')
    out=Path(out)
    out.mkdir(parents=True,exist_ok=False)
    if (s['status']=='passed' and s['purpose']=='production' and s['frozen']['protocol']==protocol()
            and s['frozen']['provider']=='native' and s.get('checkedVersion')==contracts.version(s)
            and receipts_complete(store,s)
            and s['frozen']['rules']==store.rules() and not s['issues'] and not blockers(issues)):
        save(out/'draft.json',d)
    else:
        save(out/'draft.json',dict(d,quality_pending=dict(status=s['status'],purpose=s['purpose'],version=s['version'])))
    workbook(out/'dataset.xlsx',rows)
    from dataset_io import main_table
    main_table(out,rows)
    write_report(out,rows,issues,d,[])
    if not verified:
        (out/'history').mkdir(exist_ok=True)
        save(out/'history'/'quality.json',snapshot(store,k))
    if repo:
        def current():
            if store.get(k)['version']!=s['version'] or store.rules()!=active:
                raise ValueError('版本变化，交付失效')
        release(d,out,repo,current,source_rows=rows,tool_contract=s['frozen'].get('tool_contract'))
    return s['status']


def audit_sheet(path,revision=None,custom=None):
    rows=bumi.read_grid(path)
    issues=[]
    bumi.check(None,rows,issues)
    if any(i['code'] in ('ID-01','ID-02') for i in issues):
        raise ValueError('请先核对会话及轮次编号，避免回执错位')
    doc=bumi.extract(rows)
    if [bumi.key(r) for _,r in rows]!=list(flatten(doc)):
        raise ValueError('提取后的题号与原表不一致')
    if revision:
        if revision not in (qa.REV,qa.REV[:7]):
            raise ValueError('未确认的工具基线版本')
        doc['batch']['revision']=revision
    if custom:
        qa.profile(custom)  # A deployment description does not grant a session permission.
    return doc,issues


def cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',required=True,type=Path)
    p.add_argument('--project',required=True)
    sub=p.add_subparsers(dest='cmd',required=True)
    init=sub.add_parser('start')
    init.add_argument('--draft',type=Path)
    init.add_argument('--name',required=True)
    init.add_argument('--author',required=True)
    init.add_argument('--reviewer',required=True)
    init.add_argument('--mode',choices=['create','revise','audit'],default='audit')
    init.add_argument('--request',default='')
    init.add_argument('--turns',type=int)
    init.add_argument('--plan',type=Path)
    init.add_argument('--quotas',type=Path)
    init.add_argument('--columns')
    init.add_argument('--revision',help='仅用于 Excel 只读核对，明确指定平台基线')
    init.add_argument('--tool-contract',type=Path)
    init.add_argument('--visible',type=Path)
    init.add_argument('--purpose',choices=['production','demo','development'],default='production')
    init.add_argument('--limit',type=int,default=10)
    sub.add_parser('list')
    sub.add_parser('tips')
    view=sub.add_parser('show')
    view.add_argument('job')
    apply=sub.add_parser('apply',help='确认当前版本中已预览的建议，确认后运行 run 整批复检')
    apply.add_argument('job')
    apply.add_argument('--revision',type=int,required=True)
    choice=apply.add_mutually_exclusive_group(required=True)
    choice.add_argument('--all',action='store_true')
    choice.add_argument('--keys',nargs='+')
    run=sub.add_parser('run')
    run.add_argument('job')
    run.add_argument('--timeout',type=int,default=300)
    export=sub.add_parser('deliver')
    export.add_argument('job')
    export.add_argument('--out',required=True,type=Path)
    export.add_argument('--repo',type=Path)
    validate=sub.add_parser('observe')
    validate.add_argument('code')
    validate.add_argument('data',type=Path)
    args=p.parse_args()
    st=Store(args.root,args.project)
    if args.cmd=='start':
        custom=read_json(args.tool_contract) if args.tool_contract else None
        sheet=None
        if args.draft and args.draft.suffix.lower() in ('.xlsx','.xlsm'):
            doc,sheet=audit_sheet(args.draft,args.revision,custom)
        else:
            if args.revision:
                raise ValueError('结构化稿件请沿用批次版本')
            doc=read_json(args.draft) if args.draft else None
        s=job(st,args.name,Native(args.author,args.reviewer),doc,
              args.request,args.mode,args.columns,read_json(args.visible) if args.visible else None,
              args.purpose,args.limit,args.turns,read_json(args.plan) if args.plan else None,
              read_json(args.quotas) if args.quotas else None,custom,sheet)
        result={'id':s['id'],'status':s['status']}
    elif args.cmd=='apply':
        keys=list(st.get(args.job).get('candidates',{})) if args.all else args.keys
        s=review_queue.mutate(st,args.job,args.revision,'apply',keys=keys)
        result=dict(id=args.job,status=s['status'],version=s['version'])
    elif args.cmd=='run':
        s=st.get(args.job)
        provider=Native(s['frozen']['author'],s['frozen']['reviewer'],args.timeout)
        s=Engine(st,provider).run(args.job)
        result=dict(id=args.job,status=s['status'],cycle=s['cycle'],issues=s['issues'],advice=s.get('advice',[]),author_returns=s.get('author_returns',[]))
    elif args.cmd=='list':
        result=st.list_jobs()
    elif args.cmd=='show':
        result=snapshot(st,args.job)
    elif args.cmd=='tips':
        result={'tips':st.tips(),'rules':st.rules(False)}
    elif args.cmd=='observe':
        from rulebook import observe
        result=observe(st,args.code,read_json(args.data))
    else:
        result={'status':deliver(st,args.job,args.out,args.repo),'out':str(args.out)}
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    try:
        cli()
    except (Unavailable,ValueError,KeyError,OSError,TypeError) as ex:
        sys.exit('任务未完成。'+str(ex))
