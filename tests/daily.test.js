const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync(require.resolve('../static/app.js'), 'utf8');
const section = (from, to) => source.slice(source.indexOf(from), source.indexOf(to));

for (const kind of ['morning', 'review']) {
  test(kind + ' prompts for setup, only bills on click and ignores late results', async () => {
    const calls = [];
    let model = '', finish;
    const nodes = {};
    const select = s => nodes[s] ||= {replaceChildren() { this.innerHTML = ''; }};
    const panel = {isConnected: true, dataset: {daily: kind}, querySelector: select};
    const actions = select('[data-daily-actions]');
    const button = {};
    actions.querySelector = selector => selector === 'button' || actions.innerHTML.includes('ai-daily') ? button : null;
    const state = {accountId: ''};
    const context = {
      state, document: {querySelector: select}, morningFacts: async () => '', reviewFacts: async () => '',
      async fetch(url, options) {
        calls.push({url, options});
        const data = options.method === 'POST' ? await new Promise(r => { finish = r; }) : {model};
        return {ok: true, headers: {get: () => 'application/json'}, json: async () => data};
      },
    };
    const bind = vm.runInNewContext(section('const $ =', 'function toast(') +
      section('function pageHead(', 'function stat(') +
      section('function dailyPage(', 'async function morningFacts(') + '\nbindDaily', context);
    await bind(panel);
    assert.match(actions.innerHTML, /登录/);
    assert.equal(calls.length, 0);
    state.accountId = '7';
    await bind(panel);
    assert.match(actions.innerHTML, /配置 NewToken/);
    model = 'test-model';
    await bind(panel);
    assert.equal(calls.some(c => c.options.method === 'POST'), false);
    const pending = button.onclick();
    assert.equal(button.disabled, true);
    const {url, options} = calls.at(-1);
    assert.equal(url, '/api/daily-content/' + kind);
    assert.equal(options.headers['X-Panel-Account'], '7');
    assert.equal(options.headers['X-Panel-Request'], '1');
    const result = {model, report: {title: '标题', summary: '<img>', sections: [{heading: '栏目', text: '正文'}]}};
    finish(result);
    await pending;
    const output = select('[data-report]');
    assert.match(output.innerHTML, /正文/);
    assert.match(output.innerHTML, /&lt;img&gt;/);
    const late = button.onclick();
    state.accountId = '8';
    output.innerHTML = '';
    finish(result);
    await late;
    assert.equal(output.innerHTML, '');
  });
}
