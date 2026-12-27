const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../files/www/luci-static/resources/view/status/connections.js'), 'utf8');

function fixture(handler = async () => ({ result: [], total: 14885, truncated: true, available: true })) {
  const state = { calls: [], polls: [], rows: [], hidden: false, summary: { textContent: '' } };
  const context = vm.createContext({
    console, Math, Set, Promise,
    document: { get hidden() { return state.hidden; }, querySelector: s => s === '#conntrack-summary' ? state.summary : null },
    view: { extend: v => v }, poll: { add: (fn, interval) => state.polls.push({ fn, interval }) },
    rpc: { declare: spec => (...args) => { state.calls.push(spec.method); return spec.method === 'getConntrackList' ? handler(...args) : Promise.resolve([]); } },
    L: { bind: (fn, self) => fn.bind(self), resolveDefault: (p, fallback) => Promise.resolve(p).catch(() => fallback) },
    E: () => ({}), _: s => s, fs: { read: async () => '' }, request: {},
    cbi_update_table: (selector, rows) => { state.rows = rows; }
  });
  vm.runInContext(`String.prototype.format = function(...a) { let i=0;return this.replace(/%[sd]/g,()=>String(a[i++])); };`, context);
  state.page = vm.runInContext('(function(){' + source + '})()', context);
  state.page.updateConntrack = async entries => { state.entries = entries; };
  state.page.pollData();
  state.tick = () => state.polls[0].fn();
  return state;
}

test('poll every ten seconds, retain bounded snapshot metadata', async () => {
  const f = fixture(async () => ({ result: [{ src: '192.0.2.1' }], total: 14885, available: true, truncated: true }));
  assert.equal(f.polls[0].interval, 10);
  await f.tick();
  assert.equal(f.entries.length, 1);
  assert.match(f.summary.textContent, /14885/);
  assert.match(f.summary.textContent, /sampled/);
});

test('hidden page does not issue RPC requests', async () => {
  const f = fixture(); f.hidden = true; await f.tick(); assert.deepEqual(f.calls, []);
});

test('one in-flight request even if polling callback called repeatedly', async () => {
  let resolve;
  const f = fixture(() => new Promise(r => { resolve = r; }));
  const pending = f.tick();
  await f.tick(); await f.tick();
  assert.equal(f.calls.filter(m => m === 'getConntrackList').length, 1);
  resolve({ result: [], total: 6000, available: true }); await pending;
  assert.equal(f.page.conntrackPending, false);
});

test('failed RPC releases lock and reports unavailable instead of password error', async () => {
  const f = fixture(async () => { throw new Error('offline'); }); await f.tick(); await f.tick();
  assert.equal(f.page.conntrackPending, false);
  assert.match(f.summary.textContent, /unavailable/);
  assert.equal(f.calls.filter(m => m === 'getConntrackList').length, 2);
});

test('table update failure also releases in-flight lock', async () => {
  const f = fixture(); f.page.updateConntrack = async () => { throw new Error('render failure'); };
  await assert.rejects(f.tick(), /render failure/); assert.equal(f.page.conntrackPending, false);
});

test('unexpected oversized response cannot render more than 256 rows', async () => {
  const f = fixture(async () => ({ result: Array.from({ length: 15000 }, () => ({ src: '192.0.2.1' })), total: 15000, available: true }));
  await f.tick(); assert.equal(f.entries.length, 256);
});

test('malformed result degrades to an empty bounded snapshot', async () => {
  const f = fixture(async () => ({ result: 'invalid', total: null, available: false }));
  await f.tick(); assert.equal(f.entries.length, 0); assert.match(f.summary.textContent, /unavailable/);
});

test('null response does not keep the poll lock held', async () => {
  const f = fixture(async () => null); await f.tick();
  assert.equal(f.entries.length, 0); assert.equal(f.page.conntrackPending, false);
});

test('stats called only once per poll, not once per graph', async () => {
  const f = fixture(); await f.tick(); assert.equal(f.calls.filter(m => m === 'getRealtimeStats').length, 1);
});
