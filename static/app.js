const initialUser = document.body.dataset;
const state = { view: 'dashboard', strategyId: '', accountId: initialUser.accountId,
  username: initialUser.username, nickname: document.getElementById('accountName').textContent,
  theme: initialUser.accountId ? initialUser.theme : localStorage.getItem('panel-theme') || 'royal' };
let watchTimer;
let stopDashboardEffects = () => {};
const $ = (selector) => document.querySelector(selector);
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[char]));
const fmt = (value, digits = 2) => Number(value || 0).toFixed(digits);

async function api(url, options) {
  if (state.refresh && !options && /^\/api\/(news|research|lhb|premarket|market|review)$/.test(url)) {
    state.refresh = false;
    url += '?refresh=1';
  }
  if (options?.method && /^\/api\/(account\/|quant\/|daily-content\/|watchlist(?:[/?]|$)|settings$)/.test(url)) {
    options = {...options, headers: {...options.headers, 'X-Panel-Request': '1'}};
  }
  if (/^\/api\/(quant\/|daily-content\/|watchlist(?:[/?]|$)|stock\/\d{6}\/indicators$|account\/(profile|password)$|settings$)/.test(url)) {
    options = {...options, headers: {...options?.headers, 'X-Panel-Account': String(state.accountId)}};
  }
  const response = await fetch(url, options);
  const isJson = response.headers.get('Content-Type')?.includes('application/json');
  const data = isJson ? await response.json() : {};
  if (!response.ok) {
    const error = new Error(data.error || `请求失败（${response.status}）`);
    error.status = response.status;
    if (response.status === 429) error.retryAfter = Number(data.retry_after || response.headers.get('Retry-After')) || 60;
    throw error;
  }
  if (!isJson) throw new Error('服务返回了无法读取的数据');
  return data;
}

function toast(message) {
  const element = $('#toast');
  element.textContent = message;
  element.classList.add('show');
  window.clearTimeout(toast.timer);
  toast.timer = window.setTimeout(() => element.classList.remove('show'), 2200);
}

function pageHead(eyebrow, title, description, action = '') {
  return `<div class="page-head"><div><div class="eyebrow">${eyebrow}</div><h1>${title}</h1><p>${description}</p></div><div class="head-actions">${action}</div></div>`;
}

function notice(message) {
  return message ? `<p class="scan-notice">${esc(message)}</p>` : '';
}

function loadingLabel(text) {
  return `<span class="spinner" aria-hidden="true"></span>${esc(text)}`;
}

function stat(label, value, note, tone, delta = '', key = '') {
  return `<div class="stat-card stat-${tone}" data-stat-key="${key}"><div class="stat-label">${label}</div><div class="stat-value"><strong class="stat-number" data-stat-number="${key}">${value ?? '—'}</strong>${delta ? `<small>${delta}</small>` : ''}</div><div class="stat-note" data-stat-note="${key}">${note}</div></div>`;
}

function indexCards(indices) {
  return (indices || []).map((item) => `<div class="index-card"><span>${esc(item.name)}</span><strong>${fmt(item.value)}</strong><em class="${item.change_pct < 0 ? 'down' : ''}">${item.change_pct >= 0 ? '+' : ''}${fmt(item.change_pct)}%</em></div>`).join('');
}

function flowRows(items) {
  if (!items?.length) return notice("暂未取得行业资金数据");
  const max = Math.max(...(items || []).map((item) => Math.abs(item.net)), 1);
  return (items || []).map((item) => `<div class="flow-row ${item.net < 0 ? 'negative' : ''}"><span class="name">${esc(item.name)}</span><div class="flow-bar"><i style="width:${Math.min(100, Math.abs(item.net) / max * 100)}%"></i></div><b>${item.net >= 0 ? '+' : ''}${fmt(item.net)}亿</b></div>`).join('');
}

function groupStrategyHits(hits) {
  const stocks = new Map();
  for (const hit of hits) {
    if (!stocks.has(hit.code)) stocks.set(hit.code, {...hit, hits: []});
    stocks.get(hit.code).hits.push(hit);
  }
  return [...stocks.values()];
}

function strategyTags(hits) {
  return `<div class="strategy-tags">${hits.map(hit => `
    <span class="strategy-tag tag ${hit.group === '量化策略' ? 'red' : 'purple'}" title="${esc(hit.description)}">
      ${esc(hit.strategy_name)}<b class="${hit.signal === '强' ? 'strong' : ''}">${esc(hit.signal)}</b>
    </span>`).join('')}</div>`;
}

function stockRows(items, strategyMode = '') {
  const isMarket = state.view === 'market';
  if (!items?.length) return `<div class="empty">当前没有匹配结果</div>`;
  const headers = {
    grouped: '<th>命中策略及信号</th>',
    single: '<th>策略</th><th>信号</th>',
  };
  const extraCells = item => {
    if (strategyMode === 'grouped') return `<td class="strategy-cell">${strategyTags(item.hits)}</td>`;
    if (strategyMode === 'single') return `<td><span class="tag ${item.group === '量化策略' ? 'red' : 'purple'}">${esc(item.strategy_name)}</span></td>
      <td><span class="tag ${item.signal === '强' ? 'red' : 'gold'}">${esc(item.signal)}</span></td>`;
    if (isMarket) return `<td>${item.volume.toLocaleString()}</td><td>${esc(item.trade_date)}</td>`;
    return `<td><span class="tag ${item.purple?.signal === '紫红共振' ? 'red' : 'green'}">${esc(item.purple?.signal || '—')}</span></td>
      <td>${esc(item.trade_date)}</td>`;
  };
  return `<div class="table-wrap"><table><thead><tr><th>股票</th><th>最新价</th><th>涨跌幅</th><th>市场板块</th>
    ${headers[strategyMode] || (isMarket ? '<th>成交量（股）</th><th>行情时间</th>' : '<th>紫紫红</th><th>行情日期</th>')}</tr></thead>
    <tbody>${items.map(item => `<tr>
      <td><a class="stock-link" href="#" data-stock="${esc(item.code)}"><strong>${esc(item.name)}</strong><span class="code">${esc(item.code)}</span></a></td>
      <td>${fmt(item.price)}</td>
      <td class="${item.change_pct >= 0 ? 'positive' : 'negative'}">${item.change_pct >= 0 ? '+' : ''}${fmt(item.change_pct)}%</td>
      <td>${esc(item.industry)}</td>${extraCells(item)}
    </tr>`).join('')}</tbody></table></div>`;
}

function hitCards(items) {
  if (!items?.length) return `<div class="empty">暂无策略命中</div>`;
  return `<div class="hit-grid">${items.slice(0, 10).map((item) => `<div class="hit-card" style="--hit:${item.group === '量化策略' ? '#d93650' : '#4a75d1'}"><header><strong>${esc(item.name)} <span class="code">${esc(item.code)}</span></strong><span class="tag ${item.signal === '强' ? 'red' : 'gold'}">${esc(item.signal)}信号</span></header><p>${esc(item.strategy_name)} · ${esc(item.description)}</p><small>阶段涨幅 ${fmt(item.rps, 1)}% · ${item.change_pct >= 0 ? '+' : ''}${fmt(item.change_pct)}%</small></div>`).join('')}</div>`;
}

function dashboardHits(items) {
  if (!items.length) return '<div class="empty">暂无策略命中</div>';
  return `<div class="hit-grid">${groupStrategyHits(items).slice(0, 10).map(item => `
    <div class="hit-card"><a class="stock-link" href="#" data-stock="${esc(item.code)}"><strong>${esc(item.name)}</strong><span class="code">${esc(item.code)}</span></a>
      ${strategyTags(item.hits)}
      <small>阶段涨幅 ${fmt(item.rps, 1)}% · ${item.change_pct >= 0 ? '+' : ''}${fmt(item.change_pct)}%</small>
    </div>`).join('')}</div>`;
}

const watchColumnDefs = {
  purple: '紫紫红', gs: 'BS策略', dark_pool: '暗盘主力资金', research: '机构研究度',
  main_buy: '主力三买', valuation: '估值', swing: '波段牛熊',
};

function watchUrl() {
  return '/api/watchlist?columns=' + state.watchColumns.join(',');
}

function watchReading(item, key) {
  const value = item[key];
  if (value == null) return '—';
  switch (key) {
    case 'purple': return value.lights.map((v, i) => v == null ? '—' : v ? ['紫', '紫', '红'][i] : '灰').join('') +
      (Number.isFinite(value.momentum) ? ' ' + fmt(value.momentum) : '');
    case 'gs': return value ? 'B区间' : 'S区间';
    case 'dark_pool': return (value > 0 ? '流入 ' : value < 0 ? '流出 ' : '净额 ') +
      (Math.abs(value) >= 1e8 ? fmt(Math.abs(value) / 1e8) + '亿' : fmt(Math.abs(value) / 1e4) + '万');
    case 'research': return value >= 6 ? '大牛' : value >= 3 ? '强势' : '弱势';
    case 'main_buy': return value.join(' · ') || '—';
    case 'valuation': return value;
    case 'swing': return value ? '牛' : '熊';
  }
}

function watchCell(item, key) {
  const value = item[key];
  if (value == null) return '—';
  const label = watchReading(item, key);
  if (key === 'purple') {
    const lights = value.lights.map((on, i) => on == null ? '–' :
      `<i class="${on ? (i === 2 ? 'red' : 'purple') : ''}"></i>`).join('');
    return `<span class="watch-lights" role="img" title="趋势共振 · 强势基因 · 资金动能" aria-label="${esc(label)}">${lights}</span> ${Number.isFinite(value.momentum) ? fmt(value.momentum) : ''}`;
  }
  if (key === 'main_buy') return value.map((text) => `<span class="tag ${({'一买':'gold','二买':'blue','三买':'purple'})[text] || ''}">${esc(text)}</span>`).join(' ') || '—';
  const tone = key === 'valuation' ? ({'深度低估':'gold','低估值':'blue','估值合理':'purple','高估值':'orange','严重高估':'red'})[value]
    : key === 'research' ? (value >= 6 ? 'purple' : value >= 3 ? 'red' : 'green')
    : key === 'dark_pool' ? (value > 0 ? 'red' : value < 0 ? 'green' : '') : value ? 'red' : 'green';
  return `<span class="tag ${tone || ''}">${esc(label)}</span>`;
}

function watchRank(item, key) {
  const value = item[key];
  if (value == null) return null;
  if (key === 'purple') return value.lights.filter(Boolean).length;
  if (key === 'main_buy') return value.length || null;
  if (key === 'valuation') return ['深度低估', '低估值', '估值合理', '高估值', '严重高估'].indexOf(value);
  return value;
}

function orderWatchRows(items) {
  let saved = [];
  try {
    const codes = JSON.parse(localStorage.getItem('watch-order:' + state.accountId));
    if (Array.isArray(codes)) saved = codes;
  } catch {}
  const ranks = new Map(saved.map((code, index) => [code, index]));
  const rows = [...items].sort((a, b) => (ranks.get(a.code) ?? -1) - (ranks.get(b.code) ?? -1));
  const sort = state.watchSort;
  if (!sort) return rows;
  return rows.sort((a, b) => {
    const x = watchRank(a, sort.key), y = watchRank(b, sort.key);
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    return sort.direction * (typeof x === 'string' ? x.localeCompare(y, 'zh-CN') : x - y);
  });
}

function watchSearch() {
  return `<dialog class="seat-dialog watch-search" id="watchSearch" aria-labelledby="searchTitle">
    <header class="panel-head"><h2 id="searchTitle">添加自选股票</h2><button class="btn" data-close>关闭</button></header>
    <div class="seat-dialog-body"><form>
      <input type="search" placeholder="代码、名称或拼音首字母" aria-label="搜索股票" maxlength="32" autocomplete="off" autofocus>
      <button class="btn primary">搜索</button></form>
      <p role="status">例如 600519、贵州茅台、GZMT</p><div data-matches></div>
    </div></dialog>`;
}

function bindWatchActions() {
  const dialog = $('#watchSearch');
  if (!dialog) return;
  const input = dialog.querySelector('input'), matches = dialog.querySelector('[data-matches]');
  const status = dialog.querySelector('[role=status]');
  let timer, pending, saving = false;
  const existing = code => state.exportRows.some(item => item.code === code);
  async function add(code) {
    if (saving || existing(code)) return;
    saving = true;
    try {
      await api('/api/watchlist', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code})});
      if (!dialog.isConnected) return;
      dialog.close();
      toast('已加入自选');
      render('watchlist');
    } catch (error) { status.textContent = error.message; }
    finally { saving = false; }
  }
  function cancelSearch() {
    clearTimeout(timer);
    pending?.abort();
    pending = null;
  }
  async function search(submit) {
    cancelSearch();
    matches.innerHTML = '';
    const q = input.value.trim();
    if (!q) { status.textContent = '例如 600519、贵州茅台、GZMT'; return; }
    status.textContent = '正在查找…';
    const controller = pending = new AbortController();
    let items;
    try {
      ({items} = await api('/api/watchlist/search?q=' + encodeURIComponent(q), {signal:controller.signal}));
    } catch (error) {
      if (controller.signal.aborted) return;
      if (!/^\d{6}$/.test(q) || error.status !== 503) { status.textContent = error.message; return; }
      items = [{code:q, name:'按代码添加'}];
    }
    if (controller.signal.aborted || !dialog.isConnected) return;
    if (submit && items.length === 1 && !items[0].partial && !existing(items[0].code)) return add(items[0].code);
    status.textContent = items.length ? '选择要添加的股票' : '未找到相关股票，请检查输入';
    matches.innerHTML = items.map(({code, name}) => `<button data-add="${esc(code)}" ${existing(code) ? 'disabled' : ''}>
      <strong>${esc(name)}</strong><span>${esc(code)}</span><b>${existing(code) ? '已自选' : '＋ 添加'}</b></button>`).join('');
  }
  $('[data-action="add-stock"]').onclick = () => { dialog.showModal(); input.focus(); };
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  dialog.onclose = cancelSearch;
  dialog.querySelector('form').onsubmit = event => { event.preventDefault(); search(true); };
  input.oninput = () => {
    cancelSearch();
    matches.innerHTML = '';
    timer = setTimeout(() => search(false), 200);
  };
  matches.onclick = event => {
    const button = event.target.closest('[data-add]');
    if (button) add(button.dataset.add);
  };
  const results = $('#watchResults');
  results.onclick = async event => {
    const button = event.target.closest('button');
    if (!button) return;
    const {remove, sort, shift, index} = button.dataset;
    if (remove) {
      button.disabled = true;
      try {
        await api('/api/watchlist/' + remove, {method:'DELETE'});
        if (!results.isConnected) return;
        toast('已删除自选');
        render('watchlist');
      } catch (error) { button.disabled = false; toast(error.message); }
      return;
    }
    if (sort) {
      const current = state.watchSort;
      state.watchSort = current?.key !== sort ? {key:sort, direction:-1}
        : current.direction < 0 ? {key:sort, direction:1} : null;
      state.exportRows = orderWatchRows(state.watchItems);
    } else if (shift) {
      const rows = state.exportRows;
      const i = Number(index), j = i + Number(shift);
      [rows[i], rows[j]] = [rows[j], rows[i]];
      state.watchSort = null;
      localStorage.setItem('watch-order:' + state.accountId, JSON.stringify(rows.map(row => row.code)));
    }
    const scroll = results.firstElementChild.scrollLeft;
    results.innerHTML = watchTable(state.exportRows);
    results.firstElementChild.scrollLeft = scroll;
  };
}

function watchTable(items, actions = true) {
  const columns = state.watchColumns;
  const labels = {name:'股票', price:'最新价', change_pct:'涨跌幅', ...watchColumnDefs};
  const headers = ['name','price','change_pct', ...columns].map(key => {
    if (!actions) return `<th>${labels[key]}</th>`;
    const dir = state.watchSort?.key === key ? state.watchSort.direction : 0;
    return `<th aria-sort="${dir ? dir < 0 ? 'descending' : 'ascending' : 'none'}">
      <button data-sort="${key}">${labels[key]} ${dir ? dir < 0 ? '↓' : '↑' : '↕'}</button></th>`;
  }).join('');
  return `<div class="table-wrap"><table class="watch-table"><thead><tr>${headers}${actions ? '<th>操作</th>' : ''}</tr></thead>
    <tbody>${items.map((item, i) => `<tr title="${esc(item.trade_date)}"><td><a class="stock-link" href="#" data-stock="${esc(item.code)}"><strong>${esc(item.name)}</strong><span class="code">${esc(item.code)}</span></a></td>
      <td>${item.unavailable ? '行情不可用' : fmt(item.price)}</td>
      <td class="${item.change_pct > 0 ? 'positive' : item.change_pct < 0 ? 'negative' : ''}">${item.unavailable ? '—' : (item.change_pct > 0 ? '+' : '') + fmt(item.change_pct) + '%'}</td>
      ${columns.map(key => `<td data-indicator-cell>${watchCell(item, key)}</td>`).join('')}
      ${actions ? `<td><button data-shift="-1" data-index="${i}" aria-label="上移" ${i ? '' : 'disabled'}>↑</button>
        <button data-shift="1" data-index="${i}" aria-label="下移" ${i + 1 < items.length ? '' : 'disabled'}>↓</button>
        <button class="row-action" data-remove="${esc(item.code)}">删除</button></td>` : ''}</tr>`).join('')}</tbody></table></div>`;
}

function watchChooser() {
  return `<dialog id="columnChooser" aria-labelledby="watch-title" class="seat-dialog watch-chooser">
    <header><div><h2 id="watch-title">股票池表头设置</h2><p>选择需要显示的数据列，使用箭头调整顺序</p></div>
    <button class="icon-button" data-cancel aria-label="关闭">×</button></header>
    <div data-options></div><footer><button class="btn" data-cancel>取消</button>
    <button class="btn primary" data-action="save-columns">应用</button></footer></dialog>`;
}

function bindWatchChooser() {
  const dialog = $('#columnChooser');
  if (!dialog) return;
  const options = dialog.querySelector('[data-options]');
  let order, selected;
  function paint() {
    options.innerHTML = order.map((key, i) => {
      const label = watchColumnDefs[key];
      return `<div><label><input type="checkbox" data-column="${key}" ${selected.has(key) ? 'checked' : ''}>${label}</label>
        <button class="btn" data-move="-1" aria-label="上移${label}" ${i ? '' : 'disabled'}>↑</button>
        <button class="btn" data-move="1" aria-label="下移${label}" ${i === order.length - 1 ? 'disabled' : ''}>↓</button></div>`;
    }).join('');
  }
  $('[data-action="watch-columns"]').onclick = () => {
    order = [...state.watchOrder];
    selected = new Set(state.watchColumns);
    paint();
    dialog.showModal();
  };
  options.onchange = ({target}) => {
    if (target.checked) selected.add(target.dataset.column);
    else selected.delete(target.dataset.column);
  };
  options.onclick = ({target}) => {
    if (!target.dataset.move) return;
    const from = order.indexOf(target.parentElement.querySelector('input').dataset.column);
    const to = from + Number(target.dataset.move);
    [order[from], order[to]] = [order[to], order[from]];
    paint();
    options.children[to].querySelector('input').focus();
  };
  dialog.querySelectorAll('[data-cancel]').forEach(btn => btn.onclick = () => dialog.close());
  dialog.querySelector('[data-action="save-columns"]').onclick = () => {
    state.watchOrder = order;
    state.watchColumns = order.filter(key => selected.has(key));
    localStorage.setItem(watchColumnsKey(), JSON.stringify({order, visible: state.watchColumns}));
    dialog.close();
    render('watchlist');
  };
}

function dashboardPanel(title, view, action, slot, content) {
  return `<section class="panel dashboard-panel"><div class="panel-head"><h2>${title}</h2><a href="#" data-nav="${view}">${action} →</a></div>
    <div class="panel-body" data-dashboard-slot="${slot}" aria-busy="${!content}">${content || dashboardSkeleton()}</div></section>`;
}

function dashboardSkeleton() {
  return `<div class="dashboard-skeleton" role="status"><span class="skeleton-label">${loadingLabel('加载中')}</span><i></i><i></i><i></i></div>`;
}

function dashboardTape(items) {
  if (!items.length) return '<span class="tape-empty">等待公开报价</span>';
  const quotes = items.slice(0, 12).map(item => `<span>${esc(item.name)} <b>${fmt(item.price)}</b>
    <em class="${item.change_pct < 0 ? 'negative' : item.change_pct > 0 ? 'positive' : ''}">${item.change_pct < 0 ? '▼' : item.change_pct > 0 ? '▲' : '·'} ${fmt(item.change_pct)}%</em></span>`).join('');
  return `<div class="market-tape-track"><div class="market-tape-group">${quotes}</div><div class="market-tape-group" aria-hidden="true">${quotes}</div></div>`;
}

function dashboardIndices(items) {
  return items.map(item => `<div data-index-name="${esc(item.name)}"><span>${esc(item.name)}</span>
    <strong>${fmt(item.value)}</strong><em class="${item.change_pct < 0 ? 'down' : item.change_pct > 0 ? 'up' : ''}">${item.change_pct > 0 ? '▲ +' : item.change_pct < 0 ? '▼ ' : ''}${fmt(item.change_pct)}%</em></div>`).join('');
}

function dashboard() {
  return pageHead('', '工作台', '', '<button class="btn primary" data-action="scan">⌁ 立即扫描</button>') +
    `<div data-dashboard-slot="notice"></div>
    <section class="dashboard-hero" id="dashboardHero"><canvas aria-hidden="true"></canvas>
      <div class="hero-radar" aria-hidden="true"></div>
      <div class="hero-copy"><h2>公开行情动态中枢</h2><div class="hero-status"><i aria-hidden="true"></i>
        <b data-live-clock role="status">正在接收行情</b></div></div>
      <div class="hero-ticker">${dashboardSkeleton()}</div>
    </section>
    <section class="market-tape tape-idle" aria-label="成交额排行"><span class="market-tape-label">成交额排行</span>
      <div class="market-tape-window" tabindex="0" data-dashboard-slot="tape" aria-busy="true">${dashboardSkeleton()}</div>
      <button class="tape-toggle" type="button" aria-label="暂停行情滚动" title="暂停行情滚动" aria-pressed="false">Ⅱ</button></section>
    <div class="stats-grid dashboard-stats">
      ${stat('市场上涨家数', '<span class="stat-loading" aria-label="加载中"><i></i><i></i><i></i><i></i><i></i></span>', '正在统计公开行情', 'blue', '市场宽度', 'up')}
      ${stat('涨停估算', '<span class="stat-loading" aria-label="加载中"><i></i><i></i><i></i><i></i><i></i></span>', '正在统计公开行情', 'red', '强势结构', 'limitUp')}
      ${stat('策略命中', '—', '正在读取扫描结果', 'gold', '本地引擎', 'hits')}
      ${stat('自选股票', '—', state.accountId ? '正在读取自选' : '登录后查看', 'purple', '个人关注', 'watchlist')}
    </div>
    <div class="panel-grid dashboard-sections">
      ${dashboardPanel('主要指数', 'market', '查看详情', 'indices')}
      ${dashboardPanel('行业资金', 'market', '市场总览', 'flows')}
      ${dashboardPanel('量化策略命中', 'strategies', '全部策略', 'hits')}
      ${dashboardPanel('最新资讯', 'news', '全部新闻', 'news')}
    </div>
    ${dashboardPanel('我的自选', 'watchlist', '管理自选', 'watchlist', state.accountId ? '' : watchlistLogin())}`;
}

async function market() {
  const data = await api('/api/market');
  return pageHead('MARKET OVERVIEW', '市场总览', '指数、宽度、行业资金和公开市场结构。', '<button class="btn ghost" data-action="refresh">↻ 刷新数据</button>') +
    notice(data.error) + `<div class="stats-grid">${stat('上涨家数', data.breadth.up, `下跌 ${data.breadth.down ?? '—'} 家`, 'blue')}${stat('涨停估算', data.breadth.limit_up, `炸板 ${data.breadth.broken ?? '—'} 家`, 'red')}${stat('跌停估算', data.breadth.limit_down, '公开行情统计', 'gold')}${stat('数据来源', '公开', data.source, 'purple')}</div>` +
    `<div class="panel-grid"><section class="panel"><div class="panel-head"><div><h2>指数行情</h2><p>主要指数快照</p></div></div><div class="panel-body"><div class="index-grid">${indexCards(data.indices)}</div></div></section><section class="panel"><div class="panel-head"><div><h2>行业资金</h2><p>主力净流入排名</p></div></div><div class="panel-body"><div class="flow-list">${flowRows(data.industry_flow)}</div></div></section></div>` +
    `<section class="panel" style="margin-top:18px"><div class="panel-head"><div><h2>股票行情样本</h2><p>按成交额排序的前 20 只 · 点击股票查看本地指标</p></div></div>${stockRows(data.quotes)}</section>`;
}

function animateStat(key, value) {
  const node = document.querySelector(`[data-stat-number="${key}"]`);
  if (!node || value === null || value === undefined || !Number.isFinite(Number(value))) {
    if (node) {
      node.textContent = value ?? '—';
      delete node.dataset.current;
    }
    return;
  }
  const start = Number(node.dataset.current ?? node.textContent) || 0;
  const end = Number(value);
  node.dataset.current = end;
  node.classList.toggle('rises', key === 'up' && end > start);
  if (start === end || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    node.textContent = end.toLocaleString('zh-CN');
    return;
  }
  const started = performance.now();
  const tick = now => {
    const progress = Math.min(1, (now - started) / 650);
    const eased = 1 - (1 - progress) ** 3;
    node.textContent = Math.round(start + (end - start) * eased).toLocaleString('zh-CN');
    if (progress < 1 && node.isConnected) window.requestAnimationFrame(tick);
  };
  window.requestAnimationFrame(tick);
  node.classList.remove('stat-number-pulse'); void node.offsetWidth; node.classList.add('stat-number-pulse');
}

function dashboardStat(key, value, text) {
  animateStat(key, value);
  document.querySelector(`[data-stat-note="${key}"]`).textContent = text;
}

function animateHero(hero) {
  const canvas = hero.querySelector('canvas');
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const particles = Array.from({length: 34}, (_, index) => ({
    offset: (index * 73) % 100 / 100,
    lane: index % 8,
    speed: 0.025 + (index % 5) * 0.015,
    length: 10 + (index % 7) * 13,
  }));
  let width, height, frame;
  const draw = elapsed => {
    ctx.clearRect(0, 0, width, height);
    for (const {offset, lane, speed, length} of particles) {
      const x = ((offset + elapsed * speed) % 1) * (width + 160) - 80;
      const y = 16 + lane * (height - 32) / 7;
      const trail = ctx.createLinearGradient(x - length, y, x, y);
      trail.addColorStop(0, 'transparent');
      trail.addColorStop(1, lane % 2 ? 'rgba(98, 219, 255, .72)' : 'rgba(131, 156, 255, .62)');
      ctx.fillStyle = trail;
      ctx.fillRect(x - length, y, length, 1);
      ctx.fillStyle = '#a5edff';
      ctx.fillRect(x, y - 1, 2, 3);
    }
  };
  const paint = time => {
    draw(time / 1000);
    frame = window.requestAnimationFrame(paint);
  };
  const resize = () => {
    width = hero.clientWidth;
    height = hero.clientHeight;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    if (motion.matches) draw(0);
  };
  const syncMotion = () => {
    window.cancelAnimationFrame(frame);
    if (motion.matches) draw(0);
    else frame = window.requestAnimationFrame(paint);
  };
  const observer = new ResizeObserver(resize);
  observer.observe(hero);
  resize();
  syncMotion();
  motion.addEventListener('change', syncMotion);
  return () => {
    observer.disconnect();
    motion.removeEventListener('change', syncMotion);
    window.cancelAnimationFrame(frame);
  };
}

function startDashboardEffects() {
  const hero = $('#dashboardHero');
  const stopAnimation = animateHero(hero);
  const controller = new AbortController();
  const timers = new Set();
  stopDashboardEffects = () => {
    controller.abort();
    timers.forEach(timer => window.clearTimeout(timer));
    stopAnimation?.();
  };
  const tape = $('.market-tape');
  const toggle = tape.querySelector('.tape-toggle');
  toggle.addEventListener('click', () => {
    const paused = tape.classList.toggle('is-paused');
    toggle.setAttribute('aria-pressed', String(paused));
    toggle.textContent = paused ? '▶' : 'Ⅱ';
    toggle.title = paused ? '继续行情滚动' : '暂停行情滚动';
  });
  const clock = hero.querySelector('[data-live-clock]');
  const ticker = hero.querySelector('.hero-ticker');
  const slot = key => document.querySelector(`[data-dashboard-slot="${key}"]`);
  const markup = new Map();
  const scanButton = $('[data-action="scan"]');
  const setSlot = (key, html) => {
    const element = slot(key);
    element.setAttribute('aria-busy', 'false');
    if (markup.get(key) !== html) {
      element.innerHTML = html;
      markup.set(key, html);
    }
  };
  const renderQuotes = data => {
    const {breadth, quotes} = data;
    dashboardStat('up', breadth.up, `下跌 ${breadth.down ?? '—'} 家 · 平盘 ${breadth.flat ?? '—'} 家`);
    dashboardStat('limitUp', breadth.limit_up, `炸板 ${breadth.broken ?? '—'} 家`);
    setSlot('notice', notice(data.error));
    tape.classList.toggle('tape-idle', !quotes.length);
    setSlot('tape', dashboardTape(quotes));
  };
  const parts = {
    quotes: ['/api/overview/quotes', renderQuotes],
    indices: ['/api/overview/indices', data => {
      const indices = dashboardIndices(data.items);
      if (markup.get('ticker') !== indices) {
        ticker.innerHTML = indices;
        markup.set('ticker', indices);
      }
      clock.textContent = data.updated_at ? '指数快照 ' + data.updated_at : '指数暂不可用';
      setSlot('indices', notice(data.error) + (data.items.length
        ? `<div class="index-grid">${indexCards(data.items)}</div>` : '<div class="empty">暂无指数行情</div>'));
    }],
    flows: ['/api/overview/flows', data => setSlot('flows', notice(data.error) + `<div class="flow-list">${flowRows(data.items)}</div>`)],
    news: ['/api/overview/news', data => setSlot('news', notice(data.error) + `<div class="news-list">${data.items.map(item =>
      `<div class="news-item"><span class="news-time">${esc(item.time)}</span>
      <span class="news-title">${sourceLink(item, item.title)}<small class="news-meta">${esc(item.media)}</small></span></div>`
    ).join('') || '<p class="empty">暂无资讯</p>'}</div>`)],
    hits: ['/api/overview/strategies', data => {
      scanButton.disabled = data.running;
      scanButton.setAttribute('aria-busy', String(data.running));
      scanButton.innerHTML = data.running ? loadingLabel('扫描中…') : '⌁ 立即扫描';
      dashboardStat('hits', data.updated_at ? data.count : null,
        data.error || (data.running ? '扫描中…' : data.updated_at ? '更新于 ' + data.updated_at.slice(11) : '等待扫描'));
      setSlot('hits', scanBanner(data) + dashboardHits(data.items));
    }],
    watchlist: [watchUrl(), data => {
      dashboardStat('watchlist', data.items.length, '个人自选');
      setSlot('watchlist', notice(data.indicator_error) + notice(data.items.some(item => item.unavailable) ? '部分自选行情暂不可用' : '')
        + (data.items.length ? watchTable(data.items, false) : '<div class="empty">还没有自选股票</div>'));
    }],
  };
  const {signal} = controller;
  async function refresh(part, first = false) {
    const [url, renderData] = parts[part];
    let delay = 30000;
    try {
      if (part === 'quotes' && first) {
        try {
          const cached = await api(url + '?cached=1', {signal});
          if (!signal.aborted && cached.updated_at) renderQuotes(cached);
        } catch {
          // The live request can still succeed if the cached request fails.
        }
      }
      if (signal.aborted) return;
      const data = await api(url, {signal});
      if (signal.aborted) return;
      renderData(data);
      if (part === 'watchlist') watchAccess(data);
      if (part === 'hits' && data.running) delay = 2000;
    } catch (error) {
      if (signal.aborted) return;
      const message = error.message || '数据暂不可用';
      if (part === 'quotes') {
        if (!markup.has('tape')) renderQuotes({breadth: {}, quotes: [], error: message});
        else setSlot('notice', notice(message));
      } else if (part === 'watchlist' && error.status === 401) {
        setSlot(part, watchlistLogin());
        dashboardStat('watchlist', null, '登录后查看');
      } else {
        setSlot(part, notice(message));
        if (part === 'indices') {
          ticker.innerHTML = '';
          markup.delete('ticker');
          clock.textContent = '指数暂不可用';
        }
      }
    }
    if (part === 'watchlist') return;
    const timer = window.setTimeout(() => {
      timers.delete(timer);
      refresh(part);
    }, delay);
    timers.add(timer);
  }
  Object.keys(parts).filter(part => part !== 'watchlist' || state.accountId).forEach(part => refresh(part, true));
}

function scanBanner(data) {
  if (!data.running) return notice(data.error);
  const scan = data.scan;
  const percent = scan?.total ? Math.min(100, Math.floor(scan.done * 100 / scan.total)) : null;
  const countText = scan?.total
    ? `${scan.done.toLocaleString()} / ${scan.total.toLocaleString()} 只 · ${percent}%`
    : '股票总数读取中';
  return `<div class="scan-banner" role="status" aria-live="polite">
    <div class="scan-heading"><strong>${loadingLabel('正在扫描量化策略')}</strong>
      ${scan ? `<span>${esc(scan.date)} · ${esc(scan.phase)}</span>` : '<span>正在获取 A 股列表</span>'}
      <b>${countText}</b></div>
    <progress aria-label="当前阶段进度" max="100" ${percent == null ? '' : `value="${percent}"`}></progress>
    ${data.updated_at || data.trade_date ? '<small>扫描完成后将自动更新下方结果</small>' : ''}
  </div>`;
}

async function strategies() {
  const catalog = await api('/api/strategies');
  if (!state.recent || state.recent.updated_at !== catalog.updated_at) {
    state.recent = await api('/api/strategies/recent?days=7');
  }
  const data = {...state.recent, running: catalog.running, progress: catalog.progress, error: catalog.error};
  const day = data.dates.includes(state.day) ? state.day : data.trade_date;
  const hits = data.items[day] || [];
  const selected = catalog.catalog.find(s => s.id === state.strategyId);
  const stocks = groupStrategyHits(hits);
  const rows = selected ? groupStrategyHits(hits.filter(hit => hit.strategy_id === selected.id)) : stocks;
  state.exportRows = rows;
  const dates = [...data.dates].reverse().map(date =>
    `<button data-day="${date}" class="${date === day ? 'active' : ''}">${date}</button>`).join('');
  const choices = catalog.catalog.map(s =>
    `<button type="button" class="leader-choice" style="--hit:${s.color}" data-strategy="${s.id}" aria-pressed="${s === selected}">
      <span><strong>${esc(s.name)}</strong><b>${day ? hits.filter(h => h.strategy_id === s.id).length + ' 只' : '…'}</b></span>
      <small>${esc(s.description)}</small></button>`).join('');
  const note = day ? `${day} · 已计算 ${data.coverage[day]} / ${data.total} 只 · ${esc(data.source)} · 更新于 ${esc(data.updated_at)}` : '等待公开行情和本地计算';
  return pageHead('STRATEGY CENTER', '量化策略', '最近 7 个交易日 · 选择日期和策略查看当日信号。盘中结果会随行情变化。',
    `<button class="btn primary" data-action="scan" ${data.running ? 'disabled aria-busy="true"' : ''}>${data.running ? loadingLabel('计算中…') : '重新扫描 A 股'}</button>`) +
    `<div id="strategyProgress">${scanBanner(catalog)}</div>
     ${dates ? `<div class="strategy-tabs">${dates}</div>` : ''}
     <section class="panel"><div class="panel-head"><div><h2>策略目录</h2><p>${note}</p></div>
       <button class="btn" data-strategy="" aria-pressed="${!selected}">全部策略 · ${stocks.length} 只</button></div>
       <div class="panel-body leader-choices">${choices}</div></section>
     <section class="panel" style="margin-top:18px"><div class="panel-head"><div>
       <h2>${esc(selected?.name || '全部策略')} · ${rows.length} 只</h2>
       <p>按近 60 根日线涨幅和当日涨跌幅排序 · 点击股票查看最新行情</p></div>
       <button class="btn" data-action="export">导出 CSV</button></div>
       ${day ? stockRows(rows, 'grouped') : '<div class="empty">暂无扫描结果</div>'}</section>`;
}

function feedInfo(data) {
  return esc([data.source, data.updated_at, data.error || (!data.items.length ? '暂无数据' : '')].filter(Boolean).join(' · '));
}

function sourceLink(item, text) {
  return `<a class="table-link" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(text)} ↗</a>`;
}

function lhbDetailButton(item, text = '查看明细') {
  return `<button type="button" class="table-link seat-link" aria-haspopup="dialog" data-lhb-code="${esc(item.code)}"
    data-lhb-name="${esc(item.name)}" data-lhb-date="${esc(item.date)}" data-lhb-reason="${esc(item.reason)}">${esc(text)}</button>`;
}

function briefing(data, label, link = sourceLink) {
  return `<section class="panel" style="margin-top:18px"><div class="panel-head"><div><h2>${label}</h2>
    <p>${feedInfo(data)}</p></div></div><div class="panel-body news-list">${data.items.map(item =>
      `<div class="news-item"><span class="news-time">${esc(item.date || item.time)}</span>
      <span class="news-title">${link(item, item.title || item.name + ' · ' + item.reason)}</span>
      <span>${esc(item.institution || item.media || '净买入 ' + fmt(item.net) + ' 亿')}</span></div>`).join('')}</div></section>`;
}

function dailyPage(kind) {
  const morning = kind === 'morning';
  const title = morning ? '每日早盘' : '每日复盘';
  const topics = morning ? '隔夜外围 · 指数分析 · 板块机会 · 今日验证与风险'
    : '今日定调 · 盘面速览 · 主线板块 · 资金与龙虎榜 · 次日观察与风险';
  return pageHead(morning ? 'DAILY MORNING' : 'DAILY REVIEW', title, topics,
    '<button class="btn ghost" data-action="refresh">↻ 刷新公开行情</button>') +
    `<section class="panel daily-panel" data-daily="${kind}">
       <div class="panel-head"><div><h2>AI ${morning ? '早盘' : '复盘'}简报</h2>
         <p data-daily-meta>正在读取配置…</p></div><div data-daily-actions></div></div>
       <div data-daily-status role="status"></div><div data-report></div>
     </section><div id="dailyFacts">${loadingLabel('正在读取公开行情…')}</div>`;
}

function dailyReport(report) {
  if (!report) return '';
  return `<article class="daily-report">
    <header><small>最近生成 · ${esc(report.generated_at)} 北京时间 · ${esc(report.model)} · A 股指数日期 ${esc(report.trade_date)}</small>
      ${report.quote_time ? `<small> · 行情更新 ${esc(report.quote_time)}</small>` : ''}
      ${report.data_notice ? `<aside class="seat-disclaimer">数据提示 · ${esc(report.data_notice)}</aside>` : ''}
      <h2>${esc(report.title)}</h2><p>${esc(report.summary)}</p></header>
    ${report.sections.map(({heading, text, cards}, i) => `<section>
      <h3><span>${String(i + 1).padStart(2, '0')}</span>${esc(heading)}</h3>
      ${cards ? cards.map(card => `<div class="daily-sector"><strong>${esc(card.name)}</strong>
        <p>${esc(card.analysis)}</p>
        ${card.cases.map(stock => `<button class="btn" data-stock="${esc(stock.code)}" title="${esc(stock.date)} · ${esc(stock.title)}">
          教学案例 · ${esc(stock.name)}（${esc(stock.code)}）</button>`).join('')}</div>`).join('') : `<p>${esc(text)}</p>`}
      </section>`).join('')}
    <footer>AI 根据公开数据整理，仅供研究参考。请核对原始数据，不构成投资建议。</footer></article>`;
}

const pendingDaily = new Map();
async function bindDaily(panel) {
  const kind = panel.dataset.daily;
  const account = state.accountId;
  const current = () => panel.isConnected && state.accountId === account;
  const meta = panel.querySelector('[data-daily-meta]');
  const actions = panel.querySelector('[data-daily-actions]');
  const status = panel.querySelector('[data-daily-status]');
  const output = panel.querySelector('[data-report]');
  const url = '/api/daily-content/' + kind;
  const key = account + '/' + kind;
  const facts = $('#dailyFacts');
  (kind === 'morning' ? morningFacts() : reviewFacts()).then(html => {
    if (current()) facts.innerHTML = html;
  }).catch(error => {
    if (current()) facts.textContent = '公开行情暂不可用 · ' + error.message;
  });
  if (!account) {
    meta.textContent = '登录后配置 NewToken API Key 即可生成个人简报。';
    actions.innerHTML = '<button class="btn primary">登录 / 注册</button>';
    actions.querySelector('button').onclick = () => openAccount();
    return;
  }
  const show = ({model, report}) => {
    output.innerHTML = dailyReport(report);
    meta.textContent = model ? `当前模型 ${model} · 每次生成将消耗 NewToken 额度`
      : '请先配置 NewToken API Key 并选择文本模型，账户余额须大于 0。';
    actions.innerHTML = model
      ? `<button class="btn primary" data-action="ai-daily">${report ? '重新生成' : '生成'} AI ${kind === 'morning' ? '早盘' : '复盘'}</button>`
      : '<button class="btn primary" data-newtoken>配置 NewToken</button>';
    const button = actions.querySelector('[data-action="ai-daily"]');
    if (button) button.onclick = () => generate(button);
  };
  async function generate(button) {
    button.disabled = true;
    status.innerHTML = loadingLabel('正在核对余额并生成简报…');
    if (!pendingDaily.has(key)) {
      pendingDaily.set(key, api(url, {method: 'POST'}).finally(() => pendingDaily.delete(key)));
    }
    try {
      const data = await pendingDaily.get(key);
      if (!current()) return;
      status.replaceChildren();
      show(data);
    } catch (error) {
      if (current()) {
        status.innerHTML = esc(error.message) + (error.status === 402
          ? ' <a href="https://newtoken.aiymt.com/wallet" target="_blank" rel="noopener noreferrer">去充值 ↗</a>'
          : error.status === 403 ? ' <button class="btn" data-newtoken>管理 NewToken</button>' : '');
        button.disabled = false;
      }
    }
  }
  try {
    const data = await api(url);
    if (!current()) return;
    show(data);
    const button = actions.querySelector('[data-action="ai-daily"]');
    if (button && pendingDaily.has(key)) generate(button);
  } catch (error) {
    if (current()) meta.textContent = error.message;
  }
}

function premarket() { return dailyPage('morning'); }
function review() { return dailyPage('review'); }

async function morningFacts() {
  const data = await api('/api/premarket');
  const opening = data.opening || {};
  const openingPanel = `<section class="panel opening-panel"><div class="panel-head"><div><h2>09:26 开盘前行情</h2><p>${esc(opening.schedule || '交易日北京时间 09:26 抓取公开报价')}</p></div><span class="tag ${opening.is_today ? 'green' : 'gold'}">${esc(opening.status || '等待更新')}</span></div><div class="panel-body"><p class="opening-meta">${opening.captured_at ? `抓取时间 ${esc(opening.captured_at)} · ${esc(opening.source || '')}` : '当天公开行情尚未确认，服务会在 09:26 至 09:30 重试。'}</p>${opening.items?.length ? stockRows(opening.items) : '<div class="empty">暂无 09:26 候选报价</div>'}</div></section>`;
  return openingPanel +
    `<div class="two-col"><section class="panel"><div class="panel-head"><div><h2>行业资金</h2><p>${feedInfo(data.flows)}</p></div></div>
      <div class="panel-body">${flowRows(data.focus_sectors)}</div></section>
      <section class="panel"><div class="panel-head"><div><h2>策略观察股票</h2><p>${esc(data.scan_date)}</p></div></div>
      <div class="panel-body">${hitCards(data.strategy_hits)}</div></section></div>` +
    notice(data.scan_status) + briefing(data.news, '近期新闻') + briefing(data.research, '公开研报') +
    briefing(data.lhb, '最近上榜 · 按净买入绝对值排序', lhbDetailButton);
}

async function reviewFacts() {
  const data = await api('/api/review');
  return `<section class="panel"><div class="panel-head"><div><h2>${esc(data.date)} 行情快照</h2><p>${esc(data.market_tone)}</p></div></div>
    <div class="panel-body"><div class="metric-band">
      <div><span>上涨</span><b>${esc(data.breadth.up ?? '—')}</b></div>
      <div><span>下跌</span><b>${esc(data.breadth.down ?? '—')}</b></div>
      <div><span>涨停估算</span><b>${esc(data.breadth.limit_up ?? '—')}</b></div></div>
      <p class="review-summary">${esc(data.summary)}</p><h3 class="subheading">板块资金方向</h3>${flowRows(data.sectors)}</div></section>
    <section class="panel" style="margin-top:18px"><div class="panel-head"><div><h2>强势股票与策略信号</h2>
      <p>最近一次扫描</p></div></div>${stockRows(data.leaders, 'single')}</section>`;
}

function contentDetailButton(kind, item) {
  const payload = kind === 'research' ? {id: item.id} : {url: item.url};
  return `<button type="button" class="table-link content-detail-link" data-content-kind="${kind}"
    data-content-title="${esc(item.title)}" data-content-meta="${esc(item.media || item.institution || '')}"
    data-content-payload="${esc(JSON.stringify(payload))}">详情</button>`;
}

function researchRow(item) {
  return `<tr data-institution="${esc(item.institution)}" data-rating="${esc(item.rating)}">
    <td>${esc(item.date)}</td><td><strong>${esc(item.institution)}</strong></td><td>${esc(item.title)}</td>
    <td>${esc(item.name)} ${esc(item.code)}</td><td><span class="tag green">${esc(item.rating)}</span></td>
    <td>${contentDetailButton('research', item)}</td></tr>`;
}

function newsRow(item) {
  return `<div class="news-item"><span class="news-time">${esc(item.time)}</span>
    <span class="news-title"><strong>${esc(item.title)}</strong><small class="news-meta">${esc(item.media)} · ${esc(item.stocks)}</small></span>
    <span>${contentDetailButton('news', item)}</span></div>`;
}

async function news() {
  const data = await api('/api/news');
  return pageHead('NEWS CENTER', '新闻资讯', '自动汇总公开新闻，点击详情查看正文和 AI 解读。', '<button class="btn" data-action="refresh">↻ 刷新新闻</button>') +
    `<section class="panel animated-feed"><div class="panel-head"><div><h2>最新资讯</h2><p>${feedInfo(data)}</p></div></div><div class="panel-body"><div class="news-list">${data.items.map(newsRow).join('') || '<p class="empty">暂无资讯</p>'}</div></div></section>`;
}

async function research() {
  const data = await api('/api/research');
  state.researchItems = data.items;
  state.researchVisible = Math.min(80, data.items.length);
  const options = key => [...new Set(data.items.map(r => r[key]).filter(Boolean))].sort().map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
  return pageHead('PUBLIC RESEARCH', '公开研报', '最近 90 天公开研报，滚动自动读取，最多显示 1000 条。', '<button class="btn" data-action="refresh">↻ 更新目录</button>') +
    `<div class="filter-bar"><input id="researchSearch" placeholder="搜索股票或研报标题"/><select id="institution"><option value="">全部机构</option>${options('institution')}</select><select id="rating"><option value="">全部评级</option>${options('rating')}</select></div>
    <section class="panel animated-feed"><div class="panel-head"><div><h2>研报目录</h2><p>${data.source} · ${data.updated_at}${data.error ? ' · ' + esc(data.error) : ''}</p></div><span class="tag purple">共 ${data.items.length} 条</span></div>
      <div class="table-wrap"><table><thead><tr><th>日期</th><th>机构</th><th>标题</th><th>股票</th><th>评级</th><th>详情</th></tr></thead><tbody id="researchRows">${data.items.slice(0, 80).map(researchRow).join('')}</tbody></table></div>
      <div class="feed-more" id="researchMore" role="status">${data.items.length > 80 ? '下拉加载更多研报' : '已显示全部研报'}</div></section>`;
}

async function lhb() {
  const data = await api('/api/lhb');
  return pageHead('DRAGON TIGER LIST', '龙虎榜', '按上榜日期查看成交和上榜原因，点击明细查阅公开席位。', '<button class="btn" data-action="refresh">↻ 更新龙虎榜</button>') + `<section class="panel"><div class="panel-head"><div><h2>公开龙虎榜</h2><p>${feedInfo(data)}</p></div><div class="head-actions"><select class="compact-select" id="lhbDays"><option value="3">近 3 个交易日</option><option value="7">近 7 个交易日</option><option value="10">近 10 个交易日</option></select></div></div><div class="table-wrap"><table><thead><tr><th>上榜日</th><th>股票</th><th>上榜原因</th><th>买入</th><th>卖出</th><th>净买入</th><th>席位明细</th></tr></thead><tbody>${data.items.map((item) => `<tr data-board-date="${esc(item.date)}"><td>${esc(item.date)}</td><td><a href="#" data-stock="${esc(item.code)}">${esc(item.name)}</a><span class="code">${esc(item.code)}</span></td><td>${esc(item.reason)}</td><td>${fmt(item.buy)}亿</td><td>${fmt(item.sell)}亿</td><td class="${item.net >= 0 ? 'positive' : 'negative'}">${item.net >= 0 ? '+' : ''}${fmt(item.net)}亿</td><td>${lhbDetailButton(item)}</td></tr>`).join('')}</tbody></table></div></section>`;
}

function lhbSeatTable(title, seats) {
  const amount = value => value == null ? '—' : (value / 1e4).toLocaleString('zh-CN', {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  });
  const rows = seats.map((seat, index) => `
    <tr><td>${index + 1}</td><td><strong>${esc(seat.name || '—')}</strong>${seat.identity ? `<small class="seat-identity">${esc(seat.identity)}</small>` : ''}</td>
      <td class="seat-amount">${amount(seat.buy)}</td><td class="seat-amount">${amount(seat.sell)}</td>
      <td class="seat-amount ${seat.net > 0 ? 'positive' : seat.net < 0 ? 'negative' : ''}">${amount(seat.net)}</td></tr>`).join('');
  return `<section class="seat-list"><h3>${title}</h3>${rows
    ? `<div class="table-wrap"><table aria-label="${title}"><thead><tr><th>排名</th><th>营业部或机构</th>
        <th>买入</th><th>卖出</th><th>净买入</th></tr></thead><tbody>${rows}</tbody></table></div>`
    : '<p class="empty">暂无公开席位</p>'}</section>`;
}

function bindLhbSeats() {
  const dialog = $('#lhbSeats');
  const body = dialog?.querySelector('[data-seat-body]');
  const title = $('#lhbSeatsTitle');
  const context = dialog?.querySelector('[data-seat-context]');
  if (!body || !title || !context) return;
  let request;

  async function load(url) {
    request?.abort();
    const controller = new AbortController();
    request = controller;
    body.innerHTML = `<div class="loading" role="status">${loadingLabel('正在读取席位明细')}</div>`;
    try {
      const data = await api(url, {signal: controller.signal});
      if (controller.signal.aborted || !dialog.open) return;
      body.innerHTML = `<p class="seat-meta">${esc([data.source, data.updated_at, '金额单位为万元', data.error].filter(Boolean).join(' · '))}</p>
        <p class="seat-disclaimer">游资席位只能依据公开营业部名称和历史标签做候选标注，不能据此确认交易者实名。</p>
        ${data.hot_money?.length ? lhbSeatTable('游资候选席位', data.hot_money) : ''}
        ${lhbSeatTable('买入前五', data.buy)}${lhbSeatTable('卖出前五', data.sell)}`;
    } catch (error) {
      if (controller.signal.aborted || !dialog.open) return;
      body.innerHTML = `<div class="empty" role="status">${esc(error.message)} <button class="btn" type="button">重试</button></div>`;
      body.querySelector('button').addEventListener('click', () => load(url), {once: true});
    }
  }

  $('#content').addEventListener('click', event => {
    const button = event.target.closest('[data-lhb-code]');
    if (!button) return;
    const {lhbCode: code, lhbName: name, lhbDate: date, lhbReason: reason} = button.dataset;
    title.textContent = `${name} ${code} · 龙虎榜席位明细`;
    context.textContent = `${date} · ${reason}`;
    const params = new URLSearchParams({date, reason});
    dialog.showModal();
    load(`/api/lhb/${encodeURIComponent(code)}/seats?${params}`);
  });
  dialog.addEventListener('close', () => {
    if (!dialog.open) request?.abort();
  });
}

function watchlistLogin() {
  return '<div class="empty"><button class="btn primary" type="button" data-account-login>登录后查看自选</button></div>';
}

async function watchlist() {
  const title = pageHead('MY WATCHLIST', '我的自选', '登录后在当前账号下管理自选股票。');
  if (!state.accountId) return title + watchlistLogin();
  const version = renderVersion;
  let data;
  try {
    data = await api(watchUrl());
  } catch (error) {
    if (error.status === 401) return title + watchlistLogin();
    throw error;
  }
  if (version !== renderVersion) return '';
  state.watchItems = data.items;
  state.watchSort = null;
  state.exportRows = orderWatchRows(data.items);
  watchAccess(data);
  return pageHead('MY WATCHLIST', '我的自选', '使用公开日 K 本地计算。暗盘主力资金与机构研究度为量价估算，估值反映价格相对成本线的位置。', '<button class="btn primary" data-action="add-stock">＋ 添加股票</button>') + `<section class="panel"><div class="panel-head"><div><h2>自选分组 · 默认</h2><p>点表头排序，再点切换顺序，第三次恢复。用 ↑ ↓ 调整自选顺序。</p></div><div class="head-actions"><button class="btn" data-action="watch-columns">添加 / 设置表头</button><button class="btn" data-action="export">导出自选</button></div></div>${watchChooser()}${watchSearch()}<div data-watch-notice>${notice(data.indicator_error)}</div><div id="watchResults">${data.items.length ? watchTable(state.exportRows) : '<div class="empty">还没有自选股票，点击右上角添加一只</div>'}</div></section>`;
}

async function detail(code) {
  const source = new URLSearchParams(location.search).get('source') === 'public' ? '?source=public' : '';
  const data = await api(`/api/stock/${encodeURIComponent(code)}${source}`);
  if (state.detailCode === code) state.detailData = data;
  return StockTerminal.markup(data, state.detailOrigin || 'watchlist', Boolean(state.detailNext));
}

function askAI(path, payload) {
  return api(path, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Panel-Request': '1'},
    body: JSON.stringify(payload), redirect: 'error'});
}

function articleMarkup(value) {
  const text = String(value ?? '').replace(/\r/g, '').trim();
  if (!text) return '';
  const blocks = text.split(/\n{2,}/).flatMap(block => {
    const line = block.replace(/\n+/g, ' ').replace(/\s+/g, ' ').trim();
    return line.split(/(?<=[。！？；])\s*/).filter(Boolean);
  });
  return blocks.map(block => '<p>' + esc(block) + '</p>').join('');
}

function avatarText(name) {
  return Array.from(name).slice(0, 4).join('');
}

function profileCards() {
  if (!state.accountId) return `<section class="setting-card wide profile-summary">
    <div><h3>个人账号</h3><p>登录后可以修改昵称、管理密码和保存算力配置。</p></div>
    <button class="btn primary" data-account-login>登录 / 注册</button></section>`;
  return `<form class="setting-card account-form" id="profileForm">
    <h3>个人资料</h3>
    <div class="profile-identity">
      <span class="avatar" aria-hidden="true">${esc(avatarText(state.nickname))}</span>
      <div><strong>${esc(state.nickname)}</strong><small>登录用户名　${esc(state.username)}</small></div>
    </div>
    <label>昵称<input name="nickname" required maxlength="32" value="${esc(state.nickname)}" autocomplete="nickname"></label>
    <p>头像显示昵称前四个字，颜色跟随工作台主题。</p>
    <div class="form-actions"><span role="status"></span><button type="submit" class="btn primary">保存昵称</button></div>
  </form>
  <form class="setting-card account-form" id="passwordForm">
    <h3>修改密码</h3>
    <label>当前密码<input type="password" name="current_password" required minlength="8" maxlength="128" autocomplete="current-password"></label>
    <label>新密码<input type="password" name="new_password" placeholder="8–128 个字符" required minlength="8" maxlength="128" autocomplete="new-password"></label>
    <label>确认新密码<input type="password" name="confirm" required minlength="8" maxlength="128" autocomplete="new-password"></label>
    <div class="form-actions"><span role="status"></span><button type="submit" class="btn primary">更新密码</button></div>
  </form>`;
}

async function settings() {
  const preferences = await api('/api/settings');
  const themes = [['royal','blue','皇家蓝'],['red','red','红色'],['purple','purple','紫色'],
                  ['teal','teal','青色'],['orange','orange','橙色'],['gold','gold','金色']];
  return pageHead('ACCOUNT & SETTINGS', '用户中心与设置', '管理个人资料、工作台外观和算力服务') + `
  <div class="setting-grid">
    ${profileCards()}
    <section class="setting-card">
      <h3>工作台外观</h3><p>点击色块预览主题，保存后下次打开继续使用。</p>
      <div class="theme-options">${themes.map(([id, color, name]) =>
        `<button class="theme-swatch theme-${color} ${state.theme === id ? 'selected' : ''}" data-theme-choice="${id}" title="${name}" aria-label="${name}"></button>`).join('')}</div>
      <label class="field-label">页面密度<select id="density"><option value="comfortable">舒适</option>
        <option value="compact" ${preferences.density === 'compact' ? 'selected' : ''}>紧凑</option></select></label>
      <button class="btn primary" data-action="save-settings">保存外观</button>
    </section>
    <section class="setting-card"><h3>NewToken 算力</h3>
      <p>选择文本模型并验证 API Key。账户余额大于 0 时，可查看日 K 和自选指标。指标在本地计算。</p>
      <button type="button" class="btn" data-newtoken>管理 API Key 与模型</button>
    </section>
    <section class="setting-card"><h3>公开数据</h3><p>行情、新闻、研报和龙虎榜均来自公开接口。接口限流时使用最近一次成功缓存，页面会标注更新时间。</p>
      <button class="btn ghost" data-action="health">检查数据服务</button></section>
    <section class="setting-card"><h3>策略说明</h3><p>量化策略按需扫描公开行情，信号仅供研究和观察，回测结果需要独立验证。</p>
      <button class="btn ghost" data-nav="strategies">查看策略目录 →</button></section>
  </div>`;
}

const views = { dashboard, market, strategies, premarket, review, news, research, lhb, watchlist, settings, detail: () => detail(state.detailCode) };
const labels = { dashboard: '工作台', market: '市场总览', strategies: '量化策略', premarket: '每日早盘', review: '每日复盘', news: '新闻资讯', research: '公开研报', lhb: '龙虎榜', watchlist: '我的自选', settings: '用户中心与设置', detail: '股票详情' };

let renderVersion = 0;
let scanTimer;
async function pollScan(version) {
  if (version !== renderVersion) return;
  try {
    const status = await api('/api/strategies/status');
    if (version !== renderVersion) return;
    if (!status.running) return render();
    $('#strategyProgress').innerHTML = scanBanner(status);
  } catch (error) {
    if (version !== renderVersion) return;
    $('#strategyProgress').innerHTML = notice('暂时无法读取扫描进度，正在重试…');
  }
  scanTimer = setTimeout(() => pollScan(version), 1000);
}
async function render(view = state.view) {
  clearTimeout(scanTimer);
  clearTimeout(watchTimer);
  stopDashboardEffects();
  const version = ++renderVersion;
  StockTerminal.unmount();
  state.view = view;
  document.body.dataset.view = view;
  $('#pageLabel').textContent = labels[view] || labels.dashboard;
  document.querySelectorAll('.nav-item').forEach((button) => button.classList.toggle('active', button.dataset.view === view));
  if (view === 'dashboard') {
    $('#content').innerHTML = dashboard();
    bindContent();
    startDashboardEffects();
    return;
  }
  $('#content').innerHTML = `<div class="loading" role="status">${loadingLabel('正在加载数据')}</div>`;
  try {
    const html = await views[view]();
    if (version !== renderVersion) return;
    $('#content').innerHTML = html;
    if ($('#strategyProgress') && $('[data-action="scan"]:disabled')) scanTimer = setTimeout(() => pollScan(version), 1000);
  } catch (error) {
    if (version !== renderVersion) return;
    $('#content').innerHTML = `<div class="panel"><div class="empty">数据加载失败 · ${esc(error.message)}</div></div>`;
  }
  bindContent();
}

function applyTheme(theme) {
  state.theme = theme;
  document.body.dataset.theme = theme;
  if (!state.accountId) localStorage.setItem('panel-theme', theme);
}

function bindContent() {
  bindProfile();
  const daily = $('[data-daily]');
  if (daily) bindDaily(daily);
  if ($('#lhbDays')) {
    const rows = [...document.querySelectorAll('[data-board-date]')];
    const dates = [...new Set(rows.map(row => row.dataset.boardDate))];
    const filter = () => rows.forEach(row => { row.hidden = dates.indexOf(row.dataset.boardDate) >= Number($('#lhbDays').value); });
    $('#lhbDays').addEventListener('change', filter);
    filter();
  }
  if ($('#researchSearch')) {
    const filter = () => document.querySelectorAll('[data-institution]').forEach(row => {
      row.hidden = !row.textContent.toLowerCase().includes($('#researchSearch').value.toLowerCase().trim())
        || Boolean($('#institution').value && row.dataset.institution !== $('#institution').value)
        || Boolean($('#rating').value && row.dataset.rating !== $('#rating').value);
    });
    ['#researchSearch', '#institution', '#rating'].forEach(selector => $(selector).addEventListener('input', filter));
    const more = $('#researchMore');
    const rows = $('#researchRows');
    if (more && rows && state.researchItems?.length > state.researchVisible) {
      const appendResearch = () => {
        const next = state.researchItems.slice(state.researchVisible, state.researchVisible + 80);
        rows.insertAdjacentHTML('beforeend', next.map(researchRow).join(''));
        state.researchVisible += next.length;
        more.textContent = state.researchVisible < state.researchItems.length ? '下拉加载更多研报' : '已显示全部研报';
        if (state.researchVisible >= state.researchItems.length) observer.disconnect();
        filter();
      };
      const observer = new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) appendResearch();
      }, {rootMargin: '500px'});
      observer.observe(more);
    }
  }
  document.querySelectorAll('[data-nav]').forEach((element) => element.addEventListener('click', (event) => { event.preventDefault(); render(element.dataset.nav); }));
  document.querySelectorAll('[data-content-kind]').forEach((element) => element.addEventListener('click', () => openContentDetail(element)));
  document.querySelectorAll('[data-strategy], [data-day]').forEach(button => button.addEventListener('click', () => {
    if ('day' in button.dataset) state.day = button.dataset.day;
    else state.strategyId = button.dataset.strategy;
    render('strategies');
  }));
  document.querySelectorAll('[data-action="scan"]').forEach(element => element.addEventListener('click', async () => {
    const previous = element.innerHTML;
    element.disabled = true;
    element.setAttribute('aria-busy', 'true');
    element.innerHTML = loadingLabel('计算中…');
    try {
      await api('/api/strategies/scan', { method: 'POST' });
      if (element.isConnected) render();
    } catch (error) {
      toast(error.message);
      element.disabled = false;
      element.setAttribute('aria-busy', 'false');
      element.innerHTML = previous;
    }
  }));
  $('[data-action="export"]')?.addEventListener('click', () => {
    const rows = state.exportRows || [];
    if (!rows.length) return toast('没有可导出的记录');
    const columns = ['trade_date','code','name','price','change_pct','volume'];
    const isStrategy = state.view === 'strategies';
    if (isStrategy) columns.push('strategy_name', 'signal');
    if (!isStrategy) columns.push(...state.watchColumns);
    const csv = ['交易日,代码,名称,收盘价,涨跌幅(%),成交量(股)' + (isStrategy ? ',策略,信号' :
      state.watchColumns.map(key => ',' + watchColumnDefs[key]).join('')),
      ...rows.map(row => columns.map(k => {
        const v = k === 'strategy_name' || k === 'signal'
          ? row.hits.map(hit => hit[k]).join('、')
          : !isStrategy && state.watchColumns.includes(k) ? watchReading(row, k) : row[k] ?? '';
        const safe = typeof v === 'string' && /^[=+@-]/.test(v) ? "'" + v : String(v);
        return '"' + safe.replaceAll('"', '""') + '"';
      }).join(','))].join('\r\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['\uFEFF', csv], {type: 'text/csv;charset=utf-8'}));
    a.download = labels[state.view] + '.csv';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  document.querySelectorAll('[data-action="refresh"]').forEach((element) => element.addEventListener('click', () => { state.refresh = true; render(state.view); }));
  bindWatchActions();
  bindWatchChooser();
  document.querySelectorAll('[data-action="add-detail"]').forEach((element) => element.addEventListener('click', async () => {
    if (!state.accountId) return openAccount();
    try {
      await api('/api/watchlist', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({code: element.dataset.code})});
      toast('已加入自选');
    } catch (error) {
      if (error.status === 401) openAccount();
      else toast(error.message);
    }
  }));
  document.querySelectorAll('[data-analyze-title],[data-analyze-research]').forEach(element => element.addEventListener('click', async () => {
    const id = element.dataset.analyzeResearch;
    const result = $(id ? '#researchAiResult' : '#newsAiResult');
    result.hidden = false;
    result.scrollIntoView({block: "nearest"});
    result.innerHTML = loadingLabel(id ? '正在读取公开研报并解读…' : '正在解读…');
    element.disabled = true;
    try {
      const data = await askAI(id ? '/api/research/analyze' : '/api/news/analyze', id ? {id} : {title: element.dataset.analyzeTitle});
      result.textContent = data.content;
    } catch (error) { result.textContent = error.message; } finally { element.disabled = false; }
  }));
  document.querySelectorAll('[data-theme-choice]').forEach((element) => element.addEventListener('click', () => { applyTheme(element.dataset.themeChoice); document.querySelectorAll('[data-theme-choice]').forEach(b => b.classList.toggle('selected', b === element)); }));
  $('[data-action="save-settings"]')?.addEventListener('click', async () => {
    try {
      const settings = await api('/api/settings', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({theme: state.theme, density: $('#density').value}),
      });
      document.body.dataset.density = settings.density;
      toast('工作台外观已保存');
    } catch (error) { toast(error.message); }
  });
  document.querySelectorAll('[data-action="health"]').forEach((element) => element.addEventListener('click', async () => { const data = await api('/healthz'); toast(data.ok ? '数据服务正常' : '服务检查失败'); }));
  if (state.view === 'detail' && state.detailData) {
    const terminal = $('.stock-terminal');
    if (terminal) StockTerminal.mount(terminal, state.detailData);
    $('[data-next-stock]')?.addEventListener('click', () => openStock(state.detailNext));
  }
}

function openStock(code) {
  if (state.view !== 'detail') {
    state.detailOrigin = state.view;
    state.detailCodes = [...new Set([...document.querySelectorAll('[data-stock]')].map(link => link.dataset.stock))];
  }
  const codes = state.detailCodes || [];
  state.detailNext = codes.length > 1 ? codes[(codes.indexOf(code) + 1) % codes.length] : null;
  state.detailCode = code;
  render('detail');
}

async function openNewToken(onlyIfMissing = false) {
  if (!state.accountId) return openAccount();
  const dialog = $('#newtokenDialog');
  if (dialog.open) return;
  const accountId = state.accountId;
  try {
    const config = await api('/api/quant/config');
    if (accountId !== state.accountId || dialog.open || (onlyIfMissing && config.configured)) return;
    const form = $('#newtokenForm');
    form.reset();
    form.elements.api_key.required = !config.configured;
    form.elements.api_key.placeholder = config.configured ? '留空保留当前密钥' : '';
    form.querySelector('[data-remove-key]').hidden = !config.configured;
    form.dataset.account = accountId;
    form.dataset.model = config.model;
    dialog.showModal();
    await loadNewTokenModels(form);
  } catch (error) { toast(error.message); }
}

async function loadNewTokenModels(form) {
  const model = form.elements.model;
  const status = form.querySelector('[role=status]');
  const save = form.querySelector('[type=submit]');
  const reload = form.querySelector('[data-reload-models]');
  const accountId = form.dataset.account;
  model.replaceChildren(new Option('请选择文本模型', ''));
  save.disabled = true;
  reload.disabled = true;
  status.textContent = '正在读取模型广场…';
  try {
    const {models} = await api('/api/quant/models');
    if (form.dataset.account !== accountId) return;
    for (const name of models) model.add(new Option(name, name));
    model.value = models.includes(form.dataset.model) ? form.dataset.model : '';
    status.textContent = '';
    save.disabled = false;
  } catch (error) { status.textContent = error.message; }
  finally { reload.disabled = false; }
}

function bindNewToken() {
  const dialog = $('#newtokenDialog');
  const form = $('#newtokenForm');
  const status = form.querySelector('[role=status]');
  document.addEventListener('click', event => {
    if (event.target.closest('[data-newtoken]')) openNewToken();
  });
  form.querySelector('[data-reload-models]').addEventListener('click', () => loadNewTokenModels(form));
  form.querySelector('[data-remove-key]').addEventListener('click', async () => {
    if (!window.confirm('移除 API Key 后，当前账号的私有指标将锁定。')) return;
    try {
      await api('/api/quant/config', {method: 'DELETE'});
      dialog.close();
      render();
    } catch (error) { status.textContent = error.message; }
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const submit = event.submitter;
    const accountId = state.accountId;
    submit.disabled = true;
    status.textContent = '正在验证 NewToken…';
    try {
      const {model, api_key} = Object.fromEntries(new FormData(form));
      await api('/api/quant/config', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({model, api_key: api_key.trim()})});
      if (accountId !== state.accountId) return;
      dialog.close();
      toast('NewToken 配置已验证并保存');
      render();
    } catch (error) { status.textContent = error.message; }
    finally { submit.disabled = false; }
  });
  dialog.addEventListener('close', () => { form.elements.api_key.value = ''; });
}

function watchColumnsKey() {
  return `watch-columns:${state.accountId}`;
}

function loadWatchColumns() {
  state.watchItems = [];
  state.watchSort = null;
  const keys = Object.keys(watchColumnDefs);
  state.watchOrder = keys;
  state.watchColumns = keys.filter(key => key !== 'swing');
  try {
    const saved = JSON.parse(localStorage.getItem(watchColumnsKey()));
    if (!Array.isArray(saved?.order) || !Array.isArray(saved.visible)) return;
    state.watchOrder = [...new Set([...saved.order.filter(key => keys.includes(key)), ...keys])];
    state.watchColumns = state.watchOrder.filter(key => saved.visible.includes(key));
  } catch {
    // Fall back to the current column set.
  }
}

function watchAccess(data) {
  if (!data.items.some(item => item.swing != null)) return;
  const version = renderVersion;
  async function check() {
    if (version !== renderVersion) return;
    try {
      const access = await api('/api/quant/indicator-access');
      if (!access.allowed) throw new Error('权限已变化，请重新加载');
      if (version === renderVersion) watchTimer = setTimeout(check, 60000);
    } catch (error) {
      if (version !== renderVersion) return;
      document.querySelectorAll('[data-indicator-cell]').forEach(cell => cell.textContent = '—');
      if (state.view === 'watchlist') {
        state.watchItems = data.items.map(({code, name, price, change_pct, trade_date, volume, unavailable}) =>
          ({code, name, price, change_pct, trade_date, volume, unavailable}));
        state.watchSort = null;
        state.exportRows = orderWatchRows(state.watchItems);
        $('#watchResults').innerHTML = watchTable(state.exportRows);
      }
      const notice = $('[data-watch-notice]') || $('[data-dashboard-slot="watchlist"]');
      notice?.insertAdjacentHTML('afterbegin', `<p class="scan-notice">${esc(error.message)}</p>`);
    }
  }
  watchTimer = setTimeout(check, 60000);
}

function openAccount() {
  const dialog = $('#accountDialog');
  if (!dialog) return toast('账号功能暂不可用，请更新工作台服务');
  if (!dialog.open) dialog.showModal();
}

async function openContentDetail(button) {
  const dialog = $('#contentDialog');
  if (!dialog) return;
  const body = dialog.querySelector('[data-content-body]');
  const status = dialog.querySelector('[data-content-ai-status]');
  const result = dialog.querySelector('[data-content-ai-result]');
  const aiButton = dialog.querySelector('[data-content-ai]');
  const kind = button.dataset.contentKind;
  const payload = JSON.parse(button.dataset.contentPayload);
  const detailPath = kind === 'research'
    ? '/api/research/' + encodeURIComponent(payload.id)
    : '/api/news/detail?' + new URLSearchParams(payload);
  $('#contentTitle').textContent = button.dataset.contentTitle;
  dialog.querySelector('[data-content-meta]').textContent = button.dataset.contentMeta;
  body.innerHTML = `<div class="loading" role="status">${loadingLabel('正在读取公开详情')}</div>`;
  result.hidden = true;
  status.textContent = '';
  aiButton.disabled = false;
  dialog.showModal();
  try {
    const data = await api(detailPath);
    if (!dialog.open) return;
    body.innerHTML = articleMarkup(data.content) || '<p class="article-empty">暂无正文</p>';
    aiButton.onclick = async () => {
      aiButton.disabled = true;
      status.innerHTML = loadingLabel('正在解读…');
      result.hidden = false;
      result.textContent = '';
      try {
        const ai = await askAI(kind === 'research' ? '/api/research/analyze' : '/api/news/analyze',
          kind === 'research' ? {id: payload.id} : {title: button.dataset.contentTitle});
        result.textContent = ai.content;
      } catch (error) {
        result.textContent = error.message;
      } finally {
        aiButton.disabled = false;
        status.textContent = '';
      }
    };
  } catch (error) {
    body.innerHTML = '<div class="empty">' + esc(error.message) + '</div>';
    aiButton.disabled = true;
  }
}

function bindProfile() {
  const profile = $('#profileForm');
  const password = $('#passwordForm');
  if (!profile || !password) return;
  const preview = profile.querySelector('.avatar');
  profile.elements.nickname.addEventListener('input', () => {
    preview.textContent = avatarText(profile.elements.nickname.value.trim() || state.nickname);
  });
  for (const form of [profile, password]) {
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const fields = Object.fromEntries(new FormData(form));
      const status = form.querySelector('[role=status]');
      const submit = form.querySelector('[type=submit]');
      if (form === password && fields.confirm !== fields.new_password) {
        status.textContent = '两次输入的新密码不一致';
        return;
      }
      delete fields.confirm;
      submit.disabled = true;
      status.textContent = '';
      try {
        const result = await api('/api/account/' + (form === profile ? 'profile' : 'password'), {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(fields),
        });
        if (!form.isConnected) return;
        if (form === profile) {
          state.nickname = result.nickname;
          profile.elements.nickname.value = result.nickname;
          profile.querySelector('strong').textContent = $('#accountName').textContent = result.nickname;
          preview.textContent = $('#accountCenter .avatar').textContent = avatarText(result.nickname);
          toast('昵称已更新');
        } else {
          form.reset();
          toast('密码已更新，其他设备需重新登录');
        }
      } catch (error) { status.textContent = error.message; }
      finally { submit.disabled = false; }
    });
  }
}

function updateAccount(account = {}) {
  const id = String(account.id || '');
  state.accountId = id;
  state.username = account.username || '';
  state.nickname = account.nickname || '';
  document.body.dataset.accountId = id;
  document.body.dataset.username = state.username;
  document.body.dataset.density = account.density || 'comfortable';
  applyTheme(id ? account.theme || state.theme : localStorage.getItem('panel-theme') || 'royal');
  if (state.view === 'watchlist') state.exportRows = [];
  $('#accountName').textContent = state.nickname;
  $('#accountCenter .avatar').textContent = avatarText(state.nickname);
  $('#accountCenter').hidden = !id;
  $('#accountLogout').hidden = !id;
  $('.user-chip [data-account-login]').hidden = Boolean(id);
  loadWatchColumns();
  $('#newtokenDialog').close();
  render();
  if (id) openNewToken(true);
}

function bindAccount() {
  document.addEventListener('click', event => {
    if (event.target.closest('[data-account-login]')) openAccount();
  });
  const dialog = $('#accountDialog');
  const form = $('#accountForm');
  const logout = $('#accountLogout');
  const errorLabel = form?.querySelector('.account-error');
  if (!dialog || !errorLabel || !logout || !$('#accountName')) return;
  const buttons = [...form.querySelectorAll('button')];
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const body = JSON.stringify(Object.fromEntries(new FormData(form)));
    errorLabel.hidden = true;
    buttons.forEach(button => { button.disabled = true; });
    try {
      const account = await api('/api/account/login', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body,
      });
      form.reset();
      if (dialog.open) dialog.close();
      updateAccount(account);
      toast(account.created ? '账号已创建，已自动登录' : '登录成功');
    } catch (error) {
      errorLabel.textContent = error.message;
      errorLabel.hidden = false;
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
  });
  dialog.addEventListener('close', () => {
    form.reset();
    errorLabel.hidden = true;
  });
  logout.addEventListener('click', async () => {
    logout.disabled = true;
    try {
      await api('/api/account/logout', {method: 'POST'});
      updateAccount();
    } catch (error) {
      toast(error.message);
    } finally {
      logout.disabled = false;
    }
  });
}

document.querySelectorAll('.nav-item').forEach((button) => button.addEventListener('click', () => { $('#sidebar').classList.remove('open'); render(button.dataset.view); }));
$('#content').addEventListener('click', event => {
  const link = event.target.closest('[data-stock]');
  if (!link) return;
  event.preventDefault();
  openStock(link.dataset.stock);
});
$('#mobileMenu').addEventListener('click', () => $('#sidebar').classList.toggle('open'));
$('#themeQuick').addEventListener('click', () => render('settings'));
$('#accountCenter').addEventListener('click', () => render('settings'));
bindLhbSeats();
bindAccount();
bindNewToken();
if (state.accountId) openNewToken(true);
loadWatchColumns();
applyTheme(state.theme);
const requestedCode = new URLSearchParams(location.search).get('stock');
if (/^[0-9]{6}$/.test(requestedCode || '')) {
  state.view = 'detail';
  openStock(requestedCode);
} else {
  const initial = new URLSearchParams(location.search).get('view');
  render(initial === 'leader' ? 'strategies' : initial !== 'detail' && Object.hasOwn(views, initial) ? initial : 'dashboard');
}
const beijingClock = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});
function updateClock() {
  const now = new Date();
  $('#topTime').textContent = beijingClock.format(now);
  $('#topTime').dateTime = now.toISOString();
}
updateClock();
window.setInterval(updateClock, 1000);
