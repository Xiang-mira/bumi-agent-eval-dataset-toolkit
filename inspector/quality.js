'use strict';
// All changes are bound to the server's job id and revision. The static editor
// in app.js is a different document, even when the same table was imported.
let qualityState, qualityKey, qualityFilter='', qualityScene='', qualityTimer;
let qaQuery='', qaChosen=new Set(), qaDialog=null, qaEpoch=0;
const statusNames={author_rejected:'出题已退回',pending:'等待运行',repair:'待修订',waiting:'待人工裁决',isolated:'已隔离',
  passed:'首审通过',reviewed:'首审完成',read_only:'只读报告',paused:'已暂停',active:'已启用',observing:'观察中',preview:'待确认修订',
  suspended:'已暂停',failed:'验证失败'};
const qaDims={reply:'回复质量',tools:'工具调用',context_memory:'上下文与记忆'};
const qaFields={speaker:'说话人',special_rules:'特殊判定规则',memory:'记忆事实',security:'安全与权限',predicate:'判定条件',all:'同时满足',any:'任一满足',value:'目标值',condition:'执行条件',text:'用户原话',task:'二级任务',reply:'参考回复',review:'复核依据',difficulty:'难度',primary:'主考维度',context:'上下文',
  points:'评分判据',basis:'定档依据',tool_policy:'工具设置',branches:'条件分支',completion:'完成条件',completion_review:'完成依据',
  sources:'记忆来源',evidence:'证据',normal:'正常路径',tool_semantics:'工具语义',tool_score_groups:'工具评分组',rules:'执行约束'};
const qaInfo=(title,value)=>`<details><summary>${e(title)}</summary><pre>${pretty(value)}</pre></details>`;
const qaBtn=(action,name,kind='line',id='',ico='',disabled=false)=>`<button class="${kind}" data-qa="${action}" data-id="${e(id)}" ${disabled?'disabled':''}>${icon(ico)}${e(name)}</button>`;
const qaApplyLabel=()=>(qualityState.current.status==='reviewed'?'申请所选修订':'应用所选预览')+(qaChosen.size?'（'+qaChosen.size+'）':'');
function qaLabels(j){
  return {all:'全部轮次',passed:'已通过',preview:j.status==='preview'?'待确认':'可修订',manual:'待处理',unseen:'待质检'};
}
function qaDisposition(m,k){
  if(m.j.isolated.includes(k))return 'isolated';
  if(m.state(k)!=='manual')return m.state(k);
  if(m.j.mode==='audit'||m.j.purpose==='holdout')return 'audit';
  if(m.grouped.get(k)?.some(i=>i.decision==='human'))return 'human';
  return m.j.rulingLinks?.[k]?.length?'linked':'manual';
}
function qaBadge(m,k){
  const kind=qaDisposition(m,k);
  const outcome=m.outcomes?.perKey.get(k);
  if(kind==='passed'&&outcome)return tag(m.outcomes.labels[outcome],outcome==='linkedCheck'?'review':'mint');
  if(kind==='human'&&outcome==='autoFail')return tag('自动修正失败','error');
  const label={isolated:'隔离中',human:'需直接裁决',linked:'等待关联裁决',audit:'有问题'}[kind]||qaLabels(m.j)[kind];
  const color={passed:'mint',preview:'info',human:'review',manual:'review',audit:'review',isolated:'error'}[kind]||'ghost';
  return tag(label,color);
}
function qaRoute(id) {
  const url=new URL(location.href);
  if(id)url.searchParams.set('job',id);
  else url.searchParams.delete('job');
  if(id&&batchView==='sample')url.searchParams.set('tab','sample');
  else url.searchParams.delete('tab');
  if(url.href!==location.href)history.replaceState(null,'',url);
}
// Local drafts are suggestions only. Never send them until the user submits
// the matching version. A second window must not silently replace a newer draft.
const qaDrafts=(()=>{
  const prefix='bumi.quality.draft.v1.', lifetime=7*86400000;
  const editors=new WeakMap();
  const id=(j,k,type)=>prefix+JSON.stringify([j.id,j.version,k,type]);
  try{
    for(const key of Object.keys(localStorage).filter(k=>k.startsWith(prefix))){
      try{if(Date.now()-JSON.parse(localStorage.getItem(key)).at>lifetime)localStorage.removeItem(key)}catch{}
    }
  }catch{}
  function mount(host,k,type){
    const key=id(qualityState.current,k,type);
    const fields=[...host.querySelectorAll('textarea[id]:not([readonly]):not(:disabled),select[id]:not(:disabled)')]
      .filter(el=>type!=='decide'||el.id==='qaReason');
    if(!fields.length)return;
    const initial=new Map(fields.map(el=>[el,el.value]));
    const bar=document.createElement('div');
    bar.className='qaDraft';
    bar.hidden=true;
    bar.innerHTML='<small role="status"></small><button type="button" class="link small">清除草稿</button>';
    if(type==='decide')fields[0].after(bar);
    else host.querySelector('.qaInputs').prepend(bar);
    let previous=null,unsafe=false;
    function notice(text,failed=false){
      unsafe=failed;
      bar.hidden=!text;
      bar.querySelector('small').textContent=text;
      bar.classList.toggle('error',failed);
    }
    try{
      previous=localStorage.getItem(key);
      if(previous){
        const draft=JSON.parse(previous);
        if(Date.now()-draft.at<lifetime){
          for(const el of fields){
            if(Object.hasOwn(draft.values,el.id)&&typeof draft.values[el.id]==='string')el.value=draft.values[el.id];
          }
          notice('已恢复本机草稿，尚未提交');
        }
      }
    }catch{notice('无法读取本机草稿，请保留当前窗口',true)}
    function clear(){
      try{if(localStorage.getItem(key)===previous)localStorage.removeItem(key)}catch{}
      previous=null;
      notice('');
    }
    function save(){
      const values=Object.fromEntries(fields.filter(el=>el.value!==initial.get(el)).map(el=>[el.id,el.value]));
      if(!Object.keys(values).length)return clear();
      try{
        if(localStorage.getItem(key)!==previous)return notice('另一窗口已改过草稿，本页内容尚未保存',true);
        const value=JSON.stringify({at:Date.now(),values});
        localStorage.setItem(key,value);
        previous=value;
        notice('本机草稿已保存，尚未提交');
      }catch{notice('草稿未保存，请勿关闭页面',true)}
    }
    for(const el of fields)el.addEventListener(el.tagName==='SELECT'?'change':'input',save);
    bar.querySelector('button').onclick=()=>{
      if(!confirm('清除本题这份草稿并恢复原内容？'))return;
      for(const el of fields)el.value=initial.get(el);
      clear();
    };
    editors.set(host,{clear,unsafe:()=>unsafe,active:()=>!bar.hidden});
  }
  function canClose(){
    const editor=editors.get(modal);
    if(!qaDialog||!editor?.active())return true;
    return confirm(editor.unsafe()?'本次修改未能保存。确定放弃并关闭？':'修改已存入本机草稿，尚未提交。关闭后可在本题继续编辑。确定关闭？');
  }
  modal.addEventListener('cancel',ev=>{if(!canClose())ev.preventDefault()});
  modal.addEventListener('click',ev=>{
    if(ev.target.closest('[data-a="close"]')&&!canClose()){
      ev.preventDefault();ev.stopImmediatePropagation();
    }
  },true);
  window.addEventListener('beforeunload',ev=>{
    if((modal.open&&editors.get(modal)?.unsafe())||editors.get($('#qaDetail'))?.unsafe()){
      ev.preventDefault();ev.returnValue='';
    }
  });
  return {mount,editor:host=>editors.get(host),reset:()=>editors.delete(modal)};
})();
function qaCanLeave(){
  return !$('#qaReason')?.value.trim()||!qaDrafts.editor($('#qaDetail'))?.unsafe()||
    confirm('裁决草稿未能保存。确定放弃并离开？');
}
function qaBrowseAll(){
  qualityFilter=qualityScene=qaQuery='';
  qaChosen.clear();
}
function qaSchedule(host,epoch) {
  clearTimeout(qualityTimer);
  if(host!==$('#quality') || !qualityState?.configured || epoch!==qaEpoch)return;
  qualityTimer=setTimeout(async ()=>{
    if(host!==$('#quality') || epoch!==qaEpoch)return;
    if(waiting || document.hidden || !$('#guidePage').hidden || modal.open || $('#qaReason')?.value.trim())return qaSchedule(host,epoch);
    const j=qualityState.current;
    if(!j)return qualityLoad();
    try{
      // A lightweight read avoids passing the entire batch through the UI every few seconds.
      const res=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json','X-Bumi':tok},
        body:JSON.stringify({action:'quality',sid,version:S.version,op:'poll',job:j.id})});
      if(!res.ok)throw Error('未能读取进度');
      const update=await res.json();
      if(epoch!==qaEpoch || host!==$('#quality'))return;
      if($('#guidePage').hidden&&!modal.open&&!waiting&&!$('#qaReason')?.value.trim()){
        if(update.version!==j.version||!!update.running!==!!qualityState.running||update.status!==j.status)
          return qualityLoad({job:j.id});
        if(JSON.stringify(update.progress)!==JSON.stringify(j.progress)){
          j.progress=update.progress;
          if($('#qaProgress'))$('#qaProgress').innerHTML=qaProgress(j);
        }
        if(JSON.stringify(update.performance)!==JSON.stringify(j.performance)){
          j.performance=update.performance;
          if($('#qaPerformance'))$('#qaPerformance').innerHTML=qaPerformance(j);
        }
      }
      if($('#qaSync'))$('#qaSync').textContent='';
    }catch(ex){
      if(epoch===qaEpoch && $('#qaSync'))$('#qaSync').textContent='进度更新中断，正在重试';
    }
    qaSchedule(host,epoch);
  },qualityState.running || !qualityState.current || ['pending','repair'].includes(qualityState.current.status)?3200:9000);
}

async function qualityLoad(values={}) {
  const host=$('#quality');
  if(!host||waiting)return;
  clearTimeout(qualityTimer);
  const epoch=++qaEpoch;
  try {
    const answer=await api('quality',values);
    if($('#quality')!==host||epoch!==qaEpoch)return;
    if(values.op==='edit'||values.op==='flag')qaDrafts.editor(modal)?.clear();
    if(values.op==='decide'&&values.choice!=='undo')qaDrafts.editor($('#qaDetail'))?.clear();
    if(qaDialog&&modal.open)modal.close();
    qaDialog=null;
    const switched=answer.current?.id!==qualityState?.current?.id;
    if(switched){
      qualityKey=undefined;qaBrowseAll();resetBatchView();
      if(!qualityState&&new URLSearchParams(location.search).get('tab')==='sample')batchView='sample';
    }
    if(switched||values.reloadDraft||answer.current?.version!==qualityState?.current?.version){
      qaChosen.clear();
      sampling.changeBatch(answer.current,switched);
    }
    qualityState=answer;
    if(switched&&answer.current&&batchView==='issues'&&answer.current.status==='waiting'&&!answer.current.auto_apply){
      const initial=qaModel();
      if(initial.counts.manual&&!initial.grouped.has(''))qualityFilter='manual';
    }
    if(qualityFilter==='manual'&&answer.current?.status==='passed')qualityFilter='';
    if(qualityKey!==undefined&&qualityKey!==''&&!answer.current?.rows?.[qualityKey])qualityKey=undefined;
    if(values.op && ['apply','edit','flag','decide','revise','resume','retry-failed'].includes(values.op)){
      batchView='issues';
      qaBrowseAll();
    }
    host.className='quality';
    if(!answer.configured) {
      $('#nav').replaceChildren();
      host.innerHTML=`<div class="card qaBlock"><h2>打开双模型批次</h2>
      <p>此窗口只连接了本地文件工具。请用原任务的工作目录和项目名启动检测器，再进入批次质检。</p>
      <pre>python scripts/inspector.py --quality-root 工作目录 --project 项目名</pre>
      <p>要从浏览器继续原生任务，可在启动时添加 --allow-native-run。</p></div>`;
      return
    }
    if(!answer.current) {
      $('#nav').replaceChildren();
      host.innerHTML=`<div class="card qaBlock apart"><h2>当前项目还没有双模型任务</h2>${qaBtn('refresh','刷新')}</div>`;
      return
    }
    qualityRender();
    if(values.op && values.op!=='show'){
      const messages={apply:'已应用选定的修订',edit:'已保存修改',flag:'问题已反馈',decide:'已保存裁决',resume:'已提交继续执行请求',revise:'已提交修订请求','retry-failed':'已安排失败组重新出题'};
      toast((messages[values.op]||'已更新')+(answer.running?'，正在处理':''))
    }
  }catch(ex){
    if(!host.querySelector('h1')){
      host.className='quality';
      host.innerHTML=`<div class="card qaBlock apart"><p>${e(ex.message)}</p>${qaBtn('refresh','重新加载')}</div>`;
    }
    if($('#qaJob')&&qualityState?.current)$('#qaJob').value=qualityState.current.id;
    warning(ex)
  } finally {
    qaSchedule(host,epoch)
  }
}

function qaDiff(before={},after={}){
  const delta=[];
  function compare(a,b,path){
    if(Object.is(a,b))return;
    if(a&&b&&typeof a==='object'&&typeof b==='object'&&Array.isArray(a)===Array.isArray(b)){
      for(const key of new Set([...Object.keys(a),...Object.keys(b)])){
        const rubric=path[0]===qaFields.points;
        const pair=rubric&&path.length===3;
        const label=pair&&(key==='0'||key==='yes')?'得分条件':pair&&(key==='1'||key==='no')?'失分条件':
          rubric&&path.length===1&&Object.hasOwn(qaDims,key)?qaDims[key]:
          Array.isArray(a)?'第 '+(Number(key)+1)+' 项':
          key==='value'&&a.op==='count'&&b.op==='count'?'匹配数量':Object.hasOwn(qaFields,key)?qaFields[key]:key;
        compare(Object.hasOwn(a,key)?a[key]:undefined,Object.hasOwn(b,key)?b[key]:undefined,[...path,label]);
      }
      return;
    }
    const render=v=>v===undefined?'（无）':typeof v==='string'&&v===''?'（空字符串）':pretty(v);
    delta.push(`<div class="qaDelta"><h3>${e(path.join(' / '))}</h3>
      <div class="qaPair"><div>原内容<pre>${render(a)}</pre></div>
        <div>修改后<pre>${render(b)}</pre></div></div></div>`);
  }
  compare(before,after,[]);
  return delta.join('');
}
function qaProposal(item){
  const linked=item.linked?.length?'关联轮次　'+item.linked.join('、'):'';
  const caseDiff=qaDiff(item.case_before,item.case_after);
  return `<section class="qaProposal"><div class="apart">
    <h3>${icon('edit')} 修订预览</h3> ${tag(item.kind==='rewrite'?'重新设计':'局部修正','mint')}</div>
    ${qaDiff(item.before,item.after)}${caseDiff?'<h3>同时调整会话条件</h3>'+caseDiff:''}
    ${item.case_basis?'<p class="qaLinks">共享修订依据　'+e(item.case_basis)+'</p>':''}
    ${linked?'<p class="qaLinks">'+e(linked)+'</p>':''}
    ${qaInfo('完整原稿',item.before)}${qaInfo('完整候选稿',item.after)}</section>`;
}
// Keep queue states (passed, manual, preview) stable for existing filters.
// The automatic workflow additionally accounts for how each turn got there.
function qaOutcomes(j,rows,state){
  if(!j.auto_apply)return null;
  const last=new Map(),manual=new Set(Object.keys(j.decisions||{}));
  for(const h of j.history||[])if(h.change?.scope)manual.add(h.change.scope);
  for(const r of j.revision_log||[]){
    for(const k of r.keys||[]){
      if(!r.automatic||r.undone||r.reasons?.some(q=>q.key===k&&q.reported))manual.add(k);
      if(!r.undone)last.set(k,r);
    }
  }
  const failed=new Set(j.auto_failed);
  const designs=new Set(j.design_history?.filter(x=>x.status==='approved').map(x=>x.key));
  function category(k){
    const status=state(k);
    if(status==='manual')return failed.has(k)?'autoFail':'ruling';
    if(status!=='passed')return status;
    if(manual.has(k))return 'manualDone';
    const rev=last.get(k);
    if(rev)return j.status==='passed'||rev.verified||rev.verified_keys?.includes(k)?'autoPass':'linkedCheck';
    return designs.has(k)?'autoPass':'first';
  }
  const names={ruling:'待人工裁决',autoFail:'自动修正失败',first:'首次质检通过',autoPass:'自动修正后通过',
    manualDone:'人工处理后通过',linkedCheck:'待关联复检',preview:qaLabels(j).preview,unseen:'待质检'};
  const perKey=new Map(rows.map(k=>[k,category(k)]));
  const counts={all:perKey.size,ruling:0,autoFail:0,first:0,autoPass:0};
  for(const name of perKey.values())counts[name]=(counts[name]||0)+1;
  const labels={all:'全部题目'};
  for(const name of Object.keys(counts))if(name!=='all')labels[name]=names[name];
  return {counts,labels,perKey};
}
function qaRevisionTrail(j,k,writable){
  if(!j.auto_apply)return '';
  const records=(j.revision_log||[]).filter(r=>r.keys?.includes(k));
  const latest=writable&&j.undo&&(j.revision_log||[]).findLast(r=>!r.undone);
  return [...records].reverse().map(r=>{
    const changes=r.changes.filter(x=>x.key===k||x.key===k.split('/')[0]);
    const reasons=(r.reasons||[]).filter(q=>q.key===k||!q.key);
    const passed=r.verified||r.verified_keys?.includes(k);
    const verdict=r.undone?'已撤销':passed?'独立复检通过':
      j.cycle===r.cycle&&['pending','repair','paused'].includes(j.status)?'等待复检':'该轮复检未全部通过';
    return `<details class="qaProposal qaTrail"><summary>第 ${e(r.cycle)} 轮${r.automatic?'自动修正':'人工修订'} · ${verdict}</summary>
      ${r.automatic?'<p>本题累计自动修正 '+e(j.auto_rounds?.[k]||0)+' 次</p>':''}
      ${reasons.map((q,i)=>findingView(q,j.categories||{},i)).join('')}
      ${r.undone?'<p>撤销原因　'+e(r.undo_reason)+'</p>':''}
      ${changes.map(c=>qaDiff(c.before,c.after)+qaInfo('完整原稿 · '+c.key,c.before)+qaInfo('修订稿 · '+c.key,c.after)).join('')}
      ${r.linked?.length?'<p>关联复检　'+e(r.linked.join('、'))+'</p>':''}
      ${r===latest&&['passed','reviewed','waiting','isolated'].includes(j.status)?
        qaBtn('undo','撤销上次修订（共 '+r.keys.length+' 题）','line','','undo'):''}</details>`;
  }).join('');
}
function qaModel(){
  const r=qualityState,j=r.current, candidates=j.candidates||{}, rows=Object.keys(j.rows);
  const grouped=new Map();
  for(const finding of j.issues){
    if(!grouped.has(finding.key))grouped.set(finding.key,[]);
    grouped.get(finding.key).push(finding)
  }
  const writable=!!j.editable&&!r.viewOnly&&!r.running;
  const repairable=new Set(j.status==='reviewed'&&!j.auto_apply?j.eligible||[]:[]);
  const available=Object.keys(candidates).filter(k=>j.rows[k]);
  const approved=['passed','reviewed','read_only','waiting','preview','isolated'].includes(j.status)&&!(j.auto_apply&&r.running);
  const state=k=>!approved?'unseen':candidates[k]||repairable.has(k)?'preview':grouped.has(k)||j.isolated.includes(k)?'manual':
    j.review[k] && j.blind[k]?'passed':'unseen';
  const counts={all:rows.length,passed:0,preview:0,manual:0,unseen:0};
  for(const k of rows)counts[state(k)]++;
  const all=[...new Set([...available,...grouped.keys(),...rows])];
  const outcomes=qaOutcomes(j,rows,state);
  if(outcomes){
    const priority=k=>!k||state(k)==='manual'?0:state(k)==='passed'?2:1;
    all.sort((a,b)=>priority(a)-priority(b));
  }
  return {r,j,grouped,rows,all,candidates,available,state,counts,writable,repairable,outcomes}
}
function qaProgress(j){
  const stage=j.progress||{}, done=Number(stage.done)||0, total=Number(stage.total)||j.target||0;
  const pct=total?Math.max(0,Math.min(100,100*done/total)):0;
  const unit=['分组出题','并行出题与盲审','核对合并后的题号与依赖','首组独立质检','首组独立质检与后续出题','首组盲审与后续出题'].includes(stage.stage)?'组':'轮';
  if(!stage.stage)return '';
  return `<div class="qaProgress"><span>${e(stage.stage)}</span>
      <div class="qaTrack"><i style="width:${pct}%"></i></div><span>${stage.stage==='并行出题与盲审'?'已处理 ':''}${done} / ${total} ${unit}</span></div>`;
}
function qaPerformance(j){
  const p=j.performance;
  if(!p?.limit || (j.protocolCurrent===false&&!p.calls&&!p.ready))return '';
  const seconds=Number.isFinite(p.elapsed_s)?Math.max(0,Math.floor(p.elapsed_s)):null;
  const time=seconds===null?'—':`${Math.floor(seconds/60)} 分 ${String(seconds%60).padStart(2,'0')} 秒`;
  const phase=p.ready?(j.report_first?'首审用时':'全批首次就绪用时'):p.status?'首次处理用时':'已用时间';
  const timing=j.mode==='create'?`<strong>${phase} ${time}</strong>`:'';
  const info=[`${j.adaptive?'动态':'配置'}上限 ${p.limit} 路`];
  if(p.effective!==p.limit)info.push(`当前上限 ${p.effective} 路`);
  info.push(`执行中 ${p.active} · 排队 ${p.queued}`,`峰值 ${p.peak} 路`,`重试 ${p.retries} 次 · 限流 ${p.limited} 次`);
  if(p.first_pass)info.push(`首次交付前 ${p.first_pass.calls} 次请求 · 累计 ${p.calls} 次`);
  const blindTurns=j.blindSavedTurns??j.blind_group_turns;
  if(j.mode==='create' && !j.cycle && blindTurns>0)info.push(`分组盲审已完成 ${blindTurns} / ${j.target} 轮`);
  if(j.protocolCurrent && j.reused?.blind!=null)info.push(`本轮复用盲审 ${j.reused.blind} 题 · 开卷 ${j.reused.review} 题`);
  if(j.timeout)info.push(`单次超时 ${j.timeout} 秒`);
  if(p.eligible&&!j.report_first)info.push(`首次修订预览 ${p.previewed} / ${p.eligible} 轮`);
  if(p.human&&!j.initial_report)info.push(`首次转人工 ${p.human} 轮`);
  if(p.reason)info.push(p.reason);
  return `<div class="qaPerformance">${timing}${info.map(v=>`<span>${e(v)}</span>`).join('')}</div>`;
}
function qaSidebar(m){
  const {j,counts,writable}=m;
  const filters=[...Object.entries(qaLabels(j)).map(([k,v])=>[k==='all'?'':k,v]),
    ...Object.entries(m.outcomes?.labels||{}).filter(([name])=>!['all','preview','unseen'].includes(name)),
    ['issues','全部问题'],...(j.mode==='audit'||j.purpose==='holdout'?[]:[['human','需直接裁决'],['linked','等待关联裁决']]),
    ['isolated','已隔离'],['changed','已修订'],...Object.entries(j.categories||{})];
  const select=qualityFilter;
  return `<aside class="card qaBlock qaSidebar">
    <div class="apart"><h3>题目列表 <small id="qaCount" role="status"></small></h3>${qaBtn('clear-queue','清除筛选','link small')}</div>
    <div class="qaSearch">${icon('search')}<input id="qaQuery" type="search" value="${e(qaQuery)}" placeholder="搜索题号、原话、回复或问题" aria-label="搜索轮次"></div>
    <div class="qaPick"><select id="qaFilter" aria-label="筛选轮次">${filters.map(([v,n])=>opt(v,select,n)).join('')}</select>
      <select id="qaScene" aria-label="筛选场景">${opt('',qualityScene,'全部场景')}${opts([...new Set(Object.values(j.scope))],qualityScene)}</select></div>
    ${counts.preview&&writable&&['reviewed','preview'].includes(j.status)?`<div class="qaSelectArea apart"><label><input type="checkbox" id="qaMarkAll">全选当前可选项</label>${qaBtn('selected',qaApplyLabel(),'pale small','','',!qaChosen.size)}</div>`:''}
    <div class="qaKeys"></div>
  </aside>`;
}
function qaSearch(query){
  const q=query.trim().toLowerCase(), compact=v=>v.replace(/[\s·]+/g,''), number=compact(q);
  return (key,...fields)=>!q||(number&&compact(qaNumber(key)).includes(number))||
    [key,...fields].some(v=>String(v||'').toLowerCase().includes(q));
}
function qaList(m,keepScroll=false){
  const {j,all,grouped,candidates,state,writable}=m;
  const matches=qaSearch(qaQuery);
  const keys=all.filter(k=>{
    const risks=grouped.get(k)||[];
    if(qualityScene&&j.scope[k]!==qualityScene)return false;
    if(!matches(k,j.rows[k]?.text,j.rows[k]?.reply,j.rows[k]?.task,...risks.flatMap(i=>[i.code,i.reason,i.fix])))return false;
    if(!qualityFilter)return true;
    if(m.outcomes&&Object.hasOwn(m.outcomes.labels,qualityFilter))return m.outcomes.perKey.get(k)===qualityFilter;
    if(qualityFilter==='issues')return risks.length>0;
    if(qualityFilter==='changed')return j.changed.includes(k);
    if(qualityFilter==='isolated')return j.isolated.includes(k);
    if(qualityFilter==='human'||qualityFilter==='linked')return qaDisposition(m,k)===qualityFilter;
    if(Object.hasOwn(j.categories||{},qualityFilter))return risks.some(i=>i.category===qualityFilter)||j.advice?.some(i=>i.key===k&&i.category===qualityFilter);
    return k&&state(k)===qualityFilter;
  });
  if(!keys.includes(qualityKey))qualityKey=keys[0];
  $('#qaCount').textContent=keys.filter(Boolean).length+' 轮'+(keys.includes('')?' · 含批次问题':'');
  const host=$('.qaKeys'), top=host.scrollTop;
  host.innerHTML=keys.map(k=>{
    const row=j.rows[k], checked=qaChosen.has(k);
    const eligible=writable&&(m.repairable.has(k)||j.status==='preview'&&candidates[k]);

    return `<div class="qaEntry ${k===qualityKey?'current':''}">
      ${eligible?`<input type="checkbox" data-mark="${e(k)}" aria-label="选择 ${e(k)}" ${checked?'checked':''}>`:''}
      <button data-qa="key" data-id="${e(k)}" aria-pressed="${k===qualityKey}">
        <span class="apart"><b title="${e(k)}">${e(qaNumber(k))}</b>${qaBadge(m,k)}</span>
        <span class="qaExcerpt">${e(row?.text||grouped.get(k)?.[0]?.reason||'')}</span>
        <span class="qaRowMeta">${e([row?'说话人 '+(row.speaker??'A'):'',row?.task,risksCount(grouped,k)].filter(Boolean).join(' · '))}</span>
      </button></div>`
  }).join('')||'<p class="qaSummary">没有匹配的轮次</p>';
  const cur=host.querySelector('.current');
  if(keepScroll)host.scrollTop=top;
  if(cur&&(cur.offsetTop<host.scrollTop||cur.offsetTop+cur.offsetHeight>host.scrollTop+host.clientHeight)){
    host.scrollTop=cur.offsetTop-(host.clientHeight-cur.offsetHeight)/2
  }
  qaSyncSelection();
  $('#qaDetail').innerHTML=qualityKey===undefined?noData(j.turns?'没有匹配的题目':'等待题稿',j.turns?'请修改搜索内容或清除筛选。':'题稿就绪后，可在这里逐题核对。','book',qaBtn('clear-queue','清除筛选','pale')):qaDetail(m,qualityKey,keys);
  if($('#qaReason'))qaDrafts.mount($('#qaDetail'),qualityKey,'decide');
}
function qaSyncSelection(){
  const master=$('#qaMarkAll');
  if(!master)return;
  const marks=$$('#quality input[data-mark]'), total=marks.filter(x=>x.checked).length;
  master.disabled=!marks.length;
  master.checked=marks.length!==0&&total===marks.length;
  master.indeterminate=total>0&&total<marks.length;
  const apply=$('[data-qa="selected"]');
  apply.textContent=qaApplyLabel();
  apply.disabled=!qaChosen.size;
}
function findingView(q,kinds,n){
  // Keep the evidence itself verbatim. Only tidy punctuation at the join
  // between the generated claim and the reviewer's explanation.
  const field=Object.hasOwn(qaFields,q.field)?qaFields[q.field]:q.field;
  const flags=[q.severity,q.code,field].filter(Boolean).join(' · ');
  const note=(title,v)=>v?`<dt>${title}</dt><dd>${v}</dd>`:'';
  const more=[
    note('适用规则',e(q.contract_note)),
    note('可能影响',q.impact!==q.reason?e(q.impact):''),
    note('反例或实际值',q.example?pretty(q.example):''),
    note('处理建议',e(q.fix))
  ].join('');
  const reason=String(q.reason||'').replace(/。{2,}/gu,'。');
  return `<div class="qaCall finding">
    <div class="findingHead"><b>${String(n+1).padStart(2,'0')}　${e(kinds[q.category]||'待核实')}</b><small>${e(flags)}</small></div>
    <p>${e(reason)}</p>
    ${more?`<details><summary>依据与建议</summary><dl>${more}</dl></details>`:''}
  </div>`;
}
// Summarize the question first. Keep the supporting evidence one click away.
function judgeFinding(q,j,k,i,total){
  const requirement=j.requirement_map?.[k]?.[q.field]||q.requirement||{};
  const coverage=j.review?.[k]?.coverage?.[q.field]||{};
  const quote=String(requirement.quote||'').trim();
  const basis=String(coverage.basis||q.reason||q.contract_note||q.fix||'').replace(/。{2,}/gu,'。').trim();
  const raw=q.example||coverage.behavior||'';
  const example=typeof raw==='string'?raw:JSON.stringify(raw);
  const speech=example.match(/^回复[“「]([^”」]+)[”」]/u);
  const question=quote&&coverage.status==='gap'?'现有判据是否漏掉了「'+quote+'」这项要求？':
    quote&&coverage.status==='dispute'?'如何理解「'+quote+'」这项要求？':
    quote&&coverage.status==='missing'?'核实「'+quote+'」的依据是否充分？':'';
  const text=question||basis||requirement.goal||'请核对这项判据';
  const concise=text.length>92&&!question?(text.match(/^.{1,90}?[。！？]/u)?.[0]||text.slice(0,90)+'…'):text;
  const sample=speech?'“'+speech[1]+'”':example.length>100?example.slice(0,100)+'…':example;
  const reason=String(q.reason||'').replace(/。{2,}/gu,'。');
  const more=[basis!==concise?basis:'',reason.includes(basis)&&basis?'':reason,sample!==example?example:'',q.contract_note,q.fix]
    .filter((v,n,list)=>v&&list.indexOf(v)===n&&v!==concise&&v!==sample);
  return `<section class="judgeIssue">
    <div class="judgeCaption">需要判断${total>1?' · '+(i+1)+' / '+total:''}</div>
    <h3>${e(concise)}</h3>
    ${sample?`<p><span>${speech?'反例回复':raw===coverage.behavior?'质检反例':'核对示例'}</span>${e(sample)}</p>`:''}
    ${more.length?`<details><summary>质检依据</summary>${more.map(v=>`<p>${e(v)}</p>`).join('')}</details>`:''}
  </section>`;
}
function judgeCriteria(row){
  const rubric=rowRubric(row);
  const rules=row.special_rules;
  if(!rules||rules==='N/A'||(Array.isArray(rules)&&!rules.length))return rubric;
  const body=`<p class="judgeRule">${e(Array.isArray(rules)?rules.join('；'):rules)}</p>`;
  return rubric?rubric.replace('</details>',()=>body+'</details>'):`<details><summary>评分判据</summary>${body}</details>`;
}
function qaDetail(m,k,keys){
  const {j,grouped,candidates,writable}=m;
  const row=j.rows[k]||{}, a=j.plans[k]||{}, b=j.review[k]||{}, risks=grouped.get(k)||[],
    candidate=candidates[k], decided=j.decisions[k], kinds=j.categories||{};
  const reviewable=writable&&['reviewed','waiting','isolated','preview'].includes(j.status)&&risks.length>0&&!candidate&&j.mode!=='audit'&&j.purpose!=='holdout';
  const related=new Set(row.sources||[]), history=[];
  const sid=k?.split('/')[0];
  for(const [id,item] of Object.entries(j.rows)){
    if(item.sources?.includes(k))related.add(id);
    if(sid&&id.split('/')[0]===sid&&id!==k){
      related.add(id);
      if(Number(id.split('/T')[1])<Number(k.split('/T')[1]))history.push('【'+(item.speaker??'A')+'】'+item.text)
    }
  }
  const impact=[...related].filter(x=>x in j.rows);
  const evidence={此前用户原话:history,本轮提供的可见事实:j.visible[k]||[],会话判定依据:j.goals[sid]||{}};
  const locked=j.protected?.includes(k)||j.protected?.includes(sid);
  const blocked=locked||j.isolated.includes(k);
  const claim=risks.some(q=>q.field==='evidence_plan.claim'&&q.decision==='repair');
  const rebuilt=j.design_history?.find(change=>change.key===k);
  const actions=k&&writable&&blocked?tag('受保护或隔离中','ghost'):k&&writable?[
    qaBtn('flag','反馈问题','line','','note'),qaBtn('edit','手动编辑','line','','edit'),
    m.repairable.has(k)?qaBtn('revise-one',claim?'请求重建考点说明':'申请修订本题','primary','','edit'):'',
    candidate&&j.status==='preview'?qaBtn('single','应用本题预览','primary','','circle'):''
  ].join(''):'';
  const options=[['author',j.auto_apply?'确认误报并复核':'采纳出题意见并复核'],['supply','补充依据并复检']];
  if(!locked&&k)options.push(['reviewer','采纳质检意见并修正'],['custom','指定修改方式']);
  options.push(['isolate','暂时隔离']);
  if(k&&j.mode==='create'&&!locked)options.push(['regenerate','按原能力重出']);
  const idx=keys.indexOf(k);
  const kind=qaDisposition(m,k);
  const advice=(j.advice||[]).filter(q=>q.key===k);
  const earlier=history.length?`<details class="qaEarlier"><summary>前文 · ${history.length} 轮</summary>
    ${history.map((t,i)=>`<div><b>第 ${i+1} 轮</b><span>${e(t)}</span></div>`).join('')}</details>`:'';
  const nextStep=kind==='linked'?'本轮与其他问题有关。请先查看需要直接裁决的轮次。':
    kind==='isolated'?'本轮已隔离。解除隔离并通过复检后，才能正式导出整批题目。':
    kind==='human'&&writable?'请核对下列问题，在「人工裁决」中填写依据并选择处理方式。':
    kind==='preview'&&writable?(candidate?'核对下方的修改前后差异，确认后再应用。':'本轮可申请修订。申请后请核对预览，确认后才会改动题稿。'):'';
  const step=(direction,label,move)=>`<button class="pagerArrow" data-qa="key" data-id="${e(keys[idx+move])}"
    aria-label="${label}" title="${label}" ${idx+move<0||idx+move>=keys.length?'disabled':''}>${icon(direction)}</button>`;
  if(k&&!candidate&&['human','manual','isolated','linked','passed'].includes(kind)){
    const main=options.filter(([v])=>v==='author'||v==='reviewer');
    const other=options.filter(([v])=>v!=='author'&&v!=='reviewer');
    const appendix=`<details class="judgeEvidence"><summary>判分材料</summary>
      ${qaInfo('可见上下文与会话目标',evidence)}
      ${j.briefs?.[k]||j.request?qaInfo('原始建集要求与分组目标',j.briefs?.[k]||j.request):''}
      ${j.contracts?.[k]?qaInfo('工具契约、版本与权限',j.contracts[k]):''}
      ${b.coverage?`<details><summary>原话要求与判据对应</summary>${Object.entries(b.coverage).map(([id,v])=>{
        const g=j.requirement_map?.[k]?.[id];
        return `<p><b>${e(g?.quote)}</b>　${e(g?.goal)}</p><p>${e(v.behavior)}</p><p>${e(v.basis)}</p>`;
      }).join('')}</details>`:''}
      ${b.observations?`<details><summary>逐条证据与重复归责检查</summary>${Object.entries(b.observations).map(([id,v])=>
        `<p>${e(id)}　${e(v.source)}${v.duplicate_of?' · 与 '+e(v.duplicate_of)+' 重复':''}</p>`).join('')}</details>`:''}
    </details>`;
    const sources=(row.sources||[]).filter(id=>j.rows[id]&&id.split('/')[0]!==sid);
    const voices=new Set(Object.entries(j.rows).filter(([id])=>id.split('/')[0]===sid).map(([,r])=>r.speaker??'A'));
    return `<article class="qaJudge">
      <div class="apart judgeHead">
        <span class="qaOver" title="${e(k)}">${e(qaNumber(k))}${voices.size>1?' · 说话人 '+e(row.speaker??'A'):''}${kind==='isolated'?' · 已隔离':''}</span>
        ${keys.length>1?`<div class="qaPager">${step('left','上一题',-1)}<span>${idx+1} / ${keys.length}</span>${step('right','下一题',1)}</div>`:''}
      </div>
      <h2>${e(row.text)}</h2>
      ${row.reply?`<p class="judgeReply"><span>参考回复</span>${e(row.reply)}</p>`:''}
      <div class="judgeRefs">${earlier}${judgeCriteria(row)}
        ${sources.length?`<details><summary>记忆来源</summary>${sources.map(id=>qaBtn('related',qaNumber(id),'link',id)).join(' ')}</details>`:''}
        ${appendix}
      </div>
      ${kind==='linked'?`<div class="actions judgeIssue">先处理关联题目${j.rulingLinks[k].map(id=>qaBtn('related',qaNumber(id),'line small',id)).join('')}</div>`:''}
      ${risks.map((q,i)=>judgeFinding(q,j,k,i,risks.length)).join('')}
      ${decided?.reason?`<details><summary>上次裁决</summary><p>${e(decided.reason)}</p></details>`:''}
      ${kind==='passed'&&advice.length?`<details class="judgeNotes"><summary>质检建议</summary>${advice.map((q,i)=>judgeFinding(q,j,k,i,advice.length)).join('')}</details>`:''}
      ${qaRevisionTrail(j,k,writable)}
      ${reviewable&&kind!=='linked'?`<div class="judgeForm">
        <label for="qaReason">裁决理由</label>
        <textarea id="qaReason" rows="2" maxlength="1500" placeholder="写下判断依据或具体改法"></textarea>
        <div class="actions judgeButtons">${main.map(([v])=>qaBtn('decide',v==='author'?(j.auto_apply?'确认误报并复检':'保留原题并复检'):'按质检意见修订','line',v)).join('')}</div>
        <details class="judgeOther"><summary>更多操作</summary><div class="actions">${other.map(([v,name])=>qaBtn('decide',name,'line',v)).join('')}${actions}</div></details>
      </div>`:actions?`<div class="actions judgeIssue">${actions}</div>`:''}
    </article>`;
  }
  return `<div class="apart qaItemHead">
    <div class="qaIdentity"><span class="qaOver">${e(k||'批次问题')}</span>${k?qaBadge(m,k):''}
      <small>${e([j.scope[k],row.task,row.difficulty?row.difficulty+'难度':''].filter(Boolean).join(' / '))}</small></div>
    <div class="qaPager">${step('left','上一题',-1)}<span>${idx+1} / ${keys.length}</span>${step('right','下一题',1)}</div>
  </div>
  ${earlier}
  <div class="qaDialogue">
    ${k?'<span>用户原话 · 说话人 '+e(row.speaker??'A')+'</span>':''}
    <h2>${e(row.text||(k===''?'整批问题':'当前筛选没有对应题目'))}</h2>
    ${row.reply?`<div class="qaReply"><b>参考回复</b><div>${e(row.reply)}</div></div>`:''}
  </div>
  ${row.special_rules && row.special_rules!=='N/A'?readout('特殊判定规则',row.special_rules):''}
  <div class="apart qaReviewHead">
    <h3>${risks.length?'质检发现 <span>'+risks.length+' 项</span>':kind==='passed'?'本轮已通过质检':'核验结果'}</h3>
    ${actions?'<div class="actions">'+actions+'</div>':''}
  </div>
  ${nextStep?`<p class="qaNext">${e(nextStep)}</p>`:''}
  ${kind==='unseen'&&!risks.length?'<p class="qaNext">本轮尚未完成独立质检。</p>':''}
  ${kind==='linked'?'<div class="actions qaBlocking">'+j.rulingLinks[k].map(id=>qaBtn('related',qaNumber(id),'line small',id,'arrow')).join('')+'</div>':''}
  ${risks.map((q,i)=>findingView(q,kinds,i)).join('')}
  ${advice.length?`<details class="qaAdvice"><summary>补充建议（${advice.length}）</summary>${advice.map((q,i)=>findingView(q,kinds,i)).join('')}</details>`:''}
    ${k?qaRevisionTrail(j,k,writable):''}
    ${candidate?qaProposal(candidate):''}
    ${rebuilt?`<section class="qaHint"><strong>考点说明 · ${rebuilt.status==='approved'?'独立复核通过':'保留原说明，待人工处理'}</strong>
      <p>原说明　${e(rebuilt.before)}</p>${rebuilt.after?`<p>重建说明　${e(rebuilt.after)}</p>`:''}
      <p>${e(rebuilt.reason)}</p>关联核验　${e(rebuilt.affected.join('、'))}</section>`:''}
    ${k?rowRubric(row):''}
    ${k?qaInfo('可见上下文与会话目标',evidence):''}
    ${impact.length?'<div class="qaLinks">同一会话与关联轮次</div><div class="actions qaLinked">'+impact.map(x=>qaBtn('related',x,'line',x)).join('')+'</div>':''}
    <div class="qaPair qaReasoning"><div><h3>出题依据</h3>${e(a.claim||row.review||'暂无设计')}<p>${e(a.evidence)}</p>${e(a.alternative)}</div>
    <div><h3>独立质检依据</h3>${e(j.blind[k]?.value?.expect||'暂无盲审结论')}<p>${e(b.counterexample)}</p>${e(b.fair)}<p>${e(b.basis)}</p></div></div>
    ${decided?`<div class="qaHint"><b>已记录的裁决依据</b><p>${e(decided.reason)}</p></div>`:''}
    ${reviewable?`<section class="qaDecide"><h3>人工裁决</h3><label for="qaReason">裁决依据与适用范围</label>
    <textarea id="qaReason" maxlength="1500" rows="3" placeholder="说明适用的原话、业务条件及应保留的合法例外"></textarea>
    <div class="actions">${options.map(([v,n])=>qaBtn('decide',n,'line',v)).join('')}</div>
    <small>裁决只对当前版本有效。保存后仍需复检。隔离会保留问题并暂停整批正式导出。</small></section>`:''}
${j.briefs?.[k]||j.request?qaInfo('原始建集要求与分组目标',j.briefs?.[k]||j.request):''}
    ${a.claim?qaInfo(j.mode==='create'?'当前考点和证据':'本轮能力与证据',a):''}
    ${b.alignment?'<p class="qaHint"><b>需求对照 · '+(b.alignment.met?'符合':'待处理')+'</b>　'+e(b.alignment.basis)+'</p>':''}
    ${j.contracts?.[k]?qaInfo('工具契约、版本与权限',j.contracts[k]):''}
    ${b.coverage?'<details><summary>原话要求与判据对应（'+Object.keys(b.coverage).length+'）</summary>'+Object.entries(b.coverage).map(([id,v])=>{
        const g=j.requirement_map?.[k]?.[id];
        const status={covered:'有对应项',gap:'遗漏或冲突',missing:'缺少材料',dispute:'业务争议'};
        return '<div class="qaHint"><b>'+e(id)+'　「'+e(g?.quote)+'」 '+e(g?.goal)+'　'+e(status[v.status])+'</b><p>'+e(v.behavior)+'</p>'+e(v.checks.join('、')||'没有对应判据')+'　'+e(v.basis)+'</div>';
    }).join('')+'</details>':''}
    ${b.observations?'<details><summary>逐条证据与重复归责检查</summary>'+Object.entries(b.observations).map(([id,o])=>
        '<div class="qaHint"><b>'+e(id)+' · '+(o.observable?'可观察':o.missing?'待补材料':'不可独立判断')+'</b>　'+e(o.source)+(o.duplicate_of?'　与 '+e(o.duplicate_of)+' 重复':'')+'</div>').join('')+'</details>':''}
    ${risks.some(v=>v.corroboration)?qaInfo('同一问题的其他发现依据',risks.flatMap(v=>v.corroboration||[])):''}
    ${qaInfo('完整题稿与判据',row)}${qaInfo('独立初审与反例',j.blind[k])}${qaInfo('变更条件后的核验记录',j.probes[k])}`
}
function qaModal(title,body,action,payload,label){
  qaDialog={job:qualityState.current.id,revision:qualityState.current.version,action,payload};
  showDialog(title,body,qaBtn(action,label,'primary'),true);
  modal.classList.add('qaModal');
  qaDrafts.reset();
  if(action==='confirm-edit'||action==='confirm-flag'){
    qaDrafts.mount(modal,payload.key,action+(payload.sample?'-sample-'+JSON.stringify(payload.sample):''));
  }
}
modal.addEventListener('close',()=>{if(!modal.open&&qaDialog){qaDialog=null;qaDrafts.reset();modal.replaceChildren()}});

function qaRevise(keys){
  if(!keys.length)return toast('请选择要修订的题');
  const j=qualityState.current;
  const selected=new Set(keys);
  for(const group of j.revisionGroups||[]){
    if(group.some(k=>selected.has(k)))group.forEach(k=>selected.add(k));
  }
  const extra=selected.size-keys.length;
  keys=[...selected];
  const lines=keys.map(k=>`<li>${e(k)}　${e(j.rows[k].text)}</li>`).join('');
  const claim=j.issues.some(q=>keys.includes(q.key)&&q.field==='evidence_plan.claim'&&q.decision==='repair');
  const note=claim?'<p>当考点说明与题面和证据明确冲突时，出题模型可重写一次说明。质检模型独立核验关联轮次，通过后直接更新说明并保留原题，未通过转人工。</p>':'';
  qaModal('核对申请修订的范围',`<p>仅请求处理以下 ${keys.length} 轮。需要语义判断时会调用模型。首审报告保留原样，题稿改动须经确认后才会应用。</p>${extra?hint('本次包含 '+extra+' 轮关联题，须一起核验。请核对完整列表后再确认。'):''}${note}<ol>${lines}</ol>`,
    'confirm-revise',{keys},'确认申请修订')
}
function qaConfirm(keys){
  const j=qualityState.current;
  if(!keys.length)return toast('请先勾选修订建议');
  const body=keys.map((k,n)=>`<details ${!n?'open':''}><summary>${e(k)}　${e(j.rows[k].text)}</summary>
    ${j.issues.filter(item=>item.key===k).map(i=>`<p>${e(i.reason)}</p>`).join('')}
    ${qaProposal(j.candidates[k])}</details>`).join('');
  qaModal('确认修订 · '+keys.length+' 轮',
    hint('只应用下列预览内容。修改后将整批复检，未通过前不能正式导出。')+body,
    'confirm-apply',{keys},qualityState.native&&j.provider!=='custom'?'确认应用并复检':'确认应用')
}

function qaEdit(j,k){
  const t=j.rows[k],dim=qaDims;
  const locked=column=>!!j.columns?.length&&!j.columns.includes(column);
  const textarea=(label,id,value,rows=2,off=false)=>`<label>${e(label)}<textarea rows="${rows}" id="${e(id)}" ${off?'readonly':''}>${e(value)}</textarea></label>`;
  const fields=Object.entries(t.points||{}).filter(([name])=>Object.hasOwn(dim,name)).map(([name,points])=>points.map((p,i)=>{
    const prefix=dim[name]+' · '+(i+1);
    return `<div class="qaPair">${textarea(prefix+' 正向','yes-'+name+i,p.yes??p[0],2,locked('H'))}${textarea(prefix+' 负向','no-'+name+i,p.no??p[1],2,locked('I'))}</div>`
  }).join('')).join('');
  const more=['memory','security','tool_policy','branches','basis','rules','tool_semantics','tool_score_groups','normal','evidence','sources'].filter(n=>Object.hasOwn(t,n)||['memory','security'].includes(n));
  qaModal('手动编辑 · '+k,`<div class="qaInputs">
    ${hint('修改的是当前工作版本。保存后需重新核验，已生成的首审包保持不变。请保留考点、引用关系和授权范围。')}
    ${j.columns?.length?hint('本批按历史 16 列位置限制，允许修改 '+e([...j.columns].join('、'))+' 列。其余列及配套规则只读。'):''}
    ${j.candidates?.[k]?'<details><summary>查看本题修订建议</summary>'+qaProposal(j.candidates[k])+'</details>':''}
    <label>说话人（只读）<select id="qaSpeaker" disabled>${opts(['A','B','C'],t.speaker??'A')}</select></label>
    ${hint('修订保留原说话人。更换身份会影响授权和记忆来源，需要重新建题核验。')}
    ${textarea('特殊判定规则','qaSpecial',t.special_rules||'',2,!!j.columns?.length)}
    ${textarea('用户原话'+(j.mode!=='create'?'（已有题面只读）':''),'qaText',t.text,3,j.mode!=='create'||locked('F'))}
    ${textarea('参考回复','qaReply',t.reply,2,locked('G'))}
    <label>难度<select id="qaDifficulty" ${locked('D')?'disabled':''}>${opts(['低','中','高'],t.difficulty)}</select></label>
    ${fields?'<details><summary>编辑正负答分点</summary>'+fields+'</details>':''}
    ${more.length?'<details><summary>编辑工具、分支与其他条件</summary>'+more.map(f=>textarea(qaFields[f]+(typeof t[f]==='string'?'':'（JSON）'),'advanced-'+f,fmt(t[f]??[]),4,!!j.columns?.length)).join('')+'</details>':''}
    ${textarea('本轮复核依据','qaReview',t.review||'')}
    ${textarea('修改原因（必填，未改动复核依据时也将用作本轮依据）','qaWhy','')}
    </div>`,'confirm-edit',{key:k,more},qualityState.native&&j.provider!=='custom'?'保存并复检':'保存修改')
}
function qaEdited(j,{key,more}){
  const row=j.rows[key], t=structuredClone(row);
  const take=(id,orig)=>{const area=document.getElementById(id);return area.value===area.defaultValue?orig:area.value};
  const special=take('qaSpecial',row.special_rules);
  if(special!==undefined)t.special_rules=special;
  t.text=take('qaText',row.text);
  t.reply=take('qaReply',row.reply);
  t.difficulty=$('#qaDifficulty').value;
  const review=take('qaReview',row.review);
  if(review!==undefined)t.review=review;
  for(const [name,points] of Object.entries(t.points||{})){
    if(!document.getElementById('yes-'+name+'0'))continue;
    points.forEach((p,i)=>['yes','no'].forEach((side,index)=>{
      const f=Array.isArray(p)?index:side;
      p[f]=take(side+'-'+name+i,p[f])
    }))
  }
  for(const f of more){
    const area=$('#advanced-'+f);
    if(area.value!==area.defaultValue)t[f]=typeof t[f]==='string'?area.value:parse(area.value,qaFields[f])
  }
  if(JSON.stringify(t)===JSON.stringify(row))throw Error('请先修改本题内容');
  return t
}
function qaFlag(j,k,sample,note=''){
  qaModal('反馈问题 · '+k,`<div class="qaInputs"><p>${e(j.rows[k].text)}</p>
    ${hint('提交后暂停本批导出，反馈会交给出题角色处理。'+(j.auto_apply?'有依据的修订将自动应用并复检，争议或无法修复的题交人工处理。':'已有修订预览将失效，修订稿仍需确认。')+'换版后可在「抽检」下载旧版记录。')}
    <label>问题与修订建议<textarea id="qaWhy" rows="5" maxlength="1500" placeholder="请写明原话、可能误判的情形和建议修法">${e(note)}</textarea></label></div>`,'confirm-flag',{key:k,sample},'提交反馈')
}

document.addEventListener('input',ev=>{
  if(ev.target.id==='qaQuery'){
    if(!qaCanLeave()){ev.target.value=qaQuery;return}
    qaQuery=ev.target.value;qaChosen.clear();qaList(qaModel())
  }
});
document.addEventListener('change',async ev=>{
  const t=ev.target;
  if(t.id==='qaJob'){
    if(!qaCanLeave()||!await sampling.canSwitch()){t.value=qualityState.current.id;return}
    qualityLoad({job:t.value})
  }
  if(t.id==='qaScene'||t.id==='qaFilter'){
    if(!qaCanLeave()){t.value=t.id==='qaScene'?qualityScene:qualityFilter;return}
    if(t.id==='qaScene')qualityScene=t.value;
    else qualityFilter=t.value;
    qaChosen.clear();qualityRender()
  }
  if(t.id==='qaMarkAll'||t.hasAttribute('data-mark')){
    const marks=t.id==='qaMarkAll'?$$('#quality input[data-mark]'):[t];
    for(const item of marks){
      item.checked=t.checked;
      if(t.checked)qaChosen.add(item.dataset.mark);
      else qaChosen.delete(item.dataset.mark);
    }
    qaSyncSelection()
  }
});

async function qaAction(el) {
  const {qa,id}=el.dataset, j=qualityState?.current;
  if(qa==='refresh'){
    if(qaCanLeave())await qualityLoad({job:j?.id||new URLSearchParams(location.search).get('job')});
    return
  }
  if(!j)return;
  const data={job:j.id,revision:j.version},k=qualityKey;
  if(el.closest('dialog')){
    const d=qaDialog;
    if(!d||d.action!==qa||d.job!==j.id||d.revision!==j.version)throw Error('当前版本已变化，请关闭窗口并刷新');
    if(qa==='confirm-revise')return qualityLoad({...data,op:'revise',keys:d.payload.keys});
    if(qa==='confirm-apply')return qualityLoad({...data,op:'apply',keys:d.payload.keys});
    const reason=$('#qaWhy').value.trim();
    if(!reason)throw Error('请填写具体原因');
    if(qa==='confirm-edit')return qualityLoad({...data,op:'edit',key:d.payload.key,turn:qaEdited(j,d.payload),reason});
    if(qa==='confirm-flag')return qualityLoad({...data,op:'flag',key:d.payload.key,sample:d.payload.sample,reason});
    return
  }
  if(qa!=='decide'&&qa!=='download'&&!qaCanLeave())return;
  if(qa==='count')batchView='issues';
  switch(qa){
    case 'view':
    case 'browse':
    case 'read-row':
    case 'book-page':
    case 'clear-book':
    case 'history-mode':
    case 'analysis-mode':
    case 'open-row':
    case 'clear-queue':
      return batchAction(qa,id,el);
    case 'count':
      qaBrowseAll();qualityFilter=id==='all'?'':id;qualityKey=undefined;qualityRender();window.scrollTo(0,0);return;
    case 'related':
      batchView='issues';qaBrowseAll();qualityKey=id;qualityRender();return;
    case 'key':
      qualityKey=id;qaList(qaModel(),true);
      if(el.classList.contains('pagerArrow')){
        const next=$('.qaPager button[aria-label="'+el.getAttribute('aria-label')+'"]');
        (next?.disabled?$('.qaPager button:enabled'):next)?.focus({preventScroll:true});
      }
      if(innerWidth<=800 || $('#qaDetail').getBoundingClientRect().top<0)$('#qaDetail').scrollIntoView({block:'start'});
      return;
    case 'selected': return j.status==='reviewed'?qaRevise([...qaChosen]):qaConfirm([...qaChosen]);
    case 'revise-all':return qaRevise([...qaModel().repairable]);
    case 'revise-one':return qaRevise([k]);
    case 'all': return qaConfirm(qaModel().available);
    case 'single': return qaConfirm([k]);
    case 'edit': return qaEdit(j,k);
    case 'flag': return qaFlag(j,k);
    case 'download':
      await api('quality',{...data,op:'download',kind:id},true);
      if(['preload','formal','work'].includes(id))inspection.downloaded(j);
      return;
    case 'resume':return qualityLoad({...data,op:'resume'});
    case 'retry-failed':return qualityLoad({...data,op:'retry-failed'});
    case 'decide':
    case 'undo':{
      const reason=qa==='undo'?prompt('撤销后将重新核验，请说明原因'):$('#qaReason').value;
      if(!reason)return toast('请先填写依据');
      const recent=qa==='undo'&&j.revision_log?.findLast(r=>!r.undone);
      const scope=recent?.keys?.length?'涉及 '+recent.keys.length+' 题（'+recent.keys.slice(0,4).join('、')+(recent.keys.length>4?'…':'')+'）。':'';
      const linked=qa==='undo'?'将撤销最近一版修改，同步撤回相关经验并复检。'+scope:('本题和依赖项须重新核验，所在批次包含 '+j.turns+' 轮。');
      if(!confirm(linked+'确认对 '+(qa==='undo'?'本批':k||'本批')+' 执行“'+el.textContent+'”？'))return;
      return qualityLoad({...data,op:'decide',key:qa==='undo'?'':k,choice:qa==='undo'?'undo':id,reason})
    }
    case 'suspend':
    case 'rollback':{
      const rule=qualityState.rules.find(x=>x.id===id),reason=prompt('请说明规则调整依据');
      if(rule&&reason)return qualityLoad({...data,op:'rule',rule:id,revision:rule.version,choice:qa,reason})
    }
  }
}
document.addEventListener('click',ev=>{
  const el=ev.target.closest('button[data-qa]');
  if(el&&!el.disabled&&!waiting)qaAction(el).catch(warning)
});

'use strict';
// The live document comes exclusively from the batch API. Never populate the
// separate, editable local-file workspace when opening an inspector view.
let batchView='issues', groupNumber=0, bookFilter={}, analysisMode='coverage', historyMode='changes';
const batchTabs={
  issues:['质检工作台','scan'], library:['题库浏览','book'], sample:['人工抽检','search'], analysis:['质量分析','chart'],
  insights:['专项检查','layer'], history:['修订记录','history'], export:['导出','down']
};
function resetBatchView(){
  batchView='issues';groupNumber=0;
  bookFilter={}; analysisMode='coverage'; historyMode='changes';
}
function batchNav(){
  const current=batchView==='insights'?'analysis':batchView;
  return Object.entries(batchTabs).filter(([id])=>id!=='insights').map(([id,[name,symbol]])=>
    `<button data-qa="view" data-id="${id}" ${current===id?'class="active" aria-current="page"':''}>${icon(symbol)}${name}</button>`).join('');
}

const batchStatus=(s)=>Object.hasOwn(statusNames,s)?statusNames[s]:s;
const risksCount=(groups,key)=>groups.get(key)?.length?groups.get(key).length+' 项问题':'';
const subheading=(title,sub='')=>`<div class="bxTitle"><h2>${e(title)}</h2>${sub?`<p>${e(sub)}</p>`:''}</div>`;
const timeLabel=s=>Number.isFinite(s)?(s>=60?Math.floor(s/60)+' 分 '+Math.floor(s%60)+' 秒':s.toFixed(1)+' 秒'):'未记录';
const groupTitle=j=>({production:'生产批次',demo:'演示批次',development:'开发验证',holdout:'独立验收'}[j.purpose]||'双模型批次');

function batchAction(action,id,el){
  if(action==='view'&&Object.hasOwn(batchTabs,id))batchView=id;
  if(action==='clear-queue'){qaBrowseAll();qualityKey=undefined}
  if(action==='analysis-mode')analysisMode=id;
  if(action==='view'&&id==='insights'&&el.closest('.bxPlan'))inspection.showFeatures();
  if(action==='history-mode'){batchView='history';historyMode=id}
  if(action==='browse'){
    bookFilter={page:0};
    if(['scene','tier','task','tool','session','status','signal'].includes(el.dataset.by))bookFilter[el.dataset.by]=id;
    batchView='library';
  }
  if(action==='read-row'){
    bookFilter.selected=id;
    drawBook(qaModel());
    const pane=$('#bookRead');
    if(!pane.hidden)pane.scrollIntoView({block:'nearest'});
    else $('#bookHead').scrollIntoView({block:'nearest'});
    return;
  }
  if(action==='book-page'){delete bookFilter.selected;bookFilter.page=Number(id);drawBook(qaModel());$('#bookHead').scrollIntoView({block:'nearest'});return}
  if(action==='clear-book')bookFilter={};
  if(action==='open-row'){
    const part=batchRows(qualityState.current);
    if(part.partial&&part.rows[id]){
      const row=part.rows[id];
      const origin=qualityState.current.partialNumbering?.[id];
      const title=origin?'第 '+origin.group+' 组 · '+origin.local+'（临时编号 '+id+'）':(part.group?'第 '+part.group+' 组 · ':'已保存的原稿 · ')+id;
      return showDialog(title,`<div class="qaBlock">${hint('该轮尚未并入全批。内容只供核对，最终编号以合并结果为准。')}<h2>${e(row.text)}</h2><p>${e(row.reply)}</p>${rowRubric(row)}${qaInfo('原稿字段',row)}</div>`,'',true);
    }
    qaBrowseAll();qualityKey=id;batchView='issues';
  }
  qualityRender();
  if(['view','browse','open-row'].includes(action))window.scrollTo(0,0);
  if(action==='open-row'&&innerWidth<=800)$('#qaDetail')?.scrollIntoView({block:'start'});
}

function qaMetrics(m){
  const {j}=m,counts=m.outcomes?.counts||m.counts;
  if(!counts.all)return '';
  return `<div class="qaMetrics card${m.outcomes?' qaAutomatic':''}" role="group" aria-label="按质检状态筛选">${Object.entries(m.outcomes?.labels||qaLabels(j)).map(([key,label])=>{
    const current=qualityFilter===(key==='all'?'':key);
    const rate=key==='passed'?`<span class="qaRate">${Math.round(counts.passed/counts.all*100)}%</span>`:'';
    return `<button class="qaMetric qaMetric-${key}" data-qa="count" data-id="${key}" aria-pressed="${current}">
      <small>${label}</small><strong>${counts[key]}</strong>${rate}</button>`;
  }).join('')}</div>`;
}

function qaPauseMessage(j){
  if(j.status!=='paused')return '上次处理未完成，已保留当前版本。';
  const recheck=j.cycle>0?'复检':'质检';
  const saved=Object.keys(j.decisions||{}).length?'裁决已保存。':'已保留当前版本。';
  if(/回执标识|模型回执有遗漏/.test(j.error))return '模型返回的题目编号或内容摘要未对上，'+recheck+'暂停。'+saved;
  if(/后续适用条件|要求时点/.test(j.error))return '模型未区分本轮要求和后续条件，'+recheck+'暂停。'+saved;
  return recheck+'暂停。'+saved;
}

function qaHeader(m){
  const {r,j,counts,available,writable,repairable}=m;
  const initial=j.initial_report, exporting=batchView==='export', reviewing=batchView==='issues';
  const rejected=j.status==='author_rejected';
  const rechecked=j.cycle>0||j.design_history?.length>0||(j.auto_apply&&Object.keys(j.decisions||{}).length>0);
  const status=r.running?'处理中':j.auto_apply&&j.status==='reviewed'&&j.issues.length&&!repairable.size?'待人工裁决':rechecked&&j.status==='passed'?'已通过复检':
    rechecked&&j.status==='reviewed'?'复检完成':batchStatus(j.status);
  const canRun=!r.viewOnly&&!r.running&&j.protocolCurrent!==false&&['pending','repair','paused'].includes(j.status);
  const native=r.native&&j.provider!=='custom';
  const tools=[];
  if(reviewing&&counts.all){
    if(writable&&repairable.size)tools.push(qaBtn('revise-all','申请全部可修订项（'+repairable.size+'）','line','','edit'));
    if(writable&&available.length&&j.status==='preview')tools.push(qaBtn('all','应用全部预览（'+available.length+'）','primary','','circle'));
  }
  if(!exporting&&(reviewing||batchView==='library')){
    if(initial&&!j.exportable)tools.push(qaBtn('download','下载首审包','primary','initial','down',r.running));
    else if(counts.all&&j.mode!=='audit'){
      tools.push(qaBtn('download','导出评测集',j.exportable?'primary':'line','work','down',!j.exportable||r.running));
      if(j.platformReady&&j.exportable)tools.push(qaBtn('download','导出平台包','line','formal','box',r.running));
    }
  }
  if(canRun&&native)tools.push(qaBtn('resume',j.status==='paused'&&j.cycle>0?'继续复检':'继续运行','primary','','refresh'));
  if(j.retryable_groups&&native&&!r.running&&!r.viewOnly)
    tools.push(qaBtn('retry-failed','重新出题（仅失败组）','primary','','refresh'));
  const meta=[groupTitle(j),j.auto_apply?'自动修正 · 最多 2 轮':'',r.viewOnly?'只读窗口':'','版本 '+j.version,j.summary?.sessions?j.summary.sessions+' 个会话':'',
    j.target&&j.turns!==j.target?'目标 '+j.target+' 轮':j.turns?j.turns+' 轮':'',
    initial&&j.performance?.ready?'首审用时 '+timeLabel(j.performance.elapsed_s):''].filter(Boolean);
  return `<section class="qaTop">
    <div class="bxHead">
      <div class="bxName">
        <div class="actions"><h1>${e(j.title)}</h1>${tag(status,j.status==='passed'?'mint':rejected?'error':r.running?'info':'ghost')}</div>
        <div class="bxMeta">${meta.map(x=>`<span>${e(x)}</span>`).join('')}</div>
      </div>
      <div class="bxControls">
        <div class="actions bxJob">
          <small id="qaSync" role="status"></small>
          <label class="qaSwitchJob">${icon('layer')} 切换批次 ${icon('right')}
            <select aria-label="切换批次" id="qaJob">${r.jobs.map(x=>opt(x.id,j.id,x.title+' · '+x.id.slice(0,6))).join('')}</select>
          </label>
          ${qaBtn('refresh','刷新','line','','refresh')}
        </div>
        ${tools.length?'<div class="actions bxActionRow">'+tools.join('')+'</div>':''}
      </div>
    </div>
    <div id="qaProgress" role="status">${qaProgress(j)}</div>
    ${batchView!=='history'&&r.running?`<div id="qaPerformance">${qaPerformance(j)}</div>`:''}
    ${j.protocolCurrent===false?`<div class="bxReadOnly">${icon('history')} 此批次由旧版程序创建。当前窗口可查看和下载，修改与复检请使用原版本。</div>`:''}
    ${canRun&&!native?hint(j.provider==='custom'?'请在原外接模型工作包中继续处理。':'此窗口不能运行模型。请从原项目恢复任务。'):''}
    ${j.error&&!rejected&&batchView==='history'?`<details class="qaCall"><summary>最近一次运行提示</summary><p>${e(j.error)}</p></details>`:''}
    ${j.error&&!rejected&&reviewing&&(!counts.manual||j.status==='paused')&&!r.running?`<div class="qaCall">${e(qaPauseMessage(j))} ${qaBtn('view','查看原因','link','history')}</div>`:''}
    ${m.grouped.has('')&&reviewing?`<div class="qaCall">整批存在待处理问题。${qaBtn('related','查看批次问题','link')}</div>`:''}
  </section>`;
}

function groupProgress(j){
  const returns=j.author_returns||[], groups=j.groups||[], failed=returns.at(-1);
  const rejected=j.status==='author_rejected';
  const failedIds=Object.keys(j.failed_groups||{});
  const stopped=failedIds.length>0;
  const outcome=rejected?(j.savedTurns?'已保留其他组的原稿，整批未放行。':'整批未放行。'):
    j.status==='paused'?'恢复任务后可继续处理其他组。':'其他组可继续出题和盲审，整批暂不放行。';
  const rows=groups.map(g=>{
    const problem=rejected&&!g.saved&&returns.some(n=>n.group===g.group);
    const status=g.failure||problem?['未通过','error']:g.blind?['已盲审','info']:
      g.blindTurns?['盲审 '+g.blindTurns+' / '+g.turns,'info']:g.saved?['已保存','mint']:
      g.returns?['待重交','review']:g.locked?['设计已锁定','info']:['尚未归档','ghost'];
    const topics=Object.entries(g.quotas?.scenes||g.quotas?.tasks||{})
      .filter(([,v])=>(Array.isArray(v)?v[1]:v)>0).map(([name])=>name);
    return ['第 '+e(g.group)+' 组', e(g.turns)+' 轮',e(topics.join('、')||g.request?.slice(0,30)||'按委托出题'),tag(...status),e(g.returns??0)];
  });
  return `<section class="card qaBlock bxPending">
    <div class="bxState ${rejected||stopped?'bxStopped':''}"><span class="bxIcon">${icon(rejected||stopped?'alert':'clock')}</span>
      <div><h2>${rejected?'本批未通过出题校验':j.status==='paused'?'等待恢复任务':e(j.progress?.stage||'正在准备题稿')}</h2>
      ${stopped?'<p>第 '+e(failedIds.join('、'))+' 组未通过。'+outcome+'</p>':''}
      <p>${rejected?e(j.error||failed?.errors?.[0]||'分组原稿未通过校验。'):j.partial?'可浏览已保存的原稿。分组盲审完成后仍需整批核验。':'各组通过程序校验后即可盲审，合并并封存全部盲审结论后再统一开卷。'}</p>
      ${rejected?'<p>请核对分组进度和退回记录。本批不会自动重试。'+(j.retryable_groups?'重新出题仅调用模型补齐失败组，保留其他组的原稿与盲审记录，合并后整批质检。':'')+'</p>':''}</div></div>
    <div class="bxFacts">${[['目标轮数',j.target||'—'],['已保存轮次',j.savedTurns??'—'],['已保存分组',groups.length?j.savedGroups+' / '+groups.length:'—'],['已盲审轮次',j.blindSavedTurns??j.blind_group_turns??'—']].map(([label,v])=>`<div><span>${label}</span><b>${e(v)}</b></div>`).join('')}</div>
    ${!j.groups?hint('此窗口仍在使用旧版服务。用新版 launch.py view '+j.id+' 查看已保存的分组。'):''}
    ${j.partialError?hint(j.separateGroups?.length?'无法合并全批，已按组保留可核对的原稿和统计。'+j.partialError:j.partialError):''}
    ${j.partial||j.separateGroups?.length?qaBtn('browse','查看已保存原稿','pale','','book'):''}
    ${rows.length?`<h3>分组进度</h3>${table(['分组','计划','场景或要求','当前状态','退回次数'],rows)}`:''}
    ${stopped?qaInfo('失败分组及原因',j.failed_groups):''}
    ${returns.length?returnTimeline(j):''}
    ${j.request?qaInfo('原始建集要求与分组计划',{要求:j.request,分组:groups}):''}
  </section>`;
}
function returnTimeline(j){
  return `<div class="bxReturn"><h3>出题退回记录</h3>${[...(j.author_returns||[])].reverse().map(item=>`<div>
    <b>第 ${e(item.group)} 组${item.revision?' · 第 '+e(item.revision)+' 次重新出题':''} · 第 ${e(item.attempt)} 次交稿</b>
    ${(item.errors||[]).map(reason=>`<p>${e(reason)}</p>`).join('')}
    </div>`).join('')}</div>`;
}
function rowRubric(row){
  const rows=[];
  for(const [k,points] of Object.entries(row.points||{})){
    if(!Array.isArray(points))continue;
    for(const v of points){
      rows.push([e(qaDims[k]||k),e(v?.yes??v?.[0]??'—'),e(v?.no??v?.[1]??'—')]);
    }
  }
  return rows.length?`<details><summary>评分判据（${rows.length}）</summary>${table(['维度','得分条件','失分条件'],rows)}</details>`:'';
}

function batchRows(j){
  if(j.separateGroups?.length){
    const section=j.separateGroups.find(g=>g.group===groupNumber)||j.separateGroups[0];
    return {...section,partial:true};
  }
  return j.partial&&!Object.keys(j.rows).length
    ? {rows:j.partialRows||{},scope:j.partialScope||{},partial:true}
    : {rows:j.rows,scope:j.scope,partial:false};
}
function batchLibrary(m){
  const {rows,scope,partial}=batchRows(m.j);
  const keys=Object.keys(rows);
  if(!keys.length)return blankBatch(m.j,'题库');
  const unique=items=>[...new Set(items.filter(Boolean))];
  const filter=(by,name,values)=>`<select data-book="${by}" aria-label="${e(name)}">${opt('',bookFilter[by],name)}${opts(unique(values),bookFilter[by])}</select>`;
  return `<section class="qaBlock bxBook card"><div id="bookHead" class="apart">
    ${subheading('题库浏览',partial?'仅显示已保存的原稿。合并前题号为临时编号，请按分组和组内题号核对。':'选择题目查看参考回复与评分判据。')}
    <span id="bookCount" role="status"></span></div>
    <div class="bxFilters">
      <label class="qaSearch">${icon('search')}<input type="search" id="bookQuery" aria-label="检索题库" placeholder="查题号、原话、参考回复" value="${e(bookFilter.text)}"></label>
      ${filter('scene','全部场景',Object.values(scope))}
      ${filter('task','全部任务',keys.map(k=>rows[k].task))}
      ${filter('tier','全部难度',keys.map(k=>rows[k].difficulty))}
      ${filter('speaker','全部说话人',keys.map(k=>rows[k].speaker??'A'))}
      <select data-book="status" aria-label="全部状态">${opt('',bookFilter.status,'全部状态')}${Object.entries(qaLabels(m.j)).filter(([key])=>key!=='all').map(([key,value])=>opt(key,bookFilter.status,value)).join('')}</select>
      ${qaBtn('clear-book','重置','link','','refresh')}
    </div>
    <div class="bxApplied">${['session','tool','signal'].filter(k=>bookFilter[k]).map(k=>tag('已筛选 · '+bookFilter[k],'mint')).join('')}</div>
    <div class="bookLayout"><div><div id="bookTable"></div><div id="bookPager" class="apart"></div></div>
    <aside id="bookRead" aria-label="题目详情" hidden></aside></div>
  </section>`;
}

function expressionSignals(rows){
  const keys=Object.keys(rows), count=x=>Array.from(String(x||'').replace(/\s/g,'')).length;
  const groups=new Map();
  const signals={'原话重复':[], '回复较长':[], '直接提及工具名':[]};
  for(const k of keys){
    const row=rows[k],text=String(row.text||'').trim().replace(/\s+/g,'');
    if(text){if(!groups.has(text))groups.set(text,[]);groups.get(text).push(k)}
    if(count(row.reply)>100)signals['回复较长'].push(k);
    if((M.tools||[]).some(tool=>String(row.reply||'').includes(tool)))signals['直接提及工具名'].push(k);
  }
  for(const same of groups.values())if(same.length>1)signals['原话重复'].push(...same);
  const average=field=>keys.length?(keys.reduce((v,k)=>v+count(rows[k][field]),0)/keys.length).toFixed(1):'—';
  return {signals,questions:average('text'),answers:average('reply')};
}

document.addEventListener('click',ev=>{
  const row=ev.target.closest('#bookTable tbody tr');
  if(row&&!ev.target.closest('button')&&!window.getSelection()?.toString())row.querySelector('button')?.click();
});
function drawBook(m){
  if(!$('#bookTable'))return;
  const f=bookFilter,{rows,scope,partial}=batchRows(m.j);
  const signal=f.signal?new Set(expressionSignals(rows).signals[f.signal]||[]):null;
  const matches=qaSearch(f.text||'');
  const keys=Object.keys(rows).filter(k=>{
    const row=rows[k];
    return matches(k,m.j.partialNumbering?.[k]?.local,row.text,row.reply,row.task)&&
      (!f.scene||f.scene===scope[k])&&(!f.speaker||f.speaker===(row.speaker??'A'))&&(!f.tier||f.tier===row.difficulty)&&(!f.task||f.task===row.task)&&
      (!f.session||f.session===k.split('/')[0])&&(!f.status||m.state(k)===f.status)&&
      (!f.tool||row.tool_policy?.calls?.some(x=>x.name===f.tool))&&(!signal||signal.has(k));
  });
  const size=20, pages=Math.ceil(keys.length/size);
  f.page=Math.max(0,Math.min(pages-1,f.page||0));
  $('#bookCount').textContent=new Set(keys.map(k=>k.split('/')[0])).size+' 个会话 · '+keys.length+' 轮';
  if(!keys.includes(f.selected))delete f.selected;
  if(f.selected)f.page=Math.floor(keys.indexOf(f.selected)/size);
  const multi=new Set(Object.values(rows).map(row=>row.speaker??'A')).size>1;
  $('#bookTable').innerHTML=keys.length?table(['题号','场景与任务','难度','用户原话','状态'],keys.slice(f.page*size,(f.page+1)*size).map(k=>{
    const row=rows[k],origin=m.j.partialNumbering?.[k];
    const number=`<button type="button" data-qa="${partial?'open-row':'read-row'}" class="link" data-id="${e(k)}" title="${e(k)}" aria-pressed="${f.selected===k}">${e(qaNumber(k))}</button>`+
      (multi?'<small>说话人 '+e(row.speaker??'A')+'</small>':'')+(origin?'<small>第 '+e(origin.group)+' 组 · '+e(origin.local)+'</small>':'');
    return [number,`${e(scope[k])}<small>${e(row.task)}</small>`,tag(row.difficulty,'ghost'),`<span class="bookText">${e(row.text)}</span>`,partial?tag('未合并','ghost'):qaBadge(m,k)];
  }),'bxRows'):noData('没有匹配的轮次','更换筛选条件，或重置后查看全部题目。','search',qaBtn('clear-book','清除筛选','pale'));
  const pane=$('#bookRead'),k=f.selected,idx=keys.indexOf(k);
  pane.hidden=idx<0;
  pane.innerHTML='';
  if(idx>=0){
    const row=rows[k],sid=k.split('/')[0],prior=Object.entries(rows).filter(([id])=>id.split('/')[0]===sid&&Number(id.split('/T')[1])<Number(k.split('/T')[1]));
    pane.innerHTML=`<div class="apart"><strong title="${e(k)}">${e(qaNumber(k))}</strong>${qaBtn('read-row','收起','link')}</div>
      <h3>${e(row.text)}</h3>
      ${row.reply?`<div class="bookReply"><b>参考回复</b><p>${e(row.reply)}</p></div>`:''}
      ${prior.length?`<details><summary>前文 · ${prior.length} 轮</summary>${prior.map(([id,t])=>`<p><b>${e(qaNumber(id))} · ${e(t.speaker??'A')}</b>　${e(t.text)}</p>`).join('')}</details>`:''}
      ${judgeCriteria(row)}
      <div class="apart bookControls">${qaBtn('read-row','上一题','line',keys[idx-1],'left',idx===0)}
        ${qaBtn('open-row','进入核验','pale',k)}${qaBtn('read-row','下一题','line',keys[idx+1],'right',idx===keys.length-1)}</div>`;
    pane.scrollTop=0;
  }
  $('#bookPager').innerHTML=pages>1?`<small>第 ${f.page+1} / ${pages} 页</small><div class="actions">${qaBtn('book-page','上一页','line',f.page-1,'left',!f.page)}${qaBtn('book-page','下一页','line',f.page+1,'right',f.page>=pages-1)}</div>`:'';
}
document.addEventListener('input',ev=>{
  if(ev.target.id==='bookQuery'){
    delete bookFilter.selected;bookFilter.text=ev.target.value;bookFilter.page=0;drawBook(qaModel());
  }
});
document.addEventListener('change',ev=>{
  if(ev.target.id==='savedGroup'){
    groupNumber=Number(ev.target.value);bookFilter={};qualityRender();return;
  }
  const by=ev.target.dataset.book;
  if(by){delete bookFilter.selected;bookFilter[by]=ev.target.value;bookFilter.page=0;drawBook(qaModel())}
});
function blankBatch(j,view){
  const stopped=j.status==='author_rejected';
  return `<div class="card qaBlock">${noData(stopped?'当前批次未生成可用题稿':'还没有可查看的'+view,stopped?'可在问题核验中查看退回原因与分组记录。':'分组原稿保存后，此处将显示可用数据。','layer',qaBtn('view','查看批次进度','pale','issues'))}</div>`;
}
function jump(by,key,label,cls='link'){
  return `<button data-qa="browse" data-by="${by}" data-id="${e(key)}" class="${cls}">${e(label)}${icon('right')}</button>`;
}
function sectionSwitch(kind,selected,items){
  return `<div class="bxSwitch">${Object.entries(items).map(([k,label])=>
    `<button data-qa="${kind}-mode" data-id="${k}" aria-pressed="${selected===k}">${label}</button>`).join('')}</div>`;
}
function distribution(title,data,by,total,subtitle=''){
  return `<section class="card qaBlock bxData">${subheading(title,subtitle)}<div class="bxBars">${Object.entries(data).map(([key,num])=>{
    const pct=Math.max(0,Math.min(100,num*100/(total||1)));
    const bar=`<span>${e(key)}</span><span class="bxRail"><i style="width:${pct}%"></i></span><b>${e(num)}</b><small>${Math.round(pct*10)/10}%</small>`;
    return by&&num?`<button class="bxBar" data-qa="browse" data-by="${by}" data-id="${e(key)}" title="在题库查看">${bar}</button>`:`<div class="bxBar">${bar}</div>`;
  }).join('')}</div></section>`;
}
function analysisPage(m){
  const {j}=m,{rows,partial}=batchRows(j);
  if(!j.analytics)return hint('此窗口仍在使用旧版服务。用新版 launch.py view '+j.id+' 查看已保存分组的覆盖分析。');
  const section=batchRows(j), c=section.analytics||j.analytics||{}, n=Number(c.turns||0);
  if(!n)return blankBatch(j,'覆盖统计');
  const meta=`<div class="apart bxSection">${subheading('覆盖分析',`${partial?'已保存分组':'当前题稿'} · ${c.sessions} 个会话 · ${n} 轮${partial?'，合并后重新统计':''}`)}
    ${sectionSwitch('analysis',analysisMode,{coverage:'场景与难度',tools:'工具与记忆',feel:'表达检查'})}</div>`;
  if(analysisMode==='feel'){
    const {questions,answers,signals}=expressionSignals(rows);
    return meta+`<section class="card qaBlock">
      ${subheading('对话表达检查','仅用本地规则定位值得试听或复读的原话和参考回复。提示不参与质检判定，也不影响导出。')}
      <div class="bxFacts"><div>平均原话字数<b>${questions}</b></div><div>平均回复字数<b>${answers}</b></div>
        <div>原话重复轮数<b>${signals['原话重复'].length}</b></div><div>超过 100 字的回复<b>${signals['回复较长'].length}</b></div></div>
      ${table(['提示','检查口径','涉及轮次','查看'],Object.entries(signals).map(([key,keys],i)=>[
        e(key),['忽略空白后出现相同原话，多轮承接可能合理','参考回复超过 100 个非空白字符，建议复读','参考回复包含工具目录中的英文名'][i],keys.length,keys.length?jump('signal',key,'查看题目'):'—']))}
      <h3>参考回复节选</h3><p class="muted">按回复长度从长到短列出前五轮。结合场景和用户要求判断表达是否自然。</p>
      ${Object.keys(rows).sort((a,b)=>[...String(rows[b].reply||'').replace(/\s/g,'')].length-[...String(rows[a].reply||'').replace(/\s/g,'')].length).slice(0,5).map(k=>`<div class="bxVoice">${qaBtn('open-row',k,'link',k)}<div><b>${e(rows[k].text)}</b><p>${e(rows[k].reply)}</p></div></div>`).join('')}
    </section>`;
  }
  if(analysisMode==='tools'){
    const tools=Object.entries(c.tools||{}).filter(([,v])=>v?.declared_turns||v?.requests);
    const source=Object.keys(rows).filter(k=>rows[k].sources?.length);
    return meta+`<div class="bxDash">
      ${!c.tools?'<section class="card qaBlock">'+subheading('正常路径工具请求','主表未提供完整工具规则，无法推算调用次数。')+'</section>':distribution('正常路径工具请求',Object.fromEntries(Object.entries(c.normal_calls||{}).map(([k,v])=>[k+' 次请求',v])),null,n,'共 '+(c.normal_requests||0)+' 次基准请求 · 可选工具涉及 '+(c.optional_turns||0)+' 轮')}
      ${distribution('上下文与来源',c.context||{},null,n,'明确记录来源的轮次共 '+source.length+' 轮')}
      <section class="card qaBlock bxFull">${subheading('工具覆盖','按正常路径统计。可选跳过、内部动作及重试不计入基准请求。点击英文名可查看声明该工具的题目。')}
      ${tools.length?table(['工具名','涉及轮数','基准请求','声明轮数'],tools.map(([k,v])=>[jump('tool',k,k),v.turns,v.requests,v.declared_turns])):hint(c.tools?'此批未声明外部工具。':'主表未提供完整工具规则，无法推算调用次数。')}
      ${c.unresolved_paths?.length?hint('以下轮次的工具路径尚待核实，未计入基准请求。'+c.unresolved_paths.join('、')):''}
      ${source.length?`<h3>记忆来源</h3>${table(['当前轮','来源轮'],source.map(k=>[qaBtn('open-row',k,'link',k),rows[k].sources.map(id=>rows[id]?qaBtn('open-row',id,'link',id):e(id)).join(' ')]))}`:''}
      </section></div>`;
  }
  const scenes=c.scenes||{}, quotas=section.quotas||j.quotas||j.summary?.quotas||{};
  const target=(axis,key)=>{
    if(partial)return '';
    const v=quotas[axis]?.[key];
    return Array.isArray(v)?v.join('–'):Number.isFinite(v)?String(v):'';
  };
  const coverage=j.insights?.coverage;
  const summary=partial?'':`<section class="card qaBlock bxPlan">
    <div><span>实际 / 计划轮次</span><b>${n} / ${e(j.target??'未指定')}</b></div>
    <div><span>指定功能覆盖</span><b>${coverage?.planned?e(coverage.designed)+' / '+e(coverage.planned):'未指定'}</b></div>
    <div><span>难度计划</span><b>${['低','中','高'].filter(k=>target('difficulty',k)).map(k=>k+' '+e(target('difficulty',k))).join(' · ')||'未指定'}</b></div>
    ${qaBtn('view',coverage?.gaps?.length?'查看功能缺口':'核对功能覆盖','pale','insights','right')}
  </section>`;
  const scale=Object.entries(c.difficulty||{});
  if(c.invalid_difficulty)scale.push(['未定档',c.invalid_difficulty]);
  const colors=['#247a60','#66b99b','#e5b660','#bbc7c2'];
  let deg=0;
  const stops=scale.map(([,v],i)=>`${colors[i%4]} ${deg}% ${deg+=100*v/n}%`);
  const donut=`<section class="card qaBlock bxData">${subheading('难度分布','按轮次统计 · 选择难度可查看对应题目')}
    <div class="bxDonutRow"><div class="bxDonut" style="background:conic-gradient(${stops.length?stops.join(','):'#edf3ef 0% 100%'})"><div><b>${n}</b>总轮数</div></div>
    <div>${scale.map(([key,v],i)=>`<button data-qa="browse" data-by="tier" data-id="${e(key)}" ${!v||key==='未定档'?'disabled':''}><i style="background:${colors[i%4]}"></i>${e(key)}${key==='未定档'?'':'难度'}<b>${e(v)} 轮</b><small>${Math.round(1000*v/n)/10}%</small></button>`).join('')}</div></div></section>`;
  const quota=key=>e(target('scenes',key)||'—');
  const tasks=Object.entries(M.scenes).map(([scene,names])=>[
    e(scene),quota(scene),e(scenes[scene]||0),
    names.map(k=>{
      const plan=target('tasks',k),label=k+' '+(c.tasks?.[k]||0)+(plan?' / '+plan:'');
      return c.tasks?.[k]?jump('task',k,label,'pale small'):tag(label,'ghost');
    }).join(' ')]);
  const lengths=Object.fromEntries(Object.entries(c.session_lengths||{}).map(([len,count])=>[len+' 轮会话',count]));
  return meta+summary+`<div class="bxDash">
    ${distribution('场景覆盖',scenes,'scene',n,'按轮次统计 · 选择场景可查看对应题目')}
    ${donut}
    <section class="card qaBlock bxFull">${subheading('场景与任务明细','二级任务显示实际轮数，有配额时同时标出计划轮数。')}
    ${table(['一级场景','计划轮数','当前轮数','二级任务与轮数'],tasks)}</section>
    ${distribution('评测维度',c.dimensions||{},null,n,'一轮可涉及多个维度，占比之和可能超过 100%。')}
    ${distribution('会话长度',lengths,null,c.sessions,'按会话统计')}
    </div>`;
}

function historyPage(m){
  const {r,j}=m;
  const header=`<div class="apart bxSection">${subheading('修订记录',j.changed.length+' 轮有改动 · '+j.isolated.length+' 轮隔离中 · 当前版本 '+j.version)}
    ${sectionSwitch('history',historyMode,{changes:'改动与裁决',timeline:'运行记录',rules:'经验与规则'})}</div>`;
  if(historyMode==='rules'){
    return header+`<div class="card qaBlock">${subheading('本批适用规则',j.rules.map(r=>r.id+' v'+r.version).join('、')||'本批没有附加规则')}
      <h3>本项目经验</h3>
      ${r.tips.map(t=>`<div class="qaHint"><b>${e(t.task+' · '+t.code)}</b>　${e(t.prevent)}<br>${e(t.allowed)}　·　${e(t.batches)} 批</div>`).join('')||'<p class="muted">暂无已确认的经验。</p>'}
      ${r.rules.map(x=>`<section class="qaRule"><div class="apart"><b>${e(x.id)}　v${e(x.version)}　${e(batchStatus(x.state))}</b>
      ${r.viewOnly?'':`<div class="actions">${qaBtn('suspend','暂停规则','line',x.id)}${x.version>1?qaBtn('rollback','回滚到观察','line',x.id):''}</div>`}</div>
      ${qaInfo('适用范围、对照验证与观察记录',r.versions.filter(v=>v.id===x.id))}</section>`).join('')}</div>`;
  }
  const when=h=>Number.isFinite(h.time)?new Date(h.time*1000).toLocaleString('zh-CN',{hour12:false}):'';
  if(historyMode==='timeline'){
    const p=j.performance||{}, phases={draft_ready:'首份题稿通过校验',blind_ready:'首个分组盲审完成',authored:'全部题稿通过校验',draft:'原稿合并',
      sealed:'整批盲审封存',qa:'全批质检',report:'首审包可下载',probe:j.first_check?.stage==='blind'?'首组盲审封存':'首组核验汇入'};
    return header+`<section class="card qaBlock">${subheading('运行概览',j.id+' · 流程版本 '+j.protocol.slice(0,12))}
      <div class="bxModels"><span>出题模型</span> ${e(j.models[0])}<i></i><span>质检模型</span> ${e(j.models[1])}</div>
      <div id="qaPerformance">${qaPerformance(j)}</div>
      <p class="muted">以下时间均从创建批次开始计算，各阶段可能并行，不能直接相加。</p>
      <div class="bxFacts">${Object.entries(p.milestones||{}).map(([key,v])=>`<div>${e(phases[key]||key)}<b>${timeLabel(v)}</b></div>`).join('')}</div>
      ${p.resubmissions?.length?table(['分组','交稿次数','上次交稿后等待时间'],p.resubmissions.map(x=>['第 '+e(x.group)+' 组','第 '+e(x.attempt)+' 次',x.gap_s==null?'未知':e(x.gap_s)+' 秒'])):''}
      ${j.author_returns?.length?returnTimeline(j):''}
      ${j.blind_groups_done?.length?qaInfo('按组完成的盲审',{'分组':j.blind_groups_done,'已盲审轮次':j.blind_group_turns}):''}
      ${j.first_check?qaInfo('首组独立核验记录',j.first_check):''}
      ${qaInfo('模型与独立会话回执',j.receipts)}
      ${j.numbering&&Object.keys(j.numbering).length?qaInfo('组内编号与整批编号',j.numbering):''}
    </section><section class="card qaBlock">${subheading('批次时间线','按版本从新到旧排列，展开可查看本次事件。')}
      ${[...j.history].reverse().map(h=>qaInfo('v'+h.version+'　'+when(h)+'　'+h.action,h.change||{})).join('')}</section>`;
  }
  const entries=j.history.filter(h=>h.change?.diff||h.change?.scope!==undefined||h.change?.reason||h.change?.selected||h.change?.proposal);
  const undo=j.undo&&m.writable&&['passed','reviewed','waiting','isolated'].includes(j.status);
  const candidates=m.available.map(k=>`<details><summary>${e(k)} · 待确认</summary>${qaProposal(j.candidates[k])}${qaBtn('open-row','查看并确认','pale',k,'arrow')}</details>`).join('');
  const designs=(j.design_history||[]).map(x=>`<details><summary>${e(x.key)} · 考点说明${x.status==='approved'?'已更新':'保留原设计'}</summary><p>${e(x.reason)}</p>
    ${qaDiff({说明:x.before},{说明:x.after||x.before})}${qaBtn('open-row','核对原题','link',x.key,'right')}</details>`).join('');
  // One row per affected turn. Keep the immutable event log in the timeline.
  const groups=new Map(),other=[];
  for(const h of entries.reverse()){
    const d=h.change, changes=Array.isArray(d.diff)?d.diff:[];
    const keyed=changes.length?changes:d.scope?[{key:d.scope}]:[];
    if(!keyed.length)other.push(h);
    for(const item of keyed){
      if(!groups.has(item.key))groups.set(item.key,[]);
      groups.get(item.key).push({h,item});
    }
  }
  for(const k of j.changed)if(!groups.has(k))groups.set(k,[]);
  const revisions=[...groups].sort(([a],[b])=>Number(m.grouped.has(b))-Number(m.grouped.has(a))).map(([k,items])=>{
    const row=j.rows[k],reason=items.find(x=>x.h.change.reason)?.h.change.reason;
    const issue=m.grouped.get(k)?.[0];
    const title=issue?.requirement?.goal||issue?.reason||reason||row?.text||items[0]?.h.action||'会话条件';
    return `<details class="bxTurnLog"><summary>
      <b>${e(qaNumber(k))}</b><span title="${e(title)}">${e(title)}</span>
      <small>${items.length?items.length+' 条记录':'修订记录'}</small>${row?qaBadge(m,k):''}</summary>
      ${row?qaBtn('open-row','查看本题','pale small',k,'right'):''}
      ${items.map(({h,item})=>{
        const d=h.change;
        return `<div class="bxEdit">
          <div class="apart"><b>${e(h.action)}</b><small>版本 ${e(h.version)} · ${e(when(h))}</small></div>
          ${d.reason?`<p>${e(d.reason)}</p>`:''}
          ${d.linked?.length?`<p>关联轮次　${e(d.linked.map(qaNumber).join('、'))}</p>`:''}
          ${item.before!==undefined||item.after!==undefined?qaDiff(item.before,item.after):qaInfo('查看记录',d)}
        </div>`;
      }).join('')}
    </details>`;
  }).join('');
  const batchEvents=other.length?`<details><summary>批次记录（${other.length}）</summary>
    ${other.map(h=>qaInfo('版本 '+h.version+' · '+h.action,h.change)).join('')}</details>`:'';
  return header+`<section class="card qaBlock">
    <div class="apart">${subheading('题稿与裁决','展开题目查看每次修改的依据和前后差异。')}
      ${undo?qaBtn('undo','撤销上次修订','line','','undo'):''}</div>
    ${j.normalizations?.length?qaInfo('首稿预校记录 · 按组内题号，不计入自动修正',j.normalizations):''}
    ${candidates}${designs}${revisions}${batchEvents}
    ${!candidates&&!designs&&!revisions&&!batchEvents&&!j.normalizations?.length?noData('尚未修订题稿','出题退回、模型耗时和分组进度可在运行记录中查看。','history',qaBtn('history-mode','查看运行记录','pale','timeline')):''}
    </section>`;
}

function exportPage(m){
  const {r,j}=m;
  const initial=j.initial_report, available=!!j.exportable&&!r.running;
  const reason=r.running?'当前任务正在运行，请等待本次检查完成。':j.protocolCurrent===false?'请使用创建该批次的版本继续处理。':
    j.mode==='audit'?'只读审校仅提供核验结果，不能正式导出。':j.purpose!=='production'?groupTitle(j)+'仅供核对。请使用通过质检的生产批次正式导出。':
    j.provider!=='native'?'外接模型结果仅供核验。':j.issues.length?'尚有 '+j.issues.length+' 项问题待处理。':
    j.status==='author_rejected'?'出题已退回，尚无完整原稿。':!available?'当前版本仍需完整质检、回执及规则核对。':'';
  const packs=[
    ['initial','file','首审原稿与报告','只读保存首次质检的题稿、主表与逐轮报告。包含当时的待办，后续修改不会覆盖原稿。',r.running?'请等待本次检查结束后再下载。':initial?'首次审核 · 版本 '+initial.version+' · '+initial.checked+' 轮':(j.mode!=='create'?'仅新建评测集时生成首审包。':!j.report_first?'本批次未启用独立首审包。':'整批完成首次质检后即可下载。'),'下载首审包',initial&&!r.running],
    ['work','book','正式评测集','查看 Excel 和质检摘要，保留底稿与校验清单。多人身份和预置记忆按需附带。此包未做平台离线预检。',reason||'当前版本已通过整批质检。','导出评测集',available],
    ...(j.insights?.memory?.preload?.length?[['preload','user','预置记忆','只含初始化所需的 Excel 与 JSON。可单独交给环境准备人员。',reason||'下载前重新核对当前版本与记忆授权。','导出预置记忆',available]]:[]),
    ['formal','box','平台导入包','解压后按编号导入每个 JSON 一次。需要身份映射或预置记忆时，另下载同版本评测集。',!j.platformReady?j.platformReason||'需要匹配版本的平台离线校验环境。':reason||'导出时核验平台版本和离线导入结果，通过后下载。','校验并导出平台包',available&&j.platformReady]
  ];
  const examined=!!m.rows.length&&m.rows.every(k=>j.blind[k]&&j.review[k]);
  const passed=j.status==='passed'&&!j.issues.length;
  const gates=[
    [j.turns===j.target&&j.turns?'原稿轮数与目标一致':'等待完整原稿',!!j.turns&&j.turns===j.target],
    [examined?'逐轮盲审与开卷结论齐全':'等待完整质检记录',examined],
    [passed?'所有阻断问题已解决':j.issues.length?'待处理 '+j.issues.length+' 个问题':'尚未整批通过',passed],
    [available?'正式交付条件通过':'暂不满足正式交付条件',available]
  ];
  const packCard=([kind,ico,title,text,note,label,enabled])=>`<section class="qaBlock card bxPack">
    <div class="apart"><h2>${e(title)}</h2>${tag(enabled?(kind==='formal'?'可发起校验':'可下载'):'暂不可用',enabled?'mint':'ghost')}</div>
    <p>${e(text)}</p>${note&&(!enabled||kind==='initial')?`<small>${e(note)}</small>`:''}
    ${qaBtn('download',kind==='work'?'导出正式评测集':label,enabled&&kind==='work'?'primary':'line',kind,'down',!enabled)}
    </section>`;
  const primary=packs.filter(([id])=>['work','formal'].includes(id));
  const extra=packs.filter(([id])=>id==='initial'?!!initial:id==='preload');
  const pending=j.issues.length,turns=new Set(j.issues.map(q=>q.key).filter(k=>j.rows[k])).size;
  const todo=pending?`${pending} 项待处理${turns?'，涉及 '+turns+' 轮':''}`:'';
  const canReview=pending&&!r.running&&m.rows.length;
  return `<section class="card qaBlock apart bxDelivery">
      ${subheading(available?'可以正式交付':canReview?todo:'暂不能正式交付',
        '共 '+j.turns+' 轮 · 已通过 '+m.counts.passed+' 轮'+(reason&&!(canReview&&reason.startsWith('尚有'))?' · '+e(reason):''))}
      ${canReview?qaBtn('count',j.mode==='audit'?'查看问题':'前往处理','primary','issues','right'):qaBtn('view','返回质检工作台','line','issues','left')}
    </section>
    ${available?`<div class="bxPacks bxPrimary">${primary.map(packCard).join('')}</div>`:''}
    ${extra.length?`<details class="card qaBlock bxExtra"><summary>其他导出选项</summary><div class="bxPacks bxPrimary">${extra.map(packCard).join('')}</div></details>`:''}
    <details class="card qaBlock bxExtra"><summary>正式交付检查</summary>
      <div class="bxGates">${gates.map(([text,ok])=>`<div class="${ok?'done':''}">${icon(ok?'circle':'clock')} ${e(text)}</div>`).join('')}</div>
      ${available?'':`<div class="bxPacks bxPrimary">${primary.map(packCard).join('')}</div>`}
    </details>`;
}

function qualityRender(){
  const m=qaModel(), j=m.j;
  qaRoute(j.id);
  $('#nav').innerHTML=batchNav();
  const issueView=()=>m.rows.length?qaMetrics(m)+`<div class="qaGrid">${qaSidebar(m)}<section id="qaDetail" class="card qaBlock"></section></div>`:groupProgress(j);
  const page={issues:issueView,library:batchLibrary,sample:sampling.page,analysis:analysisPage,insights:inspection.page,history:historyPage,export:exportPage}[batchView];
  const split=j.separateGroups?.length&&['library','analysis'].includes(batchView);
  const switcher=split?`<div class="apart bxGroupSwitch">
    <div><strong>分组查看 · 仅限原稿</strong><p>各组无法合并，题号和统计仅限当前分组。全批共保存 ${e(j.savedTurns)} 轮。</p></div>
    <select id="savedGroup" aria-label="选择已保存分组">${j.separateGroups.map(g=>opt(g.group,batchRows(j).group,'第 '+g.group+' 组 · '+g.analytics.turns+' 轮')).join('')}</select>
    </div>`:'';
  const analysisNav=['analysis','insights'].includes(batchView)?`<div class="bxSwitch bxSubnav">
    ${['analysis','insights'].map(id=>`<button data-qa="view" data-id="${id}" aria-pressed="${batchView===id}">${id==='analysis'?'覆盖分析':'专项检查与质量报告'}</button>`).join('')}
  </div>`:'';
  $('#quality').innerHTML=qaHeader(m)+analysisNav+switcher+page(m);
  if(batchView==='sample')sampling.render();
  if(batchView==='insights')inspection.render(m);
  if($('#qaDetail'))qaList(m);
  if($('#bookTable'))drawBook(m);
}
