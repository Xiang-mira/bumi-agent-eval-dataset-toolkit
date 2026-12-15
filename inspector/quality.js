'use strict';
let qualityState, qualityKey, qualityFilter='', qualityScene='', qualityTimer;
const statusNames={author_rejected:'出题已退回',pending:'待原生任务',repair:'待修订',waiting:'待人工裁决',isolated:'已隔离',
  passed:'已通过复检',read_only:'只读报告',paused:'技术暂停',active:'已启用',observing:'观察中',
  suspended:'已暂停',failed:'验证失败'};
const qaInfo=(title,value)=>`<details><summary>${e(title)}</summary><pre>${e(JSON.stringify(value,null,2))}</pre></details>`;
const qaBtn=(action,name,kind='line',id='')=>`<button class="${kind}" data-qa="${action}" data-id="${e(id)}">${e(name)}</button>`;

async function qualityLoad(values={}) {
  clearTimeout(qualityTimer);
  const host=$('#quality');
  if(!host) return;
  try {
    const answer=await api('quality',values);
    if($('#quality')!==host) return;
    if(answer.current?.id!==qualityState?.current?.id){
      qualityKey=null;qualityScene='';qualityFilter=''
    }
    qualityState=answer;
    host.className='quality';
    if(!answer.configured) {
      host.innerHTML=`<div class="card qaBlock"><h2>人工裁决与双模型复检</h2>
      <p>当前仅打开了静态检测器。请用双模型任务相同的工作目录和项目名启动，已有审校和修订单功能仍可使用。</p>
      <pre>python scripts/inspector.py --quality-root 工作目录 --project 项目名</pre>
      <p>工作区只读取当前项目的批次。需要从这里启动本机原生任务时，另加 --allow-native-run。</p></div>`;
      return
    }
    if(!answer.current) {
      host.innerHTML='<div class="card qaBlock">当前项目还没有双模型任务。创建后刷新此页即可查看。</div>';
      return
    }
    qualityRender();
    if(answer.running) qualityTimer=setTimeout(()=>qualityLoad({job:answer.current.id}),4500)
  } catch(ex) {
    if(!qualityState) host.textContent=ex.message;
    toast(ex.message)
  }
}
function qaChanges(entry){
  const fields={text:'用户原话',reply:'参考回复',review:'复核依据',difficulty:'定档',points:'正负判据',tool_policy:'工具设置',branches:'条件分支',completion:'完成条件'};
  const render=v=>e(typeof v==='string'?v:JSON.stringify(v,null,2));
  const diff=(entry.change.diff||[]).map(row=>{
    const changed=[...new Set([...Object.keys(row.before),...Object.keys(row.after)])].filter(k=>JSON.stringify(row.before[k])!==JSON.stringify(row.after[k]));
    return changed.map(k=>`<h3>${e(row.key)}　${e(fields[k]||k)}</h3><div class="qaPair"><div>修改前<pre>${render(row.before[k])}</pre></div><div>修改后<pre>${render(row.after[k])}</pre></div></div>`).join('')
  }).join('');
  return diff?`<details><summary>版本 ${entry.version}　${e(entry.action)}</summary>${diff}</details>`:qaInfo('版本 '+entry.version+'　'+entry.action,entry.change)
}
function qualityRender() {
  const r=qualityState,j=r.current;
  const kinds=j.categories||{}, notes=j.advice||[], allFindings=[...j.issues,...notes];
  let keys=[...new Set([...j.issues.map(i=>i.key),...Object.keys(j.rows)])];
  if(Object.hasOwn(kinds,qualityFilter)) keys=keys.filter(k=>allFindings.some(q=>q.key===k&&q.category===qualityFilter));
  if (qualityFilter==='issues') keys=keys.filter(k=>j.issues.some(i=>i.key===k));
  if (qualityFilter==='changed') keys=keys.filter(k=>j.changed.includes(k));
  if(qualityFilter==='isolated') keys=keys.filter(k=>j.isolated.includes(k));
  if(qualityFilter==='human') keys=keys.filter(k=>j.issues.some(x=>x.key===k&&x.decision==='human'));
  if(qualityScene) keys=keys.filter(k=>j.scope[k]===qualityScene);
  if(!keys.includes(qualityKey)) qualityKey=keys[0];
  const k=qualityKey, row=j.rows[k]||{}, a=j.plans[k]||{}, b=j.review[k]||{},
    risks=j.issues.filter(x=>x.key===k),decided=j.decisions[k],
    reviewable=!r.running&&['waiting','isolated'].includes(j.status)&&risks.length>0;
  const num=j.summary.affected??0;
  const batchRisk=j.issues.some(q=>!q.key);
  const related=new Set(row.sources||[]), history=[];
  const sid=k?.split('/')[0];
  for(const [id,item] of Object.entries(j.rows)){
    if(item.sources?.includes(k)) related.add(id);
    if(sid&&id.split('/')[0]===sid&&id!==k){
      related.add(id);
      if(Number(id.split('/T')[1])<Number(k.split('/T')[1])) history.push(item.text)
    }
  }
  const impact=[...related].filter(x=>x in j.rows);
  const evidence={此前用户原话:history,本轮提供的可见事实:j.visible[k]||[],会话判定依据:j.goals[sid]||{}};
  const actions=type=>new Set(j.history.filter(h=>h.action==='裁决已记录，尚未复检'&&h.change.action===type).map(h=>h.change.scope)).size;
  const active=j.status==='passed'?j.turns:0;
  const rules=j.rules.map(r=>r.id+' v'+r.version).join('、')||'未加载附加规则';
  const reason=decided?`<div class="qaCall">已记录　${e(decided.reason)} · 仅本次</div>`:'';
  const status=r.running?'处理中':statusNames[j.status];
  const canRun=!r.running&&['pending','repair','paused'].includes(j.status);
  const options=[['author','采纳出题意见并复核'],['reviewer','采纳质检意见并修正'],['supply','补充依据并复检'],['custom','指定修法'],['isolate','暂时隔离']];
  if(j.mode==='create') options.push(['regenerate','按原能力重出']);
  const changed=j.history.filter(h=>h.change.diff||h.change.scope!==undefined);
  $('#quality').innerHTML=`
  <section class="qaBlock card">
    <div class="apart"><div><span class="qaOver">双模型任务　/　${e(({production:'正式项目',demo:'演示',development:'开发验证',holdout:'独立验收'})[j.purpose])}</span><h1>${e(j.title)}</h1></div>
    <div class="actions"><select aria-label="切换批次" id="qaJob">${r.jobs.map(x=>opt(x.id,j.id,x.title+' · '+x.id.slice(0,6))).join('')}</select>${qaBtn('refresh','刷新')}</div></div>
    <div class="qaCounters">${[['当前状态',status],['本批轮数 / 目标',j.turns+' / '+(j.target??'待定')],['有问题的轮次',num],['修订涉及',j.changed.length+' 轮'],['问题记录',j.issues.length+' 项']].map(([label,v])=>`<div>${e(label)}<strong>${e(v)}</strong></div>`).join('')}</div>
    ${j.author_returns?.length?qaInfo('出题退回记录与原因',j.author_returns):''}
    <div class="qaSummary">${Object.entries(kinds).map(([c,n])=>e(n)+' '+allFindings.filter(x=>x.category===c).length+' 项').join('　')}　优化建议不阻断交付</div>
    <div class="qaSummary">${e(j.models.join('　/　'))}　·　版本 ${j.version}　·　${e(Object.entries(j.coverage).map(([x,n])=>x+' '+n).join('　'))}</div>
    <div class="qaSummary">已整批核准 ${active} 轮　·　当前隔离 ${j.isolated.length} 项　·　历史隔离 ${actions('isolate')} 项　·　申请重出 ${actions('regenerate')} 轮</div>
    <div class="qaSummary">本批规则　${e(rules)}　·　实现版本 ${e(j.protocol.slice(0,12))}</div>
    ${batchRisk?'<div class="qaCall">存在批次级问题，当前影响全批交付。</div>':''}
    ${qaInfo('场景、难度、配额与受影响轮次',j.summary)}
    ${j.sample?'<p>首组样本　'+e(j.sample)+'</p>':''}
    ${j.error?`<p class="qaCall">${e(j.error)}</p>`:''}
    ${canRun?`<div class="actions">${r.native?qaBtn('resume','继续原生任务','primary'):'等待原生任务继续处理。使用相同项目执行 dual.py run '+e(j.id)}<span>裁决保存后仍需复检。</span></div>`:''}
  </section>
  <div class="qaGrid"><aside class="card qaBlock">
    <h3>逐题核对</h3><select id="qaFilter" aria-label="筛选轮次">${[['','全部轮次'],['issues','有问题'],...Object.entries(kinds),['changed','已修订'],['human','需人工判断'],['isolated','当前隔离']].map(([v,n])=>opt(v,qualityFilter,n)).join('')}</select>
    <select id="qaScene" aria-label="筛选场景">${opt('',qualityScene,'全部场景')}${opts([...new Set(Object.values(j.scope))],qualityScene)}</select>
    <div class="qaKeys">${keys.map(x=>qaBtn('key',(x||'批次问题')+(j.issues.some(y=>y.key===x)?' · 待查':''),x===k?'primary':'line',x)).join('')||'没有匹配项'}</div></aside>
    <section class="card qaBlock"><div class="qaOver">${e(k||'批次')}　/　${e(row.task||'工作记录')}</div>
    <h2>${e(row.text||(k===''?'查看批次任务':'当前筛选没有对应题目'))}</h2>
    ${k?qaInfo('可见上下文与会话目标',evidence):''}
    ${impact.length?'<p>同会话及直接关联轮次</p><div class="actions">'+impact.map(x=>qaBtn('related',x,'line',x)).join('')+'</div>':''}
    ${[...risks,...notes.filter(q=>q.key===k)].map(q=>`<div class="qaCall"><strong>${e((kinds[q.category]||'原记录')+' · '+q.severity+' · '+q.code+' · '+q.field)}</strong><p>${e(q.reason)}</p>${q.contract_note?'<p>'+e(q.contract_note)+'</p>':''}${q.impact!==q.reason?('影响　'+e(q.impact)+'<br>'):''}反例或实值　${e(typeof q.example==='string'?q.example:JSON.stringify(q.example))}<br>建议　${e(q.fix)}</div>`).join('')}
    <div class="qaPair"><div><h3>A　出题依据</h3>${e(a.claim||row.review||'暂无设计')}<p>${e(a.evidence)}</p>${e(a.alternative)}</div>
    <div><h3>B　质检依据</h3>${e(j.blind[k]?.value?.expect||'尚未封存')}<p>${e(b.counterexample)}</p>${e(b.fair)}<p>${e(b.basis)}</p></div></div>
    ${reason}
    ${reviewable?`<label for="qaReason">裁决依据与适用范围</label>
    <textarea id="qaReason" maxlength="1500" rows="3" placeholder="说明适用的原话、业务条件及应保留的合法例外"></textarea>
    <div class="actions">${options.map(([v,n])=>qaBtn('decide',n,'line',v)).join('')}</div>
    <small>本次决定绑定当前版本，不能跳过明确错误或覆盖受保护内容。新业务规则另行确认。</small>`:''}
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
    ${qaInfo('完整题稿与判据',row)}${qaInfo('独立初审与反例',j.blind[k])}${qaInfo('条件变换',j.probes[k])}</section></div>
  <div class="qaBlock card"><div class="apart"><h2>修订与复检</h2>
  ${j.undo&&!r.running&&['passed','waiting','isolated'].includes(j.status)?qaBtn('undo','撤销上次修订'):''}</div>
  ${changed.map(qaChanges).join('')}
  ${qaInfo('完整任务记录',j.history)}${qaInfo('模型、独立会话与输入摘要',j.receipts)}</div>
  <div class="qaBlock card"><h2>本项目经验与规则</h2>
  ${r.tips.map(t=>`<div class="qaHint"><b>${e(t.task+' · '+t.code)}</b>　${e(t.prevent)}<br>${e(t.allowed)}　·　${t.batches} 批</div>`).join('')||'<p>暂无已确认的经验。</p>'}
  ${r.rules.map(x=>`<section class="qaRule"><div class="apart"><b>${e(x.id)}　v${x.version}　${e(statusNames[x.state])}</b>
  <div class="actions">${qaBtn('suspend','暂停规则','line',x.id)}${x.version>1?qaBtn('rollback','回滚到观察','line',x.id):''}</div></div>
  ${qaInfo('适用范围、对照验证与观察记录',r.versions.filter(v=>v.id===x.id))}</section>`).join('')}</div>`;
}
document.addEventListener('change',ev=>{
  if(ev.target.id==='qaJob'){qualityKey=null;qualityFilter='';qualityLoad({job:ev.target.value})}
  if(ev.target.id==='qaScene'){qualityScene=ev.target.value;qualityRender()}
  if(ev.target.id==='qaFilter'){qualityFilter=ev.target.value;qualityRender()}
});
document.addEventListener('click',ev=>{
  const el=ev.target.closest('[data-qa]');
  if(!el||!qualityState?.current)return;
  const {qa,id}=el.dataset, j=qualityState.current, data={job:j.id,revision:j.version};
  if(qa==='related'){qualityScene='';qualityFilter='';qualityKey=id;qualityRender();return}
  if(qa==='key'){qualityKey=id;qualityRender();return}
  if(qa==='refresh'){qualityLoad(data);return}
  if(qa==='resume'){qualityLoad({...data,op:'resume'});return}
  if(qa==='decide'||qa==='undo'){
    const reason=qa==='undo'?prompt('撤销后将重新核验，请说明原因'):$('#qaReason').value;
    if(!reason)return toast('请先填写依据');
    const linked=qa==='undo'?'将撤销最近一版修改。':('本题和依赖项须重新核验，所在批次包含 '+j.turns+' 轮。');
    if(!confirm(linked+'确认对 '+(qualityKey||'本批')+' 执行“'+el.textContent+'”？'))return;
    qualityLoad({...data,op:'decide',key:qualityKey,choice:qa==='undo'?'undo':id,reason});return
  }
  const rule=qualityState.rules.find(x=>x.id===id),reason=prompt('请说明规则调整依据');
  if(rule&&reason)qualityLoad({...data,op:'rule',rule:id,revision:rule.version,choice:qa,reason})
});
