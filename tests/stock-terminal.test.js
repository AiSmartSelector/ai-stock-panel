const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

// Exercise the terminal lifecycle without a canvas renderer or a live account.
test('daily charts relock, retry after recharge, and ignore late responses', async () => {
  const nodes = new Map();
  const events = {};
  const select = selector => {
    if (!nodes.has(selector)) nodes.set(selector, {
      style: {}, isConnected: true, querySelector: select, querySelectorAll: () => [],
      insertAdjacentHTML(_, value) { this.innerHTML += value; },
      getBoundingClientRect: () => ({width: 0, height: 0}), replaceChildren() {},
      addEventListener(name, fn) { events[name] = fn; },
      removeEventListener(name) { delete events[name]; },
    });
    return nodes.get(selector);
  };
  const document = select('document');
  document.createElement = () => ({style: {}});
  let timer, denied = false, delayed = false, resolveLate;
  const calls = [];
  const kline = [{time: '2026-12-18', open: 2, close: 3, high: 4, low: 1}];
  const result = {charts: {purple: [{}]}, purple: {series: [{}]}, cloud_indicators: [{
    swing: true, trend_signal: true, trend_crown_type: '上升趋势', time:'2026-12-18'
  }], kline};
  let now = 10000, limited = false;
  const context = {
    document, AbortController, Date: class extends Date { static now() { return now; } },
    ResizeObserver: class { observe() {} disconnect() {} },
    setTimeout(fn) { timer = fn; }, clearTimeout() { timer = undefined; },
    async api(path) {
      calls.push(path);
      if (limited) throw Object.assign(new Error('限流'), {status: 429, retryAfter: 2});
      if (delayed) return new Promise(resolve => { resolveLate = resolve; });
      if (denied) throw Object.assign(new Error('余额不足'), {status: 402});
      return path.endsWith('/indicator-access') ? {allowed: true} : result;
    },
  };
  const source = fs.readFileSync(require.resolve('../static/stock-terminal.js'), 'utf8');
  const terminal = vm.runInNewContext(source + '\nStockTerminal', context);
  const click = (period) => events.click({target: {closest: () => ({
    dataset: {period}, hasAttribute: name => !period && name === 'data-retry-indicators',
  })}});
  const flush = () => new Promise(resolve => setImmediate(resolve));
  const panels = select('.terminal-subcharts');
  const topup = select('[data-topup]');
  terminal.mount(select('root'), {indicator_service: true, quote: {code: '600519'}, kline});
  await flush();
  assert.match(panels.innerHTML, /紫紫红/);
  await click('day');
  assert.equal(calls.length, 1);
  assert.match(select('.terminal-overlays').innerHTML, /波段牛熊/);
  await events.click({target: {closest: () => ({dataset: {overlay: 'swing'}, hasAttribute: () => false})}});
  assert.equal(select('[data-main-label]').textContent, '波段牛熊');
  const change = dataset => events.click({target:{closest:() => ({dataset, hasAttribute:() => false})}});
  await change({model:'cloudTrend'});
  assert.match(panels.innerHTML, /主力三买/);
  assert.match(select('.terminal-overlays').innerHTML, /最近皇冠 · 2026-12-18/);
  await change({crown:'0'});
  assert.equal(select('[data-main-label]').textContent, '♛ 上升趋势');
  await change({model:'purple'});
  denied = true;
  timer();
  await flush();
  assert.equal(calls.at(-1), '/api/quant/indicator-access');
  assert.equal(panels.innerHTML, '');
  assert.equal(topup.hidden, false);
  assert.equal(select('[data-main-label]').textContent, '普通K线');
  assert.equal(select('[data-retry-indicators]').hidden, false);
  denied = false;
  await click();
  await flush();
  assert.equal(topup.hidden, true);
  assert.match(panels.innerHTML, /紫紫红/);
  await click('week');
  assert.equal(panels.innerHTML, '');
  delayed = true;
  await click('day');
  await click('week');
  delayed = false;
  denied = true;
  await click('day');
  resolveLate(result);
  await flush();
  assert.equal(panels.innerHTML, '');
  assert.equal(topup.hidden, false);
  denied = false;
  await click();
  await flush();
  denied = true;
  events.visibilitychange();
  await flush();
  assert.equal(panels.innerHTML, '');
  assert.equal(topup.hidden, false);
  const retry = select('[data-retry-indicators]');
  denied = false;
  limited = true;
  await click();
  const count = calls.length;
  assert.equal(retry.disabled, true);
  await click();
  assert.equal(calls.length, count);
  now += 1000;
  timer();
  assert.match(retry.textContent, /1 秒后自动重试/);
  now += 1000;
  timer();
  await flush();
  assert.equal(calls.length, count + 1);
  now += 2000;
  timer();
  await flush();
  assert.equal(calls.length, count + 1);
  assert.equal(retry.disabled, false);
  limited = false;
  await click();
  assert.match(panels.innerHTML, /紫紫红/);
  terminal.unmount();
  assert.equal(timer, undefined);
  assert.equal(events.visibilitychange, undefined);
});
