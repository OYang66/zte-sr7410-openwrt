'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
class Element {
  constructor(tag, attrs = {}, children = []) {
    this.tagName = tag; this.attrs = attrs; this.id = attrs.id || ''; this.style = {};
    this.disabled = false; this.checked = false; this.isConnected = true;
    this.value = attrs.value || '';
    this.children = [children].flat(Infinity).filter(v => v != null);
  }
  addEventListener() {}
  replaceChildren(...children) { this.children = children; }
  get textContent() { return this.children.map(c => c instanceof Element ? c.textContent : String(c)).join(''); }
  set textContent(value) { this.children = [value]; }
  find(id) { return this.id === id ? this : this.children.filter(c => c instanceof Element).map(c => c.find(id)).find(Boolean); }
  click() { if (!this.disabled && this.attrs.click) return this.attrs.click(); }
}
function deferred() { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; }
async function flush() { for (let i = 0; i < 40; i++) await Promise.resolve(); }
class Clock {
  constructor() { this.now = 0; this.next = 1; this.timers = new Map(); }
  set(fn, ms) { const id = this.next++; this.timers.set(id, { fn, at: this.now + ms }); return id; }
  clear(id) { this.timers.delete(id); }
  async tick(ms) {
    const end = this.now + ms;
    for (;;) {
      const item = [...this.timers].filter(([,t]) => t.at <= end).sort((a,b) => a[1].at-b[1].at)[0];
      if (!item) break;
      const [id,t] = item; this.now = t.at; this.timers.delete(id); t.fn(); await flush();
    }
    this.now = end; await flush();
  }
}
const source = fs.readFileSync(path.join(__dirname, '../files/www/luci-static/resources/view/services/sr7410-usb-share.js'), 'utf8');
const device = { device: '/dev/sda1', fstype: 'unknown', mountpoint: '', mount_count: 0, size_sectors: '2048' };
const baseline = { ok: true, devices: [device], busy: false, job: {}, lan_ip: '192.0.2.1' };
function setup(initial = baseline, action = () => Promise.resolve({ ok: true, pending: true, task_id: 'one' }), status = () => Promise.resolve(initial), service = () => Promise.resolve({ok:true})) {
  const notices = [], calls = [], clock = new Clock(), handlers = {};
  const context = vm.createContext({
    view: { extend: v => v }, E: (tag,attrs,children) => new Element(tag,attrs,children), _: v => v,
    rpc: { declare: ({method}) => (...args) => { calls.push({method,args}); return method === 'usb_action' || method === 'usb_extroot' ? action(...args) : method === 'usb_status' ? status() : service(...args); } },
    ui: { addNotification: (_,message,level) => notices.push({text:message.textContent,level}) },
    setTimeout: (fn,ms) => clock.set(fn,ms), clearTimeout: id => clock.clear(id),
    window: { addEventListener: (name,fn) => { handlers[name] = fn; } },
    location: { reload: () => { throw Error('USB view must not reload the page'); } }
  });
  const view = vm.runInContext('(function(){' + source + '\n})()',context);
  const page = view.render(initial);
  return { view, page, clock, notices, calls, handlers, get button() { return page.find('usb-action-0'); }, get state() {return page.find('usb-job-state');} };
}

test('unknown filesystem remains visible and mountable after explicit request', () => {
  const h = setup(); assert.match(h.page.textContent,/sda1/); assert.equal(h.button.disabled,false);
});
test('failed initial status is unknown, not a no-device conclusion', () => {
  const h = setup({ok:false,error:'offline'}); assert.match(h.page.textContent,/设备状态未知/); assert.match(h.state.textContent,/offline/);
});
test('missing explicit status success remains unknown', () => {
  const h=setup({devices:[]});assert.match(h.page.textContent,/设备状态未知/);
});
test('whole disks containing partitions cannot be mounted', () => {
  const h = setup({...baseline, devices:[{...device,has_partitions:true}]}); assert.equal(h.button.disabled,true);
});
test('backend ok=false displays its error without success or reload', async () => {
  const h = setup(baseline,()=>Promise.resolve({ok:false,error:'mount failed'})); await h.button.click();
  assert.equal(h.notices[0].level,'error'); assert.match(h.notices[0].text,/mount failed/);
});
test('accepted request is not declared successful while running', async () => {
  const h = setup(baseline,undefined,()=>Promise.resolve({...baseline,busy:true,job:{task_id:'one',phase:'pending',running:true,ok:false}}));
  await h.button.click(); assert.equal(h.button.disabled,true); assert.equal(h.notices.length,0);
});
test('completed matching task is confirmed by status, not acceptance alone', async () => {
  const h = setup(baseline,undefined,()=>Promise.resolve({...baseline,job:{task_id:'one',phase:'done',running:false,ok:true}}));
  await h.button.click(); assert.equal(h.notices[0].level,'info'); assert.equal(h.button.disabled,false);
});
test('failed completed task is reported without success', async () => {
  const h = setup(baseline,undefined,()=>Promise.resolve({...baseline,job:{task_id:'one',phase:'failed',running:false,ok:false,error:'postcondition failed'}}));
  await h.button.click(); assert.equal(h.notices[0].level,'error'); assert.match(h.notices[0].text,/postcondition failed/);
});
test('duplicate pending actions are suppressed', async () => {
  const d=deferred(),h=setup(baseline,()=>d.promise); const first=h.button.click();h.button.click();await flush();
  assert.equal(h.calls.filter(c=>c.method==='usb_action').length,1);d.resolve({ok:false,error:'failed'});await first;
});
test('request timeout keeps in-flight action blocked until real settlement and status refresh', async () => {
  const d=deferred(),h=setup(baseline,()=>d.promise);h.button.click();await flush();await h.clock.tick(8000);
  assert.equal(h.button.disabled,true);assert.equal(h.notices[0].level,'error');
  h.button.click();assert.equal(h.calls.filter(c=>c.method==='usb_action').length,1);
  d.resolve({ok:true,pending:true,task_id:'one'});await flush();await h.page.find('usb-refresh').click();assert.equal(h.button.disabled,false);
});
test('timed-out running backend task remains locked', async () => {
  const h=setup({...baseline,busy:true,job:{phase:'timed_out',running:true,error:'deadline'}});assert.equal(h.button.disabled,true);
  assert.match(h.state.textContent,/deadline/);await h.clock.tick(3000);assert.equal(h.button.disabled,true);
});
test('old pre-action status cannot discard the new task identifier', async () => {
  const old=deferred();let count=0;
  const h=setup(baseline,undefined,()=>++count===1?old.promise:Promise.resolve({...baseline,job:{task_id:'one',phase:'done',running:false,ok:true}}));
  h.page.find('usb-refresh').click();await flush();const pending=h.button.click();await flush();
  old.resolve(baseline);await pending;await flush();
  assert.ok(h.notices.some(n=>n.level==='info'));assert.ok(!h.notices.some(n=>/标识不一致/.test(n.text)));
});
test('shared unresolved status prevents overlapping network requests', async () => {
  const d=deferred(),h=setup(baseline,undefined,()=>d.promise);h.page.find('usb-refresh').click();h.page.find('usb-refresh').click();await flush();
  assert.equal(h.calls.filter(c=>c.method==='usb_status').length,1);d.resolve(baseline);await flush();
});
test('page exit clears pending polling', async () => {
  const h=setup({...baseline,busy:true,job:{phase:'pending',running:true}});h.handlers.pagehide();await h.clock.tick(4000);assert.equal(h.calls.length,0);
});
test('disconnected view does not continue polling', async () => {
  const h=setup({...baseline,busy:true,job:{phase:'pending',running:true}});h.page.isConnected=false;await h.clock.tick(2000);assert.equal(h.calls.length,0);
});
test('partial or old action response is not a success', async () => {
  const h=setup(baseline,()=>Promise.resolve({ok:true}));await h.button.click();assert.equal(h.notices[0].level,'error');
});
test('Samba failure propagates and does not reload or claim success', async () => {
  const h=setup(baseline,undefined,undefined,()=>Promise.resolve({ok:false,error:'samba failed'}));await h.page.find('usb-samba-submit').click();
  assert.equal(h.notices[0].level,'error');assert.match(h.notices[0].text,/samba failed/);
});
test('FTP success requires a checked backend result', async () => {
  const h=setup();await h.page.find('usb-ftp-submit').click();assert.equal(h.notices[0].level,'info');
});
test('status failure disables storage and sharing controls', async () => {
  const h=setup(baseline,undefined,()=>Promise.reject(new Error('offline')));
  await h.page.find('usb-refresh').click();
  assert.equal(h.button.disabled,true);
  assert.equal(h.page.find('usb-samba-submit').disabled,true);
  assert.equal(h.page.find('usb-ftp-submit').disabled,true);
  assert.match(h.state.textContent,/offline/);
});
test('sharing address follows LAN metadata, not the old fixed IP', () => {
  const h=setup();assert.match(h.page.textContent,/192\.0\.2\.1/);assert.doesNotMatch(h.page.textContent,/192\.168\.5\.1/);
});
test('status refresh updates LAN sharing address and running toggles after recovery', async () => {
  const h=setup({ok:false,error:'offline'},undefined,()=>Promise.resolve({...baseline,lan_ip:'10.0.0.1',samba_running:true,ftp_running:true}));
  assert.match(h.page.find('usb-samba-title').textContent,/当前 LAN 地址/);
  await h.page.find('usb-refresh').click();
  assert.match(h.page.find('usb-samba-title').textContent,/\\\\10\.0\.0\.1/);
  assert.match(h.page.find('usb-ftp-title').textContent,/ftp:\/\/10\.0\.0\.1/);
});
test('USB extroot supports both split-disk and dedicated-partition modes with confirmation and disable', async () => {
  const whole = { device: '/dev/sda', fstype: 'unknown', mountpoint: '', mount_count: 0, size_sectors: '67108864', has_partitions: true, is_partition: false };
  const part2 = { device: '/dev/sda2', fstype: 'ext4', mountpoint: '', mount_count: 0, size_sectors: '16777216', has_partitions: false, is_partition: true };
  const initExt = {
    ok: true,
    devices: [whole, part2],
    busy: false,
    job: {},
    extroot: { active: false, configured: false, pending_reboot: false, overlay_source: '/dev/mtdblock7', tools_ready: true }
  };
  const h = setup(
    initExt,
    undefined,
    () => Promise.resolve({ ...initExt, job: { task_id: 'one', phase: 'done', running: false, ok: true } })
  );
  // Cannot submit without confirmation checkbox
  await h.page.find('usb-extroot-apply').click();
  assert.equal(h.notices[0].level, 'error');
  assert.equal(h.calls.filter(c => c.method === 'usb_extroot').length, 0);

  // Mode 1: split disk with custom GiB size
  h.page.find('usb-extroot-confirm').checked = true;
  h.page.find('usb-extroot-size').value = '12';
  await h.page.find('usb-extroot-apply').click();
  const splitCall = h.calls.find(c => c.method === 'usb_extroot');
  assert.deepEqual(splitCall.args, ['split', '/dev/sda', '12']);

  // Mode 2: partition mode switches target selector and invokes part mode
  await h.page.find('usb-extroot-mode-part').click();
  h.page.find('usb-extroot-confirm').checked = true;
  await h.page.find('usb-extroot-apply').click();
  const extCalls = h.calls.filter(c => c.method === 'usb_extroot');
  assert.deepEqual(extCalls[1].args, ['part', '/dev/sda2', '']);

  // Disable mode works when configured/active
  const activeExt = {
    ok: true,
    devices: [whole, part2],
    busy: false,
    job: {},
    extroot: { active: true, configured: true, pending_reboot: false, overlay_source: '/dev/sda1', tools_ready: true }
  };
  const hActive = setup(
    activeExt,
    undefined,
    () => Promise.resolve({ ...activeExt, job: { task_id: 'one', phase: 'done', running: false, ok: true } })
  );
  await hActive.page.find('usb-extroot-disable').click();
  assert.deepEqual(hActive.calls.find(c => c.method === 'usb_extroot').args, ['disable', '-', '']);
});
