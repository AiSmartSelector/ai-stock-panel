const StockTerminal = (() => {
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[char]));
  const numeric = value => Number.isFinite(value) ? value.toFixed(2) : '—';
  const button = (attribute, value, label) => `<button type="button" ${attribute}="${value}">${label}</button>`;
  const loadingLabel = text => `<span class="spinner" aria-hidden="true"></span>${esc(text)}`;
  const models = {
    purple: ['紫一共振', '紫二基因', '红三资金', '主力启动', '六脉神剑'],
    decision: ['擒龙趋势线', '机构活跃度', '主力趋势追踪', '暗盘主力资金', '机构活跃雷达'],
    cloudTrend: ['趋势度', '攻击线与控盘线', '主力三买'],
  };
  const periods = {day: '日K', week: '周K', month: '月K', minute: '分时'};
  const overlays = {tracking: '擒龙追踪', swing: '波段牛熊', threeLine: '三线扭转', mainTrading: '主力操盘', mainEye: '主力天眼'};
  const colors = {red: '#f12030', green: '#10ae75', yellow: '#e4d800',
    purple: '#e600d7', blue: '#469ce8', text: '#a9bcd2', background: '#181d25', grid: '#303b49'};
  let observer, disposeIndicators;

  function markup(data, origin, hasNext) {
    const q = data.quote;
    const last = data.kline.at(-1);
    const previous = data.kline.at(-2);
    const metrics = [['今开', numeric(last.open)], ['最高', numeric(last.high)],
      ['最低', numeric(last.low)], ['昨收', numeric(previous?.close)], ['最新日K', q.trade_date],
      ['成交额', last.amount > 0 ? `${numeric(last.amount / 1e4)}万` : '—']];
    return `<section class="stock-terminal" aria-label="股票行情终端">
      <header class="terminal-header">
        <div><h1>${esc(q.name)} ${esc(q.code)}</h1><div class="terminal-price ${q.change_pct >= 0 ? 'up' : 'down'}">当前价 ${numeric(q.price)} · 涨跌幅 ${q.change_pct >= 0 ? '+' : ''}${numeric(q.change_pct)}%</div></div>
        <div class="terminal-actions">
          ${button('data-nav', origin, origin === 'watchlist' ? '‹ 返回自选' : '‹ 返回列表')}
          ${hasNext ? button('data-next-stock', '', '下一只') : ''}
          <button type="button" data-action="add-detail" data-code="${esc(q.code)}">＋ 加入自选</button>
        </div>
      </header>
      <div class="terminal-toolbar">
        <div class="terminal-tabs" aria-label="行情周期">${Object.entries(periods).map(([key, label]) => button('data-period', key, label)).join('')}</div>
        <div class="terminal-actions"><span data-range></span>
          ${button('data-chart-action', 'in', '＋')}${button('data-chart-action', 'out', '－')}
          ${button('data-chart-action', 'reset', '↻')}${button('data-chart-action', 'expand', '⛶ 放大')}
        </div>
      </div>
      <div class="terminal-models" aria-label="指标模型" style="display:none">
        ${button('data-model', 'purple', '量化擒龙')}${button('data-model', 'decision', '决策擒龙')}
        ${button('data-model', 'cloudTrend', '趋势模型')}
      </div>
      <div class="quant-lock-panel" data-indicator-status style="display:none">
        <span role="status"></span>
        <a class="btn primary" data-topup href="https://newtoken.aiymt.com/wallet" target="_blank" rel="noopener noreferrer" hidden>去充值</a>
        <button type="button" class="btn" data-newtoken hidden>配置 NewToken</button>
        <button type="button" class="btn" data-retry-indicators hidden>重新检查</button>
      </div>
      <div class="terminal-concepts"><span>市场</span><b>${esc(q.industry)}</b><span class="terminal-source" data-source>${esc(data.source)}</span></div>
      <div class="terminal-overlays" aria-label="主图指标"></div>
      <div class="terminal-workspace">
        <div class="terminal-plots">
          <section class="terminal-main-chart"><div class="terminal-chart-title"><b data-main-label></b><span data-readout></span></div><canvas aria-label="行情主图"></canvas></section>
          <div class="terminal-subtabs" aria-label="副图筛选"></div>
          <div class="terminal-subcharts"></div>
        </div>
        <aside class="terminal-overview"><h2>行情概览</h2>
          <dl>${metrics.map(([label, value]) => `<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>
          <p>悬停查看数值，拖动浏览历史。点击 ＋ / － 调整显示范围。</p>
          <details><summary>相关资讯</summary>
            ${[...data.research, ...data.news, ...data.lhb].slice(0, 10).map(item =>
              `<p>${data.lhb.includes(item) ? lhbDetailButton(item, item.date + ' · ' + item.reason) : sourceLink(item, item.title)}</p>`).join('') || '<p>近期公开列表未匹配到该股</p>'}
          </details>
        </aside>
      </div>
    </section>`;
  }

  function aggregate(bars, period) {
    if (period === 'day') return bars;
    const groups = new Map();
    for (const bar of bars) {
      const date = new Date(bar.time + 'T00:00:00Z');
      date.setUTCDate(date.getUTCDate() - (date.getUTCDay() + 6) % 7);
      const key = period === 'week' ? date.toISOString().slice(0, 10) : bar.time.slice(0, 7);
      const current = groups.get(key);
      if (!current) {
        groups.set(key, {...bar});
        continue;
      }
      current.time = bar.time;
      current.close = bar.close;
      current.high = Math.max(current.high, bar.high);
      current.low = Math.min(current.low, bar.low);
      current.volume += bar.volume;
      current.amount = current.amount == null || bar.amount == null ? null : current.amount + bar.amount;
    }
    return [...groups.values()];
  }

  function mount(root, data) {
    const select = selector => root.querySelector(selector);
    const mainCanvas = select('.terminal-main-chart canvas');
    const subcharts = select('.terminal-subcharts');
    const view = {period: 'day', model: 'purple', overlay: 'tracking', sub: 'all',
      count: defaultCount(), end: data.kline.length, cursor: null};
    let minute, minutePending, indicators, indicatorsPending, balanceTimer;
    let retryAt = 0, retryUsed = false, limitMessage = '';
    const cache = new Map();
    const chartRegion = select('.terminal-plots');
    function defaultCount() { return root.clientWidth < 620 ? 40 : 80; }

    function clearIndicators() {
      clearTimeout(balanceTimer);
      indicatorsPending?.abort();
      indicatorsPending = null;
      indicators = null;
      data.cloud_indicators = [];
      cache.delete('day');
    }

    function recheckBalance() {
      if (!document.hidden && (indicators || retryAt)) loadIndicators();
    }

    document.addEventListener('visibilitychange', recheckBalance);
    disposeIndicators = () => {
      document.removeEventListener('visibilitychange', recheckBalance);
      clearIndicators();
    };

    async function loadIndicators() {
      if (indicatorsPending || view.period !== 'day') return;
      clearTimeout(balanceTimer);
      const status = select('[data-indicator-status]');
      const message = status.querySelector('[role=status]');
      const setup = status.querySelector('[data-newtoken]');
      const topup = status.querySelector('[data-topup]');
      const retry = status.querySelector('[data-retry-indicators]');
      if (retryAt > Date.now()) {
        const seconds = Math.ceil((retryAt - Date.now()) / 1000);
        retry.disabled = true;
        retry.hidden = false;
        message.textContent = limitMessage || 'NewToken 暂时限流';
        retry.textContent = seconds + (retryUsed ? ' 秒后可重试' : ' 秒后自动重试');
        balanceTimer = setTimeout(() => {
          if (view.period !== 'day' || !root.isConnected) return;
          if (Date.now() < retryAt) return loadIndicators();
          retry.disabled = false;
          retry.textContent = '重新检查';
          if (retryUsed) {
            retryAt = 0;
            message.textContent = '等待结束，可重新检查指标权限';
          } else if (!document.hidden) loadIndicators();
        }, Math.min(1000, Math.max(1, retryAt - Date.now())));
        return;
      }
      if (retryAt) retryUsed = true;
      retryAt = 0;
      retry.disabled = false;
      retry.textContent = '重新检查';
      if (!data.indicator_service) {
        message.textContent = '请更新工作台并安装本地指标包';
        return;
      }
      const controller = new AbortController();
      indicatorsPending = controller;
      topup.hidden = setup.hidden = retry.hidden = true;
      message.textContent = '正在申请 NewToken 授权并在本地计算指标…';
      try {
        const options = {signal: controller.signal};
        if (indicators) {
          const access = await api('/api/quant/indicator-access', options);
          if (access.allowed !== true) throw new Error('无法核实日 K 指标权限');
        } else {
          const result = await api('/api/stock/' + data.quote.code + '/indicators', options);
          if (!root.isConnected || controller.signal.aborted) return;
          indicators = result;
          data.kline = result.kline;
          data.cloud_indicators = result.cloud_indicators || [];
          cache.clear();
          view.end = series().bars.length;
          view.cursor = null;
          sync();
        }
        if (!controller.signal.aborted) {
          retryUsed = false;
          balanceTimer = setTimeout(recheckBalance, 60000);
        }
      } catch (error) {
        if (!root.isConnected || controller.signal.aborted) return;
        clearIndicators();
        sync();
        message.textContent = error.message;
        topup.hidden = error.status !== 402;
        setup.hidden = ![401, 403].includes(error.status);
        retry.hidden = error.status === 401;
        if (error.status === 429) {
          limitMessage = error.message.split('，')[0];
          retryAt = Date.now() + (error.retryAfter || 60) * 1000;
          loadIndicators();
        }
      } finally {
        if (indicatorsPending === controller) indicatorsPending = null;
      }
    }

    function series() {
      if (cache.has(view.period)) return cache.get(view.period);
      const bars = aggregate(data.kline, view.period);
      const value = {bars, ...(view.period === 'day' ? indicators?.charts : {})};
      cache.set(view.period, value);
      return value;
    }

    function bounds() {
      const total = view.period === 'minute' ? minute?.items.length || 0 : series().bars.length;
      const end = view.period === 'minute' ? total : Math.max(Math.min(view.count, total), Math.min(total, view.end));
      return {start: view.period === 'minute' ? 0 : Math.max(0, end - view.count), end, total};
    }

    function sync() {
      const {model, period, overlay} = view;
      const hasIndicators = period === 'day' && Boolean(indicators?.charts);
      select('[data-indicator-status]').style.display = period !== 'day' || hasIndicators ? 'none' : '';
      const panels = hasIndicators ? Object.entries(models[model]) : [];
      select('.terminal-models').style.display = hasIndicators ? '' : 'none';
      if (hasIndicators && model === 'purple') panels.unshift(['resonance', '紫紫红']);
      if (view.sub === 'resonance' && period !== 'day') view.sub = 'all';
      const {sub} = view;
      select('.terminal-overlays').innerHTML = !hasIndicators ? '' : model === 'purple'
        ? Object.entries(overlays).map(([key, label]) => button('data-overlay', key, label)).join('')
        : button('data-overlay', 'ordinary', '普通日K') + button('data-overlay', 'swing', '波段牛熊')
          + (model === 'decision' ? button('data-overlay', 'gs', '擒龙趋势线主图') : button('data-overlay', 'trend', '趋势主图'));
      if (hasIndicators && model === 'cloudTrend' && overlay === 'trend') {
        const latest = data.cloud_indicators.findLastIndex(row => row.trend_signal);
        select('.terminal-overlays').insertAdjacentHTML('beforeend', latest < 0
          ? '<button disabled>暂无皇冠信号</button>'
          : button('data-crown', latest, '♛ 最近皇冠 · ' + esc(data.cloud_indicators[latest].time)));
      }
      select('.terminal-subtabs').innerHTML = !hasIndicators ? '' :
        button('data-sub', 'all', '全部副图') + panels.map(([key, name]) => button('data-sub', key, name)).join('');
      subcharts.innerHTML = panels.map(([key, name]) =>
        `<section class="terminal-indicator" data-panel="${key}" ${sub !== 'all' && sub !== key ? 'hidden' : ''}>
          <div class="terminal-chart-title"><b>${name}</b><span data-readout></span></div><canvas aria-label="${name}"></canvas></section>`).join('');
      for (const [key, value] of [['period', period], ['model', model], ['overlay', overlay], ['sub', sub]]) {
        root.querySelectorAll(`[data-${key}]`).forEach(element => {
          const active = element.dataset[key] === value;
          element.classList.toggle('active', active);
          element.setAttribute('aria-pressed', active);
        });
      }
      select('[data-source]').textContent = period === 'minute' ? minute?.source || '腾讯公开分时行情' : data.source;
      root.querySelectorAll('[data-chart-action]:not([data-chart-action="expand"])').forEach(control => {
        control.disabled = period === 'minute';
      });
      draw();
    }

    function draw() {
      const {start, end, total} = bounds();
      if (view.period === 'minute') {
        const rows = minute?.items || [];
        select('[data-main-label]').textContent = '分时';
        select('[data-range]').textContent = rows.length ? rows[0].time.slice(0, 10) : '';
        const text = rows.length ? `${rows[view.cursor ?? rows.length - 1].time}  价格 ${numeric(rows[view.cursor ?? rows.length - 1].close)}`
          : minutePending ? '正在读取分时行情…' : '暂无公开分时行情';
        select('.terminal-main-chart [data-readout]').innerHTML = minutePending && !rows.length
          ? loadingLabel(text) : esc(text);
        if (rows.length) plot(mainCanvas, rows, view.cursor, {lines: [[rows.map(row => row.close), colors.blue]], dates: true});
        else mainCanvas.getContext('2d').clearRect(0, 0, mainCanvas.width, mainCanvas.height);
        return;
      }
      const snapshot = series();
      const rows = snapshot.bars.slice(start, end);
      const index = view.cursor ?? rows.length - 1;
      select('[data-range]').textContent = `${periods[view.period]} ${rows.length}/${total}根 · ${rows[0].time} 至 ${rows.at(-1).time}`;
      drawMain(rows, snapshot, start, end, index);
      root.querySelectorAll('[data-panel]:not([hidden])').forEach(panel => {
        const config = panel.dataset.panel === 'resonance'
          ? resonancePanel(indicators.purple.series.slice(start, end), index)
          : view.model === 'cloudTrend'
          ? cloudPanel(panel.dataset.panel,
              data.cloud_indicators.slice(start, end), index)
          : view.model === 'purple'
          ? purplePanel(Number(panel.dataset.panel), snapshot.purple.slice(start, end), rows, index)
          : decisionPanel(Number(panel.dataset.panel), snapshot.decision, start, end, index);
        showReadout(panel.querySelector('[data-readout]'), config.readout);
        plot(panel.querySelector('canvas'), rows, view.cursor, config);
      });
    }

    function drawMain(rows, snapshot, start, end, index) {
      const row = rows[index];
      const config = {candles: rows, dates: true, lines: []};
      let label = '普通K线';
      const readout = [[`${row.time} 开:${numeric(row.open)} 高:${numeric(row.high)} 低:${numeric(row.low)} 收:${numeric(row.close)}`]];
      if (view.period === 'day' && indicators && view.overlay === 'swing' && data.cloud_indicators?.length) {
        const points = data.cloud_indicators.slice(start, end);
        label = '波段牛熊';
        config.candleColors = points.map(p => p.swing ? colors.red : colors.green);
        config.badges = points.flatMap((p, i) => i && points[i - 1].swing === p.swing ? []
          : [[i, p.swing ? '牛' : '熊', p.swing ? colors.red : colors.green]]);
        readout.push(points[index].swing ? ['牛', colors.red] : ['熊', colors.green]);
      } else if (snapshot.purple && view.model === 'purple' && view.overlay === 'tracking') {
        const signal = snapshot.purple[start + index];
        label = '擒龙追踪';
        const values = snapshot.purple.slice(start, end);
        config.lines = [[values.map(p => p.attack), '#888e98'], [values.map(p => p.control), colors.yellow, 2.7],
          [values.map(p => p.attack_rising ? p.attack : null), colors.red]];
        config.candleColors = values.map(item => ({red: colors.red, yellow: colors.yellow})[item.tracking_candle]);
        const names = {108: '波', 109: '趋', 110: '超', 111: '量', 112: '启', 113: '升', 114: '波', 192: '加'};
        config.markers = values.flatMap((item, i) => (item.tracking_icons || []).map(icon => [i, icon.price, names[icon.id], '#ffad37']));
        readout.push([`主力攻击线:${numeric(signal.attack)} 主力控盘线:${numeric(signal.control)}`]);
      } else if (snapshot.purple && view.model === 'purple') {
        label = overlays[view.overlay];
        const values = snapshot.overlays[view.overlay];
        const keys = ({threeLine: ['mm', 'fl', 'fs'], mainTrading: ['attack', 'control', 'defense'], mainEye: ['up', 'down']})[view.overlay];
        config.lines = keys.map((key, i) => [values.slice(start, end).map(item => item[key]), [colors.yellow, colors.blue, colors.red][i]]);
      } else if (view.period === 'day' && indicators && view.overlay !== 'ordinary'
                 && data.cloud_indicators?.length && view.model === 'cloudTrend') {
        const rows = data.cloud_indicators.slice(start, end);
        const point = rows[index];
        label = point.trend_signal ? '♛ ' + point.trend_crown_type : point.trend_state || '趋势模型';
        config.lines = [[rows.map(item => item.trend_line), colors.yellow, 2.5],
          [rows.map(item => item.trend_control), colors.blue, 2]];
        config.badges = rows.flatMap((item, i) => item.trend_signal ? [[i, '♛', item.trend_crown_color]] : []);
        readout.push([`趋势度:${numeric(point.trend_degree)}`, colors.yellow]);
      } else if (snapshot.decision && view.overlay === 'gs') {
        label = '擒龙趋势线';
        Object.assign(config, decisionPanel(0, snapshot.decision, start, end, index));
        readout.push(...config.readout);
      }
      select('[data-main-label]').textContent = label;
      showReadout(select('.terminal-main-chart [data-readout]'), readout);
      plot(mainCanvas, rows, view.cursor, config);
    }

    root.addEventListener('click', async event => {
      const control = event.target.closest('button');
      if (!control) return;
      if (control.hasAttribute('data-retry-indicators')) {
        if (control.disabled) return;
        retryUsed = false;
        return loadIndicators();
      }
      const {period, model, overlay, sub, chartAction} = control.dataset;
      if (control.dataset.crown != null) {
        const index = Number(control.dataset.crown);
        view.end = Math.min(series().bars.length, index + Math.ceil(view.count / 2));
        view.cursor = index - bounds().start;
        draw();
        return;
      }
      if (period === view.period) return;
      view.cursor = null;
      if (period) {
        if (view.period === 'day') clearIndicators();
        view.period = period;
        if (period !== 'minute') {
          view.end = series().bars.length;
          view.count = defaultCount();
        } else if (!minute && !minutePending) {
          minutePending = api(`/api/stock/${data.quote.code}/minute`).then(result => { minute = result; })
            .catch(() => { minute = {items: []}; }).finally(() => {
              minutePending = null;
              if (root.isConnected && view.period === 'minute') sync();
            });
        }
      }
      if (model && model !== view.model) {
        view.model = model;
        view.overlay = model === 'purple' ? 'tracking' : model === 'decision' ? 'gs' : 'trend';
        view.sub = 'all';
      }
      if (overlay) view.overlay = overlay;
      if (sub != null) view.sub = sub;
      if (chartAction === 'expand') {
        root.classList.toggle('terminal-expanded');
        control.textContent = root.classList.contains('terminal-expanded') ? '⛶ 还原' : '⛶ 放大';
      }
      if (chartAction === 'reset') {
        view.count = defaultCount();
        view.end = series().bars.length;
      }
      if (chartAction === 'in' || chartAction === 'out') {
        view.count = Math.min(bounds().total, Math.max(15, view.count + (chartAction === 'in' ? -15 : 15)));
      }
      if (period || model || overlay || sub != null) sync();
      else if (chartAction) draw();
      if (period === 'day') loadIndicators();
    });

    let drag;
    chartRegion.addEventListener('pointerdown', event => {
      if (view.period !== 'minute' && event.target instanceof HTMLCanvasElement) {
        drag = {x: event.clientX, end: bounds().end};
        event.target.setPointerCapture(event.pointerId);
      }
    });
    chartRegion.addEventListener('pointermove', event => {
      if (!(event.target instanceof HTMLCanvasElement)) return;
      const {start, end, total} = bounds();
      if (end === start) return;
      const rect = event.target.getBoundingClientRect();
      const step = (rect.width - 74) / (end - start);
      if (drag) view.end = Math.max(Math.min(view.count, total), Math.min(total, drag.end + Math.round((event.clientX - drag.x) / step)));
      view.cursor = Math.max(0, Math.min(end - start - 1, Math.floor((event.clientX - rect.left - 18) / step)));
      draw();
    });
    for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) {
      chartRegion.addEventListener(event, () => { drag = null; });
    }
    chartRegion.addEventListener('pointerleave', () => { view.cursor = null; draw(); });
    root.addEventListener('keydown', event => {
      if (event.key === 'Escape' && root.classList.contains('terminal-expanded')) select('[data-chart-action="expand"]').click();
    });
    observer = new ResizeObserver(draw);
    observer.observe(chartRegion);
    sync();
    loadIndicators();
  }

  function showReadout(element, values) {
    element.replaceChildren(...values.map(([text, color]) => {
      const span = document.createElement('span');
      span.textContent = text;
      if (color) span.style.color = color;
      return span;
    }));
  }

  function resonancePanel(rows, selected) {
    const point = rows[selected];
    return {
      lines: [[rows.map(row => row.ma5), colors.yellow], [rows.map(row => row.ma20), colors.purple]],
      markers: rows.flatMap((row, i) => row.resonance ? [[i, row.close, '●', colors.red]] : []),
      readout: [[`MA5:${numeric(point.ma5)}`, colors.yellow], [`MA20:${numeric(point.ma20)}`, colors.purple],
        [`量比(10日):${numeric(point.volume_ratio)}`],
        point.resonance ? ['紫红共振', colors.red] : ['等待确认']],
    };
  }

  function cloudPanel(panel, rows, selected) {
    const point = rows[selected];
    if (panel === '0') return {lines: [[rows.map(row => row.trend_degree), colors.yellow, 2.5]],
      readout: [[`趋势度:${numeric(point.trend_degree)}`, colors.yellow], [point.trend_crown_type || point.trend_state]]};
    if (panel === '1') return {lines: [[rows.map(row => row.attack_line), colors.red, 2],
      [rows.map(row => row.control_line), colors.purple, 2]],
      readout: [[`攻击线:${numeric(point.attack_line)}`, colors.red], [`控盘线:${numeric(point.control_line)}`, colors.purple]]};
    return {layers: [colors.yellow, colors.blue, colors.purple].map((color, level) =>
      rows.map(row => [level, level + (row['buy' + (level + 1)] ? .84 : 0), color])),
      range: [0, 3], guides: [1, 2], readout: [[`一买:${point.buy1 ? '信号' : '—'}`, colors.yellow],
        [`二买:${point.buy2 ? '信号' : '—'}`, colors.blue], [`三买:${point.buy3 ? '信号' : '—'}`, colors.purple]]};
  }

  function purplePanel(index, rows, candles, selected) {
    const p = rows[selected];
    const values = key => rows.map(row => row[key]);
    const maxAbs = Math.max(1, ...values('momentum').map(Math.abs));
    const momentumColors = rows.map((row, i) => row.momentum > 0
      ? (row.momentum > (rows[i - 1]?.momentum || 0) ? colors.red : colors.yellow)
      : (row.momentum > (rows[i - 1]?.momentum || 0) ? colors.blue : '#00de39'));
    switch (index) {
      case 0: return {lines: [[values('trend'), colors.yellow, 2.5], [values('trendSignal'), colors.red, 2.5]],
        bars: rows.map(row => [0, row.trend, row.trend >= 0 ? colors.purple : '#873e90']),
        zeroColors: rows.map(row => row.trend >= 0 ? '#00eb37' : colors.red),
        readout: [[`OUT1:${numeric(p.trend)}`, colors.yellow], [`OUT2:${numeric(p.trendSignal)}`, colors.red]]};
      case 1: return {candles, filled: true, lines: [[values('bull'), colors.yellow], [values('mid'), colors.red]],
        candleColors: rows.map(row => ({strong: colors.purple, secondary: colors.red, weak: '#8b8e93'})[row.gene]),
        readout: [[`牛线:${numeric(p.bull)}`, colors.yellow], [`大盘中线:${numeric(p.mid)}`, colors.red],
          [({strong: '强势', secondary: '次强', weak: '弱势'})[p.gene] || '']]};
      case 2: return {range: [-maxAbs, maxAbs], bars: rows.map((row, i) => [0, row.momentum, momentumColors[i]]),
        readout: [[`动能:${numeric(p.momentum)}`]]};
      case 3: return {range: [0, 100], layers: [rows.map(row => [50, Math.max(50, Math.min(60, row.controlDegree)), colors.yellow]),
        rows.map(row => [60, Math.max(60, Math.min(80, row.controlDegree)), colors.red]),
        rows.map(row => [80, Math.max(80, row.controlDegree), colors.purple])],
        readout: [[`控盘度:${numeric(p.controlDegree)}`], [`低控盘:${numeric(p.controlDegree >= 50 ? p.controlDegree : 0)}`, colors.yellow],
          [`中控盘:${numeric(p.controlDegree >= 60 ? p.controlDegree : 0)}`, colors.red],
          [`高控盘:${numeric(p.controlDegree >= 80 ? p.controlDegree : 0)}`, colors.purple]]};
      default: return {range: [0, 7.6], lines: [[values('allUp'), colors.yellow, 2]],
        markers: rows.flatMap((row, i) => row.states.map((up, level) => [i, (level + 1) * 1.08, up ? '↑' : '↓', up ? colors.red : '#1ecb67'])),
        readout: [['红', colors.red], [`涨买入:${numeric(p.allUp && !rows[selected - 1]?.allUp ? 7 : 0)}`, colors.yellow]]};
    }
  }

  function decisionPanel(index, data, start, end, selected) {
    const rows = data[['gs', 'activity', 'trend', 'dark_pool', 'main_radar'][index]].slice(start, end);
    const p = rows[selected];
    const line = (key, color) => [rows.map(item => item[key]), color];
    const markers = rules => rows.flatMap((item, i) => rules.filter(([key]) => item[key])
      .map(([, field, label, color]) => [i, item[field], label, color]));
    switch (index) {
      case 0: return {candles: rows, candleColors: rows.map(row => row.trend_up ? colors.red : colors.green), lines: [line('ma10', colors.blue)],
        markers: markers([['buy', 'buy_price', '↑', colors.red], ['sell', 'sell_price', '↓', colors.green]]),
        readout: [[p.trend_up ? '多头区间' : '空头区间'], [`MA10:${numeric(p.ma10)}`, colors.blue]]};
      case 1: return {range: [0, 6.6], guides: [1.56, 3, 6], layers: [rows.map(row => [0, Math.min(row.value, 3),
        row.direction === 'up' ? '#ff626a' : '#35d07f']), rows.map(row => [3, Math.max(3, row.value), '#e16dff'])],
        markers: markers([['demon', 'value', '妖', colors.purple]]), readout: [[`活跃度:${numeric(p.value)}`]]};
      case 2: return {range: [0, 4], guides: [.5, 3.2], lines: [line('bb', colors.yellow)],
        bars: rows.map(row => [row.previous_cc, row.cc, row.bb_rising ? colors.red : colors.green]),
        markers: markers([['bottom_signal', 'bb', '底', colors.purple], ['rise_signal', 'bb', '升', colors.red],
          ['top_signal', 'bb', '顶', colors.green], ['down_signal', 'bb', '下', colors.green]]),
        readout: [[`BB:${numeric(p.bb)} CC:${numeric(p.cc)}`]]};
      case 3: return {bars: rows.map(row => [0, row.value, row.value >= 0 ? colors.red : colors.green]),
        lines: [line('three_day', '#16a9bd')], readout: [[`当日:${numeric(p.value)}亿 · 3日:${numeric(p.three_day)}亿 · 5日:${numeric(p.five_day)}亿`]]};
      default: return {lines: [line('main', '#f0a128'), line('retail', '#e34c78')], guides: [-10, 0],
        markers: markers([['sell', 'main', '顶', colors.red], ['bottom', 'main', '底', colors.yellow], ['rising', 'main', '升', colors.purple]]),
        readout: [[`主力线:${numeric(p.main)}`, '#f0a128'], [`散户线:${numeric(p.retail)}`, '#e34c78']]};
    }
  }

  function plot(canvas, rows, cursor, options) {
    const {width, height} = canvas.getBoundingClientRect();
    if (width < 90 || height < 30) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const c = canvas.getContext('2d');
    c.scale(ratio, ratio);
    const left = 18, right = width - 56, top = options.badges?.length ? 30 : 14;
    const bottom = height - (options.dates ? 28 : 8);
    const layers = options.layers || (options.bars ? [options.bars] : []);
    const values = [...(options.range || []), ...(options.guides || []),
      ...(options.candles || []).flatMap(row => [row.low, row.high]),
      ...(options.lines || []).flatMap(([line]) => line),
      ...layers.flatMap(layer => layer.flatMap(([from, to]) => [from, to])),
      ...(options.markers || []).map(marker => marker[1])].filter(Number.isFinite);
    const min = Math.min(...values), max = Math.max(...values);
    const padding = (max - min || Math.max(Math.abs(max) * 0.02, 0.1)) * .045;
    const high = max + padding, low = min - padding;
    const step = (right - left) / rows.length;
    const x = i => left + step * (i + .5);
    const y = value => top + (high - value) / (high - low) * (bottom - top);
    c.font = '12px Inter, Microsoft YaHei, sans-serif';
    c.strokeStyle = colors.grid;
    c.beginPath(); c.moveTo(right, top); c.lineTo(right, bottom); c.stroke();
    for (let i = 0; i <= 4; i++) {
      const value = max - (max - min) * i / 4;
      const yy = y(value);
      c.strokeStyle = colors.grid;
      c.beginPath(); c.moveTo(left, yy); c.lineTo(right, yy); c.stroke();
      c.fillStyle = colors.text; c.fillText(numeric(value), right + 7, yy + 4);
    }
    if (options.dates) {
      const count = Math.min(6, rows.length);
      for (let slot = 0; slot < count; slot++) {
        const index = Math.floor((rows.length - 1) * slot / Math.max(1, count - 1));
        const label = rows[index].time.includes(' ') ? rows[index].time.slice(11, 16) : rows[index].time.slice(5);
        if (slot > 0 && slot < count - 1) {
          c.strokeStyle = colors.grid; c.setLineDash([4, 4]);
          c.beginPath(); c.moveTo(x(index), top); c.lineTo(x(index), bottom); c.stroke(); c.setLineDash([]);
        }
        c.fillStyle = colors.text;
        c.fillText(label, Math.min(right - 40, Math.max(left, x(index) - 18)), height - 7);
      }
    }
    for (const value of options.guides || []) {
      c.strokeStyle = '#a58e3a'; c.setLineDash([4, 4]);
      c.beginPath(); c.moveTo(left, y(value)); c.lineTo(right, y(value)); c.stroke(); c.setLineDash([]);
    }
    for (const layer of layers) {
      layer.forEach(([from, to, color], i) => {
        if (from === to) return;
        c.fillStyle = color;
        c.fillRect(x(i) - step * .33, Math.min(y(from), y(to)), Math.max(1, step * .66), Math.abs(y(from) - y(to)));
      });
    }
    options.zeroColors?.forEach((color, i) => {
      c.fillStyle = color; c.fillRect(x(i) - step / 2, y(0) - 2, step + .4, 4);
    });
    options.candles?.forEach((row, i) => {
      const up = row.close >= row.open;
      const color = options.candleColors?.[i] || (up ? colors.red : colors.green);
      const body = Math.max(1, step * .62);
      const yy = Math.min(y(row.open), y(row.close)), size = Math.max(1, Math.abs(y(row.open) - y(row.close)));
      c.strokeStyle = color; c.lineWidth = 1;
      c.beginPath(); c.moveTo(x(i), y(row.high)); c.lineTo(x(i), y(row.low)); c.stroke();
      c.fillStyle = options.filled || !up ? color : colors.background;
      c.fillRect(x(i) - body / 2, yy, body, size); c.strokeRect(x(i) - body / 2, yy, body, size);
    });
    for (const [values, color, weight = 1.7] of options.lines || []) {
      c.strokeStyle = color; c.lineWidth = weight; c.beginPath();
      values.forEach((value, i) => {
        if (!Number.isFinite(value)) return;
        if (Number.isFinite(values[i - 1])) c.lineTo(x(i), y(value));
        else c.moveTo(x(i), y(value));
      });
      c.stroke();
    }
    c.textAlign = 'center';
    c.font = `bold ${Math.max(8, Math.min(16, step + 3))}px Microsoft YaHei, sans-serif`;
    for (const [index, value, label, color] of options.markers || []) {
      c.fillStyle = color;
      const yy = Math.max(top + 10, Math.min(bottom, y(value) - 2));
      if (label === '↑' || label === '↓') {
        const half = Math.min(7, step * .55), direction = label === '↑' ? 1 : -1;
        c.save(); c.translate(x(index), yy); c.scale(1, direction);
        c.beginPath(); c.moveTo(0, -7); c.lineTo(half, 0); c.lineTo(half * .45, 0);
        c.lineTo(half * .45, 7); c.lineTo(-half * .45, 7); c.lineTo(-half * .45, 0);
        c.lineTo(-half, 0); c.closePath(); c.fill(); c.restore();
      } else c.fillText(label, x(index), yy);
    }
    for (const [index, label, color] of options.badges || []) {
      c.save();
      c.translate(x(index), y(rows[index].high) - 6);
      c.fillStyle = color;
      if (label === '♛') {
        c.beginPath();
        c.moveTo(-8, 0); c.lineTo(-11, -14); c.lineTo(-5, -9);
        c.lineTo(0, -18); c.lineTo(5, -9); c.lineTo(11, -14); c.lineTo(8, 0);
        c.closePath(); c.fill();
        c.strokeStyle = '#ffdc83'; c.lineWidth = 1.5; c.stroke();
        c.fillStyle = '#ffdc83'; c.fillRect(-7, -4, 14, 2);
      } else {
        c.font = 'bold 16px Microsoft YaHei, sans-serif';
        c.lineWidth = 4; c.strokeStyle = colors.background;
        c.strokeText(label, 0, 0); c.fillText(label, 0, 0);
      }
      c.restore();
    }
    if (cursor != null) {
      c.strokeStyle = '#8595aa'; c.lineWidth = 1; c.setLineDash([4, 4]);
      c.beginPath(); c.moveTo(x(cursor), top); c.lineTo(x(cursor), bottom); c.stroke();
    }
  }

  function unmount() {
    disposeIndicators?.();
    disposeIndicators = null;
    observer?.disconnect();
    observer = null;
  }

  return {markup, mount, unmount};
})();
