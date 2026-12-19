'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
class Element {
  constructor(tag, attrs = {}, children = []) {
    this.tagName = tag; Object.assign(this, attrs); this.children = [children].flat(Infinity).filter(v => v != null);
    this.checked = false; this.disabled = attrs.disabled != null; this.value = attrs.value || '';
  }
  replaceChildren(...children) { this.children = children; }
  get selectedOptions() { return this.children.filter(v => v.value === this.value); }
  get textContent() { return this.children.map(c => c instanceof Element ? c.textContent : String(c)).join(''); }
  find(id) { return this.id === id ? this : this.children.filter(c => c instanceof Element).map(c => c.find(id)).find(Boolean); }
}
const source = fs.readFileSync(path.join(__dirname, '../files/www/luci-static/resources/view/system/sr7410-cpu.js'), 'utf8');
const safe = { supported_khz: [1000000, 1100000, 1200000, 1300000, 1400000], current_khz: 1000000, max_khz: 1000000, requested_khz: 1000000, guard_ready: true, phase: 'safe', reason: 'default' };
function setup(initial = safe, save = () => Promise.resolve({ ok: true }), read = () => Promise.resolve(initial)) {
  const notices = [], calls = [];
  const context = vm.createContext({ E: (t, a, c) => new Element(t, a, c), _: s => s,
    view: { extend: v => v }, ui: { addNotification: (_, el, level) => notices.push({ text: el.textContent, level }) },
    rpc: { declare: ({ method }) => (...args) => { calls.push({ method, args }); return method === 'set' ? save(...args) : read(); } }
  });
  const view = vm.runInContext(`(function(){${source}\n})()`, context);
  const page = view.render(initial);
  return { view, page, notices, calls, button: page.find('sr-cpu-apply'), select: page.find('sr-cpu-frequency'), confirm: page.find('sr-cpu-confirm'), status: page.find('sr-cpu-status') };
}
test('All five frequency choices are present', () => {
  const h = setup();
  assert.deepEqual(Array.from(h.select.children, c => c.value), ['1000000', '1100000', '1200000', '1300000', '1400000']);
  assert.match(h.status.textContent, /1.0 GHz 安全设置/);
});
test('Unsupported kernel choices are disabled and explained', () => {
  const h = setup({ ...safe, supported_khz: [1000000] });
  assert.equal(h.select.children.filter(c => c.disabled).length, 4);
  assert.match(h.select.children[1].textContent, /内核不支持/);
});
test('Offline watchdog blocks all high clocks but not recovery', () => {
  const h = setup({ ...safe, guard_ready: false, guard_error: 'watchdog_unavailable' });
  assert.equal(h.select.children.filter(c => c.disabled).length, 4);
  assert.equal(h.select.children[0].disabled, false);
  assert.match(h.status.textContent, /禁止超频/);
});
test('Unknown status never displays successful protection', () => {
  const h = setup({});
  assert.match(h.status.textContent, /运行状态未确认/);
  assert.doesNotMatch(h.status.textContent, /检查通过/);
  assert.equal(h.select.children.filter(c => c.disabled).length, 4);
});
test('Crash rollback is visible and selected safe', () => {
  const h = setup({ ...safe, reason: 'unclean_restart' });
  assert.match(h.status.textContent, /已取消超频并回退/);
  assert.equal(h.select.value, '1000000');
});
test('Active frequency is not claimed to be stability certification', () => {
  assert.match(setup({ ...safe, phase: 'active', requested_khz: 1400000, max_khz: 1400000 }).status.textContent, /不代表稳定性认证/);
});
test('Risk confirmation is required before high clock RPC', async () => {
  const h = setup(); h.select.value = '1100000';
  await h.button.click();
  assert.equal(h.calls.length, 0); assert.equal(h.notices[0].level, 'error');
});
test('Confirmed selection sends exact frequency and refreshes', async () => {
  const h = setup(); h.select.value = '1200000'; h.confirm.checked = true;
  await h.button.click();
  assert.deepEqual(h.calls[0], { method: 'set', args: [1200000, true] });
  assert.deepEqual(h.calls.map(c => c.method), ['set', 'status']);
  assert.equal(h.confirm.checked, false); assert.equal(h.button.disabled, false);
});
test('Recovery needs no risk confirmation', async () => {
  const h = setup(); await h.button.click();
  assert.deepEqual(h.calls[0].args, [1000000, false]);
  assert.match(h.notices[0].text, /已恢复 1.0 GHz/);
});
test('Rejected or malformed backend replies never show success', async () => {
  for (const result of [null, {}, { ok: 1 }, { ok: false, error: 'restore_failed' }]) {
    const h = setup(safe, () => Promise.resolve(result)); await h.button.click();
    assert.equal(h.notices[0].level, 'error'); assert.equal(h.button.disabled, false);
  }
});
test('Duplicate requests are blocked while a request is pending', async () => {
  let done; const h = setup(safe, () => new Promise(resolve => { done = resolve; }));
  const first = h.button.click(); await h.button.click();
  assert.equal(h.calls.length, 1); assert.equal(h.select.disabled, true);
  done({ ok: true }); await first; assert.equal(h.select.disabled, false);
});
test('Lost response refreshes runtime without asserting success', async () => {
  const h = setup(safe, () => Promise.reject(Error('RPC disconnected'))); await h.button.click();
  assert.equal(h.notices[0].level, 'error'); assert.deepEqual(h.calls.map(c => c.method), ['set', 'status']);
});
test('Refresh failure removes stale safe status', async () => {
  const h = setup(safe, undefined, () => Promise.reject(Error('offline'))); await h.page.find('sr-cpu-refresh').click();
  assert.match(h.status.textContent, /运行状态未确认/); assert.doesNotMatch(h.status.textContent, /检查通过/);
});
test('Readonly ACL cannot set frequency and menu targets the real view', () => {
  const root = path.join(__dirname, '../files/usr/share');
  const acl = JSON.parse(fs.readFileSync(path.join(root, 'rpcd/acl.d/luci-app-sr7410-cpu.json')));
  assert.deepEqual(acl['luci-app-sr7410-cpu'].read.ubus['luci.sr7410-cpu'], ['status']);
  assert.deepEqual(acl['luci-app-sr7410-cpu'].write.ubus['luci.sr7410-cpu'], ['set']);
  const menu = JSON.parse(fs.readFileSync(path.join(root, 'luci/menu.d/luci-app-sr7410-cpu.json')));
  assert.equal(menu['admin/system/sr7410-cpu'].action.path, 'system/sr7410-cpu');
});
