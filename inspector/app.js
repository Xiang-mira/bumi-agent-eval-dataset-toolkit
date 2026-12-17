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
  stats: ['覆盖分析', 'chart'],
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
  if (waiting) throw Error('上一项操作仍在进行');
  waiting = true;
  document.body.classList.add('wait');
  const pending = setTimeout(() => {
    $('#busy').hidden = false;
    $('#busyMessage').textContent = action === 'preflight' ? '正在按平台契约预检…' : action === 'formal' ? '正在复检、分包和回读…' : '正在核对工作副本…'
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
    if (!res.ok) throw Error((await res.json()).error || '请刷新重试');
    if (!file) return await res.json();
    const href = URL.createObjectURL(await res.blob()),
      a = document.createElement('a');
    a.download = res.headers.get('Content-Disposition')?.split('"')[1] || 'bumi.zip';
    a.href = href;
    a.click();
    setTimeout(() => URL.revokeObjectURL(href), 60000);
    toast('已生成 ' + a.download)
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
    active = 'issues';
    level = group = q = dataQ = sc = tier = '';
    ix = sel = 0;
    showAll = false;
    page = 'basic'
  }
  if (!stay) {
    ix = Math.max(0, issues.findIndex(i => i.level !== 'info'));
    page = autoPage(issues[ix])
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
  if (dirty && !confirm('本轮有尚未保存的改动，确定放弃吗？')) return false;
  dirty = false;
  return true
}

function nav() {
  const batch=active==='quality';
  document.body.classList.toggle('batch-mode',batch);
  $('.brand span').textContent=batch?'批次质检':'本地文件工具';
  $('#nav').innerHTML=batch?batchNav():Object.entries(allTabs).filter(([a])=>a!=='quality')
    .map(([a, [t, i]]) => btn('nav:' + a, t, i, active === a ? 'active' : '')).join('');
  $('#toolbar').innerHTML='<div class="local">仅限本机</div>'+(batch?
    btn('nav:issues','本地文件工具','folder','line switch-mode'):
    btn('nav:quality','批次质检','layer','line switch-mode')+btn('load','导入数据','up','primary'));
}

function hero() {
  const cv = report.coverage,
    name = S.name,
    count = S.platform?.cases?.length ?? cv.sessions,
    turns = S.platform ? S.platform.cases.reduce((s, c) => s + c.turns.length, 0) : cv.turns;
  return `<section class="hero apart"><div style="min-width:0"><div class="heads"><h1>${e(name)}</h1>${tag(S.qualityPending?(S.doc?.quality_pending?.kind==='local_demo'?'演示样例 · 只读':'首审原稿 · 只读'):S.demo?'示例数据':typeLabels[S.kind],'mint')}${S.doc?.batch.schema?tag(S.doc.batch.schema,'ghost'):''}</div><div class="meta"><span>${e(count)} 个会话</span><i></i><span>${e(turns)} 轮对话</span><i></i><span>${S.doc&&!S.qualityPending?'工作副本 · 已修改 '+S.history.length+' 次':'只读查看'}</span>${S.notes.length?btn('notes','导入说明','info','link small'):''}</div></div><div class="actions">${btn('downloads','下载','down')}${btn('recheck','重新检测','refresh', 'line',S.kind==='report')}${(active==='export'?btn('nav:issues','返回核验','scan','primary'):btn('nav:export','平台导出','share','primary',false,'前往平台导出'))}</div></section>`
}

function stats() {
  const cv = report.coverage,
    total = Number(cv.turns) || 0;
  const bad = new Set(issues.filter(i => i.level !== 'info' && ikey(i)).map(ikey)).size;
  const good = Math.max(0, total - bad),
    rate = total ? Math.round(100 * good / total) : 0;
  const cell = (k, title, n, cls, ico, suffix) => `<button data-a="level:${k}" class="metric ${active==='issues'&&level===k&&k?'chosen':''}"><span class="state ${cls}">${icon(ico)}</span><div><div class="cap">${title}</div><div class="digit">${n}<small>${suffix}</small></div></div></button>`;
  return `<section class="stats card">${cell('','待处理问题',S.blocked,'info','playlist','项')+cell('error','明确错误',report.counts.error,'error','fail','项')+cell('review','需复核',report.counts.review,'review','alert','项')+cell('pending','待核验',report.counts.pending,'pending','clock','项')}<button data-a="nav:stats" class="metric" title="按会话和轮次去重，不包含整批问题"><span class="ring" style="--fill:${rate}%">${icon('ok')}</span><div><div class="cap">未命中异常</div><div class="digit">${good}<small>/ ${total} 轮</small></div></div></button></section>`
}

function render() {
  const top = window.scrollY;
  nav();
  if (active === 'quality') {
    $('#app').innerHTML = '<div id="quality" class="loading">正在读取本机批次…</div>';
    qualityLoad({job:new URLSearchParams(location.search).get('job') || qualityState?.current?.id});
    return
  }
  if(new URLSearchParams(location.search).has('job')) qaRoute(null);
  const alert = S.qualityPending ? hint(S.doc?.quality_pending?.kind==='local_demo'?'演示样例仅供核对，不能作为正式评测集导出。':'该原稿仅供核对。需要修订或正式导出时，请返回原批次处理。') : S.mismatch ? `<div class="note">${icon('alert')}<div><strong>主表和建集稿不一致</strong>　核对差异后再继续修订。</div>${btn('sync','查看差异','arrow','line small push')}</div>` :
    S.kind === 'sheet' ? hint('仅导入了表格。可以定位主表问题，实际工具参数、合法分支和记忆来源需要配套建集稿。') :
    S.kind === 'report' ? hint('正在查看历史问题清单。结论可能已过期，导入当前建集稿后再修订或导出。') : '';
  const plain = S.kind === 'report' || S.kind === 'platform';
  $('#app').innerHTML = hero() + alert + (active === 'issues' && !plain ? stats() : '') + (
    active === 'stats' ? coverageView() : active === 'history' ? historyView() : active === 'export' ? exportView() :
    S.platform ? platformView() : `<section class="layout"><aside class="card left" id="list"></aside><section class="card right" id="detail"></section></section>`);
  if ($('#list')) {
    listView();
    detailView()
  }
  window.scrollTo(0, top)
}
const levels = [
  ['', '全部状态'],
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
  $('#list').innerHTML = `<div class="head apart"><div class="h"><h2>${isData?'全部轮次':'异常清单'}</h2><span class="count" id="listSize"></span></div>${isData?btn('batch','批次配置','cog','link small',!S.canEdit):btn('filters','筛选','cog',showAll||level?'pale small':'link small')}</div><div class="filters">${isData?field('dataQ','搜索会话或原话',dataQ)+`<select id="sc" aria-label="一级场景">${opt('',sc,'全部场景')+opts(Object.keys(M.scenes),sc)}</select><select id="tier" aria-label="难度">${opt('',tier,'全部难度')+opts(['低','中','高'],tier)}</select>`:field('q','搜索题号、问题或编号',q)+`<select id="group" aria-label="问题类型">${opt('',group,'全部类型')+opts([...new Set(issues.map(i=>i.category))],group)}</select>${showAll||level?`<div class="h all"><select id="level" aria-label="问题状态">${levels.map(([v,t])=>opt(v,level,t)).join('')}</select>${btn('clearFilter','清空筛选','','link small')}</div>`:''}`}</div><div class="scroll" id="picks"></div><div class="leftfoot apart"><span id="range"></span><div class="h" id="paginate"></div></div>`;
  fillList()
}
let offset = 0;

function visible() {
  return active === 'issues' ? issues.map((i, n) => [i, n]).filter(([i]) => matches(i)) : S.rows.map(([_, r], n) => [r, n]).filter(([r]) => (!tier || tier === r[3]) && (!sc || sc === r[1]) && (!dataQ || [r[0], r[4], idshort(r[0] + '/' + r[4]), r[5], r[6]].join(' ').toLowerCase().includes(dataQ.toLowerCase())))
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
      return `<button class="pick ${sel===n?'on':''}" data-a="row:${n}"><div class="top">${tag(v[3]||'缺档',v[3]==='高'?'review':'mint')}${e(v[2])} <span class="mono">${e(v[0])} / ${e(v[4])}</span></div><span class="summary">${e(v[5].slice(0,62))}${v[5].length>62?'…':''}${icon('right')}</span><p>${risk?risk+' 项待处理':e(v[9])}</p></button>`
    }
    return `<button class="pick ${ix===n?'on':''}" data-a="issue:${n}"><div class="top">${statusTag(v)}<span>${e(v.category)}</span><span class="mono">${e(v.code)}</span></div><span class="summary">${e(v.reason.slice(0,80))}${icon('right')}</span><p>${e(ikey(v).replace('/','  /  ')||'整批检查')}${v.field?'　·　'+e(colName(v.field)):''}</p></button>`
  }).join('') || noData(items.length ? '暂无记录' : !data && !S.blocked ? '待处理问题已清零' : '没有匹配的记录', !data && !S.blocked ? '可查看已复核项或进入导出检查。' : '调整筛选条件后重试。', 'scan', !data && !S.blocked ? btn('level:info', '查看提示与已复核', '', 'link') : btn('clearFilter', '清空筛选', '', 'link'));
  $('#range').textContent = items.length ? `${offset+1} – ${Math.min(offset+60,items.length)} / ${items.length} ${data?'轮':'项'}` : '0 项';
  $('#paginate').innerHTML = items.length > 60 ? btn('prevPage', '', 'left', 'square small', !offset, '上一页') + btn('nextPage', '', 'right', 'square small', offset + 60 >= items.length, '下一页') : data ? '' : btn('handoff', '反馈给出题角色', 'share', 'link small', !S.blocked||S.qualityPending, '下载本批修订单');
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
    node.innerHTML = noData(S.blocked ? '选择要核验的问题' : S.kind === 'report' ? '历史清单没有待办项' : '本批没有待处理问题', S.blocked ? '从左侧选择问题，查看判据、依据和关联轮次。' : S.doc ? '完成平台预检后，可生成整批正式文件。' : '导入建集稿后即可进入平台检查。', 'circle', S.doc && !S.blocked ? btn('nav:export', '进入导出检查', 'arrow', 'primary') : btn('clearFilter', '查看全部', '', 'line'));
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
    node.innerHTML = `<div class="apart head"><h2>${e(ikey(i)||row&&row[0]+' / '+row[4]||'批次核验')}</h2>${tag(S.mismatch?'待对账':typeLabels[S.kind])}</div><div class="scroll content">${pre(i)}${S.mismatch&&!S.qualityPending?btn('sync','对账并选择版本','book','primary'):''}${row?[5,6,7,8,9,10].map(j=>readout(M.headers[j],row[j])).join(''):S.doc?readout('批次配置',S.doc.batch):hint('此处为只读记录。请导入原始建集稿后修订。')}</div><div class="foot">${S.canEdit?btn('batch','编辑批次配置','cog')+(caseIndex>=0?btn('openCase:'+caseIndex,'编辑会话规则','edit'):''):btn('load','导入配套资料','up')}${btn('handoff','反馈给出题角色','share','line push',!S.blocked||S.qualityPending)}</div>`;
    return
  }
  const more = issues.filter(x => x.level !== 'info' && ikey(x) === current.k).length;
  const related = left ? '' : issues.map((it, n) => ikey(it) === current.k && it.level !== 'info' ? btn('issueOut:' + n, it.code, 'alert', 'pale small') : '').join('');
  const items = visible(),
    j = items.findIndex(([_, n]) => n === (left ? ix : sel));
  node.innerHTML = `<div class="head apart"><div class="heads"><h2 class="h">${e(row[0])} <span class="crumb">/</span> ${e(row[4])}</h2>${tag(row[1],'mint')}${tag(row[2])}${related||''}</div><div class="h">${btn('case','会话规则','cog','link small')}${btn('prev','','left','square line small',j<1,'上一项')}${btn('next','','right','square line small',j+1>=items.length,'下一项')}</div></div><div class="tabs" id="tabs"></div><div class="scroll content" id="pane"></div><div class="foot">${btn('undo','','undo','square line',!S.undo,'撤销上次修订')}${btn('redo','','redo','square line',!S.redo,'重做上次修订')}<span class="small muted keyinfo" id="saveState">${more?'本轮 '+more+' 项待处理':'仅修改工作副本'}</span><div class="push"></div>${S.demo&&more?btn('demo-fix','示例修正','circle','pale',false,'查看此轮示例修正'):''}${btn('rawTurn','高级编辑','','line')}${btn('save','保存并复检','save','primary')}</div>`;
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
    points: '正负答分点',
    rules: '工具与分支',
    context: '会话与记忆'
  }).map(([v, n]) => btn('tab:' + v, n, '', page === v ? 'active' : '')).join('');
  let body = '';
  if (page === 'basic') {
    const parent = Object.keys(M.scenes).find(x => M.scenes[x].includes(t.task)) || '';
    const p = t.tool_policy || {
      mode: 'not_applicable',
      calls: []
    };
    const path = t.normal || p.calls?.map((_, j) => j).filter(j => p.mode === 'required' && !p.calls[j].optional && !p.calls[j].condition) || [];
    const tool = p.mode === 'required' && path.length > 0 && path.length <= 3 ? ['', '低', '中', '高'][path.length] : '';
    const dims = Object.keys(M.dims).filter(d => t.points?.[d]?.length);
    body = `<div class="row tri">${field('一级场景','parent',parent,['',...Object.keys(M.scenes)])}${field('二级任务','task',t.task,['',...(M.scenes[parent]||[])])}${field('难度','difficulty',t.difficulty,['','低','中','高'])}</div>`;
    if (tool) body += `<div class="block green compact apart" style="margin-top:-4px"><span class="h small">${icon('layer')}正常路径 · ${path.length} 次请求　工具定档为${tool}</span>${tool!==t.difficulty?btn('setTier:'+tool,'采用'+tool+'难度','arrow','link small'):''}</div>`;
    body += field('对话文本', 'text', t.text, '', '用户原话', 'user') + field('预期回复', 'reply', t.reply, '', '自然口语示范', 'note');
    for (const d of dims.filter(d => ['intent', 'context_memory'].includes(d))) {
      const b = t.basis?.[d] || [];
      body += `<div class="row" style="grid-template-columns:136px 1fr">${field(M.dims[d]+'档位','tier-'+d,b[0]||'',['','低','中','高'])}${field('定档理由','why-'+d,b[1]||'','line')}</div>`
    }
    body += field('语义复核记录', 'review', t.review || '', '', '保留合理答法，指出迷惑性错答', 'eye') + `<div class="h">${dims.map(d=>tag(M.dims[d],'mint')).join('')}${btn('tab:points','编辑考点','edit','link small')}</div>`;
  } else if (page === 'points') {
    body = `<p class="sub" style="margin-bottom:14px">同号正负条款配对。只勾选有独立考点的维度，工具放最后。变更条款后核对完成条件和证据。</p>`;
    for (const d of ['intent', 'context_memory', 'reply', 'tools']) {
      const items = t.points?.[d] || [];
      body += `<div class="block"><div class="apart" style="margin-bottom:11px"><strong>${e(M.dims[d])}　${tag(items.length?items.length+' 项':'不适用',items.length?'mint':'')}</strong>${btn('add:'+d,'添加','plus','line small')}</div>`;
      items.forEach((p, j) => {
        const v = Array.isArray(p) ? p : [p.yes, p.no];
        body += `<div class="apart"><span class="mono muted">${e(p.id|| (d==='tools'?'第 '+(j+1)+' 项':'t'+(current.ti+1)+'_'+d+'_'+(j+1)))}</span>${btn('del:'+d+':'+j,'','trash','square small',false,'移除本对条款')}</div><div class="row">${field((j+1)+'. 正向答分点','yes-'+d+'-'+j,v[0]||'')}${field((j+1)+'. 负向答分点','no-'+d+'-'+j,v[1]||'')}</div>`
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
      not_applicable: '不评工具',
      required: '必调',
      optional: '可选',
      forbidden: '禁调'
    };
    body += `<div class="row"><label class="field"><span class="fieldhead">调用策略</span><select data-k="mode">${Object.entries(map).map(([k,v])=>opt(k,p.mode,v)).join('')}</select></label>${field('基准请求下标','normal',t.normal?.join(', ')||'','line','从 0 起，逗号分隔')}</div><div class="apart" style="margin-bottom:12px"><h3>预期调用</h3>${btn('call','增加调用','plus','line small')}</div>`;
    (p.calls || []).forEach((call, j) => {
      const opts = [...M.tools];
      if (!opts.includes(call.name)) opts.unshift(call.name);
      body += `<div class="block"><div class="apart"><span class="mono">#${j}</span><select aria-label="工具名称" data-k="call-${j}">${opts.map(name=>opt(name,call.name)).join('')}</select>${btn('uncall:'+j,'','trash','square',false,'移除本次调用')}</div><div style="margin-top:10px">${field('调用参数','args-'+j,call.arguments||{},'code','JSON')}</div>${branchPick(t,call,j)}</div>`
    });
    body += field('证据要求', 'evidence', t.evidence || '') + `<div class="actions">${btn('ruleEdit','编辑分支、顺序和评分组','cog')}${btn('case','完成条件','file')}${btn('batch','工具权限','layer')}</div>`;
    if (t.branches?.length) body += `<div class="rule"></div>` + t.branches.map(b => readout(b.id, b.requirement)).join('');
  } else {
    const links = flat.filter(a => a.t.sources?.includes(k));
    body = readout('本会话目标', current.c.task_goal) + field('上下文类型', 'context', t.context || '', ['', '同一会话', '跨会话记忆']) + field('来源轮次', 'sources', (t.sources || []).join(', '), 'line', '如 Session-001/T01，多项用逗号分隔') + field('依据与送达要求', 'evidence', t.evidence || '');
    body += `<p class="sub">来源轮</p><div class="linkrow">${(t.sources||[]).map(k=>btn('goto:'+k,k,'link','pale small',!byKey.has(k))).join('')||'未关联'}</div><p class="sub">使用本轮信息的题目</p><div class="linkrow">${links.map(a=>btn('goto:'+a.k,a.k,'right','line small')).join('')||'暂无显式引用'}</div>`;
    body += `<div class="rule"></div><h3 style="margin-bottom:12px">完整会话 · ${current.c.turns.length} 轮</h3>` + current.c.turns.map((x, n) => `<div class="block ${n===current.ti?'green':''}">${btn('goto:'+turnID(current.ci,n),'T'+String(n+1).padStart(2,'0'),'link','link small')}<p>${e(x.text)}</p><p class="muted">${e(x.reply)}</p></div>`).join('');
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
  return `<div class="row"><label class="field"><span class="fieldhead">何时调用</span><select data-k="condition-${j}">${opt('',cur,'无分支条件')+choices.map(([id,v])=>opt(id,cur,v)).join('')}</select></label><label class="field"><span class="fieldhead">必要性</span><select data-k="optional-${j}">${opt('no',call.optional?'yes':'no',t.tool_policy.mode==='optional'?'本轮可选':'满足条件时必调')+opt('yes',call.optional?'yes':'no','允许跳过')}</select></label></div>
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
        if (!/^\d+$/.test(x)) throw Error('下标应为整数');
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

function coverageView() {
  const c = report.coverage;
  if (!c.turns) return noData('缺少逐轮覆盖数据', '请导入建集稿或包含主表的工作包。', 'chart', btn('load', '导入', 'up', 'primary'));
  const panel = (name, cnt) => `<div class="card widecard"><h2>${name}</h2>${bars(cnt)}</div>`;
  const mem = c.context || {};
  const tools = c.tools ? table(['模型工具', '涉及轮数', '基准请求数', '声明轮数'], Object.entries(c.tools).map(([k, v]) => [`<code>${e(k)}</code>`, e(v?.turns), e(v?.requests), e(v?.declared_turns)])) : '';
  return `<div class="grid">${panel('一级场景 · 轮',c.scenes)}${panel('难度分布 · 轮',{...c.difficulty,'无效标签':c.invalid_difficulty})}${panel('评测维度 · 可多选',c.dimensions)}${panel('记忆与来源 · 轮',mem)}</div>
 <div class="card widecard"><h2>二级场景与会话</h2>${table(['一级场景','轮数','二级任务与轮数'],Object.entries(M.scenes).map(([k,a])=>[e(k),e(c.scenes[k]),a.map(x=>tag(x+' '+(c.tasks[x]||0),'mint')).join(' ')]))}<div class="tags">${Object.entries(c.session_lengths||{}).map(([k,v])=>tag(k+' 轮会话 × '+v)).join('')}</div></div>
 <div class="card widecard"><h2>工具覆盖</h2>${tools?`<div class="tags">${Object.entries(c.normal_calls||{}).map(([k,v])=>tag(k+' 次调用 · '+v+' 轮','mint')).join('')}${tag('联网与普通工具同轮 '+c.web_combo_turns)}${tag('有顺序要求 '+c.web_combo_ordered)}</div><p class="sub" style="margin-top:12px">正常路径共 ${e(c.normal_requests)} 次请求。可选跳过、内部动作和重试不计入基准次数。</p>${tools}`:hint('主表没有完整工具规则，无法从工具名称推算次数。')}</div>`
}
const pathNames = {
  batch: '批次',
  cases: '会话',
  turns: '轮次',
  difficulty: '难度',
  text: '对话文本',
  reply: '预期回复',
  review: '复核记录',
  evidence: '证据要求',
  task: '任务',
  basis: '定档依据',
  context: '上下文',
  points: '答分点',
  tools: '工具决策',
  tool_policy: '工具策略',
  sources: '来源',
  calls: '调用',
  condition: '条件',
  branches: '分支',
  completion: '完成条件',
  intent: '意图理解',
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
  return '<section class="card widecard"><h2>反馈给下次出题</h2><p>已通过本批复检。请核对以下经验是否适用。只在本机保存任务分类、规则和修订摘要，不保存题面或身份。</p><ul>' +
    list + '</ul>' + btn('remember','确认并记住出题经验','circle','primary') + '</section>';
}

function historyView() {
  return lessonPanel() + `<section class="card widecard"><div class="apart"><h2>修订记录 · ${S.history.length}</h2><div class="actions">${btn('undo','撤销','undo','line',!S.undo)}${btn('redo','重做','redo','line',!S.redo)}${btn('download:history','下载记录','down','line',!S.history.length)}</div></div><div class="rule"></div>${S.history.length?[...S.history].reverse().map((x,j)=>`<details class="block" ${j?'':'open'}><summary style="cursor:pointer"><strong>${e(x.title)}　${e(x.focus)}</strong>　${tag('待处理 '+x.before+' → '+x.after,'mint')}　<small class="muted">${e(x.at.replace('T',' ').slice(0,19))}</small></summary><div style="margin-top:12px" class="sub">${x.removed.length?'已解除　'+e(x.removed.join('、')):''}　${x.added.length?'新增　'+e(x.added.join('、')):''}</div>${x.details?readout('说明',x.details):''}${diffs(x.diff)}${x.truncated?hint('本次变更较多，只展示前 80 个字段。'):''}</details>`).join(''):noData('还没有修订记录','本批修改记录保存在本地服务内存中，退出前请下载工作包。','history')}</section>`
}

function exportView() {
  const c = report.coverage,
    pkg = S.receipt?.packages || [];
  const gate = (n, title, txt, ok) => `<div class="block ${ok?'green':''}">${tag(ok?'已通过':'待处理',ok?'mint':'review')}<h3>${n}. ${title}</h3><p class="sub">${e(txt)}</p></div>`;
  let risk = issues.filter(x => x.level !== 'info');
  return `<div class="card widecard"><div class="apart"><div><h2>平台导出</h2><p class="sub">${S.demo?'演示样例仅供练习，下载的示例副本为只读，不能正式导出。':''}当前按 Bumi-Eval-Platform 提交 ${e(M.revision.slice(0,7))} 离线校验。下载文件后自行导入，不提交线上任务。</p></div>${tag(S.ready?'可以导出':S.platform?'只读预检':'暂未放行',S.ready?'mint':'review')}</div>
 <div class="gates">${gate(1,'完整工作副本',S.mismatch?'主表和建集稿不一致':S.doc?'核对主表、建集稿及关联规则':'需上传建集稿，平台文件只支持格式检查',S.doc&&!S.mismatch&&S.doc.batch?.schema)}${gate(2,'整批问题清零',S.blocked?'还有 '+S.blocked+' 项待处理':'核对错误、待核验项和复核结论',S.doc&&!S.blocked)}${gate(3,'平台离线预检',pkg.length?pkg.length+' 包通过前端导入与后端严格校验。':'检查实际展开的字段、条件、大小与映射',pkg.length)}</div>
 <div class="actions">${btn('preflight','运行预检','scan',S.ready?'line':'primary',!S.canPreflight)}${btn('download:formal','下载正式交付包','box','primary',!S.ready)}${btn('download:work','保存工作包','save','line',!S.canEdit)}${btn('batch','批次配置','cog','line',!S.canEdit)}</div></div>
 ${risk.length?`<div class="card widecard"><h2>待处理项目 · ${risk.length}</h2>${table(['题目','状态','问题','处理'],risk.slice(0,60).map(i=>[e(ikey(i)||'整批'),statusTag(i),e(i.reason),btn('issueOut:'+issues.indexOf(i),'定位','right','link small')]))}${risk.length>60?btn('nav:issues','查看全部问题','arrow'):''}</div>`:''}
 ${pkg.length?`<div class="card widecard"><h2>预检结果</h2>${table(['文件','用例与轮次','契约与量表','文件大小','最大预检请求体'],pkg.map(p=>[e(p.file||'当前文件'),e(p.cases+' 例 / '+p.turns+' 轮'),e(p.version+' / '+p.rubric),bytes(p.file_bytes),bytes(Math.max(p.inspect_bytes,p.validate_bytes))]))}<p class="sub">当前校验不连接线上部署。实际权限、设备状态、记忆持久化与送达仍需在运行时确认。只将正式包内 platform 文件夹下的 JSON 导入平台。</p></div>`:''}`
}

function bytes(n) {
  return n > 1048576 ? (n / 1048576).toFixed(2) + ' MiB' : (n / 1024).toFixed(1) + ' KiB'
}

function platformView() {
  return `<div class="card widecard"><div class="apart"><h2>${e(S.platform.schemaVersion)}</h2>${btn('nav:export','查看格式预检','arrow','primary')}</div>${hint('平台文件未保留难度与正负答分点，不能还原为完整主表。下方为只读内容。')}${table(['会话','轮次','用户原话','工具策略'],S.platform.cases.flatMap(c=>c.turns.map((t,j)=>[e(c.sample_id),e(j+1),e(t.text),e(t.tool_policy?.mode)])))} </div>`
}

function editor(title, obj, fn, advice) {
  opener = fn;
  showDialog(title, (advice ? hint(advice) : '') + `<textarea id="jsonEdit" class="code" spellcheck="false" style="height:45dvh" aria-label="规则 JSON">${pretty(obj)}</textarea>`, btn('applyJson', '预览修改', 'eye', 'primary'), true)
}

function importer(merge = false) {
  files = [];
  const txt = merge ? '返回修订稿时保留全部会话、编号、原配额与保护范围。先查看差异，再决定是否合并。' : '建议同时选择 draft.json 和 dataset.xlsx，或导入 Skill 交付 ZIP。单独主表可审校，平台文件和历史报告支持只读查看。';
  showDialog(merge ? '合并 Skill 修订稿' : '导入数据', `<p class="sub">${txt}</p><div class="drop" id="drop"><div class="iconbox">${icon('up')}</div><strong>将文件拖到这里，或点击下方选择文件</strong><span class="muted small">XLSX、JSON 或 ZIP，合计不超过 64 MiB</span><input type="file" multiple id="files" accept=".json,.xlsx,.xlsm,.zip"><div class="filelist small"></div></div><label class="field"><div class="fieldhead">工作表名称 <small>多张同名表头时选填</small></div><input id="sheet" placeholder="自动识别评测数据集"></label>${!merge&&S.history.length?hint('导入新批次会替换当前工作副本。请先下载工作包。'):''}<div class="actions">${!merge?btn('demo','载入示例','layer','link'):''}${S.doc&&S.canEdit?btn('download:work','下载当前工作包','save','link'):''}</div>`, btn(merge ? 'merge' : 'upload', merge ? '预览合并' : '导入并检测', 'scan', 'primary'));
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
  if (files.reduce((v, f) => v + f.size, 0) > 64 * 1024 * 1024) throw Error('批次合计不能超过 64 MiB');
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
  if (S.history.length && !confirm('确定已保存本批工作包，并切换到新数据集吗？')) return;
  const data = await api('load', values);
  modal.close();
  offset = 0;
  apply(data, true);
  toast('导入完成，已检查当前批次')
}

function downloads() {
  showDialog('保存副本与报告', `<div class="block"><h3>工作副本</h3><p class="sub">保存当前批次，稍后可重新导入。工作包和修订单都可能包含完整题库，分享前请核对范围。</p><div class="actions" style="margin-top:12px">${btn('download:work','工作包 ZIP','box','line',!S.canEdit)}${btn('download:draft','建集稿 JSON','file','line',!S.doc)}</div></div><div class="block"><h3>核验记录</h3><div class="actions">${btn('download:report','问题清单 JSON','down')}${btn('download:markdown','核验报告 MD','file','line',S.kind==='report')}${btn('download:history','修订记录','history','line',!S.history.length)}</div></div><div class="actions">${btn('handoff','反馈给出题角色','share','line',!S.blocked||S.qualityPending)}${btn('return','合并修订稿','up','line',!S.doc||S.qualityPending)}${btn('nav:export','正式导出','arrow','primary push')}</div>`)
}

function handoff() {
  const codes = {};
  issues.filter(i => i.level !== 'info').forEach(i => codes[i.code] = (codes[i.code] || 0) + 1);
  showDialog('反馈给出题角色', `<p>单个题目可以直接在这里修改。遇到重复问题、跨会话重编或规则误报时，下载修订单，交给 <code>$bumi-eval-dataset</code> 统一修订。</p><label class="field">选择问题范围<select id="handoffCode">${opt('','','所有待处理问题')+Object.entries(codes).map(([k,v])=>opt(k,'',k+' · '+v+' 项 · '+issues.find(i=>i.code===k).module)).join('')}</select></label>${hint('修订单会包含本批完整工作稿、问题依据与修订历史。文件仅下载到本机。共享规则需单独确认后再改。')}<div class="rule"></div><p class="sub">优先合并带版本校验的返回包。以普通建集稿合并时，请逐项核对全部差异。</p>${btn('return','合并 Skill 修订稿','up','line',!S.doc||S.qualityPending)}`, btn('order', '下载修订单', 'down', 'primary'))
}
async function preview(action, values) {
  const x = await api(action, values);
  cmd = {
    ...values,
    action,
    commit: true,
    stamp: x.stamp
  };
  if (!x.diff.length && !S.mismatch) throw Error('内容没有变化');
  showDialog(x.title + ' · 确认差异', `<div class="tags">${tag('涉及 '+x.changed.length+' 轮','mint')+tag('关联复核 '+x.linked.length+' 轮')+tag('改后错误 '+x.counts.error,x.counts.error?'error':'mint')+tag('待核验 '+x.counts.pending)}</div>${x.linked.length?hint('需要连带核对 '+x.linked.join('、')):''}${diffs(x.diff)||hint('将用当前建集稿重新生成主表。原文件不变。')}${x.diff.length>=250?hint('变更较多，仅展示前 250 处。'):''}<p class="sub">保存后自动复检整个批次。之前的预检结果会失效。</p>`, btn('commit', '确认保存并复检', 'circle', 'primary'), true)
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
    level = group = q = dataQ = sc = tier = ''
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
    if (!S.receipt) toast('预检未通过，请查看错误详情', true);
    else toast('已通过平台离线预检')
  } else toast('整批复检完成，剩余 ' + S.blocked + ' 项待处理')
}

function editBatch() {
  const {
    resolutions,
    followups,
    ...config
  } = S.doc.batch;
  const form = `<div class="row">
 <label class="field">平台格式<select id="schema">${opt('',config.schema,'待确认')+opt('v3',config.schema,'v3 · v7 量表')+opt('v2',config.schema,'v2 · v6 量表')}</select></label>
 <label class="field">仓库版本<input id="rev" value="${e(config.revision||'')}" placeholder="已核对 51139b7"></label>
 <label class="field">测试身份别名<input id="identity" value="${e(config.identity||'')}" placeholder="请勿填写真实密钥"></label>
 <label class="field">时区<input id="timezone" value="${e(config.timezone||'')}" placeholder="Asia/Shanghai"></label></div>
 <label class="h"><input type="checkbox" id="memory" ${config.memory===true?'checked':''}> 入口支持长期记忆，来源与目标使用同一身份</label>
 <div class="rule"></div><h3>本批允许的模型工具</h3><p class="sub">仅勾选已确认开放且有权限的工具，联网检索还需在会话中开启。</p>
 <div class="tool-grid">${M.tools.map(x=>`<label class="h mono"><input type="checkbox" name="tool" value="${x}" ${config.tools?.includes(x)?'checked':''}>${x}</label>`).join('')}</div>
 <div class="rule"></div><p class="sub">规模、配额与保护范围不随修题改变。更改入口条件会使原复核依据失效。</p>`;
  showDialog('批次配置', form, btn('batchRaw', '完整配置', 'cog') + btn('applyBatch', '预览修改', 'eye', 'primary'), true)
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
      if (!map.has(k)) map.set(k, '请核实该引用是否仍有效');
    return [...map.entries()].map(([k, v]) => `<label class="h" style="align-items:baseline;margin:8px 0"><input name="${id}" type="checkbox" value="${e(k)}" ${arr.includes(k)?'checked':''}><span class="sub">${e(v)} <code>${e(k)}</code></span></label>`).join('')
  };
  const c = base.completion || {};
  const form = `<label class="field">会话任务目标<textarea id="goal">${e(base.task_goal)}</textarea></label><label class="h"><input id="allowWeb" type="checkbox" ${base.allow_web_search?'checked':''}>允许本用例联网检索</label><div class="rule"></div>
 <h3>哪些要求满足后才算完成</h3><p class="sub">选择与整题目标相关的考点。任务是否完成与行为是否合格分别判定。</p>
 ${list('checks',tasks,c.required_checks)}
 ${branches.size||c.required_branches?.length?`<div class="rule"></div><h3>必须同时满足的分支</h3>${list('branches',branches,c.required_branches)}<label class="field">多分支可同时成立的依据<textarea id="completionReview">${e(base.completion_review)}</textarea></label>`:''}
 <label class="field">独立回查轮次 <small class="muted">按整数轮号填写，多个用逗号分隔</small><input id="verifyTurns" value="${e(c.verification_turns?.join(', '))}"></label>`;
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
    editor('本轮完整规则', edit, obj => save(obj), '可修改嵌套的证据引用、条件和判据编号。脚本会按新内容重建主表。')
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
  if (unchanged) throw Error('请先修改本轮内容');
  const cmdData = {
    ci: current.ci,
    ti: current.ti,
    value: obj
  };
  if (obj.review && obj.review === current.t.review) {
    opener = cmdData;
    return showDialog('原复核结论还适用吗', readout('本轮复核记录', obj.review) + hint('如果题意、条件或允许的答法有变化，请保留待核验状态，修订后再补充依据。'), btn('invalidate', '清空旧记录', '', 'line') + btn('retain', '已核实，继续沿用', 'circle', 'primary'))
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
      active = b;
      group = sc = q = level = tier = dataQ = '';
      offset = ix = sel = 0;
      page = b === 'issues' ? autoPage(issues[0]) : 'basic';
      render();
      return;
    case 'load':
    case 'return':
      if (dirty) throw Error('有尚未保存的修改，请先保存或切换题目');
      importer(a === 'return');
      return;
    case 'upload':
    case 'merge':
      await upload(a === 'merge');
      return;
    case 'demo': {
      if (S.history.length && !confirm('载入示例将替换当前工作副本，确定已保存吗？')) return;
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
      if (!confirm('已核对本批修订，并将这些通用经验留给以后同类出题？')) return;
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
      level = group = q = dataQ = sc = tier = '';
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
      sc = tier = dataQ = '';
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
    case 'setTier':
      collect();
      edit.difficulty = b;
      changed();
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
        return [e(ikey(i) || '整批'), e(i.field || '顺序'), e(i.actual), e(ref && ref[i.field.charCodeAt(0) - 65])]
      });
      showDialog('核对主表与建集稿', hint('主表的内容与配套规则不同。请先核实两份文件是否同一批次。选择后仅在副本中重新生成。') + table(['题号', '列', '主表', '建集稿'], tableRows, 'diff') + `<p class="sub">按主表同步只允许可一一对应的字段。已有评分、编号变动或增减判据时，需反馈给出题角色 核对。</p>`, btn('use-draft', '采用建集稿', 'file') + btn('use-sheet', '同步主表改动', 'book', 'primary'), true);
      return
    }
    case 'use-draft':
    case 'use-sheet':
      return preview(a, {});
    case 'review':
      if (!cleanExit()) return;
      showDialog('复核这项风险', hint('确认为误报或合法分支时填写证据。若题目有误，请回到题目修订。错误和待核验项不能手动消除。') + readout('检查依据', issues[ix].reason) + '<textarea id="decision" rows="4" placeholder="核对了哪些原话或记录，为什么本题允许这种处理？"></textarea>', btn('decide', '保存复核结论', 'save', 'primary'));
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
    case 'batch':
      if (dirty) throw Error('请先保存当前编辑');
      editBatch();
      return;
    case 'applyBatch':
      return preview('batch', {
        value: editedBatch()
      });
    case 'batchRaw':
      editor('批次完整配置', editedBatch(), value => preview('batch', {
        value
      }), '不能在此改变原始规模、配额和保护范围。');
      return;
    case 'rawTurn':
    case 'ruleEdit':
      codeEditor(a);
      return;
    case 'applyJson':
      return opener(parse($('#jsonEdit').value));
    case 'demo-fix':
      if (dirty) throw Error('请先保存当前编辑或切换题目');
      return preview('demo-fix', {
        ci: current.ci,
        ti: current.ti
      });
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
  if (['level', 'group', 'sc', 'tier'].includes(t.id)) {
    if (!cleanExit()) {
      listView();
      return
    }
    if (t.id === 'level') level = t.value;
    if (t.id === 'group') group = t.value;
    if (t.id === 'sc') sc = t.value;
    if (t.id === 'tier') tier = t.value;
    listReset()
  }
});
window.addEventListener('beforeunload', event => {
  if (dirty || $('#qaReason')?.value.trim() || (modal.open && qaDialog && $('#qaWhy')?.value.trim())) {
    event.preventDefault();
    event.returnValue = ''
  }
});
window.addEventListener('DOMContentLoaded', () => {
  api('open').then(r => {
    if(new URLSearchParams(location.search).get('job')) active='quality';
    apply(r);
  }).catch(ex => {
    $('#app').innerHTML = noData('未能连接检测器', ex.message, 'fail')
  });
});
