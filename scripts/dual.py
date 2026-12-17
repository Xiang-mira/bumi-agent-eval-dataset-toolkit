"""Durable two-model authoring and adversarial review. No actual Agent execution."""
import argparse
from collections import defaultdict, deque
import hashlib
import os
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial
import performance
import author_payload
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
import review_reuse
import design_rebuild
import initial_report
from dataset_io import make_grid, read_json, save, workbook, PARENT
from inspector_work import impact_guard
from native_session import Native, Unavailable, verify
from quality_store import Store
from review_state import (reason_valid, digest, flatten, location, blockers, affected,
                          expire_reviews, mark_followups, signature)

ROOT=Path(__file__).resolve().parents[1]
CREATE="""你是出题模型 A。先按用户需求确定任务达成的可观察结果、必要证据和缺证处理，再生成布米 Agent 能力评测题。严格模仿提供的 JSON 契约，不要额外字段。以完整会话为单位。场景采用 task 对应的二级任务。把合法替代和能识别错误的具体反例分别写入逐轮设计 alternative、shortcut，避免重复填写 review。只有额外的题面特例才在题稿补充完整 review。按本轮关键能力定档，允许只评回复质量。回复必须自然可说，不写判题说明。正负条款成对，completion 的 ID 对应实际条款。不得照搬例题，不引入不必要的调用。纯意图题无工具要求时不写 tool_policy 和 tools 判据。示范中的 batch 配额或授权不自动继承。"""
REPAIR="""你是出题模型 A，按反馈只修订受影响的轮次，保持用户意图、原题ID、考点、上下文依赖和定档依据。只返回 {"edits":[{"key":"完整题号","changes":{"需要替换的轮级字段":"完整新值","review":"具体更新的复核说明和合法替代"}}]}。字段只列有改动的顶层键，数组或对象要完整替换，不能省略同级已有内容。必要时可对当前会话额外给 case_changes，仅允许 completion、completion_review。只改共享完成条件时，每个应修题号都须单列 edit，附相同的 case_changes 和 case_basis（说明变化如何消除本题对应问题）。不得删题、降低考点要求、改用户原话迁就错误或添加虚假依据。DIFF-03 的已有各维度依据一致且有效时，只纠正误填的难度标签，允许向上或向下恢复原定档位。修订后必须补充新的具体 review。引用仅允许平台已有字段。工具请求只支持 name、arguments、result、optional、condition、max_calls、stable_arguments、readback_after。predicate.source 只支持 turn、tool、path、call、before。$tool_state 只支持 turn、where、field、origin、fallback_where。禁止自造 binding、select、result_binding 等字段。只改已证实的缺陷，不推测产品支持分页聚合。如有 proposed 字段，先核对其是否符合真实目标与依据。数学与分支明确时优先只替换必要字段，禁止编造额外功能或改写本来合法的分支。只在题面、授权、明确评分契约有依据时扩充判据。不要擅自改变难度和已正确的依据。context 中的原始题号、前文、身份授权与目标只作为核对材料，不能据此改变其他题或扩大授权。reply 应直接对用户说话，不能夹带阅卷指令。记忆从实际来源还原，不得自行补长期授权。auto_tools_N 为第 N 轮工具策略检查，可以写入 required_checks，禁止调用时也可以作为检查；不要与工具评分分组混淆。无法表达则返回空 edits。"""
BLOCKED={'reviewed','preview','author_rejected','waiting','isolated','read_only','passed'}


def chunks(data,n):
    for start in range(0,len(data),n):
        yield data[start:start+n]


def repair_groups(doc, keys, limit):
    """Keep one connected conversation together when it fits a request."""
    if len(keys)<=limit:
        return [keys] if keys else []
    owners={sid:n for n,c in enumerate(evidence.related_sessions(doc)) for sid in c}
    components=defaultdict(list)
    selected=set(keys)
    for key in flatten(doc):
        if key in selected:
            components[owners[key.split('/')[0]]].append(key)
    if sum(map(len,components.values()))!=len(keys):
        raise ValueError('修订题号重复或缺失')
    groups=[]
    for part in components.values():
        if len(part)>limit:
            groups.extend(chunks(part,limit))
            continue
        dest=next((g for g in groups if len(g)+len(part)<=limit),None)
        if dest is None:
            groups.append(part)
        else:
            dest.extend(part)
    return groups


def repair_width(doc,groups,limit):
    """Keep the old serial read-after-edit semantics across linked chunks."""
    if limit==1 or len(groups)<2:
        return 1
    component={sid:n for n,group in enumerate(evidence.related_sessions(doc)) for sid in group}
    seen=set()
    for group in groups:
        current={component[k.split('/')[0]] for k in group}
        if current & seen:
            return 1
        seen.update(current)
    return limit


def job(store,name,provider,doc=None,request='',mode='revise',columns=None,visible=None,
        purpose='production',limit=10,turns=None,parts=None,quotas=None,tool_contract=None,sheet_issues=None,*,report_first=True):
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
    tool_scope=None
    if mode == 'create':
        tool_scope=check_plan(parts,turns,quotas,request=request,limit=limit)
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
    frozen=dict(tool_contract=custom,tool_scope=tool_scope,sheet_issues=sheet_issues,provider='custom' if getattr(provider,'external',False) else 'native',
                rules=store.rules() if purpose=='production' else [],tips=store.tips() if purpose=='production' else [],
                author=provider.author,reviewer=provider.reviewer,
                protocol=protocol(),report_first=bool(report_first and mode=='create' and purpose!='holdout'),
                **performance.settings(provider))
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
        self.window=None
        self.workers=1

    def configure(self,s):
        if self.window is None or self.window.job!=s['id']:
            self.window=performance.Window(self.store,s)
            self.workers=s['frozen'].get('review_workers',1)
            if type(self.provider) is Native and s['frozen'].get('timeout'):
                self.provider.timeout=s['frozen']['timeout']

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
        self.configure(s)
        with self.window.request(s,role,key,request,cache is not None) as times:
            result,receipt=cache or self.provider.call(role,prompt,data)
            times['received']=time.monotonic()
            times['output_chars']=len(json.dumps(result,ensure_ascii=False,separators=(',',':')))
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
        # Equal text in different sessions must never share a request or a seal.
        # The blind view receives only opaque bindings, never actual row IDs.
        if keys is not None:
            scope.append(digest(list(keys)))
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
        trace={} if keys is not None and role in ('blind','review') else None
        wire,hint=rows,''
        if role=='review' and s['frozen'].get('compact_input'):
            wire,hint=review_reuse.pack(rows)
        answers=self.invoke(s,role,prompt+hint+contracts.BIND,wire,validate,trace=trace)
        if trace is not None:
            with self.receipt_lock:
                review_reuse.record(s,role,keys,data,answers,trace)
        return answers

    def reuse_probe(self,s,role,rows):
        return review_reuse.reusable(self.store,s,role,rows,opener=True)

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
        author_payload.prepare(instructions,s['frozen'])
        if s['frozen'].get('compact_output'):
            instructions['examples']=author_payload.compact_examples(instructions['examples'])
        if s['frozen'].get('tool_scope') is not None:
            instructions['frozen_tools']=s['frozen']['tool_scope']
        raw=self.invoke(s,'author',CREATE+production.author_prompt(instructions)+contracts.JOINT+author_payload.output_hint(s['frozen']),instructions,lambda obj:obj)
        return instructions,raw

    @staticmethod
    def merge_receipts(s,source):
        # Snapshot workers can finish in any order, never replace the live ledger.
        current=s.setdefault('receipt_hashes',{})
        for key,stamp in source.get('receipt_hashes',{}).items():
            if current.get(key,stamp)!=stamp:
                raise Unavailable('并行回执与已保存版本冲突')
        current.update(source.get('receipt_hashes',{}))

    def create(self,s):
        self.configure(s)
        # The extra thread coordinates the probe. Only invoke() reserves a model slot.
        width=s['frozen']['author_workers']
        with (ThreadPoolExecutor(max_workers=width+1) as pool,
              ThreadPoolExecutor(max_workers=width) as checks):
            try:
                self._create(s,pool,checks)
            except BaseException as exc:
                self.window.stop(exc)
                raise
            finally:
                if s['status']=='author_rejected':
                    self.window.stop(Unavailable('出题已停止'))

    def _author_steps(self,s,local,plan,index,context,previous,examples,first):
        """The coordinator owns state. Yield only the next independent call or local check."""
        from check_dependencies import REV
        part=plan[index-1]
        brief=contracts.brief(s,part,index)
        instructions,raw=yield 'author',partial(self.submit_group,local,plan,index,context,previous,examples)
        import author_retry
        slots=instructions['slots']
        rejected=s.setdefault('author_returns',[])
        tool_scope=s['frozen'].get('tool_scope')
        blueprint=patch_request=output=None
        for attempt in range(1,4):
            self.merge_receipts(s,local)
            failures=[]
            if blueprint is None:
                try:
                    # A single group is also the whole batch. Both constraints
                    # bind the design, even when they specify different dimensions.
                    if len(plan)==1 and s.get('quotas'):
                        contracts.validate_design(slots,raw,brief,s['quotas'])
                    blueprint=contracts.validate_design(slots,raw,brief,part.get('quotas'))
                except (ValueError,TypeError,AttributeError) as exc:
                    failures.append('考点设计未通过，请重新提交本组设计和题稿。'+str(exc))
                else:
                    frozen=dict(brief=deepcopy(brief),plan=deepcopy(blueprint),receipt=digest(raw))
                    self._lock_design(s,index,frozen)
            elif patch_request is None and (not isinstance(raw,dict) or 'blueprint' in raw):
                failures.append('设计已锁定，返修只提交 draft。')
            invalid_patch=False
            if patch_request is None:
                output=deepcopy(raw.get('draft')) if isinstance(raw,dict) else None
            else:
                try:
                    output=author_retry.apply(output,patch_request,raw)
                except ValueError as exc:
                    # Retain the last full draft and the same authorized targets.
                    invalid_patch=True
                    failures.append(str(exc))
            if isinstance(output,dict) and isinstance(output.get('batch'),dict):
                cfg=output['batch']
                if tool_scope is not None:
                    cfg.setdefault('tools',deepcopy(tool_scope))
                cfg.setdefault('schema',context.get('schema','v3'))
                cfg.setdefault('revision',context.get('revision',REV[:7]))
                if part.get('quotas'):
                    cfg['quotas']=part['quotas']
                if len(plan)==1 and s.get('quotas'):
                    cfg['quotas']=s['quotas']
            before=digest(output)
            output,normalized=canonical_draft(output)
            assembled=author_retry.assemble_reviews(output,blueprint)
            if assembled:
                normalized['design_reviews']=assembled
            if not failures:
                failures+=batch_plan.tool_failures(output,tool_scope)
            if not failures:
                failures=yield 'check',partial(production.feedback,output,blueprint,s['frozen'].get('tool_contract'))
                if not failures and len(plan)==1 and s.get('quotas'):
                    failures=batch_plan.group_failures(output,plan,tool_scope)
            if first is not None and not failures:
                try:
                    batch_plan.merge([first,output])
                except ValueError as exc:
                    failures.append('请对照首组 environment 核对共享配置。'+str(exc))
            if normalized:
                record=dict(group=index,attempt=attempt,changes=normalized,
                            before=before,after=digest(output))
                if record not in s.setdefault('normalizations',[]):
                    s['normalizations'].append(record)
                    self.store.save(s,'按主表顺序整理首稿结构',record)
            prior=next((r for r in rejected if (r['group'],r['attempt'])==(index,attempt)),None)
            if not failures and prior is None:
                return output
            note=dict(group=index,attempt=attempt,errors=failures,draft_hash=digest(raw),
                      repeat_hash=digest(output if not invalid_patch and blueprint is not None and output is not None else raw))
            if patch_request is not None:
                note['targets']=[r['key'] for r in patch_request['targets']]
            if prior is None:
                rejected.append(note)
                self.store.save(s,'首稿退回出题角色',note)
            else:
                # Use the exact recorded error order to reconstruct the original request key.
                if sorted(prior['errors'])!=sorted(failures) or dict(prior,errors=failures)!=note:
                    raise ValueError('重放的退回依据或稿件与已保存记录不一致')
                note=prior
            if attempt==3 or any(r['group']==index and r['attempt']<attempt and
                                 r['repeat_hash']==note['repeat_hash'] for r in rejected):
                s.update(status='author_rejected',error='首稿未通过，已停止重复出题。'+failures[0])
                self.store.save(s,'停止无效出题，未进入盲审',note)
                return None
            prior_errors=patch_request['rejection']['errors'] if invalid_patch else None
            patch_request=author_retry.prepare(instructions,output,blueprint,note,prior_errors)
            if patch_request is not None:
                retry=patch_request
                prompt=author_retry.PROMPT
            else:
                retry=dict(instructions,rejection=note,previous_draft=output)
                if blueprint is not None:
                    retry.pop('slots',None)
                    retry['blueprint']=blueprint
                contract=contracts.JOINT if blueprint is None else contracts.DRAFT_ONLY
                prompt=CREATE+production.author_prompt(instructions)+contract+author_payload.output_hint(s['frozen'])
            raw=yield 'author',partial(self.invoke,local,'author',prompt,retry,lambda obj:obj)

    def _lock_design(self,s,index,frozen):
        # A later group can lock its design before earlier groups have responded.
        # Keep blueprints a dense, ordered prefix even across a process restart.
        plans=s['blueprints']
        waiting=s.get('pending_designs',{})
        prior=plans[index-1] if index<=len(plans) else waiting.get(str(index))
        if prior is not None:
            if prior!=frozen:
                raise ValueError('已锁定设计与原始回执不一致')
            return
        waiting[str(index)]=frozen
        while str(len(plans)+1) in waiting:
            plans.append(waiting.pop(str(len(plans)+1)))
        if waiting:
            s['pending_designs']=waiting
        else:
            s.pop('pending_designs',None)
        self.store.save(s,'联合交稿后锁定能力与证据',dict(group=index,contract=digest(frozen)))

    def _create(self,s,pool,checks):
        examples=[read_json(ROOT/'assets'/name) for name in ('example.json','reminder-draft.json')]
        if not any(k in s['request'] for k in ('提醒','改期')):
            examples=examples[:1]
        plan=batch_plan.plan(s['target'],s['limit'],s.get('parts'))
        saved=s.setdefault('draft_groups',[])
        for index,part in enumerate(plan,1):
            prior=(s['blueprints'][index-1] if index<=len(s['blueprints'])
                   else s.get('pending_designs',{}).get(str(index)))
            if prior is not None and prior['brief']!=contracts.brief(s,part,index):
                raise ValueError('分组目标与已冻结的原始任务不一致')

        def on_done(future):
            if not future.cancelled() and future.exception() is not None:
                self.window.stop(future.exception())

        def collect(numbers,probe=None):
            # A chain owns at most one future, never waits on a worker from inside
            # the same pool. Each completed check can immediately submit its retry.
            source=deepcopy(s)
            first=saved[0] if saved else None
            context={k:v for k,v in first['batch'].items() if k not in (
                'sessions','turns','quotas','purpose','execution','notes')} if first else {}
            if s['frozen'].get('tool_scope') is not None:
                context['tools']=deepcopy(s['frozen']['tool_scope'])
            previous=[t['text'] for t in flatten(first).values()][-16:] if first else []
            pending={}
            ready={}
            retries=deque()
            available=time.monotonic()
            width=source['frozen']['author_workers']

            def schedule(index,steps,step,queued):
                self.window.check()
                kind,action=step
                executor=checks if kind=='check' else pool
                future=executor.submit(performance.scheduled,queued,index,action)
                pending[future]=(index,steps,kind)
                future.add_done_callback(on_done)

            def refill():
                # Local checks run on their own bounded pool. They do not reserve
                # an author slot or prevent the next independent group from starting.
                busy=sum(kind=='author' for _,_,kind in pending.values())
                for _ in range(width-busy):
                    if retries:
                        schedule(*retries.popleft())
                        continue
                    number=next(numbers,None)
                    if number is None:
                        break
                    local=dict(source,receipt_hashes=dict(source.get('receipt_hashes',{})))
                    steps=self._author_steps(s,local,plan,number,context,previous,examples,first)
                    schedule(number,steps,next(steps),available)
            refill()
            while pending or probe is not None:
                futures=set(pending)
                if probe is not None:
                    futures.add(probe)
                done,_=wait(futures,return_when=FIRST_COMPLETED)
                # Observe failures before admitting more work.
                results={future:future.result() for future in done}
                if probe in results:
                    self.merge_probe(s,results.pop(probe))
                    probe=None
                # Drain this completion set before launching retries. A different
                # group in the same set may have exhausted its submission limit.
                to_check=[]
                for future,result in results.items():
                    index,steps,_=pending.pop(future)
                    try:
                        step=steps.send(result)
                    except StopIteration as finished:
                        if finished.value is None:
                            return
                        ready[index]=finished.value
                        # Other completed drafts are recoverable from verified
                        # receipts. Publish only the contiguous, ordered prefix.
                        while len(saved)+1 in ready:
                            n=len(saved)+1
                            output=ready.pop(n)
                            saved.append(output)
                            self.store.save(s,'分组原稿已保存',dict(group=n,turns=plan[n-1]['turns'],
                                                               content=signature(output)))
                        self.progress(s,'分组出题',len(saved)+len(ready),len(plan))
                    else:
                        queue=to_check if step[0]=='check' else retries
                        queue.append((index,steps,step,time.monotonic()))
                for check in to_check:
                    schedule(*check)
                refill()

        if not saved:
            self.progress(s,'分组出题',0,len(plan))
            collect(iter([1]))
            if s['status']=='author_rejected':
                return
        if len(plan)>1:
            probe=None
            if 'first_check' not in s:
                self.progress(s,'首组盲审与后续出题',1,len(plan))
                args=(deepcopy(s),saved[0],s['blueprints'][0])
                if s['frozen']['workers']==1:
                    self.merge_probe(s,self.probe_first(*args))
                else:
                    self.window.reserve_probe(True)
                    probe=pool.submit(self.probe_first,*args)
                    probe.add_done_callback(on_done)
                    probe.add_done_callback(lambda _:self.window.reserve_probe(False))
            collect(iter(range(len(saved)+1,len(plan)+1)),probe)
            if s['status']=='author_rejected':
                return
        if len(saved)!=len(plan) or len(s['blueprints'])!=len(plan) or s.get('pending_designs'):
            raise ValueError('分组原稿或已锁定设计不完整')
        parts=list(saved)
        designs=[entry for group in s['blueprints'] for entry in group['plan']]
        briefs=[group['brief'] for group in s['blueprints'] for _ in group['plan']]
        self.progress(s,'核对合并后的题号与依赖',len(parts),len(plan))
        try:
            d=batch_plan.merge(parts,s.get('quotas')) if len(parts)>1 else parts[0]
            s['numbering']=batch_plan.numbering(parts,d)
        except ValueError as exc:
            s.update(status='author_rejected',error='无法合并全部分组。'+str(exc))
            self.store.save(s,'分组前提冲突，保留各组原稿',dict(reason=str(exc)))
            return
        if s.get('quotas'):
            d['batch']['quotas']=s['quotas']
        if len(parts)>1:
            failures=production.feedback(d,designs,s['frozen'].get('tool_contract'))
            if not failures:
                failures=batch_plan.group_failures(d,plan,s['frozen'].get('tool_scope'))
            if failures:
                s.update(status='author_rejected',error='合并后未通过。'+failures[0])
                self.store.save(s,'分组整体条件不一致',dict(errors=failures))
                return
        s.pop('draft_groups',None)
        s.update(source=deepcopy(d),doc=d,
                 plans=dict(zip(flatten(d),designs,strict=True)),briefs=dict(zip(flatten(d),briefs,strict=True)))
        self.store.save(s,'出题完成',dict(content=signature(d)))
        performance.milestone(self.store,s,'draft')

    def probe_first(self,s,output,frozen):
        """Diagnose the first group without making it a second deliverable or applying edits."""
        first=s
        keys=flatten(output)
        first.update(doc=deepcopy(output),source=output,target=len(keys),sample_probe=True,
                     numbering=batch_plan.numbering([output],output),blueprints=[deepcopy(frozen)],briefs=dict.fromkeys(keys,frozen['brief']),
                     visible={k:v for k,v in (s.get('visible') or {}).items() if k in keys})
        self.inspect(first)
        return first

    def merge_probe(self,s,first):
        self.merge_receipts(s,first)
        output=first['doc']
        keys=flatten(output)
        s['probe_proofs']=first['qa_proofs']
        s['first_check']=dict(stage='blind',turns=len(keys),issues=[],source=signature(output))
        self.store.save(s,'首组独立盲审已封存',s['first_check'])
        performance.milestone(self.store,s,'probe')

    def inspect(self,s):
        d=s['doc']
        # A restart may replay current-cycle submissions from verified receipts.
        # Only the last committed review is eligible for cross-cycle reuse.
        s['qa_proofs']={}
        if s.get('qa_prior') and (getattr(self.provider,'external',False) or (self.provider.author,self.provider.reviewer)!=(
                s['frozen']['author'],s['frozen']['reviewer'])):
            raise Unavailable('当前模型配置与复检批次冻结版本不符')
        if s.get('qa_prior') and (s['purpose']=='production' and s['frozen']['rules']!=self.store.rules()):
            s.pop('qa_prior')
        details=evidence.bundles(d,s['frozen'].get('tool_contract'))
        limit=s['limit']
        keys=list(details)
        if len(keys)!=s['target']:
            raise ValueError('实际数量与目标数量不一致')
        plans={}
        if s['mode']=='create':
            frozen=[entry for group in s['blueprints'] for entry in group['plan']]
            plans=design_rebuild.effective(s,dict(zip(keys,frozen,strict=True)))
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
        prior.update(review_reuse.reusable(self.store,s,'blind',views))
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
        if s.get('sample_probe'):
            return
        self.checkpoint(s,'盲审封存',dict(hash=digest(seals),reused=len(prior)))
        static=s['frozen'].get('sheet_issues')
        if static is None:
            static=lessons.diagnose(d)
            production.extra_checks(d,s['frozen'].get('tool_contract'),static)
        _,probes,review_input=self.review_materials(s,static,details,views)
        checks=review_reuse.reusable(self.store,s,'review',{k:review_input(k) for k in prior})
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
        evidence.verify_seals(s,views)
        s.pop('qa_prior',None)
        self.resolve(s,static)

    def review_materials(self,s,static,details=None,views=None):
        d=s['doc']
        if details is None:
            details=evidence.bundles(d,s['frozen'].get('tool_contract'))
        if views is None:
            views=dict(pair for group in evidence.blind_groups(d,s['visible'],s['limit']) for pair in group)
        plans,seals=s['plans'],s['seals']
        position={k:n for n,k in enumerate(details)}
        facts=defaultdict(list)
        for issue in blockers(static):
            facts[location(issue)].append(issue)
        outstanding=s.get('unresolved',[]) if s['cycle'] else s.get('first_check',{}).get('issues',[])
        original=flatten(s['source']) if s.get('numbering') else {}
        for issue in outstanding:
            if issue['key'] and not any(x['id']==issue['id'] for x in facts[issue['key']]):
                facts[issue['key']].append(dict(issue,origin='先前待核对问题'))
        probes={}
        for k,x in details.items():
            t=x['turn']
            probes[k]=assurance.probes(t,int(k.rsplit('T',1)[1]))+list(assurance.contrast(t))
        def review_input(k):
            t=details[k]['turn']
            item=dict(key=k,**qa.records(views[k],seals[k]['value'],details[k]),
                brief=s['briefs'].get(k) or ({'request':s['request']} if s['request'] else None),
                evidence_plan=plans.get(k),sources={q:details[q]['turn']['text'] for q in t.get('sources',[]) if q in position and position[q]<position[k]},
                risks=facts[k],probes=probes[k],ruling=s['decisions'].get(k),
                tips=contracts.select_tips(s['frozen']['tips'],{t['task']},t['text']))

            if k in s.get('numbering',{}):
                mapping=s['numbering'][k]
                if t.get('sources',[])==mapping['sources'] and t['text']==original[k]['text']:
                    item['numbering']=mapping
            return item
        return views,probes,review_input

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
        outstanding=s.get('unresolved',[]) if s['cycle'] else s.get('first_check',{}).get('issues',[])
        issues.extend(deepcopy(list(s.get('flags',{}).values())))
        issues=review_queue.reconcile(issues,outstanding,s['review'])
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
            for ids in evidence.related_sessions(d):
                if any(k.split('/')[0] in ids for k in human):
                    eligible={k for k in eligible if k.split('/')[0] not in ids}
            s['eligible']=sorted(eligible) if '' not in human else []
            s['status']='repair' if s['eligible'] else 'waiting'
        first=s['frozen'].get('report_first') and not s.get('sample_probe')
        if first:
            s['status']='reviewed' if issues else 'passed'
            if not issues:
                s['eligible']=[]
        s['checkedVersion']=contracts.version(s)
        if first and not s['cycle'] and not s.get('initial_report'):
            performance.milestone(self.store,s,'qa')
            s['initial_report']=initial_report.prepare(self.store,s)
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
        if design_rebuild.process(self,s):
            return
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
        groups=repair_groups(d,pending,s['limit'])
        width=repair_width(d,groups,s['frozen']['author_workers'])
        completed=len(local)
        meta_edits={}
        shared_basis={}
        invalid={}
        self.progress(s,'出题角色准备修订稿',completed,len(keys))
        def request_edits(group):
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
            prompt=REPAIR+contracts.REPAIR+contracts.BIND+repair_policy.format_hint(data)
            if s['mode']=='create':
                prompt+=' 新建题若需大改，可在原意、授权和考点不变时重写题面。请直接给出可预览应用的完整改动，不只给建议。'
            if any(x['ruling'] and x['ruling']['action']=='regenerate' for x in data):
                prompt+=' 对指定重出的题可更改原话。按原考点、难度、需求和覆盖补题，保留题号并重新核验。'
            return self.invoke(s,'repair',prompt,data,validate)

        for group,edits in run_groups(groups,request_edits,width):
            missing=set(group)-{edit['key'] for edit in edits}
            edits=edits+[dict(key=k,changes={}) for k in sorted(missing) if not s['decisions'].get(k)]
            for e in edits:
                k=e['key']
                original=idx[k]
                proposal=dict(original,**e['changes'])
                narrowed=repair_policy.bounded_change(original,proposal,[i for i in s['issues'] if i['key']==k])
                if narrowed.get('difficulty')!=proposal.get('difficulty') and (s['decisions'].get(k) or d['batch'].get('quotas')):
                    narrowed=original
                # Edits are already receipted. Treat bad shared metadata as a
                # rejected proposal, never as a technical pause replaying it forever.
                meta=e.get('case_changes',{})
                if not isinstance(meta,dict) or set(meta)-{'completion','completion_review'}:
                    invalid[k]='禁止改变用例目标'
                    continue
                sid=k.split('/')[0]
                if meta:
                    prior=meta_edits.setdefault(sid,{})
                    if any(name in prior and prior[name]!=value for name,value in meta.items()):
                        invalid[k]='同一会话收到了相互冲突的完成条件'
                        continue
                    prior.update(meta)
                    cases[sid].update(meta)
                    if reason_valid(e.get('case_basis')):
                        shared_basis[k]=e['case_basis']
                original.update(narrowed)
            completed+=len(group)
            self.progress(s,'出题角色准备修订稿',completed,len(keys))
        try:
            review_queue.prepare(self,s,change,keys,shared_basis=shared_basis,invalid=invalid)
        except (ValueError,KeyError,TypeError,IndexError,AttributeError) as exc:
            if self.store.get(s['id'])['version']!=s['version']:
                raise
            for issue in s['issues']:
                if issue['key'] in keys:
                    issue.update(decision='human',impact='修订未应用。'+str(exc)[:220])
            review_queue.finish_without_preview(s)
            s['error']='修订稿未通过，已保留原版。'+str(exc)[:250]
            self.store.save(s,'修订越界或保护冲突',dict(reason=str(exc)[:220]))


    def validate_patch(self,s,edited,keys,manual=False):
        before=s['doc']
        if edited['batch']!=before['batch']:
            raise ValueError('修订不得更改批次条件')
        impact_guard(before,edited)
        old,new=flatten(before),flatten(edited)
        expire_reviews(before,edited)
        selected=set(keys)
        for key in sorted(selected):
            repair_policy.validate_structure(key,old[key],new[key])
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
            design_rebuild.verify(s,self.store)
            failures=production.feedback(edited,[s['plans'][k] for k in flatten(edited)],
                                         s['frozen'].get('tool_contract'),recheck=True)
            if not failures:
                failures=batch_plan.group_failures(edited,s.get('parts'),s['frozen'].get('tool_scope'))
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
        review_reuse.retain(s,edited,changed)
        review_queue.hold_unresolved(s,keys)
        review_queue.clear(s)
        retract=bool(s.get('learned'))
        for k in keys:
            s.get('flags',{}).pop(k,None)
        s.update(learned=None,changed=sorted(set(s['changed'])|changed),doc=edited,cycle=s['cycle']+1,reused={},
                 status='pending',stalled=sorted(stalled),seals={},review={},issues=[],advice=[],plans={})
        return self.store.save(s,'手动修订并撤销过期复核' if manual else '确认修订并撤销过期复核',
                               dict(diff=changes,linked=sorted(linked)),retract=retract)

    def run(self,k,expected_version=None):
        with self.store.executing(k):
            if expected_version is not None and self.store.get(k)['version']!=expected_version:
                raise ValueError('任务已更新，请刷新后重新确认')
            self.window=None
            return self._run(k)

    def _run(self,k):
        self.store.history(k)
        s=self.store.get(k)
        if s['frozen']['protocol']!=protocol():
            raise Unavailable('当前实现与批次冻结版本不同，保留原任务并以新版本重新建批')
        self.configure(s)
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
            performance.finish(self.store,s)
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



def request_revision(store,k,version,keys=None):
    """Request a single round of proposals against a checked, unchanged draft."""
    with store.executing(k):
        s=review_queue._load(store,k,version)
        if (s['status']!='reviewed' or not review_queue.editable(s)
                or not s['frozen'].get('report_first') or s.get('checkedVersion')!=contracts.version(s)
                or not receipts_complete(store,s)):
            raise ValueError('当前版本没有可处理的完整质检结果')
        initial_report.download(store,s)
        available=s['eligible']
        selected=available if keys is None else keys
        if (not isinstance(selected,list) or not selected or not all(isinstance(x,str) for x in selected)
                or len(set(selected))!=len(selected) or not set(selected)<=set(available)):
            raise ValueError('请选择当前可修订的题号')
        for sessions in evidence.related_sessions(s['doc']):
            linked={x for x in available if x.split('/')[0] in sessions}
            if linked.intersection(selected) and not linked.issubset(selected):
                raise ValueError('请一起选择关联的可修订题号 '+', '.join(sorted(linked)))
        s.pop('error',None)
        s.update(status='repair',revision_requested=list(selected),eligible=list(selected),
                 revision_available=[x for x in available if x not in selected])
        return store.save(s,'按需生成修订建议',dict(selected=selected,version=version))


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
        # A direct edit's note describes the reverted change, not an earlier
        # complaint. Explicitly reported manual findings do belong to the draft.
        s['unresolved']=[deepcopy(i) for i in revision['reasons']
                         if i['code']!='MANUAL-01' or i.get('reported')]
        for issue in revision['reasons']:
            if issue.get('reported'):
                s.setdefault('flags',{})[issue['key']]=issue
        restored=revision['prior']
        remaining={k for k,t in flatten(restored).items() if t!=flatten(s['source'])[k]}
        s.update(doc=restored,status='pending',cycle=s['cycle']+1,changed=sorted(remaining),
                 issues=[],advice=[],seals={},review={},learned=None,decisions={},plans={})
        return store.save(s,'撤销并撤回相关经验',dict(reason=reason),retract=retract)
    if s['status'] not in ('reviewed','waiting','isolated','preview') or action not in (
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
        design_rebuild.verify(s,store)
        evidence.verify_seals(s)
        return bool(store.audit_calls(s['id'],s.get('receipt_hashes') or {}))
    except (ValueError,TypeError,KeyError,AttributeError):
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
                first_check=s.get('first_check'),reused=s.get('reused',{}),progress=store.poll(k)['progress'],
                eligible=s.get('eligible',[]),initial_report=s.get('initial_report'),
                design_history=s.get('design_history',[]),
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
            design_rebuild.verify(s,store)
            failures=production.feedback(d,[s['plans'][k] for k in flatten(d)],
                                         s['frozen'].get('tool_contract'),recheck=True,publishing=bool(repo))
            if not failures:
                failures=batch_plan.group_failures(d,s.get('parts'),s['frozen'].get('tool_scope'))
            if failures:
                raise ValueError(failures[0])
        if len(rows)!=s['target']:
            raise ValueError('缺少逐轮复检或题量不符')
        evidence.verify_seals(s)
        if s.get('checkedVersion')!=contracts.version(s):
            raise ValueError('当前稿或独立结论与审核摘要不一致')
        store.audit_calls(k,s.get('receipt_hashes') or {})
        if any(not reason_valid(r.get('basis')) for r in s['review'].values()):
            raise ValueError('逐轮审查依据不完整')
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
    init.add_argument('--auto-repair',action='store_true',help='新建时在首审后主动请求修订预览')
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
    init.add_argument('--timeout',type=int,default=300,help='随任务冻结的单请求超时秒数')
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
    run.add_argument('--timeout',type=int,help='仅兼容无冻结超时的任务。新批次用 start --timeout')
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
        s=job(st,args.name,Native(args.author,args.reviewer,args.timeout),doc,
              args.request,args.mode,args.columns,read_json(args.visible) if args.visible else None,
              args.purpose,args.limit,args.turns,read_json(args.plan) if args.plan else None,
              read_json(args.quotas) if args.quotas else None,custom,sheet,report_first=not args.auto_repair)
        result={'id':s['id'],'status':s['status']}
    elif args.cmd=='apply':
        keys=list(st.get(args.job).get('candidates',{})) if args.all else args.keys
        s=review_queue.mutate(st,args.job,args.revision,'apply',keys=keys)
        result=dict(id=args.job,status=s['status'],version=s['version'])
    elif args.cmd=='run':
        s=st.get(args.job)
        timeout=s['frozen'].get('timeout')
        if timeout and args.timeout is not None and timeout!=args.timeout:
            raise ValueError('该批次已冻结单请求超时，请使用创建时的值')
        provider=Native(s['frozen']['author'],s['frozen']['reviewer'],timeout or args.timeout or 300)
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
