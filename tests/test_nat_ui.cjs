'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Element {
  constructor(tag, attrs = {}, children = []) {
    this.tagName = tag;
    this.attrs = attrs;
    Object.assign(this, attrs);
    this.style = {};
    this.disabled = false;
    this.checked = false;
    this.children = [children].flat(Infinity).filter(v => v != null);
  }
  addEventListener() {}
  replaceChildren(...children) { this.children = children; }
  get textContent() { return this.children.map(c => c instanceof Element ? c.textContent : String(c)).join(''); }
  find(id) { return this.id === id ? this : this.children.filter(c => c instanceof Element).map(c => c.find(id)).find(Boolean); }
}
const source = fs.readFileSync(path.join(__dirname, '../files/www/luci-static/resources/view/network/sr7410-nat-iptv.js'), 'utf8');
const standard = { fullcone: false, nat_phase: 'standard', nat_core_active: true, fullcone_mod: true, flow_active: true, flow_hw_active: true };
function setup(initial = standard, save = () => Promise.resolve({ ok: true }), status = () => Promise.resolve(initial)) {
  const notices = [], calls = [];
  const context = vm.createContext({
    view: { extend: v => v },
    rpc: { declare: ({ method }) => (...args) => { calls.push({ method, args }); return method === 'set_nat' ? save(...args) : status(); } },
    ui: { addNotification: (_, message, level) => notices.push({ text: message.textContent, level }) },
    E: (tag, attrs, children) => new Element(tag, attrs, children), _: s => s,
    setTimeout: () => { throw Error('NAT must not force a page reload'); },
    location: { reload: () => { throw Error('NAT must not force a page reload'); } }
  });
  const view = vm.runInContext(`(function(){${source}\n})()`, context);
  const page = view.render(initial);
  return { page, notices, calls, button: page.find('sr-nat-submit'), state: page.find('sr-nat-status') };
}

test('Loaded module alone is not shown as NAT1 ready', () => {
  const h = setup();
  assert.match(h.state.textContent, /标准 NAT 规则已运行/);
  assert.match(h.state.textContent, /不等于 NAT1 验证成功/);
  assert.doesNotMatch(h.state.textContent, /NAT1 就绪/);
});

test('Configured Fullcone with failed rules is displayed as fallback with its error', () => {
  const h = setup({ ...standard, fullcone: true, nat_phase: 'fallback', nat_error: 'module failed' });
  assert.match(h.state.textContent, /已回退标准 NAT/);
  assert.match(h.state.textContent, /module failed/);
});

test('Missing runtime status is unknown, not standard success', () => {
  assert.match(setup({}).state.textContent, /未取得 NAT 运行状态/);
});

test('Successful save reports success and refreshes actual state', async () => {
  const h = setup();
  await h.button.click();
  assert.equal(h.notices[0].level, 'info');
  assert.deepEqual(h.calls.map(c => c.method), ['set_nat', 'nat_iptv_status']);
  assert.equal(h.button.disabled, false);
});

test('Backend ok=false reports the backend error, not success', async () => {
  const h = setup(standard, () => Promise.resolve({ ok: false, nat_error: 'nft check failed' }));
  await h.button.click();
  assert.equal(h.notices.length, 1);
  assert.equal(h.notices[0].level, 'error');
  assert.match(h.notices[0].text, /nft check failed/);
  assert.equal(h.button.disabled, false);
});

test('RPC rejection restores the button and permits retry', async () => {
  let n = 0;
  const h = setup(standard, () => ++n === 1 ? Promise.reject(Error('RPC offline')) : Promise.resolve({ ok: true }));
  await h.button.click();
  assert.equal(h.notices[0].level, 'error');
  await h.button.click();
  assert.equal(h.notices[1].level, 'info');
});

test('Duplicate pending save is blocked', async () => {
  let resolve;
  const h = setup(standard, () => new Promise(yes => { resolve = yes; }));
  const pending = h.button.click();
  h.button.click();
  assert.equal(h.calls.length, 1);
  assert.equal(h.button.disabled, true);
  resolve({ ok: true });
  await pending;
  assert.equal(h.button.disabled, false);
});

test('Failed status refresh removes stale runtime success', async () => {
  const h = setup(standard, () => Promise.resolve({ ok: true }), () => Promise.reject(Error('read failed')));
  await h.button.click();
  assert.match(h.state.textContent, /未取得 NAT 运行状态/);
  assert.match(h.state.textContent, /read failed/);
  assert.equal(h.button.disabled, false);
});

test('Missing or nonboolean save success is not accepted', async () => {
  for (const result of [null, {}, { ok: 1 }]) {
    const h = setup(standard, () => Promise.resolve(result));
    await h.button.click();
    assert.equal(h.notices[0].level, 'error');
  }
});
