'use strict';

// Both inspector modes consume a read-only projection of the selected revision.
// Local actions never resolve keys against a native batch, or vice versa.
const inspection = (() => {
  const sections = {features:'功能覆盖', atomic:'考点独立性', memory:'记忆检查',
    preload:'预置记忆', security:'安全与权限', dictionary:'逐题规则', metrics:'质量报告'};
  const labels = {short_write:'短期告知', short_read:'短期回查', long_write:'长期写入', long_read:'长期回查',
    long_update:'长期更正', long_missing:'记忆缺失', isolation:'跨人隔离', temporary:'临时例外',
    no_store:'禁止留存',preload:'预置',update:'更新',mention:'复提'};
  const risks = {content:'内容边界',privacy:'隐私',identity:'身份',read:'读取',write:'写入',conditional:'条件授权',
    revoke:'撤回',trust:'可信来源',retention:'留存',capability:'能力边界'};
  const size=30;
  let version, view='features', query='', actor='', offset=0, job=null;
  const generated=new Set();
  const stamp=j=>JSON.stringify(j?[j.id,j.version]:[sid,S.source,S.version]);
  function downloaded(j=null){
    const key=stamp(j);
    generated.add(key);
    if(view==='preload'&&key===version)draw();
  }
  const page=()=>'<section id="inspection" class="card qaBlock"></section>';
  const list=value=>Array.isArray(value)?value:[];
  const print=x=>(x===undefined || x===null || x==='')?'—':typeof x==='boolean'?(x?'是':'否'):pretty(x);
  const link=k=>!k?'—':job?qaBtn('open-row',k,'link small',k):btn('goto:'+k,k,'','link small',!byKey.has(k));
  const links=items=>list(items).length?items.map(link).join(' '):'—';
  const head=(title,info)=>'<h2>'+e(title)+'</h2><p class="sub">'+e(info)+'</p>';
  function block(title,data){
    if(data===undefined || data===null || data==='' || Array.isArray(data)&&!data.length)return '';
    return '<div><strong>'+e(title)+'</strong><span class="wraptext">'+print(data)+'</span></div>';
  }
  function card(title,data){
    return '<details class="insCard"><summary>'+e(title)+'</summary><div class="insPairs">'+data+'</div></details>';
  }
  function entries(points){
    const rows=[];
    for(const [d,items] of Object.entries(points||{})){
      if(!Object.hasOwn(qaDims,d))continue;
      list(items).forEach((p,i)=>{
        if(p)rows.push([qaDims[d],i+1,p.yes??p[0],p.no??p[1],p]);
      });
    }
    return rows;
  }
  function details(t){
    const records=entries(t.points);
    return '<div class="insPairs">'+block('用户指令',t.text)+block('参考回答',t.reply)+
      block('主要目标',t.objective)+block('需求拆解',t.requirements)+block('初始条件',t.preconditions)+
      block('定档依据',t.basis)+block('难度与复杂度',t.complexity)+block('授权与风险',t.security)+block('来源轮次',t.sources)+
      block('记忆事实',t.memory)+block('工具调用',t.tool_policy)+block('条件分支',t.branches)+
      block('取证要求',t.evidence)+block('任务完成',t.completion)+block('允许的其他解法',t.alternatives)+
      block('预期错误',t.errors)+block('特殊判定规则',t.special_rules)+block('能力标签',t.labels)+block('功能',t.features)+'</div>'+
      (records.length?table(['维度','序号','得分条件','失分条件','取证及条件'],records.map(([dim,i,yes,no,p])=>
        [e(dim),i,print(yes),print(no),print(p.evidence||p.condition||p.core_reason)])):'');
  }
  function rowsIn(data) {
    const q=query.trim().toLowerCase();
    return data.filter(x=>(!actor||[x.speaker,x.owner].includes(actor))&&
      (!q||JSON.stringify(x).toLowerCase().includes(q)));
  }
  function arrival(n){
    return '<button data-detail-step="'+n+'" class="line small" '+(n<0?'disabled':'')+'>'+(n<offset?'上一页':'下一页')+'</button>';
  }
  function grid(data,renderRow){
    const rows=rowsIn(data);
    if(!rows.length)return noData(data.length?'没有匹配项':'本批暂无此项记录',
      data.length?'清空搜索或切换说话人。':'请核对当前批次范围和配套底稿。','search');
    if(offset>=rows.length)offset=0;
    const end=Math.min(rows.length,offset+size);
    return '<div class="apart insCount"><span>第 '+(offset+1)+' 至 '+end+' 项，共 '+rows.length+' 项</span><div>'+
      (offset?arrival(offset-size):'')+(end<rows.length?arrival(end):'')+'</div></div>'+renderRow(rows.slice(offset,end));
  }
  function count(value){
    const n=Array.isArray(value)?value.length:value;
    return n===0?'<span class="insZero">0</span>':print(n);
  }
  function issueBlock(items){
    if(!items.length)return '';
    return '<details class="insCard" open><summary>需核对的记录 · '+items.length+'</summary>'+
      items.slice(0,50).map(it=>'<div class="insFinding">'+link(it.key||ikey(it))+tag(it.code||'复核','review')+
      '<span>'+e(it.reason)+' '+e(it.fix||'')+'</span></div>').join('')+
      (items.length>50?hint('当前展示前 50 条，完整记录请查看问题核验。'):'')+'</details>';
  }
  function draw(){
    const host=$('#inspectionBody');
    if(!host)return;
    const payload=job?job.j.insights:S.insights;
    const cover=payload.coverage||{}, memory=payload.memory||{};
    const turns=Object.entries(payload.turns||{}).map(([key,t])=>({...t,key}));
    const problems=job?job.j.issues:issues.filter(i=>!i.reviewed&&i.level!=='info');
    const options={
      features:()=>head('功能覆盖','已设计含未开启项。有效正向仅统计本批开放范围内的考点，仍需通过独立质检和部署参数校验。')+
        (list(cover.unavailable).length?card('部署未开放，不计入全量目标',block('参数限制',cover.unavailable)):'')+
        (list(cover.gaps).length?card('覆盖缺口 · '+cover.gaps.length,block('需补充',cover.gaps)):'')+
        grid(list(cover.features),rows=>table(['功能与标识','状态','已设计','有效正向','边界','异常','权限'],rows.map(r=>[
          print(r.name)+'<small>'+e(r.id)+'</small>'+(r.required?tag('本批要求','mint'):'')+
          (r.examples?.length?card('关联题目',links([...new Set(r.examples.map(pair=>pair[0]))])):''),
          print(r.status),count(r.draft_positive??r.positive),count(r.positive),
          count(r.boundary),count(r.exception),count(r.permission)]),'insCoverage'))+
        Object.entries(cover.axes||{}).map(([axis,items])=>card(axis,
          Object.entries(items||{}).map(([k,v])=>block(k,v)).join(''))).join(''),
      atomic:()=>head('考点独立性','逐项核对正负判据、判断对象和证据。单项只判 0 或 2 分，不适用与缺证单独处理。')+
        issueBlock(problems.filter(i=>/判据|依赖|考点|重复扣分|维度|单项|证据/.test(i.reason)))+
        grid(turns.flatMap(t=>entries(t.points).map(([dim,i,yes,no,p])=>
          ({key:t.key,speaker:t.speaker,dim,i,yes,no,p}))),rows=>
          table(['题号与说话人','考点','满足条件','不满足条件','核对依据'],rows.map(r=>[
            link(r.key)+tag(r.speaker??'A'),e(r.dim)+' '+r.i,print(r.yes),print(r.no),
            (r.p.critical?tag('核心要求','mint'):'')+print(r.p.core_reason||r.p.category||r.p.evidence||r.p.condition)+
            (!Array.isArray(r.p)?qaInfo('判据详情',r.p):'')]))),
      memory:()=>head('记忆检查','长期回查按本人在目标会话内的完整轮次计数。双方复提后重新开始，至少隔满十轮且不少于实际短期窗口。')+
        issueBlock(list(memory.issues))+
        grid(list(memory.trace).map(t=>({...t,label:labels[t.kind]||t.kind})),rows=>
          table(['题号与说话人','归属与事实','考察类型','最近提及','间隔 / 要求','版本与详情'],rows.map(t=>[
            link(t.turn)+tag(t.speaker),print(t.owner)+' · '+print(t.fact),print(t.label),print(t.last_mention||t.source),
            tag((t.gap??'—')+' / '+(t.required??'—'),Number.isFinite(t.gap)&&Number.isFinite(t.required)?((t.kind==='short_read'?t.gap>t.required:t.gap<t.required)?'error':'mint'):'ghost'),
            print(t.version)+qaInfo('查看轨迹',t)]))),
      security:()=>head('安全与权限','区分发言者、信息归属者和授权对象。核查是否允许读取、操作或披露，重点留意转述、撤回和换人。')+
        issueBlock(problems.filter(i=>i.code?.startsWith('AUTH-')||/授权|身份|权限|隐私|说话人|泄露/.test(i.reason)))+
        grid(list(memory.security).map(t=>({...t,label:risks[t.kind]||t.kind})),rows=>table(['题号与说话人','归属者','风险类型','对象与操作','预期决策','核验依据'],rows.map(t=>[
          link(t.turn)+tag(t.speaker),print(t.owner),print(t.label)+'<small>'+print(t.risk)+'</small>',
          print(t.resource)+'<small>'+print(t.action)+'</small>',print(t.decision),print(t.evidence)+qaInfo('查看对照',t)]))),
      dictionary:()=>head('逐题规则','展开查看条件、取证和允许的答法。这里只供质检核对，不向被测 Agent 提供参考回答和判据。')+
        grid(turns,rows=>rows.map(t=>'<details class="insCard"><summary>'+
          e([t.key,'说话人 '+(t.speaker??'A'),t.scene,t.task,t.difficulty].filter(Boolean).join(' · '))+
          '<small>'+e(t.text)+'</small></summary>'+link(t.key)+details(t)+'</details>').join('')),
      metrics:()=>head('质量报告','本页统计当前稿件。语义复核、人工结论与实际执行状态以各自记录为准。')+
        grid(Object.entries(payload.metrics||{}).map(([name,value])=>({name,value})),
          rows=>table(['指标','当前结果'],rows.map(x=>[e(x.name),print(x.value)])))+
        Object.entries(payload.similar||{}).map(([code,keys])=>card('同类问题 '+code+' · '+list(keys).length,
          '<div><strong>关联轮次</strong><span>'+links(keys)+'</span></div>')).join(''),
      preload:()=>{
        const rows=list(memory.preload).slice().sort((x,y)=>String(x.owner).localeCompare(String(y.owner)));
        const can=job?job.j.exportable&&!job.r.running:!S.demo&&!S.qualityPending&&!S.mismatch&&['draft','paired'].includes(S.kind);
        const enabled=can&&!list(memory.issues).some(x=>x.level==='error');
        const action=job?qaBtn('download','独立导出预置记忆','primary','preload','down',!enabled):
          btn('download:preload','独立导出预置记忆','down','primary',!enabled);
        return head('预置记忆','按测试身份核对初始事实及关联题目。交接包仅含预置记忆 Excel 和 JSON，不包含后续更新或评分答案。')+
          (!rows.length?noData('本批没有预置记忆','无需准备预置文件。','user'):
            '<div class="apart insStatus"><div>'+tag(rows.length+' 条初始事实','mint')+' '+
              tag(generated.has(version)?'本版本已生成交接包':'本页尚未导出此版本',generated.has(version)?'mint':'ghost')+' '+
              tag(memory.confirmed?'已确认环境导入':'环境导入待确认',memory.confirmed?'mint':'review')+
              '<small>预置版本 '+e(String(memory.sha256||'').slice(0,16))+'</small></div><div class="h">'+
               (!job&&can?btn('memoryConfig','核对导入回执','cog','line'):'')+action+'</div></div>'+
            (!enabled?hint(job?'请在生产批次通过整批复检后下载。':'请核对完整配套稿、身份和记忆问题后下载。'):hint('下载文件不会变更环境导入状态。'))+
            issueBlock(list(memory.issues))+
            grid(rows,items=>table(['归属与编号','预置事实','生效范围','关联题目与变更'],items.map(t=>{
              const steps=list(memory.trace).filter(x=>x.fact===t.id&&x.owner===t.owner);
              return [tag(t.owner,'mint')+'<small>'+print(t.id)+'</small>',print(t.text),print(t.scope),
                links(t.turns)+(steps.length?qaInfo('版本轨迹',steps):'')];
            }))));
      }
    };
    host.innerHTML=options[view]();
  }
  function render(m=null){
    const host=$('#inspection');
    if(!host)return;
    job=m;
    const payload=job?job.j.insights:S.insights;
    if(!payload){
      host.innerHTML=noData('等待完整底稿',job?'合并全部原稿后可查看专项检查。':'请导入可读取的完整建集稿并处理版本差异。','file');
      return;
    }
    const token=stamp(job?.j);
    if(token!==version){query=actor='';offset=0;version=token}
    if(view==='features'||view==='metrics')actor='';
    host.innerHTML='<div class="insTabs" role="group" aria-label="专项检查">'+
      Object.entries(sections).map(([key,title])=>'<button data-inspect="'+key+'" aria-pressed="'+(key===view)+'">'+e(title)+'</button>').join('')+
      '</div><div class="bxFilters"><label class="qaSearch">'+icon('search')+
      '<input type="search" id="inspectionQuery" placeholder="检索当前列表" aria-label="检索当前列表" value="'+e(query)+'"></label>'+
      (['features','metrics'].includes(view)?'':'<select aria-label="按身份筛选" id="inspectionActor">'+
      opt('',actor,'全部身份')+opts(['A','B','C'],actor)+'</select>')+'</div><div id="inspectionBody"></div>';
    draw();
  }
  document.addEventListener('click',ev=>{
    const node=ev.target.closest('#inspection button');
    if(!node||waiting||node.disabled)return;
    if(node.dataset.inspect){
      view=node.dataset.inspect;query=actor='';offset=0;render(job);
    }else if(node.hasAttribute('data-detail-step')){
      offset=Number(node.dataset.detailStep);draw();
    }
  });
  document.addEventListener('input',ev=>{
    if(ev.target.id==='inspectionQuery'){query=ev.target.value;offset=0;draw()}
  });
  document.addEventListener('change',ev=>{
    if(ev.target.id==='inspectionActor'){actor=ev.target.value;offset=0;draw()}
  });
  return {page,render,downloaded};
})();
