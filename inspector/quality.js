'use strict';
// All changes are bound to the server's job id and revision. The static editor
// in app.js is a different document, even when the same table was imported.
let qualityState, qualityKey, qualityFilter='', qualityScene='', qualityTimer;
let qaQuery='', qaSample=null, qaChosen=new Set(), qaDialog=null, qaEpoch=0;
const statusNames={author_rejected:'出题已退回',pending:'待原生任务',repair:'待修订',waiting:'待人工裁决',isolated:'已隔离',
  passed:'已通过复检',read_only:'只读报告',paused:'技术暂停',active:'已启用',observing:'观察中',preview:'待确认修订',
  suspended:'已暂停',failed:'验证失败'};
const qaFields={predicate:'判定条件',all:'同时满足',any:'任一满足',value:'目标值',condition:'执行条件',text:'用户原话',task:'二级任务',reply:'参考回复',review:'复核依据',difficulty:'难度',primary:'主考维度',context:'上下文',
  points:'正负判据',basis:'定档依据',tool_policy:'工具设置',branches:'条件分支',completion:'完成条件',completion_review:'完成依据',
  sources:'记忆来源',evidence:'证据',normal:'正常路径',tool_semantics:'工具语义',tool_score_groups:'工具评分组',rules:'执行约束'};
const qaInfo=(title,value)=>`<details><summary>${e(title)}</summary><pre>${pretty(value)}</pre></details>`;
const qaBtn=(action,name,kind='line',id='',ico='',disabled=false)=>`<button class="${kind}" data-qa="${action}" data-id="${e(id)}" ${disabled?'disabled':''}>${icon(ico)}${e(name)}</button>`;
const qaApplyLabel=()=>qaChosen.size?'应用所选（'+qaChosen.size+'）':'应用所选';
const qaLabels={all:'全部轮次',passed:'已通过',preview:'待修正',manual:'待裁决',unseen:'待质检'};
function qaRoute(id) {
  const url=new URL(location.href);
  if(id)url.searchParams.set('job',id);
  else url.searchParams.delete('job');
  history.replaceState(null,'',url);
}
function qaCanLeave(){
  return !$('#qaReason')?.value.trim() || confirm('尚未提交裁决依据。放弃本次填写吗？')
}
function qaBrowseAll(){
  qualityFilter=qualityScene=qaQuery='';
  qaSample=null;
}
function qaSchedule(host,epoch) {
  clearTimeout(qualityTimer);
  if(host!==$('#quality') || !qualityState?.configured || epoch!==qaEpoch)return;
  qualityTimer=setTimeout(async ()=>{
    if(host!==$('#quality') || epoch!==qaEpoch)return;
    if(waiting || document.hidden || modal.open || $('#qaReason')?.value.trim())return qaSchedule(host,epoch);
    const j=qualityState.current;
    if(!j)return qualityLoad();
    try{
      // A lightweight read avoids passing the entire batch through the UI every few seconds.
      const res=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json','X-Bumi':tok},
        body:JSON.stringify({action:'quality',sid,version:S.version,op:'poll',job:j.id})});
      if(!res.ok)throw Error('未能读取进度');
      const update=await res.json();
      if(epoch!==qaEpoch || host!==$('#quality'))return;
      if(!modal.open&&!waiting&&!$('#qaReason')?.value.trim()){
        if(update.version!==j.version||!!update.running!==!!qualityState.running||update.status!==j.status)
          return qualityLoad({job:j.id});
        if(JSON.stringify(update.progress)!==JSON.stringify(j.progress)){
          j.progress=update.progress;
          $('#qaProgress').innerHTML=qaProgress(j);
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
    if(qaDialog&&modal.open)modal.close();
    qaDialog=null;
    const switched=answer.current?.id!==qualityState?.current?.id;
    if(switched){qualityKey=undefined;qaBrowseAll()}
    if(switched||answer.current?.version!==qualityState?.current?.version){
      qaChosen.clear();
      qaSample=null;
    }
    qualityState=answer;
    host.className='quality';
    if(!answer.configured) {
      host.innerHTML=`<div class="card qaBlock"><h2>打开双模型批次</h2>
      <p>此窗口只连接了本地文件工具。请用原任务的工作目录和项目名启动检测器，再进入批次质检。</p>
      <pre>python scripts/inspector.py --quality-root 工作目录 --project 项目名</pre>
      <p>要从浏览器继续原生任务，可在启动时添加 --allow-native-run。</p></div>`;
      return
    }
    if(!answer.current) {
      host.innerHTML=`<div class="card qaBlock apart"><h2>当前项目还没有双模型任务</h2>${qaBtn('refresh','刷新')}</div>`;
      return
    }
    qaRoute(answer.current.id);
    qualityRender();
    if(values.op && values.op!=='show'){
      const messages={apply:'已应用选定的修订',edit:'已保存修改',flag:'问题已反馈',decide:'已保存裁决',resume:'已提交继续执行请求'};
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
        const label=Array.isArray(a)?'第 '+(Number(key)+1)+' 项':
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
function qaChanges(entry){
  const diff=(entry.change.diff||[]).map(row=>`<h3>${e(row.key)}</h3>${qaDiff(row.before,row.after)}`).join('');
  return diff?`<details><summary>版本 ${entry.version}　${e(entry.action)}</summary>${diff}</details>`:qaInfo('版本 '+entry.version+'　'+entry.action,entry.change)
}
function qaProposal(item){
  const linked=item.linked?.length?'关联轮次　'+item.linked.join('、'):'';
  const caseDiff=qaDiff(item.case_before,item.case_after);
  return `<section class="qaProposal"><div class="apart">
    <h3>${icon('edit')} 修订预览</h3> ${tag(item.kind==='rewrite'?'A 重新设计':'局部修正','mint')}</div>
    ${qaDiff(item.before,item.after)}${caseDiff?'<h3>同时调整会话条件</h3>'+caseDiff:''}
    ${linked?'<p class="qaLinks">'+e(linked)+'</p>':''}
    ${qaInfo('完整原稿',item.before)}${qaInfo('完整候选稿',item.after)}</section>`;
}
function qaModel(){
  const r=qualityState,j=r.current, candidates=j.candidates||{}, rows=Object.keys(j.rows);
  const grouped=new Map();
  for(const finding of j.issues){
    if(!grouped.has(finding.key))grouped.set(finding.key,[]);
    grouped.get(finding.key).push(finding)
  }
  const writable=!!j.editable&&!r.running;
  const available=Object.keys(candidates).filter(k=>j.rows[k]);
  const approved=['passed','read_only','waiting','preview','isolated'].includes(j.status);
  const state=k=>!approved?'unseen':candidates[k]?'preview':grouped.has(k)||j.isolated.includes(k)?'manual':
    j.review[k] && j.blind[k]?'passed':'unseen';
  const counts={all:rows.length,passed:0,preview:0,manual:0,unseen:0};
  for(const k of rows)counts[state(k)]++;
  const all=[...new Set([...grouped.keys(),...available,...rows])];
  return {r,j,grouped,rows,all,candidates,available,state,counts,writable}
}
function qaProgress(j){
  const stage=j.progress||{}, done=Number(stage.done)||0, total=Number(stage.total)||j.target||0;
  const pct=total?Math.max(0,Math.min(100,100*done/total)):0;
  const unit=['分组出题','核对合并后的题号与依赖','首组独立质检'].includes(stage.stage)?'组':'轮';
  if(!stage.stage)return '';
  return `<div class="qaProgress"><span>${e(stage.stage)}</span>
      <div class="qaTrack"><i style="width:${pct}%"></i></div><span>${done} / ${total} ${unit}</span></div>`;
}
function qaHeader(m){
  const {r,j,counts,available,writable}=m;
  const status=r.running?'处理中':statusNames[j.status]||j.status;
  const native=r.native&&j.provider!=='custom';
  const canRun=!r.running&&j.protocolCurrent!==false&&['pending','repair','paused'].includes(j.status);
  const exportable=!!j.exportable&&!r.running;
  const canApply=writable&&j.status==='preview'&&available.length;
  const counters=Object.entries(qaLabels).map(([key,label])=>{
    const selected=qualityFilter===(key==='all'?'':key)&&!qaSample;
    const sym={all:'book',passed:'circle',preview:'edit',manual:'user',unseen:'clock'}[key];
    return `<button class="qaMetric qaMetric-${key}" data-qa="count" data-id="${key}" aria-pressed="${selected}">
      <span>${icon(sym)}${label}</span><strong>${counts[key]}</strong></button>`;
  }).join('');
  const tools=[canApply?qaBtn('all','一键应用全部（'+available.length+'）','primary','','circle'):'',
    qaBtn('sample','自主抽检','line','','search',!counts.passed),
    qaBtn('download','导出评测集',exportable?'primary':'line','work','down',!exportable),
    j.platformReady?qaBtn('download','导出平台包','line','formal','box',!exportable):''].join('');
  const note=j.protocolCurrent===false?'此任务使用旧版，请重新建批核验。':j.provider==='custom'?'外接模型任务仅供核验，不能正式导出。':j.mode==='audit'?'只读审校不会改动原题。':j.purpose!=='production'?'此批用于演示或验证，不能正式导出。':
    !exportable?'整批质检通过后可导出。':!j.platformReady?'可导出主表、底稿与报告。平台包需另配校验环境。':'导出评测集包含主表、底稿与报告。导入评测平台请选择平台包。';
  const type={production:'生产批次',demo:'演示',development:'开发验证',holdout:'独立验收'};
  return `<section class="qaTop">
    <div class="apart">
      <div class="qaOver">${e(type[j.purpose]||'双模型任务')}　/　${e(j.id.slice(0,8))}　·　版本 ${j.version}</div>
      <div class="actions"><small id="qaSync" role="status"></small><select aria-label="切换批次" id="qaJob">${r.jobs.map(x=>opt(x.id,j.id,x.title+' · '+x.id.slice(0,6))).join('')}</select>${qaBtn('refresh','刷新','line','','refresh')}</div>
    </div>
    <div class="apart qaHero">
      <div class="actions"><h1>${e(j.title)}</h1>${tag(status,j.status==='passed'?'mint':r.running?'info':'review')}</div>
      <div class="actions">${tools}</div>
    </div>
    <div class="apart qaSummary"><span>出题 A　${e(j.models[0])}　·　质检 B　${e(j.models[1])}　·　目标 ${e(j.target??'待定')} 轮</span><span>${e(note)}</span></div>
    <div id="qaProgress" role="status">${qaProgress(j)}</div>
    ${j.error?`<p class="qaCall">${e(j.error)}</p>`:''}
    ${canRun?`<div class="actions">${native?qaBtn('resume','继续原生任务','primary'):'请在相同项目中继续运行 dual.py run '+e(j.id)}<span>裁决保存后仍需复检。</span></div>`:''}
    ${m.grouped.has('')?`<div class="qaCall">整批存在待处理问题。${qaBtn('related','查看批次问题','link')}</div>`:''}
    ${j.status==='author_rejected'&&j.author_returns?.length?qaInfo('出题退回记录与原因',j.author_returns):''}
  </section>
  <div class="qaMetrics card">${counters}</div>`
}
function qaSidebar(m){
  const {j,counts,writable}=m;
  const filters=[['','全部轮次'],['passed','已通过'],['preview','待修正'],['manual','待裁决'],['unseen','待质检'],
    ['issues','有问题'],['human','需人工判断'],['isolated','当前隔离'],['changed','已修订'],...Object.entries(j.categories||{})];
  const select=qualityFilter;
  return `<aside class="card qaBlock qaSidebar">
    <div class="apart"><h3>逐题核对</h3><small id="qaCount"></small></div>
    ${qaSample?`<div class="qaSampling apart">抽检 ${qaSample.length} 轮${qaBtn('end-sample','退出抽检','link')}</div>`:''}
    <div class="qaSearch">${icon('search')}<input id="qaQuery" type="search" value="${e(qaQuery)}" placeholder="查题号、原话或问题" aria-label="搜索轮次"></div>
    <div class="qaPick"><select id="qaFilter" aria-label="筛选轮次">${filters.map(([v,n])=>opt(v,select,n)).join('')}</select>
      <select id="qaScene" aria-label="筛选场景">${opt('',qualityScene,'全部场景')}${opts([...new Set(Object.values(j.scope))],qualityScene)}</select></div>
    ${counts.preview&&writable&&j.status==='preview'?`<div class="qaSelectArea apart"><label><input type="checkbox" id="qaMarkAll">全选可修项</label>${qaBtn('selected',qaApplyLabel(),'pale small','','',!qaChosen.size)}</div>`:''}
    <div class="qaKeys"></div>
  </aside>`;
}
function qaList(m,keepScroll=false){
  const {j,all,grouped,candidates,state,writable}=m;
  const q=qaQuery.trim().toLowerCase();
  const keys=(qaSample||all).filter(k=>{
    const risks=grouped.get(k)||[];
    if(qualityScene&&j.scope[k]!==qualityScene)return false;
    if(q&&![k,j.rows[k]?.text,j.rows[k]?.task,...risks.flatMap(i=>[i.code,i.reason])].some(v=>String(v||'').toLowerCase().includes(q)))return false;
    if(!qualityFilter)return true;
    if(qualityFilter==='issues')return risks.length>0;
    if(qualityFilter==='changed')return j.changed.includes(k);
    if(qualityFilter==='isolated')return j.isolated.includes(k);
    if(qualityFilter==='human')return risks.some(i=>i.decision==='human');
    if(Object.hasOwn(j.categories||{},qualityFilter))return risks.some(i=>i.category===qualityFilter)||j.advice?.some(i=>i.key===k&&i.category===qualityFilter);
    return k&&state(k)===qualityFilter;
  });
  if(!keys.includes(qualityKey))qualityKey=keys[0];
  $('#qaCount').textContent=keys.length+' 项';
  const host=$('.qaKeys'), top=host.scrollTop;
  host.innerHTML=keys.map(k=>{
    const mode=state(k), row=j.rows[k], checked=qaChosen.has(k);
    const eligible=writable&&j.status==='preview'&&candidates[k];
    const label=j.isolated.includes(k)?'隔离中':qaLabels[mode];
    return `<div class="qaEntry ${k===qualityKey?'current':''}">
      ${eligible?`<input type="checkbox" data-mark="${e(k)}" aria-label="选择 ${e(k)}" ${checked?'checked':''}>`:''}
      <button data-qa="key" data-id="${e(k)}" aria-pressed="${k===qualityKey}">
        <span class="apart"><b>${e(k||'批次问题')}</b>${tag(label,{preview:'review',passed:'mint',manual:'pending',unseen:'ghost'}[mode])}</span>
        <span class="qaExcerpt">${e(row?.text||grouped.get(k)?.[0]?.reason||'')}</span>
      </button></div>`
  }).join('')||'<p class="qaSummary">没有匹配的轮次</p>';
  const cur=host.querySelector('.current');
  if(keepScroll)host.scrollTop=top;
  if(cur&&(cur.offsetTop<host.scrollTop||cur.offsetTop+cur.offsetHeight>host.scrollTop+host.clientHeight)){
    host.scrollTop=cur.offsetTop-(host.clientHeight-cur.offsetHeight)/2
  }
  qaSyncSelection();
  $('#qaDetail').innerHTML=qualityKey===undefined?noData(j.turns?'没有匹配项':'等待题稿',j.turns?'试试其他筛选条件。':'题稿就绪后，可在这里逐题核对。','book'):qaDetail(m,qualityKey);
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
function qaDetail(m,k){
  const {r,j,grouped,candidates,writable}=m;
  const row=j.rows[k]||{}, a=j.plans[k]||{}, b=j.review[k]||{}, risks=grouped.get(k)||[],
    candidate=candidates[k], decided=j.decisions[k], kinds=j.categories||{};
  const reviewable=writable&&['waiting','isolated','preview'].includes(j.status)&&risks.length>0&&!candidate&&j.mode!=='audit'&&j.purpose!=='holdout';
  const related=new Set(row.sources||[]), history=[];
  const sid=k?.split('/')[0];
  for(const [id,item] of Object.entries(j.rows)){
    if(item.sources?.includes(k))related.add(id);
    if(sid&&id.split('/')[0]===sid&&id!==k){
      related.add(id);
      if(Number(id.split('/T')[1])<Number(k.split('/T')[1]))history.push(item.text)
    }
  }
  const impact=[...related].filter(x=>x in j.rows);
  const evidence={此前用户原话:history,本轮提供的可见事实:j.visible[k]||[],会话判定依据:j.goals[sid]||{}};
  const blocked=j.protected?.includes(k)||j.protected?.includes(sid)||j.isolated.includes(k);
  const actions=k&&writable&&blocked?tag('受保护或隔离中','ghost'):k&&writable?[
    qaBtn('flag','反馈问题','line','','note'),qaBtn('edit','手动编辑','line','','edit'),
    candidate&&j.status==='preview'?qaBtn('single','应用本题','primary','','circle'):''
  ].join(''):'';
  const options=[['author','采纳出题意见并复核'],['reviewer','采纳质检意见并修正'],['supply','补充依据并复检'],['custom','指定修法'],['isolate','暂时隔离']];
  if(k&&j.mode==='create'&&!blocked)options.push(['regenerate','按原能力重出']);
  return `<div class="apart"><div class="qaOver">${e([k||'批次',j.scope[k],row.task,row.difficulty?row.difficulty+'难':null].filter(Boolean).join('　/　'))}</div>
    <div class="actions">${actions}</div></div>
    <h2>${e(row.text||(k===''?'查看批次问题':'当前筛选没有对应题目'))}</h2>
    ${row.reply?`<div class="qaReply"><b>参考回复</b><div>${e(row.reply)}</div></div>`:''}
    ${[...risks,...(j.advice||[]).filter(q=>q.key===k)].map(q=>`<div class="qaCall"><strong>${e([kinds[q.category]||'问题',q.severity,q.code,Object.hasOwn(qaFields,q.field)?qaFields[q.field]:q.field].filter(Boolean).join(' · '))}</strong><p>${e(q.reason)}</p>${q.contract_note?'<p>'+e(q.contract_note)+'</p>':''}${q.impact&&q.impact!==q.reason?('影响　'+e(q.impact)+'<br>'):''}${q.example?'反例或实值　'+pretty(q.example)+'<br>':''}${q.fix?'建议　'+e(q.fix):''}</div>`).join('')}
    ${candidate?qaProposal(candidate):''}
    ${k?qaInfo('可见上下文与会话目标',evidence):''}
    ${impact.length?'<div class="qaLinks">同会话及直接关联轮次</div><div class="actions">'+impact.map(x=>qaBtn('related',x,'line',x)).join('')+'</div>':''}
    <div class="qaPair"><div><h3>A　出题依据</h3>${e(a.claim||row.review||'暂无设计')}<p>${e(a.evidence)}</p>${e(a.alternative)}</div>
    <div><h3>B　质检依据</h3>${e(j.blind[k]?.value?.expect||'尚未封存')}<p>${e(b.counterexample)}</p>${e(b.fair)}<p>${e(b.basis)}</p></div></div>
    ${decided?`<div class="qaCall">已记录　${e(decided.reason)} · 仅本次</div>`:''}
    ${reviewable?`<section class="qaDecide"><h3>人工裁决</h3><label for="qaReason">裁决依据与适用范围</label>
    <textarea id="qaReason" maxlength="1500" rows="3" placeholder="说明适用的原话、业务条件及应保留的合法例外"></textarea>
    <div class="actions">${options.map(([v,n])=>qaBtn('decide',n,'line',v)).join('')}</div>
    <small>决定仅对当前版本生效。保存后仍须复检，不能跳过明确错误或改写受保护内容。</small></section>`:''}
${j.briefs?.[k]||j.request?qaInfo('原始建集要求与分组目标',j.briefs?.[k]||j.request):''}
    ${a.claim?qaInfo(j.mode==='create'?'出题前冻结的考点和证据':'本轮能力与证据',a):''}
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
    ${qaInfo('完整题稿与判据',row)}${qaInfo('独立初审与反例',j.blind[k])}${qaInfo('条件变换',j.probes[k])}`
}
function qaFooter({r,j}){
  const changed=j.history.filter(h=>h.change.diff||h.change.scope!==undefined);
  const rules=j.rules.map(r=>r.id+' v'+r.version).join('、')||'未加载附加规则';
  return `<div class="qaBlock card qaFooter">
    <div class="apart"><h2>批次记录</h2>
      ${j.undo&&j.editable&&!r.running&&['passed','waiting','isolated'].includes(j.status)?qaBtn('undo','撤销上次修订'):''}</div>
    <div class="qaSummary">${j.changed.length} 轮已修订　·　${j.isolated.length} 轮已隔离　·　${j.issues.length} 个待处理问题　·　${(j.advice||[]).length} 条非阻断建议</div>
    <div class="qaSummary">适用规则　${e(rules)}　·　流程版本 ${e(j.protocol.slice(0,12))}</div>
    ${qaInfo('场景、难度、配额与受影响轮次',j.summary)}
    ${j.first_check?qaInfo('首组质检记录（'+j.first_check.turns+' 轮，'+j.first_check.issues.length+' 个问题）',j.first_check):''}
    ${j.sample?'<p>首组样本　'+e(j.sample)+'</p>':''}
    ${j.status!=='author_rejected'&&j.author_returns?.length?qaInfo('出题退回记录与原因',j.author_returns):''}
    ${changed.map(qaChanges).join('')}
    ${qaInfo('完整任务记录',j.history)}${qaInfo('模型、独立会话与输入摘要',j.receipts)}</div>
    <div class="qaBlock card qaFooter"><h2>本项目经验与规则</h2>
    ${r.tips.map(t=>`<div class="qaHint"><b>${e(t.task+' · '+t.code)}</b>　${e(t.prevent)}<br>${e(t.allowed)}　·　${t.batches} 批</div>`).join('')||'<p>暂无已确认的经验。</p>'}
  ${r.rules.map(x=>`<section class="qaRule"><div class="apart"><b>${e(x.id)}　v${x.version}　${e(statusNames[x.state])}</b>
  <div class="actions">${qaBtn('suspend','暂停规则','line',x.id)}${x.version>1?qaBtn('rollback','回滚到观察','line',x.id):''}</div></div>
  ${qaInfo('适用范围、对照验证与观察记录',r.versions.filter(v=>v.id===x.id))}</section>`).join('')}</div>`;
}

function qualityRender(){
  const m=qaModel();
  $('#quality').innerHTML=qaHeader(m)+`<div class="qaGrid">${qaSidebar(m)}<section id="qaDetail" class="card qaBlock"></section></div>`+qaFooter(m);
  qaList(m)
}
function qaModal(title,body,action,payload,label){
  qaDialog={job:qualityState.current.id,revision:qualityState.current.version,action,payload};
  showDialog(title,body,qaBtn(action,label,'primary'),true);
  modal.classList.add('qaModal')
}
modal.addEventListener('close',()=>{qaDialog=null});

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

function qaSampleDialog(m){
  const keys=m.rows.filter(k=>m.state(k)==='passed');
  if(!keys.length)return;
  qaModal('自主抽检',
    `<p>从已自动质检通过的轮次中随机抽取，可按场景缩小范围。保留原题号与关联内容，查看不会改变题稿或导出状态。</p>
    <div class="qaPair qaInputs"><label>场景<select id="qaSampleScene">${opt('','','全部场景')}${opts([...new Set(keys.map(k=>m.j.scope[k]))],'')}</select></label>
    <label>抽检轮数<input type="number" min="1" max="${keys.length}" id="qaSize" value="${Math.min(10,keys.length)}"></label></div>
    <p class="muted" id="qaPool">可抽检 ${keys.length} 轮</p>`,'draw',{keys},'开始抽检')
}
function qaPool(){
  const scene=$('#qaSampleScene').value;
  return qaDialog.payload.keys.filter(k=>!scene||qualityState.current.scope[k]===scene)
}
function qaDraw(){
  const pool=qaPool(), n=$('#qaSize').valueAsNumber;
  if(!Number.isInteger(n)||n<1||n>pool.length)throw Error('请填写 1 至 '+pool.length+' 的整数');
  for(let i=0;i<n;i++){
    const idx=i+Math.floor(Math.random()*(pool.length-i));
    [pool[i],pool[idx]]=[pool[idx],pool[i]]
  }
  qaBrowseAll();qaSample=pool.slice(0,n);qualityKey=qaSample[0];modal.close();qualityRender()
}

function qaEdit(j,k){
  const t=j.rows[k],dim={reply:'回复质量',intent:'意图理解',tools:'工具决策',context_memory:'上下文与记忆'};
  const locked=column=>!!j.columns?.length&&!j.columns.includes(column);
  const textarea=(label,id,value,rows=2,off=false)=>`<label>${e(label)}<textarea rows="${rows}" id="${e(id)}" ${off?'readonly':''}>${e(value)}</textarea></label>`;
  const fields=Object.entries(t.points||{}).filter(([name])=>Object.hasOwn(dim,name)).map(([name,points])=>points.map((p,i)=>{
    const prefix=dim[name]+' · '+(i+1);
    return `<div class="qaPair">${textarea(prefix+' 正向','yes-'+name+i,p.yes??p[0],2,locked('H'))}${textarea(prefix+' 负向','no-'+name+i,p.no??p[1],2,locked('I'))}</div>`
  }).join('')).join('');
  const more=['tool_policy','branches','basis','rules','tool_semantics','tool_score_groups','normal','evidence','sources'].filter(n=>Object.hasOwn(t,n));
  qaModal('手动编辑 · '+k,`<div class="qaInputs">
    ${hint('当前编辑原稿。保存后，旧建议需要重新核验。请保留考点、关联引用与授权边界。')}
    ${j.columns?.length?hint('本批仅允许修改主表 '+e([...j.columns].join('、'))+' 列。其余列及配套规则只读。'):''}
    ${j.candidates?.[k]?'<details><summary>查看本题修订建议</summary>'+qaProposal(j.candidates[k])+'</details>':''}
    ${textarea('用户原话'+(j.mode!=='create'?'（已有题面只读）':''),'qaText',t.text,3,j.mode!=='create'||locked('F'))}
    ${textarea('参考回复','qaReply',t.reply,2,locked('G'))}
    <label>难度<select id="qaDifficulty" ${locked('D')?'disabled':''}>${opts(['低','中','高'],t.difficulty)}</select></label>
    ${fields?'<details><summary>编辑正负答分点</summary>'+fields+'</details>':''}
    ${more.length?'<details><summary>编辑工具、分支与其他条件</summary>'+more.map(f=>textarea(qaFields[f]+(typeof t[f]==='string'?'':'（JSON）'),'advanced-'+f,fmt(t[f]),4,!!j.columns?.length)).join('')+'</details>':''}
    ${textarea('本轮复核依据','qaReview',t.review||'')}
    ${textarea('修改原因（必填，未改动复核依据时也将用作本轮依据）','qaWhy','')}
    </div>`,'confirm-edit',{key:k,more},qualityState.native&&j.provider!=='custom'?'保存并复检':'保存修改')
}
function qaEdited(j,{key,more}){
  const row=j.rows[key], t=structuredClone(row);
  const take=(id,orig)=>{const area=document.getElementById(id);return area.value===area.defaultValue?orig:area.value};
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
function qaFlag(j,k){
  qaModal('反馈问题 · '+k,`<div class="qaInputs"><p>${e(j.rows[k].text)}</p>
    ${hint('提交后暂停本批导出，反馈会交给出题角色处理。修订稿仍需确认，整批复检通过后才能导出。')}
    <label>问题与修订建议<textarea id="qaWhy" rows="5" maxlength="1500" placeholder="请写明原话、可能误判的情形和建议修法"></textarea></label></div>`,'confirm-flag',{key:k},'提交反馈')
}

document.addEventListener('input',ev=>{
  if(ev.target.id==='qaQuery'){
    if(!qaCanLeave()){ev.target.value=qaQuery;return}
    qaQuery=ev.target.value;qaList(qaModel())
  }
});
document.addEventListener('change',ev=>{
  const t=ev.target;
  if(t.id==='qaJob'){
    if(!qaCanLeave()){t.value=qualityState.current.id;return}
    qualityLoad({job:t.value})
  }
  if(t.id==='qaScene'||t.id==='qaFilter'){
    if(!qaCanLeave()){t.value=t.id==='qaScene'?qualityScene:qualityFilter;return}
    if(t.id==='qaScene')qualityScene=t.value;
    else qualityFilter=t.value;
    qualityRender()
  }
  if(t.id==='qaSampleScene'){
    const count=qaPool().length;
    $('#qaPool').textContent='可抽检 '+count+' 轮';
    $('#qaSize').max=count;
    $('#qaSize').value=Math.min(count,$('#qaSize').valueAsNumber||1)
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
    if(qa==='draw')return qaDraw();
    if(qa==='confirm-apply')return qualityLoad({...data,op:'apply',keys:d.payload.keys});
    const reason=$('#qaWhy').value.trim();
    if(!reason)throw Error('请填写具体原因');
    if(qa==='confirm-edit')return qualityLoad({...data,op:'edit',key:d.payload.key,turn:qaEdited(j,d.payload),reason});
    if(qa==='confirm-flag')return qualityLoad({...data,op:'flag',key:d.payload.key,reason});
    return
  }
  if(qa!=='decide'&&qa!=='download'&&!qaCanLeave())return;
  switch(qa){
    case 'count':
      qaBrowseAll();qualityFilter=id==='all'?'':id;qualityKey=undefined;qualityRender();return;
    case 'end-sample':
      qaBrowseAll();qualityRender();return;
    case 'related':
      qaBrowseAll();qualityKey=id;qualityRender();return;
    case 'key':
      qualityKey=id;qaList(qaModel(),true);
      if(innerWidth<=800 || $('#qaDetail').getBoundingClientRect().top<0)$('#qaDetail').scrollIntoView({block:'start'});
      return;
    case 'sample': return qaSampleDialog(qaModel());
    case 'selected': return qaConfirm([...qaChosen]);
    case 'all': return qaConfirm(qaModel().available);
    case 'single': return qaConfirm([k]);
    case 'edit': return qaEdit(j,k);
    case 'flag': return qaFlag(j,k);
    case 'download':
      await api('quality',{...data,op:'download',kind:id},true);return;
    case 'resume':return qualityLoad({...data,op:'resume'});
    case 'decide':
    case 'undo':{
      const reason=qa==='undo'?prompt('撤销后将重新核验，请说明原因'):$('#qaReason').value;
      if(!reason)return toast('请先填写依据');
      const linked=qa==='undo'?'将撤销最近一版修改。':('本题和依赖项须重新核验，所在批次包含 '+j.turns+' 轮。');
      if(!confirm(linked+'确认对 '+(k||'本批')+' 执行“'+el.textContent+'”？'))return;
      return qualityLoad({...data,op:'decide',key:k,choice:qa==='undo'?'undo':id,reason})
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
