'use strict';
const $ = s => document.querySelector(s),
  $$ = s => [...document.querySelectorAll(s)];
const icons = {
  alert: 'M10.3 4.3 2.4 18A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3L13.7 4.3a2 2 0 0 0-3.4 0M12 9v4m0 4h.01',
  fail: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 7v6m0 4h.01',
  ok: 'M5 12l5 5L20 7',
  circle: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M7.5 12l3 3 6-6',
  clock: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 6v6l4 2',
  search: 'M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0m-2.2 5.8L22 22',
  scan: 'M8 3H4a1 1 0 0 0-1 1v4m18 0V4a1 1 0 0 0-1-1h-4M3 16v4a1 1 0 0 0 1 1h4m8 0h4a1 1 0 0 0 1-1v-4M3 12h18M7 8h10M7 16h6',
  book: 'M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM3 9h18M9 9v12M3 15h18',
  chart: 'M4 20V9m6 11V4m6 16v-7m5 7V8',
  history: 'M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5m4 0v5l3 2',
  up: 'M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5',
  down: 'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  right: 'm9 6 6 6-6 6',
  left: 'm15 6-6 6 6 6',
  close: 'M6 6l12 12M6 18 18 6',
  playlist: 'M8 5h13M8 12h13M8 19h13M3 5h.01M3 12h.01M3 19h.01',
  file: 'M5 3h9l5 5v13H5V3m9 0v6h5M8 13h8m-8 4h5',
  share: 'M14 4h6v6m0-6L10 14m9-1v7H4V5h7',
  undo: 'M4 10h11a6 6 0 0 1 0 12m-6-17-5 5 5 5',
  redo: 'M20 10H9a6 6 0 0 0 0 12m6-17 5 5-5 5',
  edit: 'M4 20l4-1 13-13-3-3L5 16l-1 4M14 6l4 4M12 20h9',
  info: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 11v6m0-10h.01',
  note: 'M4 3h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H9l-6 4V4a1 1 0 0 1 1-1M7 8h10m-10 4h6',
  save: 'M4 4h12l4 4v12H4ZM8 4v6h8V4M8 20v-6h8v6',
  refresh: 'M3 12a9 9 0 0 1 15-7l3 3m0-5v5h-5M21 12a9 9 0 0 1-15 7l-3-3m0 5v-5h5',
  plus: 'M12 5v14M5 12h14',
  trash: 'M4 6h16M9 6V3h6v3m3 0-1 15H7L6 6m4 4v7m4-7v7',
  link: 'M8 15l8-8m-5-1 2-2a5 5 0 0 1 7 7l-3 3m-4 3-2 2a5 5 0 0 1-7-7l3-3',
  cog: 'M4 7h4m4 0h8M4 17h8m4 0h4M8 4h4v6H8zm4 10h4v6h-4z',
  layer: 'm2 8 10-5 10 5-10 5Zm1 5 9 4.5 9-4.5M3 17l9 4.5 9-4.5',
  user: 'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 6 0 0 1 16 0',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  box: 'M3 7l9-4 9 4v11l-9 4-9-4ZM3 7l9 5 9-5M12 12v10',
  folder: 'M3 6a2 2 0 0 1 2-2h6l2 3h7a1 1 0 0 1 1 1v11H3V6Z',
  eye: 'M2 12q10-16 20 0-10 16-20 0M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0'
};

function icon(n) {
  return n ? `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[n]||icons.info}"/></svg>` : ''
}
const e = x => String(x ?? '').replace(/[&<>"']/g, s => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;'
} [s]));
const fmt = x => typeof x === 'string' ? x : JSON.stringify(x, null, 2);
const pretty = x => e(fmt(x));
const btn = (a, label, ico = '', cls = 'line', off = false, title = '') => `<button class="${cls}" data-a="${e(a)}" ${off?'disabled':''} title="${e(title||label)}" aria-label="${e(title||label)}">${icon(ico)}${e(label)}</button>`;
const tag = (t, cls = '') => `<span class="tag ${cls}">${e(t)}</span>`;
const opt = (x, k, v = x) => `<option value="${e(x)}" ${x===k?'selected':''}>${e(v)}</option>`;
const opts = (list, k) => list.map(x => opt(x, k)).join('');
const lv = {
    error: '明确错误',
    pending: '待核验',
    review: '需复核',
    info: '提示'
  },
  sym = {
    error: 'fail',
    review: 'alert',
    pending: 'clock',
    info: 'info'
  };
const statusTag = i => `<span class="tag ${i.level}">${icon(i.reviewed?'circle':sym[i.level])}${i.reviewed?'已复核':lv[i.level]}</span>`;
const allTabs = {
  quality: ['批次质检', 'user'],
  issues: ['问题核验', 'scan'],
  data: ['题库浏览', 'book'],
  sample: ['抽检', 'search'],
  stats: ['覆盖分析', 'chart'],
  insights: ['专项检查', 'layer'],
  history: ['修订记录', 'history'],
  export: ['平台导出', 'box']
};
const typeLabels = {
  draft: '建集稿',
  sheet: '单表审校',
  paired: '主表和建集稿',
  platform: '平台文件',
  report: '历史报告'
};
const noData = (title, desc = '', ico = 'circle', cta = '') => `<div class="blank"><div class="iconbox">${icon(ico)}</div><h2>${e(title)}</h2><p>${e(desc)}</p>${cta}</div>`;
const hint = (txt) => `<div class="note">${icon('info')}<div>${e(txt)}</div></div>`;
const tok = $('meta[name=bumi-key]').content;
let S, M, active = 'issues',
  ix = 0,
  page = 'basic',
  level = '',
  group = '',
  q = '',
  dataQ = '',
  sc = '',
  person = '',
  tier = '',
  sel = 0,
  showAll = false,
  edit, dirty = false,
  waiting = false,
  cmd, files = [],
  opener = null;
let sid = sessionStorage.getItem('b-sid');
let flat = [],
  issues = [],
  current = null,
  report, byKey = new Map();
const modal = $('#modal');
const turnID = (ci, ti) => S.doc.cases[ci].sample_id + '/T' + String(ti + 1).padStart(2, '0');
const ikey = i => [i?.session, i?.turn].filter(Boolean).join('/');
const idshort = k => k.replace('Session-', 'S').replace('/', ' · ');
let toastTimer;

function toast(txt, error = false) {
  const msg = $('#toast');
  msg.textContent = txt;
  msg.className = error ? 'error' : '';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => msg.textContent = '', 4500)
}

function warning(ex) {
  const msg = ex.message || String(ex);
  if (modal.open && $('#modal .inline-error')) {
    const line = $('#modal .inline-error');
    line.textContent = msg;
    line.scrollIntoView({block:'nearest'})
  }
  else toast(msg, true);
}
async function api(action, values = {}, file = false) {
  if (waiting) throw Error('请等待上一项操作完成。');
  waiting = true;
  document.body.classList.add('wait');
  const pending = setTimeout(() => {
    $('#busy').hidden = false;
    $('#busyMessage').textContent = action === 'preflight' ? '正在本机验证平台导入格式…' : action === 'formal' ? '正在复检并核对导出文件…' : '正在核对工作副本…'
  }, 260);
  try {
    const res = await fetch('/api', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Bumi': tok
      },
      body: JSON.stringify({
        action,
        sid,
        version: S?.version,
        ...values
      })
    });
    if (!res.ok) throw Error((await res.json()).error || '操作失败，请刷新页面后重试。');
    if (!file) return await res.json();
    const href = URL.createObjectURL(await res.blob()),
      a = document.createElement('a');
    a.download = res.headers.get('Content-Disposition')?.split('"')[1] || 'bumi.zip';
    a.href = href;
    a.click();
    setTimeout(() => URL.revokeObjectURL(href), 60000);
    toast('已生成文件 ' + a.download)
  } catch (ex) {
    if (ex instanceof TypeError) throw Error('本机检测服务未连接，请重新启动检测器');
    throw ex
  } finally {
    clearTimeout(pending);
    waiting = false;
    $('#busy').hidden = true;
    document.body.classList.remove('wait')
  }
}

function apply(response, reset = false, stay = false) {
  if (response.sid) {
    sid = response.sid;
    sessionStorage.setItem('b-sid', sid);
    M = response.meta
  }
  S = response;
  report = S.report;
  byKey = new Map();
  flat = [];
  dirty = false;
  if (S.doc) S.doc.cases.forEach((c, ci) => c.turns.forEach((t, ti) => {
    const k = turnID(ci, ti);
    byKey.set(k, flat.length);
    flat.push({
      ci,
      ti,
      t,
      c,
      k
    })
  }));
  let order = {
    error: 0,
    pending: 1,
    review: 2,
    info: 3
  };
  issues = [...report.issues].sort((a, b) => order[a.level] - order[b.level]);
  if (reset) {
    active = S.gold ? 'data' : 'issues';
    level = group = q = dataQ = sc = person = tier = '';
    ix = sel = 0;
    showAll = false;
    page = 'basic'
  }
  if (!stay) {
    ix = Math.max(0, issues.findIndex(i => i.level !== 'info'));
    page = active === 'data' ? 'basic' : autoPage(issues[ix])
  }
  if (sel >= S.rows.length) sel = 0;
  render()
}

function autoPage(i) {
  const code = i?.code || '';
  if (/^(POINT|SCORE|DIM)-/.test(code)) return 'points';
  if (/^(BR|ORDER|TOOL|AUTH)-/.test(code)) return 'rules';
  if (/^(MEM|REF|LINK)-/.test(code)) return 'context';
  return 'basic'
}

function showDialog(title, body, actions = '', wide = false) {
  modal.className = wide ? 'wide' : '';
  modal.innerHTML = `<div class="apart head"><h2 id="dialogTitle">${e(title)}</h2>${btn('close','','close','square',false,'关闭')}</div><div class="modalbody">${body}<div class="inline-error" role="alert"></div></div><div class="foot"><div class="push"></div>${btn('close',actions?'取消':'关闭')}${actions}</div>`;
  if (!modal.open) modal.showModal()
}

function cleanExit() {
  if (dirty && !confirm('本轮修改尚未保存。确认放弃修改并离开吗？')) return false;
  dirty = false;
  return true
}

// Keep the same tutorial and file controls when moving between workspaces.
document.addEventListener('click',event=>{
  const menu=$('#batchTools');
  if(menu?.open&&!event.target.closest('#batchTools summary'))menu.open=false;
});
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&$('#batchTools')?.open){
    $('#batchTools').open=false;
    $('#batchTools summary').focus();
  }
});
function nav() {
  const batch=active==='quality';
  document.body.classList.toggle('batch-mode',batch);
  const tools=$('#batchTools');
  tools.hidden=!batch;
  tools.open=false;
  if(batch)$('#batchToolsPanel').append($('#guideLink'),$('#toolbar'));
  else {
    $('#guideReturn').before($('#guideLink'));
    $('#guideReturn').after($('#toolbar'));
  }
  $('.brand span').textContent=batch?'批次质检':'本地文件工具';
  $('#nav').innerHTML=batch?batchNav():Object.entries(allTabs).filter(([a])=>a!=='quality')
    .map(([a, [t, i]]) => btn('nav:' + a, t, i, active === a ? 'active' : '')).join('');
  $('#toolbar').innerHTML=(batch?
    btn('nav:issues','本地文件工具','folder','line switch-mode'):
    (typeof qualityLoad==='function'?btn('nav:quality','批次质检','layer','line switch-mode'):'')+btn('load','导入数据','up','primary'));
}

function hero() {
  const cv = report.coverage,
    name = S.name,
    count = S.platform?.cases?.length ?? cv.sessions,
    turns = S.platform ? S.platform.cases.reduce((s, c) => s + c.turns.length, 0) : cv.turns;
  return `<section class="hero apart"><div style="min-width:0"><div class="heads"><h1>${e(name)}</h1>${tag(S.qualityPending?(S.doc?.quality_pending?.kind==='local_demo'?'演示样例 · 只读':S.doc?.quality_pending?.kind==='initial_report'?'首审原稿 · 只读':'工作副本 · 只读'):S.gold?'预置金集':S.demo?'练习样例':typeLabels[S.kind],'mint')}${S.doc?.batch.schema?tag(S.doc.batch.schema,'ghost'):''}</div><div class="meta"><span>${e(count)} 个会话</span><i></i><span>${e(turns)} 轮对话</span><i></i><span>${S.mismatch?'待核对版本':S.canEdit?'工作副本 · 已修改 '+S.history.length+' 次':S.kind==='report'?'历史记录 · 只读':'本地检查 · 只读'}</span>${S.notes.length?btn('notes','导入说明','info','link small'):''}</div></div><div class="actions">${btn('downloads','下载','down')}${btn('recheck','重新检查','refresh', 'line',S.kind==='report')}${(active==='export'?btn('nav:issues','返回核验','scan','primary'):btn('nav:export','平台导出','share','primary',false,'查看平台导出条件'))}</div></section>`
}

function stats() {
  const cv = report.coverage,
    total = Number(cv.turns) || 0;
  const bad = new Set(issues.filter(i => i.level !== 'info' && ikey(i)).map(ikey)).size;
  const good = Math.max(0, total - bad);
  const cell = (k, title, n) => `<button data-a="level:${k}" class="metric" aria-pressed="${active==='issues'&&level===k}">
    <small>${title}</small><strong>${n}</strong><span>项</span></button>`;
  return `<section class="stats card" aria-label="本地检查概览">
    ${cell('','待处理',S.blocked)+cell('error','明确错误',report.counts.error)+cell('review','需复核',report.counts.review)+cell('pending','待核验',report.counts.pending)}
    <button data-a="nav:stats" class="metric clearTurns" title="共 ${total} 轮，${good} 轮未发现单题问题。整批问题另计。点击查看覆盖分析。">
      <small>未发现问题</small><strong>${good}</strong><span>轮</span></button></section>`
}

function render() {
  const top = window.scrollY;
  nav();
  if (active === 'quality') {
    $('#app').innerHTML = '<div id="quality" class="loading">正在读取本机批次…</div>';
    qualityLoad({job:new URLSearchParams(location.search).get('job') || qualityState?.current?.id});
    return
  }
  if(typeof qaRoute==='function'&&new URLSearchParams(location.search).has('job')) qaRoute(null);
  const alert = S.qualityPending ? hint(S.doc?.quality_pending?.kind==='local_demo'?'演示样例仅供核对，不能作为正式评测集导出。':'该原稿仅供核对。需要修订或正式导出时，请返回原批次处理。') : S.mismatch ? `<div class="note">${icon('alert')}<div><strong>主表和建集稿不一致</strong>　核对差异后再继续修订。</div>${btn('sync','查看差异','arrow','line small push')}</div>` :
    S.gold ? hint('当前为金集的本地副本，修改不会覆盖原表。基准路径用于统计工具覆盖，完整参数和记忆来源仍需配套建集稿核实。') :
    S.kind === 'sheet' ? hint('仅导入了表格。可以定位主表问题，实际工具参数、合法分支和记忆来源需要配套建集稿。') :
    S.kind === 'report' ? hint('正在查看历史问题清单。结论可能已过期，导入当前建集稿后再修订或导出。') : '';
  const plain = S.kind === 'report' || S.kind === 'platform';
  $('#app').innerHTML = hero() + alert + (active === 'issues' && !plain ? stats() : '') + (
    active === 'insights' ? inspection.page() : active === 'sample' ? sampling.page() : active === 'stats' ? coverageView() : active === 'history' ? historyView() : active === 'export' ? exportView() :
    S.platform ? platformView() : `<section class="layout"><aside class="card left" id="list"></aside><section class="card right" id="detail"></section></section>`);
  if (active === 'sample') sampling.render();
  if (active === 'insights') inspection.render();
  if ($('#list')) {
    listView();
    detailView()
  }
  window.scrollTo(0, top)
}
const levels = [
  ['', '全部待处理'],
  ['error', '明确错误'],
  ['review', '需复核'],
  ['pending', '待核验'],
  ['info', '提示与已复核']
];

function matches(i) {
  return (level ? level === i.level : i.level !== 'info') && (!group || i.category === group) && (!q || [i.code, i.session, idshort(ikey(i)), ikey(i), i.reason, i.field, i.actual, i.category].join(' ').toLowerCase().includes(q.toLowerCase()))
}

function listView() {
  const isData = active === 'data';
  const field = (id, ph, value) => `<label class="search">${icon('search')}<input id="${id}" type="search" placeholder="${ph}" aria-label="${ph}" value="${e(value)}"></label>`;
  $('#list').innerHTML = `<div class="head apart"><div class="h"><h2>${isData?'全部轮次':'问题清单'}</h2><span class="count" id="listSize"></span></div>${isData?btn('batch','批次配置','cog','link small',!S.canEdit):btn('filters','筛选','cog',showAll||level?'pale small':'link small')}</div><div class="filters">${isData?field('dataQ','搜索题号、原话或回复',dataQ)+`<select id="sc" aria-label="一级场景">${opt('',sc,'全部场景')+opts(Object.keys(report.coverage.scenes||M.scenes),sc)}</select><select id="tier" aria-label="难度">${opt('',tier,'全部难度')+opts(['低','中','高'],tier)}</select><select class="all" id="person" aria-label="说话人">${opt('',person,'全部说话人')+opts([...new Set(S.rows.map((_,n)=>speakerAt(n)))],person)}</select>`:field('q','搜索题号、问题或代码',q)+`<select id="group" aria-label="问题类型">${opt('',group,'全部类型')+opts([...new Set(issues.map(i=>i.category))],group)}</select>${showAll||level?`<div class="h all"><select id="level" aria-label="问题状态">${levels.map(([v,t])=>opt(v,level,t)).join('')}</select>${btn('clearFilter','清空筛选','','link small')}</div>`:''}`}</div><div class="scroll" id="picks"></div><div class="leftfoot apart"><span id="range"></span><div class="h" id="paginate"></div></div>`;
  fillList()
}
let offset = 0;

const speakerAt = n => S.rowIdentity?.[n]?.[0] ?? 'A';
function archivedColumns(id){
  const source=S.doc?.legacy_archive || S.doc?.quality_pending;
  const item=source?.source_rows?.find(x=>x.values?.[0]+'/'+x.values?.[4]===id);
  if(!item||!['legacy','gold'].includes(item.format))return '';
  return '<details><summary>历史原表字段（仅供迁移核对）</summary>'+
    (item.format==='legacy'?readout('正负判据与原标签',item.values.slice(7,11)):['会话编号','一级场景','二级场景','难度','轮次','用户指令','参考回答','意图理解','上下文记忆','工具决策','回复质量','特殊判定规则'].map((name,i)=>readout(name,item.values[i])).join(''))+
    '</details>';
}
function visible() {
  return active === 'issues' ? issues.map((i, n) => [i, n]).filter(([i]) => matches(i)) : S.rows.map(([_, r], n) => [r, n]).filter(([r,n]) => (!person || person === speakerAt(n)) && (!tier || tier === r[3]) && (!sc || sc === r[1]) && (!dataQ || [r[0], r[4], idshort(r[0] + '/' + r[4]), r[5], r[6]].join(' ').toLowerCase().includes(dataQ.toLowerCase())))
}

function colName(k) {
  const i = 'ABCDEFGHIJKLMNOP'.indexOf(k);
  if (i >= 0 && k.length === 1) return k + ' 列 · ' + M.headers[i];
  return ({
    review: '语义复核',
    evidence: '证据要求',
    tool_policy: '调用策略',
    condition: '分支条件',
    tool_score_groups: '评分组',
    normal: '基准路径',
    completion: '完成条件'
  })[k] || k
}

function fillList() {
  const data = active === 'data',
    items = visible();
  if (offset >= items.length) offset = 0;
  $('#listSize').textContent = items.length;
  $('#picks').innerHTML = items.slice(offset, offset + 60).map(([v, n]) => {
    if (data) {
      const risk = issues.filter(i => i.level !== 'info' && ikey(i) === v[0] + '/' + v[4]).length;
      return `<button class="pick ${sel===n?'on':''}" data-a="row:${n}"><div class="top">${tag(v[3]||'未定难度',v[3]==='高'?'review':'mint')}${e(v[2])} · ${e(speakerAt(n))} <span class="mono">${e(v[0])} / ${e(v[4])}</span></div><span class="summary">${e(v[5].slice(0,62))}${v[5].length>62?'…':''}${icon('right')}</span><p>${risk?risk+' 项待处理':e(v[9])}</p></button>`
    }
    return `<button class="pick ${ix===n?'on':''}" data-a="issue:${n}"><div class="top">${statusTag(v)}<span>${e(v.category)}</span><span class="mono">${e(v.code)}</span></div><span class="summary">${e(v.reason.slice(0,80))}${icon('right')}</span><p>${e(ikey(v).replace('/','  /  ')||'整批检查')}${v.field?'　·　'+e(colName(v.field)):''}</p></button>`
  }).join('') || noData(items.length ? '暂无记录' : !data && !S.blocked ? '没有待处理问题' : '没有匹配的记录', !data && !S.blocked ? '可查看提示和已复核项目。' : '调整筛选条件后重试。', 'scan', !data && !S.blocked ? btn('level:info', '查看提示与已复核', '', 'link') : btn('clearFilter', '清空筛选', '', 'link'));
  $('#range').textContent = items.length ? `${offset+1} – ${Math.min(offset+60,items.length)} / ${items.length} ${data?'轮':'项'}` : '0 项';
  $('#paginate').innerHTML = items.length > 60 ? btn('prevPage', '', 'left', 'square small', !offset, '上一页') + btn('nextPage', '', 'right', 'square small', offset + 60 >= items.length, '下一页') : data ? '' : btn('handoff', '准备修订单', 'share', 'link small', !S.blocked||S.qualityPending, '准备修订单');
}

function field(title, k, val, type = '', msg = '', ico = '') {
  const c = type === 'code' ? 'code' : '';
  return `<label class="field"><span class="fieldhead"><span class="h">${icon(ico)}${e(title)}</span><small>${e(msg)}</small></span>${Array.isArray(type)?`<select data-k="${k}">${opts(type,val)}</select>`:type==='line'?`<input data-k="${k}" value="${e(val)}">`:`<textarea rows="${c?7:2}" spellcheck="false" class="${c}" data-k="${k}">${pretty(val)}</textarea>`}</label>`
}

function readout(label, value) {
  return `<div class="block"><h3>${e(label)}</h3><div class="wraptext">${pretty(value)||'—'}</div></div>`
}

function pre(i) {
  if (!i) return '';
  let value = typeof i.actual === 'object' ? fmt(i.actual) : String(i.actual ?? '');
  return `<div class="hint ${i.level}">${icon(sym[i.level])}<div><strong>${e(i.reason)}</strong><p>${e(i.fix)}</p>${value?`<p class="wraptext small">当前值　${e(value.slice(0,160))}</p>`:''}${i.decision?`<p>复核依据　${e(i.decision)}</p>`:''}</div>${i.level==='review'&&S.canEdit?btn('review','填写复核依据','','line small'):''}</div>`
}

function mapToRow(i) {
  const explicit = S.rows.findIndex(([n]) => n === i.row);
  if (explicit !== -1) return explicit;
  return S.rows.findIndex(([n, r]) => r[0] + '/' + r[4] === ikey(i))
}

function detailView() {
  const left = active === 'issues',
    i = left ? issues[ix] : null;
  let node = $('#detail');
  current = null;
  edit = null;
  dirty = false;
  if (left && (!i || !matches(i))) {
    node.innerHTML = noData(S.blocked ? '请选择一项问题' : S.kind === 'report' ? '历史报告中没有待处理问题' : '本地检查未发现待处理问题', S.blocked ? '在问题清单中选择一项，查看原文、判据和修改建议。' : S.qualityPending ? '此文件为只读副本。请回到原批次查看独立质检结果。' : S.demo ? '此处仅供练习。点击「导入数据」检查自己的文件。' : S.doc ? '本地检查不包含模型审校。可前往「平台导出」查看预检条件。' : '导入当前建集稿后，可重新检查。', 'circle', S.doc && !S.blocked ? btn('nav:export', '查看导出条件', 'arrow', 'primary') : btn('clearFilter', '查看全部', '', 'line'));
    return
  }
  let idx = left ? mapToRow(i) : sel,
    row = S.rows[idx]?.[1];
  let at = row ? byKey.get(row[0] + '/' + row[4]) : null;
  if (row && S.doc && !S.mismatch && idx < flat.length && flat[idx].k === row[0] + '/' + row[4]) at = idx;
  current = flat[at];
  if (current) edit = structuredClone(current.t);
  if (!row || !S.canEdit || !current) {
    let caseIndex = i && S.doc ? S.doc.cases.findIndex(c => i.reason.includes(c.sample_id)) : -1;
    node.innerHTML = `<div class="apart head"><h2>${e(ikey(i)||row&&row[0]+' / '+row[4]||'批次核验')}</h2>${tag(S.mismatch?'版本不一致':typeLabels[S.kind])}</div><div class="scroll content">${pre(i)}${S.mismatch&&!S.qualityPending?btn('sync','比较并选择版本','book','primary'):''}${row?readout('说话人',speakerAt(idx))+readout('特殊判定规则',S.rowIdentity?.[idx]?.[1]||'N/A')+[5,6,7,8,9,10].map(j=>readout(M.headers[j],row[j])).join('')+archivedColumns(row[0]+'/'+row[4]):S.doc?readout('批次配置',S.doc.batch):hint('当前记录仅供查看。如需修订，请使用原始建集稿。')}</div><div class="foot">${S.canEdit?btn('batch','编辑批次配置','cog')+(caseIndex>=0?btn('openCase:'+caseIndex,'编辑会话规则','edit'):''):btn('load','导入配套资料','up')}${btn('handoff','准备修订单','share','line push',!S.blocked||S.qualityPending)}</div>`;
    return
  }
  const more = issues.filter(x => x.level !== 'info' && ikey(x) === current.k).length;
  const related = left ? '' : issues.map((it, n) => ikey(it) === current.k && it.level !== 'info' ? btn('issueOut:' + n, it.code, 'alert', 'pale small') : '').join('');
  const items = visible(),
    j = items.findIndex(([_, n]) => n === (left ? ix : sel));
  node.innerHTML = `<div class="head apart"><div class="heads"><h2 class="h">${e(row[0])} <span class="crumb">/</span> ${e(row[4])}</h2>${tag(row[1],'mint')}${tag(row[2])}${tag('说话人 '+speakerAt(idx))}${related||''}</div><div class="h">${btn('case','会话规则','cog','link small')}${btn('prev','','left','square line small',j<1,'上一项')}${btn('next','','right','square line small',j+1>=items.length,'下一项')}</div></div><div class="tabs" id="tabs"></div><div class="scroll content" id="pane"></div><div class="foot">${btn('undo','','undo','square line',!S.undo,'撤销上次修订')}${btn('redo','','redo','square line',!S.redo,'重做上次修订')}<span class="small muted keyinfo" id="saveState">${more?'本轮 '+more+' 项待处理':'仅修改本地副本'}</span><div class="push"></div>${btn('rawTurn','高级编辑','','line')}${btn('save','保存并复检','save','primary')}</div>`;
  pane()
}

function pane() {
  const el = $('#pane');
  if (!el || !edit) return;
  const t = edit,
    i = active === 'issues' ? issues[ix] : null;
  const k = current.k;
  $('#tabs').innerHTML = Object.entries({
    basic: '题目与回复',
    points: '评分判据',
    rules: '工具与分支',
    context: '会话与记忆'
  }).map(([v, n]) => btn('tab:' + v, n, '', page === v ? 'active' : '')).join('');
  let body = '';
  if (page === 'basic') {
    const scenes = S.doc?.legacy_archive && ['记忆检索','记忆管理'].includes(t.task) ? {...M.scenes,'个性化记忆':[t.task]} : M.scenes;
    const parent = Object.keys(scenes).find(x => scenes[x].includes(t.task)) || '';
    const p = t.tool_policy || {
      mode: 'not_applicable',
      calls: []
    };
    const path = t.normal || p.calls?.map((_, j) => j).filter(j => p.mode === 'required' && !p.calls[j].optional && !p.calls[j].condition) || [];
    const dims = Object.keys(M.dims).filter(d => t.points?.[d]?.length);
    body = `<div class="row tri">${field('一级场景','parent',parent,['',...Object.keys(scenes)])}${field('二级任务','task',t.task,['',...(scenes[parent]||[])])}${field('难度','difficulty',t.difficulty,['','低','中','高'])}</div>`;
    body += field('说话人', 'speaker', t.speaker??'A', ['A','B','C'], S.doc?.legacy_archive?'原表无说话人列，练习副本默认用 A':'只标发言者。使用 C 需注明第三人参与的理由');
    if (path.length) body += hint('正常路径需调用 '+path.length+' 次工具。请结合认知和执行复杂度定档。');
    body += field('用户原话', 'text', t.text, '', '', 'user') + field('参考回复', 'reply', t.reply, '', '可接受其他等效答法', 'note');
    body += field('特殊判定规则','special_rules',t.special_rules||'','','只写适用条件与判断依据');
    body += archivedColumns(k);
    for (const d of dims.filter(d => ['reply', 'context_memory'].includes(d))) {
      const b = t.basis?.[d] || [];
      body += `<div class="row" style="grid-template-columns:136px 1fr">${field(M.dims[d]+'档位','tier-'+d,b[0]||'',['','低','中','高'])}${field('定档理由','why-'+d,b[1]||'','line')}</div>`
    }
    body += field('语义复核记录', 'review', t.review || '', '', '说明可接受的答法和应排除的错误', 'eye') + `<div class="h">${dims.map(d=>tag(M.dims[d],'mint')).join('')}${btn('tab:points','编辑评分判据','edit','link small')}</div>`;
  } else if (page === 'points') {
    body = `<p class="sub" style="margin-bottom:14px">每项判据都需写明通过和不通过的条件。只添加可独立评分的维度。修改后请核对完成条件和证据。</p>`;
    for (const d of ['context_memory', 'tools', 'reply']) {
      const items = t.points?.[d] || [];
      body += `<div class="block"><div class="apart" style="margin-bottom:11px"><strong>${e(M.dims[d])}　${tag(items.length?items.length+' 项':'不适用',items.length?'mint':'')}</strong>${btn('add:'+d,'添加','plus','line small')}</div>`;
      items.forEach((p, j) => {
        const v = Array.isArray(p) ? p : [p.yes, p.no];
        body += `<div class="apart"><span class="mono muted">${e(p.id|| (d==='tools'?'第 '+(j+1)+' 项':'t'+(current.ti+1)+'_'+d+'_'+(j+1)))}</span>${btn('del:'+d+':'+j,'','trash','square small',false,'删除这对判据')}</div><div class="row">${field((j+1)+'. 正向判据','yes-'+d+'-'+j,v[0]||'')}${field((j+1)+'. 负向判据','no-'+d+'-'+j,v[1]||'')}</div>`
      });
      body += '</div>'
    }
    body += btn('case', '核对任务完成条件', 'cog');
  } else if (page === 'rules') {
    const p = t.tool_policy || {
      mode: 'not_applicable',
      calls: []
    };
    const map = {
      not_applicable: '不考查工具',
      required: '必须调用',
      optional: '可选调用',
      forbidden: '禁止调用'
    };
    body += `<div class="row"><label class="field"><span class="fieldhead">调用策略</span><select data-k="mode">${Object.entries(map).map(([k,v])=>opt(k,p.mode,v)).join('')}</select></label>${field('正常路径调用编号','normal',t.normal?.join(', ')||'','line','从 0 开始，逗号分隔')}</div><div class="apart" style="margin-bottom:12px"><h3>预期调用</h3>${btn('call','添加调用','plus','line small')}</div>`;
    (p.calls || []).forEach((call, j) => {
      const opts = [...M.tools];
      if (!opts.includes(call.name)) opts.unshift(call.name);
      body += `<div class="block"><div class="apart"><span class="mono">#${j}</span><select aria-label="工具名称" data-k="call-${j}">${opts.map(name=>opt(name,call.name)).join('')}</select>${btn('uncall:'+j,'','trash','square',false,'移除本次调用')}</div><div style="margin-top:10px">${field('调用参数','args-'+j,call.arguments||{},'code','JSON')}</div>${branchPick(t,call,j)}</div>`
    });
    body += field('证据要求', 'evidence', t.evidence || '') + `<div class="actions">${btn('ruleEdit','编辑分支、顺序和评分组','cog')}${btn('case','完成条件','file')}${btn('batch','工具权限','layer')}</div>`;
    if (t.branches?.length) body += `<div class="rule"></div>` + t.branches.map(b => readout(b.id, b.requirement)).join('');
  } else {
    const links = flat.filter(a => a.t.sources?.includes(k));
    body = readout('本会话目标', current.c.task_goal) + field('上下文类型', 'context', t.context || '', ['', '同一会话', '跨会话记忆']) + field('来源轮次', 'sources', (t.sources || []).join(', '), 'line', '如 Session-001/T01，多项用逗号分隔') + field('来源事实与送达要求', 'evidence', t.evidence || '');
    body += field('记忆事实与版本','memory',t.memory||[],'code','JSON 数组，注明归属人和来源')+
      field('安全与权限','security',t.security||[],'code','JSON 数组，注明对象、动作及授权决策');
    body += `<p class="sub">本轮引用的题目</p><div class="linkrow">${(t.sources||[]).map(k=>btn('goto:'+k,k,'link','pale small',!byKey.has(k))).join('')||'未关联'}</div><p class="sub">引用本轮的题目</p><div class="linkrow">${links.map(a=>btn('goto:'+a.k,a.k,'right','line small')).join('')||'暂无关联题目'}</div>`;
    body += `<div class="rule"></div><h3 style="margin-bottom:12px">完整会话 · ${current.c.turns.length} 轮</h3>` + current.c.turns.map((x, n) => `<div class="block ${n===current.ti?'green':''}">${btn('goto:'+turnID(current.ci,n),'T'+String(n+1).padStart(2,'0'),'link','link small')}<p>【${e(x.speaker??'A')}】${e(x.text)}</p><p class="muted">${e(x.reply)}</p></div>`).join('');
  }
  el.innerHTML = pre(i) + body;
  el.scrollTop = 0;
  if (page === 'rules') $$('[data-k^="args-"]').forEach(a => a.style.minHeight = (Math.min(180, Math.max(62, a.value.split('\n').length * 20 + 20))) + 'px')
}

function branchPick(t, call, j) {
  const branches = (t.branches || []).filter(v => v?.id);
  const choices = branches.flatMap(v => [
    [v.id + '|met', v.id + ' · 条件满足'],
    [v.id + '|conflict', v.id + ' · 条件不满足']
  ]);
  const cur = call.condition ? call.condition.branch + '|' + call.condition.when : '';
  if (cur && !choices.some(a => a[0] === cur)) choices.push([cur, '引用失效 · ' + cur]);
  const earlier = t.tool_policy.calls.slice(0, j).filter(c => ['modify_reminder', 'cancel_reminder', 'create_reminder'].includes(c.name));
  const targets = [...new Set(earlier.map(c => c.name).concat(call.readback_after ? [call.readback_after] : []))];
  return `<div class="row"><label class="field"><span class="fieldhead">何时调用</span><select data-k="condition-${j}">${opt('',cur,'无分支条件')+choices.map(([id,v])=>opt(id,cur,v)).join('')}</select></label><label class="field"><span class="fieldhead">必要性</span><select data-k="optional-${j}">${opt('no',call.optional?'yes':'no',t.tool_policy.mode==='optional'?'本轮可选':'条件满足时必须调用')+opt('yes',call.optional?'yes':'no','允许跳过')}</select></label></div>
 ${call.name==='get_reminders'&&targets.length?`<label class="field">写入后复查<select data-k="readback-${j}">${opt('',call.readback_after,'普通查询')+opts(targets,call.readback_after)}</select></label>`:''}
 ${call.condition?`<p class="sub">${e(branches.find(v=>v.id===call.condition.branch)?.requirement||'待核对条件')}</p>`:''}`
}

function changed() {
  dirty = true;
  if ($('#saveState')) $('#saveState').textContent = '有未保存的修改'
}

function collect() {
  if (!edit || !$('#pane')) return;
  const t = edit;
  for (const el of $$('#pane [data-k]')) {
    if (el.dataset.touched !== '1') continue;
    const k = el.dataset.k,
      v = el.value,
      [name, d, j] = k.split('-');
    if (k === 'parent') continue;
    if (k === 'normal') {
      if (!v.trim()) delete t.normal;
      else t.normal = v.split(/[,，\s]+/).filter(Boolean).map(x => {
        if (!/^\d+$/.test(x)) throw Error('调用编号应为从 0 开始的整数。');
        return +x
      })
    } else if (k === 'mode') {
      t.tool_policy ??= {
        calls: []
      };
      t.tool_policy.mode = v
    } else if (k === 'sources') t.sources = v.split(/[\n,，\s]+/).filter(Boolean);
    else if (['tier', 'why'].includes(name)) {
      t.basis ??= {};
      t.basis[d] ??= ['', ''];
      t.basis[d][name === 'tier' ? 0 : 1] = v
    } else if (['yes', 'no'].includes(name)) {
      let p = t.points[d][+j];
      p[Array.isArray(p) ? +(name === 'no') : name] = v
    } else if (['condition', 'optional', 'readback'].includes(name)) {
      const call = t.tool_policy.calls[+d];
      if (name === 'condition') {
        if (v) {
          const [branch, when] = v.split('|');
          call.condition = {
            branch,
            when
          }
        } else delete call.condition
      }
      if (name === 'optional') {
        if (v === 'yes') call.optional = true;
        else delete call.optional
      }
      if (name === 'readback') {
        if (v) call.readback_after = v;
        else delete call.readback_after
      }
    } else if (name === 'call') t.tool_policy.calls[+d].name = v;
    else if (name === 'args') t.tool_policy.calls[+d].arguments = parse(v, '调用参数');
    else if (k === 'memory' || k === 'security') {
      const entries=parse(v);
      if(!Array.isArray(entries)||entries.some(x=>!x||typeof x!=='object'||Array.isArray(x)))throw Error('请填写 JSON 对象数组。');
      t[k]=entries;
    }
    else t[k] = v;
  }
}

function parse(str, label = 'JSON') {
  try {
    return JSON.parse(str)
  } catch (ex) {
    throw Error(label + ' 格式有误。' + ex.message)
  }
}

const table = (header, rows, cls = '') => `<div class="scrolltable"><table class="${cls}"><thead><tr>${header.map(h=>`<th>${e(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(cell=>`<td>${cell}</td>`).join('')+'</tr>').join('')}</tbody></table></div>`;

function bars(data) {
  const max = Math.max(1, ...Object.values(data).map(Number));
  return Object.entries(data).map(([key, v]) => `<div class="barline"><span>${e(key)}</span><div class="track"><div class="fill" style="width:${Number(v)/max*100}%"></div></div><b>${e(v)}</b></div>`).join('')
}

function goldToolCoverage(c) {
  const names = {
    get_robot_status:'设备状态', adjust_volume:'音量调节', set_tts_voice:'音色切换', sleep_conversation:'会话休眠',
    capture_robot_camera:'拍摄画面', locate_target:'目标定位', identify_visible_people:'人员识别',
    get_reminder_clock:'日期与时间', get_reminders:'查询提醒', create_reminder:'创建提醒',
    modify_reminder:'修改提醒', cancel_reminder:'取消提醒', move_robot:'移动控制',
    perform_robot_action:'单个动作', execute_robot_plan:'组合动作', stop_robot_motion:'停止运动',
    resume_robot_motion:'恢复运动', web_search:'联网搜索', render_output:'输出编排'
  };
  const tools=Object.entries(c.tools);
  const summary=[['覆盖工具',tools.length,'种'],['预期调用',c.normal_requests,'次'],
    ['有调用的轮次',c.tool_turns,'轮'],['考查零调用',c.zero_tool_turns,'轮']];
  const counts=Object.entries(c.normal_calls).map(([n,count])=>tag(`${n} 次调用 · ${count} 轮`,'mint'));
  return `<div class="bxFacts">${summary.map(([title,n,unit])=>`<div>${title}<b>${e(n)} ${unit}</b></div>`).join('')}</div>
    <div class="tags">${counts.join('')}${tag('联网与其他工具同轮 '+c.web_combo_turns+' 轮，其中 '+c.web_combo_ordered+' 轮有先后依赖')}</div>
    <p class="sub" style="margin-top:12px">按第三批金集的成功路径统计。可合查的请求合并计数，缺证补查和重试不计入。同一轮多次使用同一工具只计 1 轮，调用次数逐次计入。实际执行可能因条件分支而变化。</p>
    ${table(['工具名称','涉及轮数','基准调用次数'],tools.map(([id,v])=>[
      `${e(names[id]||id)} <code>${e(id)}</code>`,e(v?.turns),e(v?.requests)]),'goldTools')}`;
}

function coverageView() {
  const c = report.coverage;
  if (!c.turns) return noData('缺少逐轮覆盖数据', '请导入建集稿或包含主表的工作包。', 'chart', btn('load', '导入', 'up', 'primary'));
  const panel = (name, cnt) => `<div class="card widecard"><h2>${name}</h2>${bars(cnt)}</div>`;
  const mem = c.context || {};
  const gold = c.tool_source==='gold_baseline' && c.tools;
  const tools = !gold && c.tools ? table(['工具名称', '涉及轮数', '正常路径调用次数', '声明轮数'], Object.entries(c.tools).map(([k, v]) => [`<code>${e(k)}</code>`, e(v?.turns), e(v?.requests), e(v?.declared_turns)])) : '';
  return `<div class="grid">${panel('场景分布（轮）',c.scenes)}${panel('难度分布（轮）',{...c.difficulty,'无效标签':c.invalid_difficulty})}${panel('评测维度（同一轮可计入多项）',c.dimensions)}${panel('记忆来源（轮）',mem)}</div>
 <div class="card widecard"><h2>任务分布与会话长度</h2>${table(['一级场景','轮数','二级任务与轮数'],Object.keys(c.scenes).map(k=>[e(k),e(c.scenes[k]),(M.scenes[k]||['记忆检索','记忆管理']).map(x=>tag(x+' '+(c.tasks[x]||0),'mint')).join(' ')]))}<div class="tags">${Object.entries(c.session_lengths||{}).map(([k,v])=>tag(k+' 轮会话 '+v+' 个')).join('')}</div></div>
 <div class="card widecard" id="toolCoverage"><h2>工具覆盖</h2>${gold?goldToolCoverage(c):tools?`<div class="tags">${Object.entries(c.normal_calls||{}).map(([k,v])=>tag(k+' 次调用 · '+v+' 轮','mint')).join('')}${tag('联网与其他工具同轮使用 '+c.web_combo_turns+' 轮')}${tag('有调用顺序要求 '+c.web_combo_ordered+' 轮')}</div><p class="sub" style="margin-top:12px">按题稿的正常路径统计，共需调用工具 ${e(c.normal_requests)} 次。不计可跳过的调用、内部动作和重试。</p>${tools}`:hint(S.gold?'当前副本与金集基准记录不匹配。请先保存修改，再重新载入金集以查看原表统计。':'主表缺少完整的工具调用规则，无法统计调用次数。')}</div>`
}
const pathNames = {
  batch: '批次',
  cases: '会话',
  turns: '轮次',
  difficulty: '难度',
  text: '用户原话',
  reply: '参考回复',
  review: '复核记录',
  evidence: '证据要求',
  task: '任务',
  basis: '定档依据',
  context: '上下文',
  points: '评分判据',
  tools: '工具调用',
  tool_policy: '工具策略',
  sources: '来源',
  calls: '调用',
  condition: '条件',
  branches: '分支',
  completion: '完成条件',
  speaker: '说话人', special_rules: '特殊判定规则', memory: '记忆事实', security: '安全与权限',
  context_memory: '上下文与记忆',
  yes: '正向',
  no: '负向'
};

function pathText(path) {
  return path.map((x, j) => typeof x === 'number' ? String(x + 1) : (Object.hasOwn(pathNames, x) ? pathNames[x] : x)).join(' › ')
}

function diffs(list) {
  return list?.length ? table(['位置', '修改前', '修改后'], list.map(([path, a, b]) => [e(pathText(path)), pretty(a) || '—', pretty(b) || '—']), 'diff') : ''
}

function lessonPanel() {
  if (!S.lessonCandidates?.length) return '';
  const list = S.lessonCandidates.map(x => '<li><b>' + e(x.task + ' · ' + x.code) +
    '</b>　' + e(x.prevent) + ' ' + e(x.allowed) + '</li>').join('');
  return '<section class="card widecard"><h2>可复用的出题经验</h2><p>本地复检未发现待处理问题。确认后，仅将任务分类、规则和修订摘要保存在本机，供后续出题参考。</p><ul>' +
    list + '</ul>' + btn('remember','确认保存经验','circle','primary') + '</section>';
}

function historyView() {
  return lessonPanel() + `<section class="card widecard"><div class="apart"><h2>修订记录 · ${S.history.length}</h2><div class="actions">${btn('undo','撤销','undo','line',!S.undo)}${btn('redo','重做','redo','line',!S.redo)}${btn('download:history','下载记录','down','line',!S.history.length)}</div></div><div class="rule"></div>${S.history.length?[...S.history].reverse().map((x,j)=>`<details class="block" ${j?'':'open'}><summary style="cursor:pointer"><strong>${e(x.title)}　${e(x.focus)}</strong>　${tag('待处理 '+x.before+' → '+x.after,'mint')}　<small class="muted">${e(x.at.replace('T',' ').slice(0,19))}</small></summary><div style="margin-top:12px" class="sub">${x.removed.length?'已解决　'+e(x.removed.join('、')):''}　${x.added.length?'新增　'+e(x.added.join('、')):''}</div>${x.details?readout('说明',x.details):''}${diffs(x.diff)}${x.truncated?hint('本次变更较多，只展示前 80 个字段。'):''}</details>`).join(''):noData('还没有修订记录','修改并确认保存后，记录会显示在这里。停止服务前请下载工作包。','history')}</section>`
}

function exportView() {
  const c = report.coverage,
    pkg = S.receipt?.packages || [];
  const gate = (n, title, txt, ok, skip = '') => `<div class="block ${!skip&&ok?'green':''}">${tag(skip?'不适用':ok?'已通过':'待处理',skip?'ghost':ok?'mint':'review')}<h3>${n}. ${title}</h3><p class="sub">${e(skip||txt)}</p></div>`;
  let risk = issues.filter(x => x.level !== 'info');
  return `<div class="card widecard"><div class="apart"><div><h2>平台导出</h2><p class="sub">${S.qualityPending?'当前文件为只读副本，不支持预检或正式导出。':S.demo?'样例可用于练习预检，不能正式导出。':S.platform?'平台文件仅支持离线格式检查。':S.kind==='report'?'历史报告仅供查阅。请先导入建集稿。':'本地预检只验证平台导入要求，不包含双模型独立质检。'} 不会向线上平台提交任务。平台版本 ${e(M.revision.slice(0,7))}。</p></div>${tag(S.ready?'可以导出':S.platform?'仅预检':S.qualityPending||S.kind==='report'?'仅查看':'暂不可导出',S.ready?'mint':S.qualityPending||S.platform||S.kind==='report'?'ghost':'review')}</div>
 <div class="gates">${gate(1,'核对工作副本',S.mismatch?'请核对主表与建集稿的差异。':S.doc?(S.doc.batch?.schema?'已读取建集稿和平台格式。':'请在批次配置中补充平台格式。'):'正式导出需要配套建集稿。',S.doc&&!S.mismatch&&S.doc.batch?.schema,S.platform?'平台文件可直接预检，无需工作副本。':'')}${gate(2,'处理整批问题',S.blocked?'请先处理下方 '+S.blocked+' 项问题。':S.doc?'本地检查未发现待处理问题。':'请先导入建集稿进行检查。',S.doc&&!S.blocked,S.platform?'仅检查导入格式，不核验题目内容。':'')}${gate(3,'平台离线预检',pkg.length?pkg.length+' 个文件包通过离线导入与校验。':'核对平台字段、条件、映射关系和文件大小。',pkg.length,S.qualityPending?'当前文件只读。请回到原批次查看导出条件。':S.kind==='report'?'历史报告不能用于预检。':'')}</div>
 <div class="actions">${btn('preflight','运行预检','scan',S.ready?'line':'primary',!S.canPreflight)}${btn('download:formal','下载平台导入包','box','primary',!S.ready)}${btn('download:work','下载工作包','save','line',!S.canEdit)}${btn('batch','批次配置','cog','line',!S.canEdit)}</div></div>
 ${risk.length?`<div class="card widecard"><h2>待处理问题 · ${risk.length}</h2>${table(['题目','状态','问题','处理'],risk.slice(0,60).map(i=>[e(ikey(i)||'整批'),statusTag(i),e(i.reason),btn('issueOut:'+issues.indexOf(i),'定位','right','link small')]))}${risk.length>60?btn('nav:issues','查看全部问题','arrow'):''}</div>`:''}
 ${pkg.length?`<div class="card widecard"><h2>预检结果</h2>${table(['文件','会话与轮次','格式与量表','文件大小','最大请求大小'],pkg.map(p=>[e(p.file||'当前文件'),e(p.cases+' 个会话 / '+p.turns+' 轮'),e(p.version+' / '+p.rubric),bytes(p.file_bytes),bytes(Math.max(p.inspect_bytes,p.validate_bytes))]))}<p class="sub">实际权限、设备状态及记忆是否已保存和送达，需在评测运行时确认。平台包解压后，每个 JSON 按编号导入一次。要保留可编辑的底稿，请另存工作包。</p></div>`:''}`
}

function bytes(n) {
  return n > 1048576 ? (n / 1048576).toFixed(2) + ' MiB' : (n / 1024).toFixed(1) + ' KiB'
}

function platformView() {
  return `<div class="card widecard"><div class="apart"><h2>${e(S.platform.schemaVersion)}</h2>${btn('nav:export','前往格式预检','arrow','primary')}</div>${hint('平台文件缺少本地难度和正负判据。此处仅供查看，编辑题目需导入建集稿。')}${table(['会话','轮次','用户原话','工具策略'],S.platform.cases.flatMap(c=>c.turns.map((t,j)=>[e(c.sample_id),e(j+1),e(t.text),e(t.tool_policy?.mode)])))} </div>`
}

function editor(title, obj, fn, advice) {
  opener = fn;
  showDialog(title, (advice ? hint(advice) : '') + `<textarea id="jsonEdit" class="code" spellcheck="false" style="height:45dvh" aria-label="规则 JSON">${pretty(obj)}</textarea>`, btn('applyJson', '预览修改', 'eye', 'primary'), true)
}

function importer(merge = false) {
  files = [];
  const txt = merge ? '请选择 Skill 返回的修订包或建集稿。请保留原会话、题号、配额和保护范围。确认差异后才会合并。' : '建议同时导入 draft.json 和 dataset.xlsx，也可直接导入工作包 ZIP。单独导入主表时只能检查表内信息。平台文件和历史报告仅供查看。';
  showDialog(merge ? '合并修订稿' : '导入数据', `<p class="sub">${txt}</p><div class="drop" id="drop"><div class="iconbox">${icon('up')}</div><strong>拖入文件或点击下方按钮选择</strong><span class="muted small">XLSX、XLSM、JSON 或 ZIP，总计不超过 64 MiB</span><input type="file" multiple id="files" accept=".json,.xlsx,.xlsm,.zip"><div class="filelist small"></div></div><label class="field"><div class="fieldhead">工作表名称 <small>多张表使用相同表头时填写</small></div><input id="sheet" placeholder="留空自动识别"></label>${!merge&&S.history.length?hint('导入将替换当前副本。如需保留修改，请先下载工作包。'):''}<div class="actions">${!merge?btn('demo','载入金集（500 轮）','layer','link'):''}${S.doc&&S.canEdit?btn('download:work','下载当前工作包','save','link'):''}</div>`, btn(merge ? 'merge' : 'upload', merge ? '预览合并' : '导入并检测', 'scan', 'primary'));
  const pick = list => {
    files = [...list];
    $('.filelist').textContent = files.map(x => x.name + '（' + bytes(x.size) + '）').join('、')
  };
  $('#files').onchange = ev => pick(ev.target.files);
  $('#drop').ondragover = ev => {
    ev.preventDefault();
    $('#drop').classList.add('over')
  };
  $('#drop').ondragleave = () => $('#drop').classList.remove('over');
  $('#drop').ondrop = ev => {
    ev.preventDefault();
    $('#drop').classList.remove('over');
    pick(ev.dataTransfer.files)
  }
}
async function upload(merge) {
  if (!files.length) throw Error('请先选择文件');
  if (files.reduce((v, f) => v + f.size, 0) > 64 * 1024 * 1024) throw Error('所选文件总大小不能超过 64 MiB。');
  const values = {
    sheet: $('#sheet').value,
    files: await Promise.all(files.map(file => new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve({
        name: file.name,
        base64: fr.result.split(',')[1]
      });
      fr.onerror = () => reject(Error('读取文件失败'));
      fr.readAsDataURL(file)
    })))
  };
  if (merge) return preview('return', values);
  if (S.history.length && !confirm('导入会替换当前副本。确认已保存所需内容并继续吗？')) return;
  const data = await api('load', values);
  modal.close();
  offset = 0;
  apply(data, true);
  toast(S.kind==='report'?'已载入历史报告。':S.kind==='platform'?'已导入平台文件，可运行离线预检。':'导入完成，已执行本地检查。')
}

function downloads() {
  showDialog('下载副本与报告', `<div class="block"><h3>工作副本</h3><p class="sub">${S.qualityPending?'只读文件不能另存为可编辑工作包。':S.gold?'金集原表保留最初的 500 轮。工作包包含本次修改，重新导入后只读。':S.demo?'样例可用于练习。下载的示例副本仅供查看。':S.canEdit?'下载工作包可保留当前题库与修订记录，下次导入后可继续编辑。':'当前文件无法保存为工作包。'}</p><div class="actions" style="margin-top:12px">${S.gold?btn('download:gold','金集原表 XLSX','down','line'):''}${btn('download:work','工作包 ZIP','box','line',!S.canEdit)}${btn('download:draft','建集稿 JSON','file','line',!S.doc)}</div></div><div class="block"><h3>本地检查记录</h3><div class="actions">${btn('download:report','问题清单 JSON','down')}${btn('download:markdown','检查报告 MD','file','line',S.kind==='report')}${btn('download:history','修订记录','history','line',!S.history.length)}</div></div><div class="actions">${btn('handoff','准备修订单','share','line',!S.blocked||S.qualityPending)}${btn('return','合并修订稿','up','line',!S.doc||S.qualityPending)}${btn('nav:export','查看导出条件','arrow','primary push')}</div>`)
}

function handoff() {
  const codes = {};
  issues.filter(i => i.level !== 'info').forEach(i => codes[i.code] = (codes[i.code] || 0) + 1);
  showDialog('准备修订单', `<p>先选择需要处理的问题，下载修订单后交给 <code>$bumi-eval-dataset</code>。检测器不会自动发送文件。</p><label class="field">选择问题范围<select id="handoffCode">${opt('','','所有待处理问题')+Object.entries(codes).map(([k,v])=>opt(k,'',k+' · '+v+' 项 · '+issues.find(i=>i.code===k).module)).join('')}</select></label>${hint('即使只选一类问题，修订单仍可能包含完整题库、问题依据和修订历史。分享前请核对权限。')}<div class="rule"></div><p class="sub">收到修订稿后，优先选择带版本信息的修订包。合并前请核对差异。</p>${btn('return','合并修订稿','up','line',!S.doc||S.qualityPending)}`, btn('order', '下载修订单', 'down', 'primary'))
}
async function preview(action, values) {
  const x = await api(action, values);
  cmd = {
    ...values,
    action,
    commit: true,
    stamp: x.stamp
  };
  if (!x.diff.length && !S.mismatch) throw Error('未检测到改动，请先修改内容。');
  showDialog(x.title + ' · 核对改动', `<div class="tags">${tag('改动 '+x.changed.length+' 轮','mint')+tag('需关联复核 '+x.linked.length+' 轮')+tag('修改后错误 '+x.counts.error+' 项',x.counts.error?'error':'mint')+tag('待核验 '+x.counts.pending+' 项')}</div>${x.linked.length?hint('请同时核对关联轮次　'+x.linked.join('、')):''}${diffs(x.diff)||hint('将用当前建集稿重新生成主表。原文件不变。')}${x.diff.length>=250?hint('变更较多，仅展示前 250 处。'):''}<p class="sub">确认后只修改本地副本，并重新检查整批题目。导出前需重新运行平台预检。</p>`, btn('commit', '确认保存并复检', 'circle', 'primary'), true)
}

function listReset() {
  offset = 0;
  const match = visible()[0];
  if (active === 'data') sel = match ? match[1] : -1;
  else {
    ix = match ? match[1] : -1;
    page = autoPage(issues[ix])
  }
  fillList();
  detailView()
}

function focusItem(n, tab = 'issues') {
  if (!cleanExit()) return;
  if (tab !== active) {
    active = tab;
    level = group = q = dataQ = sc = person = tier = ''
  }
  if (tab === 'issues') {
    ix = n;
    if (issues[n]?.level === 'info') level = 'info';
    page = autoPage(issues[ix])
  } else {
    sel = n;
    page = 'basic'
  }
  const pos = visible().findIndex(a => a[1] === n);
  offset = Math.max(0, Math.floor(pos / 60) * 60);
  const y = $('#picks')?.scrollTop || 0;
  render();
  $('#picks').scrollTop = y;
  const focused = $('.pick.on');
  if (focused && $('#picks')) {
    const rect = focused.getBoundingClientRect(),
      container = $('#picks').getBoundingClientRect();
    if (rect.top < container.top || rect.bottom > container.bottom) $('#picks').scrollTop += rect.top - container.top - 12
  }
  if (innerWidth <= 780) $('#detail').scrollIntoView({
    behavior: 'smooth',
    block: 'start'
  })
}
async function change(action, v = {}) {
  const fresh = await api(action, v);
  modal.close();
  offset = 0;
  const here = active === 'data' && S.doc ? sel : null;
  if (active === 'issues') {
    group = q = level = '';
    showAll = false
  }
  apply(fresh, false, here !== null);
  if (action === 'preflight') {
    if (!S.receipt) toast('平台预检未通过，请查看下方待处理问题。', true);
    else toast('已通过平台离线预检')
  } else toast('本地复检完成，剩余 ' + S.blocked + ' 项待处理')
}

function editBatch() {
  const {
    resolutions,
    followups,
    ...config
  } = S.doc.batch;
  const form = `<div class="row">
 <label class="field">平台格式<select id="schema">${opt('',config.schema,'待确认')+opt('v3',config.schema,'v3 · v7 量表')+opt('v2',config.schema,'v2 · v6 量表')}</select></label>
 <label class="field">平台仓库版本<input id="rev" value="${e(config.revision||'')}" placeholder="填写已核对的提交号"></label>
 <label class="field">测试身份别名<input id="identity" value="${e(config.identity||'')}" placeholder="请勿填写真实密钥"></label>
 <label class="field">时区<input id="timezone" value="${e(config.timezone||'')}" placeholder="Asia/Shanghai"></label></div>
 <label class="h"><input type="checkbox" id="memory" ${config.memory===true?'checked':''}> 测试环境支持长期记忆，已按说话人隔离身份和记忆</label>
 <details class="block"><summary>说话人和记忆条件</summary>
 <label class="field">第三人 C 参与的必要性<input id="speakerC" value="${e(S.doc.speaker_c_reason||'')}" placeholder="优先使用 A、B。仅需三方参与时填写。"></label>
 <label class="field">实际短期记忆窗口（轮）<input type="number" min="1" step="1" id="shortWindow" value="${e(S.doc.short_term_window??'')}"></label>
 <label class="field">历史隔离方案<textarea id="isolationPlan">${e(S.doc.history_isolation_plan||'')}</textarea></label>
 <label class="field">预置事实 JSON（只填测试前的合成事实）<textarea class="code" id="preloadFacts">${pretty(S.doc.memory_preload||[])}</textarea></label>
 <p class="sub">预置版本 ${e(S.insights?.memory?.sha256||'暂无')}。修改事实后请清空旧回执，先保存再重新导出。</p>
 <label class="field">本版本已导入目标环境的回执<textarea id="preloadReceipt" placeholder="收到真实回执后再填写，文件生成不代表已导入。">${e(S.doc.preload_confirmation?.receipt||'')}</textarea></label>
 </details>
 <div class="rule"></div><h3>本批允许的模型工具</h3><p class="sub">只勾选已获授权的工具。联网检索还需在会话规则中启用。</p>
 <div class="tool-grid">${M.tools.map(x=>`<label class="h mono"><input type="checkbox" name="tool" value="${x}" ${config.tools?.includes(x)?'checked':''}>${x}</label>`).join('')}</div>
 <div class="rule"></div><p class="sub">此处不能调整题量、配额或保护范围。更改测试条件后需重新复核。</p>`;
  showDialog('批次配置', form, btn('batchRaw', '完整配置', 'cog') + btn('applyBatch', '预览修改', 'eye', 'primary'), true)
}

function editedIdentity(){
  const facts = parse($('#preloadFacts').value || '[]');
  if(!Array.isArray(facts))throw Error('请填写预置事实数组。');
  const receipt=$('#preloadReceipt').value.trim();
  const fields={
    speaker_c_reason:$('#speakerC').value.trim(),
    short_term_window:$('#shortWindow').value===''?null:Number($('#shortWindow').value),
    history_isolation_plan:$('#isolationPlan').value.trim(),
    memory_preload:facts,
    preload_confirmation:receipt===S.doc.preload_confirmation?.receipt?S.doc.preload_confirmation:
      receipt?{receipt,sha256:S.insights?.memory?.sha256}:null
  };
  return Object.fromEntries(Object.entries(fields).filter(([k,v])=>
    (k in S.doc || (Array.isArray(v)?v.length:!!v)) && JSON.stringify(v)!==JSON.stringify(S.doc[k])));
}

function editedBatch() {
  const {
    resolutions,
    followups,
    ...cfg
  } = S.doc.batch;
  for (const [k, selector] of Object.entries({
      revision: '#rev',
      schema: '#schema',
      identity: '#identity',
      timezone: '#timezone'
    })) {
    const v = $(selector).value.trim();
    if (v || k in cfg) cfg[k] = v;
  }
  if ($('#memory').checked || 'memory' in cfg) cfg.memory = $('#memory').checked;
  const selected = $$('input[name="tool"]:checked').map(i => i.value),
    old = cfg.tools || [];
  cfg.tools = Array.isArray(old) && selected.length === old.length && selected.every(a => old.includes(a)) ? old : selected;
  return cfg;
}

function caseEditor(ci) {
  const {
    turns,
    ...base
  } = S.doc.cases[ci];
  const tasks = new Map(),
    branches = new Map();
  turns.forEach((t, j) => {
    Object.entries(t.points || {}).forEach(([d, items]) => {
      if (d !== 'tools') items.forEach((item, n) => tasks.set(item.id || ('t' + (j + 1) + '_' + d + '_' + (n + 1)), '第 ' + (j + 1) + ' 轮 · ' + M.dims[d] + ' · ' + (item.yes || item[0])))
    });
    if (t.tool_policy && t.tool_policy.mode !== 'not_applicable') {
      tasks.set('auto_tools_' + (j + 1), '第 ' + (j + 1) + ' 轮 · 工具调用');
      if (t.tool_policy.mode === 'required' && t.tool_policy.calls?.length) tasks.set('auto_args_' + (j + 1), '第 ' + (j + 1) + ' 轮 · 工具参数')
    }
    (t.branches || []).forEach(b => branches.set(b.id, '第 ' + (j + 1) + ' 轮 · ' + b.requirement));
  });
  const list = (id, map, arr = []) => {
    for (const k of arr)
      if (!map.has(k)) map.set(k, '找不到引用的判据或分支，请核对编号');
    return [...map.entries()].map(([k, v]) => `<label class="h" style="align-items:baseline;margin:8px 0"><input name="${id}" type="checkbox" value="${e(k)}" ${arr.includes(k)?'checked':''}><span class="sub">${e(v)} <code>${e(k)}</code></span></label>`).join('')
  };
  const c = base.completion || {};
  const form = `<label class="field">会话目标<textarea id="goal">${e(base.task_goal)}</textarea></label><label class="h"><input id="allowWeb" type="checkbox" ${base.allow_web_search?'checked':''}>允许本会话联网检索</label><div class="rule"></div>
 <h3>任务完成条件</h3><p class="sub">勾选完成任务所必需的判据。任务完成情况和各项行为得分分别判定。</p>
 ${list('checks',tasks,c.required_checks)}
 ${branches.size||c.required_branches?.length?`<div class="rule"></div><h3>必须同时满足的分支</h3>${list('branches',branches,c.required_branches)}<label class="field">说明这些分支为何能同时成立<textarea id="completionReview">${e(base.completion_review)}</textarea></label>`:''}
 <label class="field">独立回查轮次 <small class="muted">从 1 开始，多个轮号用逗号分隔</small><input id="verifyTurns" value="${e(c.verification_turns?.join(', '))}"></label>`;
  showDialog(base.sample_id + ' · 会话规则', form, btn('caseRaw:' + ci, '完整配置', 'cog') + btn('applyCase:' + ci, '预览修改', 'eye', 'primary'), true)
}

function editedCase(ci) {
  const {
    turns,
    ...cfg
  } = S.doc.cases[ci];
  cfg.task_goal = $('#goal').value;
  if ($('#allowWeb').checked || 'allow_web_search' in cfg) cfg.allow_web_search = $('#allowWeb').checked;
  const values = group => $$(`input[name="${group}"]:checked`).map(a => a.value);
  const checks = values('checks'),
    br = values('branches'),
    vt = $('#verifyTurns').value.split(/[\s,，]+/).filter(Boolean).map(x => {
      if (!/^\d+$/.test(x)) throw Error('回查轮次必须是整数');
      return +x
    });
  cfg.completion = {
    required_checks: checks,
    required_branches: br,
    verification_turns: vt
  };
  if ($('#completionReview')?.value || cfg.completion_review) cfg.completion_review = $('#completionReview')?.value || '';
  return cfg;
}

function codeEditor(type) {
  if (!S.canEdit) return;
  if (type === 'rawTurn') {
    collect();
    editor('本轮完整内容与规则', edit, obj => save(obj), '可编辑本轮内容、证据、条件和判据编号。保存后会按新内容重建主表。')
  } else if (type === 'ruleEdit') {
    collect();
    const fields = ['tool_policy', 'normal', 'rules', 'branches', 'tool_semantics', 'tool_score_groups'];
    editor('工具与条件规则', Object.fromEntries(fields.filter(k => k in edit).map(k => [k, edit[k]])), obj => {
      const t = structuredClone(edit);
      for (const f of fields) delete t[f];
      if (Object.keys(obj).some(k => !fields.includes(k))) throw Error('此处只编辑工具与条件字段');
      return save({
        ...t,
        ...obj
      })
    }, '调用从 0 编号。写入需要满足条件时，复查也要核对实际分支。');
  }
}

function save(obj) {
  const unchanged = JSON.stringify(obj) === JSON.stringify(current.t);
  if (unchanged) throw Error('本轮内容没有变化。');
  const cmdData = {
    ci: current.ci,
    ti: current.ti,
    value: obj
  };
  if (obj.review && obj.review === current.t.review) {
    opener = cmdData;
    return showDialog('是否保留原复核记录？', readout('本轮复核记录', obj.review) + hint('题意、条件或可接受的答法有变化时，请清空旧记录，待修订后重新填写依据。'), btn('invalidate', '清空旧记录', '', 'line') + btn('retain', '已核实，继续沿用', 'circle', 'primary'))
  }
  return preview('turn', cmdData)
}
async function act(name) {
  const [a, b, c] = name.split(':');
  switch (a) {
    case 'close':
      modal.close();
      return;
    case 'nav':
      if (!cleanExit()) return;
      modal.close();
      if(active==='quality') {
        if (!qaCanLeave()) return;
        if(b!=='quality') {
          clearTimeout(qualityTimer);
          qaEpoch++;
          qaRoute(null);
        }
      }
      active = active==='quality' && b==='issues' && S.gold ? 'data' : b;
      group = sc = person = q = level = tier = dataQ = '';
      offset = ix = sel = 0;
      page = active === 'issues' ? autoPage(issues[0]) : 'basic';
      render();
      return;
    case 'load':
    case 'return':
      if (dirty) throw Error('本轮修改尚未保存。请先保存，或切换题目并放弃修改。');
      importer(a === 'return');
      return;
    case 'upload':
    case 'merge':
      await upload(a === 'merge');
      return;
    case 'demo': {
      if ((!S.gold || S.history.length) && !confirm('载入金集将替换当前本地副本。已保存需要保留的内容，继续载入吗？')) return;
      const resp = await api('demo');
      modal.close();
      offset = 0;
      apply(resp, true);
      return
    }
    case 'notes':
      showDialog('本批导入说明', S.notes.map(n => hint(n)).join(''));
      return;
    case 'downloads':
      if (!dirty) downloads();
      else throw Error('请先保存本轮改动，再下载副本');
      return;
    case 'remember': {
      if (!confirm('确认将这些出题经验保存在本机，供后续同类任务参考吗？')) return;
      const fresh = await api('remember', {confirmed:true});
      apply(fresh, false, true);
      toast(fresh.learnedCount ? '已保存本批出题经验' : '相同经验已记录，无需重复保存');
      return
    }
    case 'handoff':
      if (dirty) throw Error('请先保存本轮修改');
      handoff();
      return;
    case 'order':
      await api('handoff', {
        code: $('#handoffCode').value
      }, true);
      modal.close();
      return;
    case 'download':
      await api(b, {}, true);
      if(['preload','formal'].includes(b))inspection.downloaded();
      modal.close();
      return;
    case 'level':
      if (!cleanExit()) return;
      active = 'issues';
      level = b;
      q = group = '';
      offset = 0;
      showAll = !!b;
      ix = issues.findIndex(matches);
      page = autoPage(issues[ix]);
      render();
      return;
    case 'filters':
      showAll = !showAll;
      listView();
      return;
    case 'clearFilter':
      if (!cleanExit()) return;
      level = group = q = dataQ = sc = person = tier = '';
      showAll = false;
      offset = ix = sel = 0;
      page = active === 'data' ? 'basic' : autoPage(issues[0]);
      render();
      return;
    case 'issueOut':
      group = q = level = '';
    case 'issue':
      focusItem(+b);
      return;
    case 'row':
      focusItem(+b, 'data');
      return;
    case 'goto':
      sc = person = tier = dataQ = '';
      focusItem(byKey.get(b), 'data');
      return;
    case 'next':
    case 'prev': {
      const items = visible();
      const next = items.findIndex(([_, n]) => n === (active === 'data' ? sel : ix)) + (a === 'next' ? 1 : -1);
      if (items[next]) focusItem(items[next][1], active);
      return
    }
    case 'nextPage':
    case 'prevPage': {
      const next = visible()[offset + (a === 'nextPage' ? 60 : -60)];
      if (next) {
        focusItem(next[1], active);
        $('#picks').scrollTop = 0
      }
      return
    }
    case 'tab':
      collect();
      page = b;
      pane();
      return;
    case 'add':
    case 'del': {
      collect();
      edit.points ??= {};
      edit.points[b] ??= [];
      if (a === 'add') edit.points[b].push(['', '']);
      else {
        edit.points[b].splice(+c, 1);
        if (!edit.points[b].length) {
          delete edit.points[b];
          if (edit.basis) delete edit.basis[b]
        }
      }
      changed();
      pane();
      return
    }
    case 'uncall':
    case 'call': {
      collect();
      edit.tool_policy ??= {
        mode: 'required',
        calls: []
      };
      if (a === 'call') {
        if (['not_applicable', 'forbidden'].includes(edit.tool_policy.mode)) edit.tool_policy.mode = 'required';
        edit.tool_policy.calls.push({
          name: S.doc.batch.tools?.[0] || M.tools[0],
          arguments: {}
        })
      } else edit.tool_policy.calls.splice(+b, 1);
      changed();
      pane();
      return
    }
    case 'sync': {
      const list = issues.filter(i => i.code.startsWith('SYNC-'));
      const rows = S.canonical || [];
      const tableRows = list.map(i => {
        const ref = rows.find(([_, r]) => r[0] + '/' + r[4] === ikey(i))?.[1];
        const mapped = S.canonicalPublic?.[ikey(i)];
        const col=M.publicHeaders.indexOf(i.field);
        const expected=col!==-1 ? mapped?.[col] : ref && ref[i.field.charCodeAt(0)-65];
        return [e(ikey(i) || '整批'), e(i.field || '顺序'), e(i.actual), e(expected)]
      });
      showDialog('核对主表与建集稿', hint('请先核实主表和建集稿是否属于同一批次，再选择以哪份内容为准。仅修改本地副本。') + table(['题号', '列', '主表', '建集稿'], tableRows, 'diff') + `<p class="sub">仅支持同步一一对应的字段。若已有评分、题号变动或判据增减，请交由出题方核对。</p>`, btn('use-draft', '采用建集稿', 'file') + btn('use-sheet', '同步主表改动', 'book', 'primary'), true);
      return
    }
    case 'use-draft':
    case 'use-sheet':
      return preview(a, {});
    case 'review':
      if (!cleanExit()) return;
      showDialog('填写复核依据', hint('仅在确认原题合理时填写依据。题目有误时，请返回修改。明确错误和待核验项不能手动消除。') + readout('需复核的问题', issues[ix].reason) + '<label class="field">复核依据<textarea id="decision" rows="4" placeholder="写明已核对的原话或记录，并说明原题为何合理。"></textarea></label>', btn('decide', '保存复核结论', 'save', 'primary'));
      return;
    case 'decide':
      return change('review', {
        id: issues[ix].id,
        reason: $('#decision').value
      });
    case 'case':
    case 'openCase': {
      if (dirty) throw Error('请先保存当前编辑');
      caseEditor(a === 'case' ? current.ci : +b);
      return
    }
    case 'applyCase':
      return preview('case', {
        ci: +b,
        value: editedCase(+b)
      });
    case 'caseRaw':
      editor('会话完整配置', editedCase(+b), value => preview('case', {
        ci: +b,
        value
      }), '保留原编号。若缺少考点，请先回到题目修订。');
      return;
    case 'memoryConfig':
      if (dirty) throw Error('请先保存当前编辑');
      editBatch();
      $('#preloadReceipt').closest('details').open=true;
      $('#preloadReceipt').focus();
      return;
    case 'batch':
      if (dirty) throw Error('请先保存当前编辑');
      editBatch();
      return;
    case 'applyBatch':
      return preview('batch', {
        value: editedBatch(),identity:editedIdentity()
      });
    case 'batchRaw': {
      const identity=editedIdentity();
      editor('批次完整配置', editedBatch(), value => preview('batch', {
        value,identity
      }), '不能在此改变原始规模、配额和保护范围。');
      return;
    }
    case 'rawTurn':
    case 'ruleEdit':
      codeEditor(a);
      return;
    case 'applyJson':
      return opener(parse($('#jsonEdit').value));
    case 'invalidate':
    case 'retain':
      return preview('turn', {
        ...opener,
        confirmed: a === 'retain'
      });
    case 'save':
      collect();
      return save(edit);
    case 'commit': {
      const {
        action,
        ...params
      } = cmd;
      await change(action, params);
      return
    }
    case 'recheck':
    case 'undo':
    case 'redo':
    case 'preflight':
      if (cleanExit()) return change(a);
  }
}
document.addEventListener('click', ev => {
  const b = ev.target.closest('button[data-a]');
  if (!b || b.disabled || waiting) return;
  act(b.dataset.a).catch(warning)
});
document.addEventListener('input', ev => {
  const t = ev.target;
  if (t.dataset.k && t.closest('#pane')) {
    t.dataset.touched = '1';
    changed();
    return
  }
  if (['q', 'dataQ'].includes(t.id)) {
    if (!cleanExit()) {
      t.value = t.id === 'q' ? q : dataQ;
      return
    }
    if (t.id === 'q') q = t.value;
    else dataQ = t.value;
    listReset()
  }
});
document.addEventListener('change', ev => {
  const t = ev.target;
  if (t.dataset.k?.startsWith('call-') || t.dataset.k?.startsWith('condition-')) {
    const y = $('#pane').scrollTop;
    collect();
    pane();
    $('#pane').scrollTop = y;
    changed();
    return
  }
  if (t.dataset.k === 'parent') {
    collect();
    edit.task = M.scenes[t.value]?.[0] || '';
    pane();
    changed();
    return
  }
  if (['level', 'group', 'sc', 'tier', 'person'].includes(t.id)) {
    if (!cleanExit()) {
      listView();
      return
    }
    if (t.id === 'level') level = t.value;
    if (t.id === 'group') group = t.value;
    if (t.id === 'sc') sc = t.value;
    if (t.id === 'tier') tier = t.value;
    if (t.id === 'person') person = t.value;
    listReset()
  }
});
window.addEventListener('beforeunload', event => {
  if (dirty || sampling.unsaved() || $('#qaReason')?.value.trim() || (modal.open && typeof qaDialog!=='undefined' && qaDialog && $('#qaWhy')?.value.trim())) {
    event.preventDefault();
    event.returnValue = ''
  }
});
window.addEventListener('DOMContentLoaded', () => {
  installGuide();
  api('open').then(r => {
    if(typeof qualityLoad==='function'&&new URLSearchParams(location.search).get('job')) active='quality';
    else if(new URLSearchParams(location.search).get('tab')==='sample')active='sample';
    else if(new URLSearchParams(location.search).get('tab')==='stats')active='stats';
    else if(r.gold) active='data';
    apply(r);
    if(active==='stats'&&location.hash==='#toolCoverage')$('#toolCoverage')?.scrollIntoView();
  }).catch(ex => {
    $('#app').innerHTML = noData('未能连接检测器', ex.message, 'fail')
  });
});

function qaNumber(k){
  const m=/^Session-(\d+)\/T(\d+)$/.exec(k);
  return m?'会话 '+Number(m[1])+' · 第 '+Number(m[2])+' 轮':k||'批次问题';
}

// The tutorial is a separate local page. Keep the working DOM, draft inputs,
// filters and scroll position intact while reading it. Never run a job here.
function installGuide() {
  const root=$('#guidePage'), link=$('#guideLink'), back=$('#guideReturn');
  const pages=[...root.querySelectorAll('article')];
  const menu=$('#guideMenu'), select=$('#guideSelect');
  const prev=$('#guidePrev'), next=$('#guideNext'), originalTitle=document.title;
  let position=0, savedY=0, priorFocus, sourceHash='';
  const path=i=>'#guide/'+pages[i].id;
  pages.forEach((page,i)=>{
    const title=page.querySelector('h2').textContent;
    const item=document.createElement('button');
    item.innerHTML='<span>'+String(i+1).padStart(2,'0')+'</span>'+e(title);
    item.addEventListener('click',()=>turn(i));
    menu.append(item);
    select.add(new Option((i+1)+'　'+title,String(i)));
    page.querySelector('h2').tabIndex=-1;
  });
  function show(i,focus=true){
    if(root.hidden){
      savedY=window.scrollY;
      priorFocus=document.activeElement;
      document.body.classList.add('guiding');
      $('#app').hidden=true;
      root.hidden=false;
    }
    position=i;
    pages.forEach((page,n)=>{
      page.hidden=n!==i;
      if(n===i)menu.children[n].setAttribute('aria-current','page');
      else menu.children[n].removeAttribute('aria-current');
    });
    select.value=String(i);
    prev.disabled=i===0;
    next.textContent=i+1===pages.length?'返回工作台':'下一页';
    $('#guidePageNumber').textContent='第 '+(i+1)+' 页，共 '+pages.length+' 页';
    $('#guideIndex').textContent='使用教程　/　'+String(i+1).padStart(2,'0');
    const heading=pages[i].querySelector('h2');
    document.title=heading.textContent+' · 使用教程 · 布米';
    if(focus)heading.focus({preventScroll:true});
    window.scrollTo(0,0);
  }
  function turn(i,focus=true){
    if(i<0||i>=pages.length)return;
    history.replaceState(history.state,'',path(i));
    show(i,focus);
  }
  function close(){
    if(root.hidden)return;
    if(location.hash.startsWith('#guide/')){
      const url=new URL(location.href);
      url.hash=sourceHash;
      history.replaceState(history.state,'',url);
    }
    root.hidden=true;
    $('#app').hidden=false;
    document.body.classList.remove('guiding');
    document.title=originalTitle;
    const target=active==='quality'?$('#batchTools summary'):
      priorFocus?.isConnected&&priorFocus!==document.body?priorFocus:link;
    target.focus({preventScroll:true});
    window.scrollTo(0,savedY);
  }
  function route(){
    const i=pages.findIndex((page,n)=>path(n)===location.hash);
    if(i>=0)show(i);
    else close();
  }
  link.addEventListener('click',()=>{
    if(modal.open||waiting)return;
    sourceHash=location.hash;
    history.pushState(null,'',path(0));
    show(0);
  });
  back.addEventListener('click',close);
  prev.addEventListener('click',()=>turn(position-1));
  next.addEventListener('click',()=>position===pages.length-1?close():turn(position+1));
  select.addEventListener('change',()=>turn(Number(select.value),false));
  document.addEventListener('keydown',event=>{
    if(root.hidden||event.altKey||event.ctrlKey||event.metaKey||(event.target===select&&event.key!=='Escape'))return;
    if(event.key==='Escape')close();
    else if(event.key==='ArrowRight')turn(position+1);
    else if(event.key==='ArrowLeft')turn(position-1);
    else return;
    event.preventDefault();
  });
  window.addEventListener('hashchange',route);
  route();
}

// Keep both workspaces in the original script set so running inspectors can reload safely.
// Standalone files stay in memory. Managed samples persist separately from the batch.
const sampling=(()=>{
  const axes={speaker:'说话人',scene:'一级场景',task:'二级任务',tier:'难度',combo:'维度组合',length:'会话长度'};
  const modes={balanced:'均匀分配',proportional:'按原比例',random:'完全随机',custom:'自定义数量'};
  const labels={todo:'待核对',ok:'未发现问题',issue:'发现问题'};
  const origins={target:'抽中目标',session:'会话补入',source:'来源补入'};
  function allocate(caps,n,mode){
    const counts=caps.map(()=>0),total=caps.reduce((a,b)=>a+b,0);
    if(!Number.isInteger(n)||n<0||n>total)throw Error('抽检数量超出可选范围');
    if(!n)return counts;
    if(mode==='proportional'){
      const order=caps.map((cap,i)=>{
        counts[i]=Math.floor(n*cap/total);
        return {i,rem:n*cap%total};
      }).sort((a,b)=>b.rem-a.rem);
      const extra=n-counts.reduce((a,b)=>a+b,0);
      for(let i=0;i<extra;i++)counts[order[i].i]++;
    }else{
      while(n>0)for(let i=0;i<caps.length&&n;i++){
        if(counts[i]<caps[i]){counts[i]++;n--}
      }
    }
    return counts;
  }
  function shuffle(items){
    const a=items.slice();
    for(let i=a.length-1;i>0;i--){
      const j=Math.floor(Math.random()*(i+1));
      [a[i],a[j]]=[a[j],a[i]];
    }
    return a;
  }
  function plan(rows,{filters,axis,mode,size,unit,quotas,priority}){
    const pool=rows.filter(r=>Object.entries(filters).every(([key,v])=>!v||
      (key==='dim'?r.dims.includes(v):r[key]===v)));
    const buckets=new Map();
    for(const r of pool){
      if(!buckets.has(r[axis]))buckets.set(r[axis],[]);
      buckets.get(r[axis]).push(r.id);
    }
    const groups=Array.from(buckets,([label,ids])=>({label,ids}));
    const percent=unit==='percent';
    let count=percent?Math.ceil(pool.length*size/100):Number(size),error='';
    if(!pool.length)error='筛选范围内没有可抽检的轮次，请调整条件。';
    else if(mode==='custom'){
      count=0;
      for(const g of groups){
        const value=quotas.get(g.label)??0;
        g.n=Number(value);
        if(value===''||!Number.isInteger(g.n)||g.n<0||g.n>g.ids.length){
          error='各类数量须为整数，不能超过对应的可选轮数。';break;
        }
        count+=g.n;
      }
      if(!error&&!count)error='请至少为一个类别分配 1 轮。';
    }else if(!Number.isInteger(Number(size))||size<1||size>(percent?100:pool.length)){
      error='请填写 1 至 '+(percent?100:pool.length)+' 的整数。';
    }else if(mode!=='random'){
      // Randomize equal remainders once per setup, never between preview and draw.
      const order=priority?groups.slice().sort((a,b)=>priority.get(a.label)-priority.get(b.label)):groups;
      const counts=allocate(order.map(g=>g.ids.length),count,mode);
      order.forEach((g,i)=>g.n=counts[i]);
    }
    return {pool,groups,count,error,mode};
  }
  function draw(p){
    if(p.error)throw Error(p.error);
    return p.mode==='random'?shuffle(p.pool.map(r=>r.id)).slice(0,p.count):
      shuffle(p.groups.flatMap(g=>shuffle(g.ids).slice(0,g.n)));
  }

  // Keep the original row number as the local ID even if a file has duplicate keys.
  function buildRows(m){
    const notes=new Map(),sessions=new Map(),seen=new Map();
    function add(id,text){
      if(text&&id!=null){
        if(!notes.has(id))notes.set(id,new Set());
        notes.get(id).add(text);
      }
    }
    let rows;
    if(m){
      const {j}=m;
      rows=m.rows.map(id=>{
        const r=j.rows[id],dims=Object.keys(r.points||{}).filter(k=>r.points[k]?.length);
        return {id,key:id,speaker:r.speaker??'A',special:r.special_rules,sources:r.sources||[],scene:j.scope[id],task:r.task,tier:r.difficulty,text:r.text,reply:r.reply,
          dims:dims.map(k=>qaDims[k]||k),status:m.state(id),row:r};
      });
      for(const q of [...j.issues,...(j.advice||[])])add(q.key,[q.code,q.reason].filter(Boolean).join(' · '));
    }else{
      rows=S.rows.map(([num,r],i)=>({id:String(i),key:[r[0],r[4]].join('/'),num,scene:r[1],task:r[2],
        tier:r[3],speaker:speakerAt(i),special:S.rowIdentity?.[i]?.[1],text:r[5],reply:r[6],dims:String(r[9]||'').split(/[,，、;；\n]/).map(v=>v.trim()).filter(Boolean),
        sources:flat[i]?.t?.sources||[],positive:r[7],negative:r[8],compact:['gold','current'].includes(S.rowFormats?.[i])}));
      const lookup=new Map(rows.map(r=>[r.num,r.id])),keys=new Map(rows.map(r=>[r.key,r.id]));
      for(const q of issues)if(q.level!=='info'&&!q.reviewed)
        add(lookup.get(q.row)??keys.get(ikey(q)),[q.code,q.reason].filter(Boolean).join(' · '));
    }
    for(const r of rows){
      r.session=r.key.split('/')[0];
      if(!sessions.has(r.session))sessions.set(r.session,[]);
      sessions.get(r.session).push(r);
      for(const a of ['scene','task','tier'])r[a]=String(r[a]||'未标注');
      r.combo=[...new Set(r.dims)].sort().join(' + ')||'未标注';
      const text=String(r.text||'').replace(/\s+/g,'');
      if(!text)add(r.id,'用户原话为空');
      else{
        if(!seen.has(text))seen.set(text,[]);
        seen.get(text).push(r);
      }
      if(!String(r.reply||'').trim())add(r.id,'缺少参考回复');
      if(Array.from(String(r.reply||'')).length>100)add(r.id,'参考回复超过 100 字，请核对口播长度');
      if(!r.dims.length)add(r.id,'缺少评测维度');
      if(!m&&(!r.positive?.trim()||(!r.compact&&!r.negative?.trim())))add(r.id,'正向或负向答分点缺失');
      if((M.tools||[]).some(t=>String(r.reply||'').includes(t)))add(r.id,'参考回复直接提到了工具名');
    }
    for(const same of seen.values())if(same.length>1)for(const r of same)add(r.id,'原话在题库中重复出现，共 '+same.length+' 轮');
    for(const r of rows){
      r.history=sessions.get(r.session);
      r.length=r.history.length+' 轮';
      r.hints=[...notes.get(r.id)||[]];
    }
    return rows.filter(r=>r.status!=='unseen');
  }
  const memory={};
  // Preserve this tab’s copy if the batch changes before the last save succeeds.
  const previous=new Map();
  // Draws and notes use a private counter. Never change the batch revision
  // until the user explicitly submits an issue.
  function restore(w,store){
    if(!store)return;
    w.store=store;
    const saved=store.current;
    if(!saved)return;
    const {draft,settings,distribution,inclusionCounts}=saved;
    const items=draft.rows.map(([key,origin,mark,note])=>({r:w.index.get(key),origin,mark,note}));
    if(items.some(x=>!x.r)){
      w.problem='旧抽检样本与当前可见题号不匹配，请刷新批次';
      return;
    }
    w.token=saved.token;
    Object.assign(w.config,{axis:settings.axis,mode:settings.mode,scope:settings.scope,filters:{...settings.filters},
      unit:settings.percent==null?'count':'percent',size:settings.percent??settings.count,
      priority:priorities(w.rows,settings.axis),quotas:new Map(distribution.map(g=>[g.category,g.selected]))});
    w.sample={items,distribution,inclusionCounts,config:settings,filter:draft.filter,
      selected:items.find(x=>x.r.id===draft.selected)};
    w.restored=true;
  }
  async function sampleApi(w,op,body){
    const response=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json','X-Bumi':tok},
      body:JSON.stringify({action:'quality',sid,version:S.version,op,job:w.job,revision:w.version,...body})});
    const answer=await response.json();
    if(!response.ok)throw Error(answer.error||'本机服务暂不可用');
    return answer;
  }
  function saveStatus(w){
    const status=$('#spSave');
    if(!status||memory.batch!==w)return;
    const message=w.problem?'保存失败 · '+w.problem:w.changed||w.pending?'正在保存抽检进度…':
      w.restored?'已从本机恢复抽检进度':'抽检进度已保存到本机';
    status.innerHTML=`<span class="${w.problem?'spWarn':'spHint'}">${e(message)}</span>${w.problem?
      button('retry','重试保存')+button('reload','重新载入')+(w.configuring?button('report','下载本页副本'):''):''}`;
  }
  function saveSoon(w,delay=0){
    if(!w.store||!w.sample)return;
    w.changed=true;
    w.restored=false;
    clearTimeout(w.timer);
    saveStatus(w);
    w.timer=setTimeout(()=>flush(w),delay);
  }
  async function flush(w,retry=false){
    if(!w.store)return true;
    if(w.saving)return w.saving;
    if(w.problem&&!retry)return false;
    w.problem='';
    clearTimeout(w.timer);
    w.saving=(async()=>{
      try{
        while(w.pending||w.changed){
          if(!w.pending){
            const s=w.sample;
            const draft={rows:s.items.map(({r,origin,mark,note})=>[r.id,origin,mark,note]),
              selected:s.selected?.r.id||null,filter:s.filter};
            w.pending={draft,request:crypto.randomUUID(),token:w.token,
              report:w.newDraw?reportData(w):undefined};
            w.changed=false;
            w.newDraw=false;
          }
          const result=await sampleApi(w,'sample-save',w.pending);
          if(w.pending.report&&w.token){
            w.store.history.unshift({id:w.token[0],version:w.version,count:w.oldCount});
          }
          w.token=result.token;
          w.pending=null;
        }
        return true;
      }catch(err){
        w.problem=err.message;
        return false;
      }finally{
        saveStatus(w);
      }
    })();
    const ok=await w.saving;
    w.saving=null;
    return ok;
  }
  async function archive(w,id){
    const {report,draft}=await sampleApi(w,'sample-report',{id:Number(id)});
    const stats={...report.summary,todo:0,ok:0,issue:0};
    draft.rows.forEach(([,origin,mark,note],i)=>{
      Object.assign(report.rows[i],{inclusion:origins[origin],decision:labels[mark],note});
      stats[mark]++;
    });
    report.summary=stats;
    download(fileFor(report));
  }
  function pending(w){return !!(w&&(w.changed||w.pending||w.problem))}
  function unsaved(){
    return pending(memory.batch)||[...previous.values()].some(file=>file.unsaved);
  }
  async function canSwitch(){
    if(pending(memory.batch))await flush(memory.batch);
    return !unsaved()||confirm('有未保存的抽检记录。请先下载本页副本，确认放弃并切换批次吗？');
  }
  function changeBatch(job,switched){
    const w=memory.batch;
    if(switched||!job)previous.clear();
    else if(w?.sample&&w.job===job.id&&w.version!==job.version){
      clearTimeout(w.timer);
      previous.set(String(w.version),{...snapshot(w),unsaved:pending(w)});
    }
    delete memory.batch;
  }
  function priorities(rows,axis){
    return new Map(shuffle([...new Set(rows.map(r=>r[axis]))]).map((name,i)=>[name,i]));
  }
  function defaults(rows,batch){
    const passed=rows.filter(r=>r.status==='passed').length;
    return {mode:'balanced',axis:'scene',unit:'count',scope:'turns',size:Math.min(10,passed||rows.length),
      filters:{status:batch&&passed?'passed':''},quotas:new Map(),priority:priorities(rows,'scene')};
  }
  function workspace(m){
    const scope=m?'batch':'file';
    const token=m?[m.j.id,m.j.version]:[sid,S.version,S.source];
    const identity=JSON.stringify(token);
    if(memory[scope]?.identity!==identity||m&&!m.r.running&&memory[scope].running){
      const rows=buildRows(m);
      memory[scope]={identity,rows,index:new Map(rows.map(r=>[r.id,r])),batch:!!m,
        config:defaults(rows,!!m),title:m?m.j.title:S.name,version:token[1],job:m?.j.id,running:m?.r.running};
      if(m&&!m.r.viewOnly&&!m.r.running&&m.j.protocolCurrent!==false)restore(memory[scope],m.j.samples);
    }
    return memory[scope];
  }
  const button=(action,label,cls='line',id='',off=false)=>`<button type="button" data-spot="${action}" data-id="${e(id)}" class="${cls}" ${off?'disabled':''}>${e(label)}</button>`;
  const choices=(values,chosen)=>Object.entries(values).map(([id,name])=>opt(id,chosen,name)).join('');
  const slots=(rows,field)=>[...new Set(rows.flatMap(r=>field==='dim'?r.dims:r[field]))];
  function setup(w){
    const c=w.config;
    const select=(key,title,values)=>`<label>${title}<select data-setting="${key}">${choices(values,c[key])}</select></label>`;
    const filter=(key,title)=>`<label>${title}<select data-filter="${key}">${opt('',c.filters[key],'全部')}${opts(slots(w.rows,key),c.filters[key])}</select></label>`;
    const scope=select('scope',w.batch?'补齐上下文':'抽检范围',{turns:'所选轮次',sessions:'完整会话及来源'});
    const ways={...modes,balanced:'按'+axes[c.axis]+'均匀抽取',proportional:'按'+axes[c.axis]+'原比例抽取'};
    const custom=c.mode==='custom';
    return `<div class="spSetup">
      <section class="card spPanel">
        <div class="apart"><h2>抽检设置</h2>${button('reset','重置','link')}</div>
        <div class="spFields spQuick">
          ${w.batch?`<label>抽检范围<select data-filter="status">${choices({'':'全部已质检',passed:'已通过',manual:'待处理',preview:'可修订或待确认'},c.filters.status)}</select></label>`:scope}
          ${custom?'':`<label>${c.unit==='percent'?'抽检比例（%）':'抽检轮数'}<input id="spSize" type="number" min="1" step="1" value="${e(c.size)}"></label>`}
          ${select('mode','分配方式',ways)}
        </div>
        <details id="spAdvanced" ${w.advanced?'open':''}>
          <summary>高级设置</summary>
          <div class="spFields">
          ${filter('scene','一级场景')}${filter('task','二级任务')}${filter('tier','难度')}${filter('dim','评测维度')}${filter('length','会话长度')}${filter('speaker','说话人')}
          ${w.batch?scope:''}
          ${select('axis',c.mode==='random'?'查看分布':'分配依据',axes)}
          ${custom?'':select('unit','抽检规模',{count:'按轮数',percent:'按比例'})}
          </div>
        </details>
        <div id="spActive" class="spHint"></div>
        <div class="spTotals" id="spTotals" aria-live="polite"></div>
        <div class="spBottom"><p id="spMessage" role="status"></p><div class="actions">
          ${w.sample?button('back','返回上次结果'):''}${button('draw','开始抽检','primary')}</div></div>
        <details class="spPlanDetails" ${custom||w.planOpen?'open':''}>
          <summary>${custom?'填写各类抽取数量':'查看抽检分布'}</summary>
          <div id="spBuckets"></div>
        </details>
      </section></div>`;
  }
  function preview(w,keep=false){
    const c=w.config,p=plan(w.rows,c),manual=p.mode==='custom',random=p.mode==='random';
    if($('#spSize'))$('#spSize').max=c.unit==='percent'?100:p.pool.length;
    const count=p.error?'—':p.count;
    $('#spTotals').innerHTML=`<span>可选 <b>${p.pool.length}</b> 轮</span><span>计划抽取 <b>${count}</b> 轮</span><span>覆盖 <b>${p.error||random?'—':p.groups.filter(g=>g.n).length}</b> 类</span>`;
    const host=$('#spBuckets');
    if(!keep)host.innerHTML=`<div class="spLine spHeading"><span>${axes[c.axis]}</span><span>可选</span><span>${random?'占比':'抽取'}</span></div>`+
      p.groups.map((g,i)=>`<div class="spLine"><span>${e(g.label)}</span><span>${g.ids.length}</span>${manual?
        `<input type="number" data-quota="${i}" min="0" step="1" max="${g.ids.length}" aria-label="${e(g.label)}抽取轮数" value="${e(c.quotas.get(g.label)??0)}">`:
        `<b>${random?Math.round(g.ids.length/p.pool.length*1000)/10+'%':g.n??'—'}</b>`}</div>`).join('');
    const selected=Object.entries(c.filters).filter(([key,value])=>key!=='status'&&value).map(([,value])=>value);
    if(c.scope==='sessions')selected.push('将补齐会话和来源，实际轮数可能增加');
    $('#spActive').textContent=selected.join(' · ');
    $('#spMessage').textContent=p.error||(c.unit==='percent'&&!manual?'按比例向上取整。':w.store?'进度自动保存在本机。':'仅本页暂存，关闭前请下载报告。');
    $('#spMessage').classList.toggle('spWarn',!!p.error);
    $('[data-spot="draw"]').disabled=!!p.error;
  }

  function start(w){
    const c=w.config,p=plan(w.rows,c);
    if(p.error)return toast(p.error,true);
    if(w.sample?.items.some(x=>x.mark!=='todo'||x.note)&&
        !confirm(w.store?'当前抽检将归档供下载。确定重新抽取吗？':'重新抽取将替换当前抽检记录。如需保留，请先下载报告。确定重新抽取吗？'))return;
    let ids=draw(p);
    const picked=new Set(ids),targets=new Set(ids.map(id=>w.index.get(id).session));
    if(c.scope==='sessions'){
      const sessions=new Map(),required=new Set(targets);
      for(const r of w.rows)sessions.set(r.session,r.history);
      for(const session of required){
        const linked=sessions.get(session);
        if(!linked || linked.some(r=>!w.index.has(r.id)))
          return toast('关联会话尚未完整提供或质检。请补齐来源后再抽取完整会话。',true);
        for(const r of linked)for(const key of r.sources)
          if(typeof key==='string'&&/^Session-\d+\/T\d+$/.test(key))required.add(key.split('/')[0]);
      }
      ids=w.rows.filter(r=>required.has(r.session)).map(r=>r.id);
    }
    const groups=new Map(),inclusionCounts={target:0,session:0,source:0};
    function group(category,available=0){
      if(!groups.has(category))groups.set(category,{category,available,selected:0,sessionAdded:0,sourceAdded:0,totalWithContext:0});
      return groups.get(category);
    }
    for(const g of p.groups)group(g.label,g.ids.length);
    const items=ids.map(id=>{
      const r=w.index.get(id),origin=picked.has(id)?'target':targets.has(r.session)?'session':'source';
      const g=group(r[c.axis]);
      g[{target:'selected',session:'sessionAdded',source:'sourceAdded'}[origin]]++;
      g.totalWithContext++;
      inclusionCounts[origin]++;
      return {r,origin,mark:'todo',note:''};
    });
    w.oldCount=w.sample?.items.length;
    w.newDraw=true;
    w.sample={items,distribution:[...groups.values()],inclusionCounts,selected:items[0],filter:'all',config:{axis:c.axis,mode:c.mode,scope:c.scope,totalWithContext:items.length,filters:{...c.filters},
      available:p.pool.length,count:p.count,percent:c.mode!=='custom'&&c.unit==='percent'?Number(c.size):null}};
    w.configuring=false;
    saveSoon(w);
  }
  function summary(sample){
    const stats={all:sample.items.length,hints:0,todo:0,ok:0,issue:0};
    for(const {r,mark} of sample.items){stats[mark]++;if(r.hints.length)stats.hints++}
    return stats;
  }
  const visibleItems=s=>s.items.filter(x=>s.filter==='all'||s.filter===x.mark||(s.filter==='hints'&&x.r.hints.length));
  function nextPending(s,x){
    const i=s.items.indexOf(x);
    const next=s.items.slice(i+1).concat(s.items.slice(0,i)).find(v=>v.mark==='todo');
    s.selected=next||x;
    if(!visibleItems(s).includes(s.selected))s.filter=next?'todo':'all';
  }
  function feedbackAllowed(m,r){
    return m?.writable&&!m.j.protected?.some(k=>k===r.id||k===r.session)&&!m.j.isolated.includes(r.id);
  }
  function result(w){
    const s=w.sample,stats=summary(s),list=visibleItems(s);
    if(!list.includes(s.selected))s.selected=list[0];
    const name={all:'全部样本',hints:'有提示',...labels};
    const metric=Object.entries(stats).map(([id,n])=>`<button data-spot="filter" data-id="${id}" aria-pressed="${id===s.filter}">${name[id]} <b>${n}</b></button>`).join('');
    return `<div class="card spPanel spResult">
      <div class="apart"><h2>抽检结果</h2><div class="actions">${button('configure','调整设置')}${button('report','下载报告','primary')}</div></div>
      <div class="spSummary">${metric}</div>
      <details><summary>${modes[s.config.mode]} · 按${axes[s.config.axis]}查看分布 · ${Object.entries(origins).map(([k,v])=>v+' '+s.inclusionCounts[k]+' 轮').join(' · ')}</summary>
        ${table([axes[s.config.axis],'可选目标',...Object.values(origins),'全部样本'],s.distribution.map(g=>[e(g.category),g.available,g.selected,g.sessionAdded,g.sourceAdded,g.totalWithContext]),'spDistribution')}</details>
      <p class="spHint" role="status">已核对 ${stats.all-stats.todo} / ${stats.all} 轮。${stats.issue?
        (w.batch?'仅记入报告、尚未提交反馈 '+stats.issue+' 轮。':'报告已记录 '+stats.issue+' 轮问题。'):''}${w.store?'':'关闭前请下载报告。'}</p>
    </div>
    ${list.length?`<div class="qaGrid">
      <aside class="card qaSidebar"><strong>${name[s.filter]} · ${list.length} 轮</strong>
        <div class="qaKeys">${list.map(x=>`<div class="qaEntry ${x===s.selected?'current':''}">
        <button data-spot="pick" data-id="${e(x.r.id)}" aria-pressed="${x===s.selected}">
          <span class="apart"><b>${e(qaNumber(x.r.key))}</b>${tag(labels[x.mark],x.mark==='ok'?'mint':x.mark==='issue'?'error':'ghost')}</span>
          <span class="qaExcerpt">${e(x.r.text)}</span><span class="spHint">${origins[x.origin]} · ${e(x.r.task)}${x.r.hints.length?' · 有提示':''}</span>
        </button></div>`).join('')}</div></aside>
      ${detail(w,s.selected,list)}</div>`:noData('此分类暂无记录','选择其他分类继续检查。','circle',button('filter','全部样本','line','all'))}`;
  }
  function detail(w,x,list){
    const {r,mark,note}=x,i=list.indexOf(x),prior=r.history.slice(0,r.history.indexOf(r));
    const m=w.batch?qaModel():null;
    const canFlag=feedbackAllowed(m,r),more=w.sample.items.some(v=>v!==x&&v.mark==='todo');
    const rubric=w.batch?rowRubric(r.row):`<details><summary>评分判据</summary><b>得分条件</b><p>${e(r.positive)}</p><b>失分条件</b><p>${r.compact&&!r.negative?'原表未单列失分条件，可配合完整底稿核对。':e(r.negative)}</p></details>`;
    return `<section class="card qaBlock" id="spDetail">
      <div class="apart"><b data-sample-key="${e(r.key)}" title="${e(r.key)}">${e(qaNumber(r.key))}${r.num!=null?' · 第 '+e(r.num)+' 行':''}</b><div class="actions">
      ${button('pick','上一题','line small',list[i-1]?.r.id,!i)}${button('pick','下一题','line small',list[i+1]?.r.id,i===list.length-1)}</div></div>
      <div class="qaDialogue"><span>用户原话 · ${e(r.speaker)}</span><h2>${e(r.text)}</h2><div class="qaReply"><b>参考回复</b><div>${e(r.reply||'未提供')}</div></div></div>
      <div class="spRefs">
      ${prior.length?`<details><summary>会话前文（${prior.length} 轮）</summary>${prior.map(v=>`<p>${e(qaNumber(v.key))} 【${e(v.speaker)}】 ${e(v.text)}</p>`).join('')}</details>`:''}
      ${rubric}${r.special&&r.special!=='N/A'?`<details><summary>特殊判定规则</summary><p>${e(r.special)}</p></details>`:''}
      </div>
      ${r.hints.length?`<div class="spSignals"><strong>请重点核对</strong>${r.hints.map(text=>`<p>${e(text)}</p>`).join('')}</div>`:''}
      <label>抽检备注<textarea id="spNote" rows="2" maxlength="1500" placeholder="发现问题时，写下依据和建议改法">${e(note)}</textarea></label>
      <div class="spActions actions">
        ${button('ok',more?'通过并下一题':'通过','primary')}
        ${canFlag?button('flag','反馈问题并修订'):''}
        ${button('next','暂时跳过','line','',!more)}
        ${mark!=='issue'?button('issue','仅记入报告','link'):''}
        ${mark!=='todo'?button('todo','撤销标记','link'):''}${button('open',w.batch?'完整核验':'查看原题','link')}
      </div>
      ${!canFlag&&w.batch?'<p class="spHint">本题仅可记录抽检意见，不能提交修订。</p>':''}
      </section>`;
  }
  function reportData(w){
    const s=w.sample;
    const report={source:w.title,job:w.job,version:w.version,scope:'抽检记录，仅代表本次样本',settings:s.config,
      distribution:s.distribution,inclusionCounts:s.inclusionCounts,summary:summary(s),rows:s.items.map(({r,origin,mark,note})=>({
        inclusion:origins[origin],
        key:r.key,speaker:r.speaker,special_rules:r.special,row:r.num,reviewStatus:r.status,scene:r.scene,task:r.task,difficulty:r.tier,dimensions:r.dims,length:r.length,
        text:r.text,reply:r.reply,signals:r.hints,decision:labels[mark],note}))};
    return report;
  }
  function snapshot(w){return fileFor(reportData(w))}
  function fileFor(report){
    return {blob:new Blob([JSON.stringify(report,null,2)],{type:'application/json'}),version:report.version,count:report.rows.length};
  }
  function download({blob,version,count}){
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download='布米抽检报告-v'+version+'-'+count+'轮.json';
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }
  function page(){
    return '<div id="spotPage"></div>';
  }
  function render(w=workspace(active==='quality'?qaModel():null)){
    const host=$('#spotPage');
    if(!host)return;
    const archive=w.batch&&previous.size?`<section class="card spPanel" role="status">
      <h2>批次已换版 · 本页抽检副本</h2>
      <p class="spHint">如有未保存的笔记，请下载本页副本。以下记录不能向当前版本提交反馈。</p>
      <div class="actions">${[...previous].reverse().map(([id,file])=>button('report','下载版本 '+id+' 报告（'+file.count+' 轮）','line',id)).join('')}</div></section>`:'';
    const setting=!w.sample||w.configuring;
    const files=w.store?.history||[];
    const saved=files.length?`<details class="card spPanel"><summary>历史抽检 · ${files.length} 份（仅供下载）</summary>
      <div class="actions">${files.map(f=>button('archive','版本 '+f.version+' · #'+f.id+'（'+f.count+' 轮）','line',f.id)).join('')}</div></details>`:'';
    if(!w.rows.length){
      host.innerHTML=archive+saved+noData('暂无可抽检的轮次',w.batch?'请等待批次完成质检。':'请导入含逐轮题目的主表或建集稿。','search');
      return;
    }
    host.innerHTML=archive+(w.store&&w.sample?'<div class="actions" id="spSave" role="status"></div>':'')+
      (setting?setup(w):result(w))+saved;
    saveStatus(w);
    if(setting)preview(w);
    else{
      const cur=host.querySelector('.qaEntry.current');
      if(cur)cur.parentElement.scrollTop=cur.offsetTop-cur.parentElement.clientHeight/2;
    }
  }
  function current(){
    return workspace(active==='quality'?qaModel():null);
  }
  async function action(el){
    const {spot,id}=el.dataset,w=current(),s=w.sample,c=w.config;
    const x=s?.selected;
    switch(spot){
      case 'reset':w.config=defaults(w.rows,w.batch);w.advanced=w.planOpen=false;break;
      case 'draw':
        if(w.store&&unsaved()&&(!await flush(w)||memory.batch!==w))return;
        start(w);break;
      case 'retry':return flush(w,true);
      case 'reload':
        if(confirm('重新载入前请先下载本页副本。放弃未保存的改动并读取本机最新进度吗？')){
          await qualityLoad({job:w.job,reloadDraft:true});
        }
        return;
      case 'archive':return archive(w,id);
      case 'report':{
        const file=id?previous.get(id):snapshot(w);
        download(file);
        if(id)file.unsaved=false;
        return;
      }
      case 'configure':w.configuring=true;c.priority=priorities(w.rows,c.axis);break;
      case 'back':w.configuring=false;break;
      case 'filter':s.filter=id;break;
      case 'pick':s.selected=s.items.find(v=>v.r.id===id);break;
      case 'open':
        if(!w.batch)return focusItem(Number(x.r.id),'data');
        return batchAction('open-row',x.r.id,el);
      case 'flag': {
        if(!x.note.trim())return toast('请先填写问题说明',true);
        if(!w.batch||!feedbackAllowed(qaModel(),x.r)||w.submitting)return;
        w.submitting=true;
        try{
          // The server requires a saved issue on this exact sample revision.
          // Keep this question in view even when the current filter is "待核对".
          if(x.mark!=='issue'){
            x.mark='issue';
            if(!visibleItems(s).includes(x))s.filter='issue';
            render(w);
            saveSoon(w);
          }
          if(w.store&&!await flush(w))return;
          if(memory.batch!==w||w.sample!==s||x!==s.selected||x.mark!=='issue'||
            !$('#spDetail')||w.pending||w.changed||modal.open||!feedbackAllowed(qaModel(),x.r))return;
          qaFlag(qualityState.current,x.r.id,w.token,x.note);
        }finally{w.submitting=false}
        return;
      }
      case 'issue':
        if(!x.note.trim()){
          $('#spNote').focus();return toast('请在抽检备注中写明发现的问题',true);
        }
        x.mark='issue';
        if(!visibleItems(s).includes(x))s.filter='issue';
        break;
      case 'ok':
        x.mark='ok';
        nextPending(s,x);
        break;
      case 'todo':
        x.mark='todo';
        if(!visibleItems(s).includes(x))s.filter='todo';
        break;
      case 'next':nextPending(s,x);break;
    }
    render(w);
    if(['filter','pick','next','issue','ok','todo'].includes(spot))saveSoon(w);
    if(['draw','back','configure'].includes(spot))$('#spotPage').scrollIntoView({block:'start'});
    if(['next','pick','ok'].includes(spot)&&innerWidth<=800)$('#spDetail')?.scrollIntoView({block:'start'});
  }
  function listen(){
    document.addEventListener('click',ev=>{
      const el=ev.target.closest('#spotPage [data-spot]');
      if(!el||el.disabled||waiting)return;
      action(el).catch(warning)
    });
    document.addEventListener('input',ev=>{
      const t=ev.target;
      if(!t.closest('#spotPage'))return;
      const w=current(),c=w.config;
      if(t.id==='spNote'){
        const x=w.sample.selected;
        x.note=t.value;
        saveSoon(w,180);
        if(x.mark==='issue'&&!x.note.trim()){
          x.mark='todo';
          w.sample.filter='all';
          render(w);
          $('#spNote').focus({preventScroll:true});
        }
      }
      if(t.id==='spSize'){c.size=t.value;preview(w)}
      if(t.hasAttribute('data-quota')){
        const g=plan(w.rows,c).groups[Number(t.dataset.quota)];
        c.quotas.set(g.label,t.value);
        preview(w,true);
      }
    });
    document.addEventListener('change',ev=>{
      const t=ev.target;
      if(!t.matches('#spotPage select'))return;
      const w=current(),c=w.config,{filter,setting}=t.dataset;
      w.advanced=$('#spAdvanced').open;
      w.planOpen=$('.spPlanDetails').open;
      if(filter)c.filters[filter]=t.value;
      else c[setting]=t.value;
      if(setting==='axis')c.priority=priorities(w.rows,c.axis);
      const n=plan(w.rows,c).pool.length;
      if(setting==='unit')c.size=t.value==='percent'?10:Math.min(10,n||1);
      if(filter&&c.unit==='count'&&n&&c.size>n)c.size=n;
      if(setting==='axis'||filter||setting==='mode'){
        const p=plan(w.rows,{...c,mode:'balanced'});
        c.quotas=new Map(p.groups.map(g=>[g.label,g.n??0]));
      }
      render(w);
      $(filter?`[data-filter="${filter}"]`:`[data-setting="${setting}"]`)?.focus({preventScroll:true});
    });
  }
  if(typeof document!=='undefined')listen();
  return {page,render,allocate,plan,draw,summary,changeBatch,unsaved,canSwitch};
})();
