'use strict';

// Run with: node tests/test_ui_optimization.cjs
// No packages, router, network access, project scripts, or source rewriting.
const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const VIEWS = {
	hardware: 'files/www/luci-static/resources/view/status/include/15_sr7410_hw.js',
	wifi: 'files/www/luci-static/resources/view/network/wifi-advanced.js',
	speed: 'files/www/luci-static/resources/view/network/sr7410-speedtest.js',
	mesh: 'files/www/luci-static/resources/view/network/zte-mesh.js'
};
const EXTRA = 'luci.sr7410-extra';
const TASK_A = '00000000-0000-4000-8000-000000000001';
const TASK_B = '00000000-0000-4000-8000-000000000002';

function deferred() {
	let resolve, reject;
	const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
	return { promise, resolve, reject };
}

async function flush() {
	// Flush the RPC, UI then/catch/finally chains without waiting for fake timers.
	for (let i = 0; i < 24; i++) await Promise.resolve();
}

class Clock {
	constructor() { this.now = 1000000; this.next = 1; this.timers = new Map(); }
	set(fn, delay = 0, interval = 0) {
		const id = this.next++;
		this.timers.set(id, { fn, at: this.now + Math.max(0, Number(delay) || 0), interval });
		return id;
	}
	clear(id) { this.timers.delete(id); }
	async tick(ms) {
		const end = this.now + ms;
		let iterations = 0;
		for (;;) {
			const due = [...this.timers.entries()]
				.filter(([, timer]) => timer.at <= end)
				.sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
			if (!due) break;
			assert.ok(++iterations < 10000, 'fake timer runaway');
			const [id, timer] = due;
			this.now = timer.at;
			this.timers.delete(id);
			if (timer.interval) {
				timer.at += timer.interval;
				this.timers.set(id, timer);
			}
			timer.fn();
			await flush();
		}
		this.now = end;
		await flush();
	}
}

class Element {
	constructor(tag, attrs = {}, children = []) {
		this.tagName = tag;
		this.attributes = attrs;
		this.children = [];
		this.listeners = new Map();
		this.style = {};
		this.disabled = false;
		this.checked = false;
		this.isConnected = false;
		this.value = attrs.value == null ? '' : String(attrs.value);
		this.id = attrs.id || '';
		this.className = attrs.class || '';
		if (typeof attrs.click === 'function') this.addEventListener('click', attrs.click);
		for (const [key, value] of Object.entries(attrs)) {
			if (key !== 'click' && key !== 'style' && key !== 'class') this[key] = value;
		}
		this.append(children);
	}
	append(children) {
		if (Array.isArray(children)) { children.forEach(child => this.append(child)); return; }
		if (children == null) return;
		if (children instanceof Element) {
			children.parentNode = this;
			children.connect(this.isConnected);
		}
		this.children.push(children);
	}
	appendChild(child) { this.append(child); return child; }
	connect(connected) {
		this.isConnected = connected;
		for (const child of this.children) if (child instanceof Element) child.connect(connected);
	}
	get textContent() {
		return this.children.map(child => child instanceof Element ? child.textContent : String(child)).join('');
	}
	set textContent(value) { this.replace(value); }
	set innerText(value) { this.textContent = value; }
	get innerText() { return this.textContent; }
	replace(children) {
		for (const child of this.children) if (child instanceof Element) child.connect(false);
		this.children = [];
		this.append(children);
	}
	addEventListener(type, fn, options = {}) {
		const list = this.listeners.get(type) || [];
		list.push({ fn, once: !!options.once });
		this.listeners.set(type, list);
	}
	removeEventListener(type, fn) {
		this.listeners.set(type, (this.listeners.get(type) || []).filter(item => item.fn !== fn));
	}
	dispatch(type) {
		const event = { type, target: this, currentTarget: this, preventDefault() {}, stopPropagation() {} };
		return (this.listeners.get(type) || []).slice().map(item => {
			if (item.once) this.removeEventListener(type, item.fn);
			return item.fn.call(this, event);
		});
	}
	click() { if (!this.disabled) return this.dispatch('click'); }
	querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
	querySelectorAll(selector) {
		const matches = element => selector[0] === '#'
			? element.id === selector.slice(1)
			: selector[0] === '.'
				? element.className.split(/\s+/).includes(selector.slice(1))
				: element.tagName === selector;
		const result = [];
		for (const child of this.children) {
			if (!(child instanceof Element)) continue;
			if (matches(child)) result.push(child);
			result.push(...child.querySelectorAll(selector));
		}
		return result;
	}
}

function E(tag, attrs, children) {
	if (Array.isArray(tag)) return new Element('fragment', {}, tag.length ? tag : attrs);
	if (attrs instanceof Element || Array.isArray(attrs) || attrs == null || typeof attrs !== 'object') {
		children = attrs;
		attrs = {};
	}
	return new Element(tag, attrs, children);
}

function harness(name) {
	const clock = new Clock();
	const rpcHandlers = new Map();
	const calls = [];
	const stats = new Map();
	const notifications = [];
	const writes = [];
	const storage = new Map();
	const uciCounts = { save: 0, apply: 0, load: 0 };
	const uciImpl = { save: () => Promise.resolve(), apply: () => Promise.resolve() };
	const window = new Element('window');
	window.location = { hostname: '192.168.5.1', reload() { window.reloads++; } };
	window.reloads = 0;
	window.setTimeout = (fn, ms) => clock.set(fn, ms);
	window.clearTimeout = id => clock.clear(id);
	window.setInterval = (fn, ms) => clock.set(fn, ms, Math.max(1, ms));
	window.clearInterval = id => clock.clear(id);
	const rpc = {
		declare(spec) {
			const key = spec.object + '.' + spec.method;
			return (...args) => {
				calls.push({ key, args, at: clock.now });
				const metric = stats.get(key) || { total: 0, active: 0, maxActive: 0 };
				metric.total++;
				metric.active++;
				metric.maxActive = Math.max(metric.maxActive, metric.active);
				stats.set(key, metric);
				let result;
				try {
					assert.ok(rpcHandlers.has(key), 'unexpected RPC: ' + key);
					result = rpcHandlers.get(key)(...args);
				} catch (error) { result = Promise.reject(error); }
				return Promise.resolve(result).then(value => { metric.active--; return value; }, error => {
					metric.active--;
					throw error;
				});
			};
		}
	};
	const uci = {
		load() { uciCounts.load++; return Promise.resolve([]); },
		sections(config, type) { return [...storage.values()].filter(s => s['.config'] === config && s['.type'] === type); },
		get(config, section, option) { return storage.get(config + '.' + section)?.[option]; },
		set(config, section, option, value) {
			writes.push({ action: 'set', config, section, option, value });
			storage.get(config + '.' + section)[option] = value;
		},
		unset(config, section, option) {
			writes.push({ action: 'unset', config, section, option });
			delete storage.get(config + '.' + section)[option];
		},
		save() { uciCounts.save++; return uciImpl.save(); },
		apply() { uciCounts.apply++; return uciImpl.apply(); }
	};
	const ui = {
		addNotification(_title, node, level) { notifications.push({ text: node.textContent, level }); },
		createHandlerFn(owner, fn) { return (...args) => fn.apply(owner, args); },
		showModal() {}, hideModal() {}
	};
	const dom = { content(node, children) { node.replace(children); return node; } };
	const callbacks = [];
	const poll = { add(fn, interval) { callbacks.push({ fn, interval }); }, remove(fn) {
		const index = callbacks.findIndex(item => item.fn === fn);
		if (index >= 0) callbacks.splice(index, 1);
	} };
	const hintImpl = { get: () => Promise.resolve({}) };
	const network = { getHostHints() { return hintImpl.get(); } };
	// Render the real Mesh view and collect its real poll callback. The form stub
	// only supplies option registration; it does not implement Mesh status logic.
	class Option { value() {} depends() {} }
	class Section { tab() {} taboption() { return new Option(); } option() { return new Option(); } }
	class FormMap {
		section() { return new Section(); }
		render() { return Promise.resolve(E('div', { class: 'form-stub' })); }
	}
	const form = {
		Map: FormMap, GridSection: { extend: value => value }, NamedSection: Section,
		Flag: Option, Value: Option, ListValue: Option, MultiValue: Option
	};
	class FakeDate extends Date { static now() { return clock.now; } }
	const context = vm.createContext({
		E, rpc, uci, ui, dom, poll, network, form, window, Date: FakeDate,
		Promise, console, location: window.location,
		setTimeout: window.setTimeout, clearTimeout: window.clearTimeout,
		setInterval: window.setInterval, clearInterval: window.clearInterval,
		view: { extend: value => value }, baseclass: { extend: value => value },
		L: { resolveDefault: (promise, fallback) => Promise.resolve(promise).catch(() => fallback) }
	});
	vm.runInContext(`
		function _(s) { return s; }
		String.prototype.format = function() {
			var args = arguments, index = 0;
			return this.replace(/%[%sd]/g, function(token) {
				return token === '%%' ? '%' : String(args[index++]);
			});
		};
	`, context);
	const filename = path.join(ROOT, VIEWS[name]);
	const source = fs.readFileSync(filename, 'utf8');
	const view = new vm.Script('(function() {\n' + source + '\n})()', { filename }).runInContext(context);
	return {
		view, clock, window, calls, stats, notifications, writes, uci, uciCounts, uciImpl, storage, callbacks, hintImpl,
		rpc(object, method, handler) { rpcHandlers.set(object + '.' + method, handler); },
		count(object, method) { return stats.get(object + '.' + method)?.total || 0; },
		metric(object, method) { return stats.get(object + '.' + method) || { total: 0, active: 0, maxActive: 0 }; },
		mount(root) { root.connect(true); return root; }
	};
}

function button(root, label) {
	const found = root.querySelectorAll('button').find(node => node.textContent === label);
	assert.ok(found, 'missing button: ' + label);
	return found;
}

async function wifiFixture() {
	const h = harness('wifi');
	const radios = [
		{ '.name': 'radio0', band: '5g', mu_beamformer: '1', he_mu_beamformer: '1', punct_acs_threshold: '75' },
		{ '.name': 'radio1', band: '2g', mu_beamformer: '1', he_mu_beamformer: '1' }
	];
	for (const radio of radios) h.storage.set('wireless.' + radio['.name'], { ...radio, '.config': 'wireless', '.type': 'wifi-device' });
	h.rpc('luci.sr7410-wifi-adv', 'status', () => ({ radios, hostapd: {} }));
	const root = h.mount(h.view.render(await h.view.load()));
	return { ...h, root, submit: button(root, '提交'), mu: root.querySelector('#sr7410_mu_mimo'),
		punct: root.querySelector('#sr7410_punct'), threshold: root.querySelectorAll('input').find(node => node.type === 'number') };
}

function speedFixture() {
	const h = harness('speed');
	const root = h.mount(h.view.render({ homebox_port: '3300', wan_log: 'initial log' }));
	return { ...h, root, start: button(root, '开始全球网测'), log: root.querySelector('pre') };
}

function status(task = TASK_A, extra = {}) {
	return { wan_task: task, wan_busy: true, wan_log: 'running', wan_result: '', ...extra };
}

const hardwareStatus = { cpu: { model: 'fixture CPU', temp_c: '45.0' }, wifi: {}, ethernet: {}, npu: {}, sw_offload: {} };

function meshStatus() {
	return { installed: true, running: true, attached: true, role: 'master', age: 0,
		state: { running: true, al_mac: '00:11:22:33:44:55', config_applied: 1, nodes: [] } };
}

async function meshFixture() {
	const h = harness('mesh');
	h.storage.set('zte_mesh.main', { '.config': 'zte_mesh', '.type': 'zte_mesh', '.name': 'main', mesh_role: 'master' });
	h.rpc('luci.zte-mesh', 'status', () => meshStatus());
	return h;
}

// Wi-Fi: invoke the source's actual button handler and assert UCI side effects.
test('WiFi: unchanged submission does not write, save, apply, or reload', async () => {
	const h = await wifiFixture();
	h.submit.click();
	await flush();
	assert.equal(h.writes.length, 0);
	assert.equal(h.uciCounts.save, 0);
	assert.equal(h.uciCounts.apply, 0);
	assert.equal(h.window.reloads, 0);
	assert.match(h.notifications.at(-1).text, /未变化/);
});

test('WiFi: effective MU change saves once, standard-applies once, and blocks duplicate clicks', async () => {
	const h = await wifiFixture();
	const saving = deferred();
	h.uciImpl.save = () => saving.promise;
	h.mu.parentNode.click();
	h.submit.dispatch('click');
	h.submit.dispatch('click'); // Exercise the source guard, not just browser disabled behavior.
	assert.equal(h.uciCounts.save, 1);
	assert.equal(h.uciCounts.apply, 0);
	assert.equal(h.submit.disabled, true);
	saving.resolve();
	await flush();
	assert.equal(h.uciCounts.apply, 1);
	assert.equal(h.uci.get('wireless', 'radio0', 'eht_mu_beamformer'), '0');
	assert.equal(h.uci.get('wireless', 'radio1', 'he_mu_beamformer'), '0');
	assert.equal(h.submit.disabled, false);
	assert.equal(h.count('luci.sr7410-wifi-adv', 'apply'), 0);
	assert.equal(h.window.reloads, 0);
	assert.equal(h.clock.timers.size, 0);
	h.submit.click();
	await flush();
	assert.equal(h.uciCounts.save, 1, 'successful submission must update its unchanged baseline');
});

test('WiFi: a valid puncturing threshold changes only the 5 GHz threshold', async () => {
	const h = await wifiFixture();
	h.threshold.value = '82';
	h.submit.click();
	await flush();
	assert.equal(h.uciCounts.save, 1);
	assert.equal(h.uciCounts.apply, 1);
	assert.equal(h.uci.get('wireless', 'radio0', 'punct_acs_threshold'), '82');
	assert.equal(h.uci.get('wireless', 'radio1', 'punct_acs_threshold'), undefined);
});

test('WiFi: invalid active threshold does not write or submit', async () => {
	const h = await wifiFixture();
	h.threshold.value = '101';
	h.submit.click();
	await flush();
	assert.equal(h.writes.length, 0);
	assert.equal(h.uciCounts.save, 0);
	assert.equal(h.submit.disabled, false);
	assert.equal(h.notifications.at(-1).level, 'error');
});

for (const phase of ['save', 'apply']) {
	test('WiFi: ' + phase + ' rejection leaves the same edit retryable', async () => {
		const h = await wifiFixture();
		let attempts = 0;
		h.uciImpl[phase] = () => ++attempts === 1 ? Promise.reject(new Error(phase + ' failed')) : Promise.resolve();
		h.mu.parentNode.click();
		h.submit.click();
		await flush();
		assert.equal(h.submit.disabled, false);
		assert.equal(h.submit.textContent, '提交');
		assert.match(h.notifications.at(-1).text, new RegExp(phase + ' failed'));
		h.submit.click();
		await flush();
		assert.equal(h.uciCounts.save, 2);
		assert.equal(h.uciCounts.apply, phase === 'save' ? 1 : 2);
		assert.equal(h.submit.disabled, false);
		h.submit.click();
		await flush();
		assert.equal(h.uciCounts.save, 2);
	});
}

// Hardware: render real status markup, including fan-out of one shared request.
test('Hardware: load returns without issuing the optional RPC', async () => {
	const h = harness('hardware');
	assert.equal(await h.view.load(), null);
	assert.equal(h.calls.length, 0);
	assert.equal(h.clock.timers.size, 0);
});

test('Hardware: render defers RPC and shares one in-flight request across renders', async () => {
	const h = harness('hardware');
	const sample = deferred();
	h.rpc('luci.sr7410-hw', 'status', () => sample.promise);
	const first = h.mount(h.view.render());
	const second = h.mount(h.view.render());
	assert.equal(h.calls.length, 0, 'render must not synchronously issue the optional RPC');
	await h.clock.tick(0);
	assert.equal(h.count('luci.sr7410-hw', 'status'), 1);
	assert.equal(h.metric('luci.sr7410-hw', 'status').maxActive, 1);
	sample.resolve(hardwareStatus);
	await flush();
	assert.match(first.textContent, /fixture CPU/);
	assert.match(second.textContent, /fixture CPU/);
	assert.equal(h.view.sampleRequest, null);
	const third = h.mount(h.view.render());
	assert.match(third.textContent, /fixture CPU/, 'cached status should render immediately');
	assert.equal(h.count('luci.sr7410-hw', 'status'), 1);
	await h.clock.tick(0);
	assert.equal(h.count('luci.sr7410-hw', 'status'), 2, 'a settled request must not permanently suppress resampling');
});

test('Hardware: shared rejection is visible in both panels and permits retry', async () => {
	const h = harness('hardware');
	const sample = deferred();
	h.rpc('luci.sr7410-hw', 'status', () => sample.promise);
	const first = h.mount(h.view.render());
	const second = h.mount(h.view.render());
	await h.clock.tick(0);
	sample.reject(new Error('offline'));
	await flush();
	assert.match(first.textContent, /通信失败.*未知/);
	assert.match(second.textContent, /通信失败.*未知/);
	assert.equal(h.view.sampleRequest, null);
	h.rpc('luci.sr7410-hw', 'status', () => hardwareStatus);
	const retry = h.mount(h.view.render());
	await h.clock.tick(0);
	assert.match(retry.textContent, /fixture CPU/);
	assert.equal(h.count('luci.sr7410-hw', 'status'), 2);
});

// Speedtest: all timing is virtual, including RPC watchdog and overall deadline.
test('Speed: repeated clicks while start is pending create only one job', async () => {
	const h = speedFixture();
	const launch = deferred();
	h.rpc(EXTRA, 'run_wan_speedtest', () => launch.promise);
	h.rpc(EXTRA, 'speedtest_status', () => status());
	h.start.dispatch('click');
	h.start.dispatch('click');
	assert.equal(h.count(EXTRA, 'run_wan_speedtest'), 1);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 0);
	launch.resolve({ ok: true, task: TASK_A });
	await flush();
	h.start.dispatch('click');
	assert.equal(h.count(EXTRA, 'run_wan_speedtest'), 1);
	assert.equal(h.start.disabled, true);
	h.window.dispatch('pagehide');
	assert.equal(h.clock.timers.size, 0);
});

test('Speed: a 2.5-second status RPC does not overlap with another poll', async () => {
	const h = speedFixture();
	const first = deferred(), second = deferred();
	let calls = 0;
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => ++calls === 1 ? first.promise : second.promise);
	h.start.click();
	await flush();
	await h.clock.tick(2500);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 1);
	assert.equal(h.metric(EXTRA, 'speedtest_status').maxActive, 1);
	first.resolve(status());
	await flush();
	await h.clock.tick(999);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 1);
	await h.clock.tick(1);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 2);
	assert.equal(h.metric(EXTRA, 'speedtest_status').maxActive, 1);
	second.resolve(status(TASK_A, { wan_busy: false, wan_result: '0', wan_log: 'finished' }));
	await flush();
	assert.equal(h.start.disabled, false);
	assert.equal(h.clock.timers.size, 0);
	assert.equal(h.notifications.length, 0);
	assert.equal(h.log.textContent, 'finished');
});

test('Speed: busy/rejected start response never enters polling', async () => {
	const h = speedFixture();
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: false, error: 'busy' }));
	h.start.click();
	await flush();
	await h.clock.tick(20000);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 0);
	assert.equal(h.clock.timers.size, 0);
	assert.equal(h.start.disabled, false);
	assert.match(h.notifications.at(-1).text, /busy/);
});

test('Speed: start RPC rejection is visible and can be retried', async () => {
	const h = speedFixture();
	h.rpc(EXTRA, 'run_wan_speedtest', () => Promise.reject(new Error('launch denied')));
	h.start.click();
	await flush();
	assert.equal(h.start.disabled, false);
	assert.match(h.notifications.at(-1).text, /launch denied/);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 0);
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => status(TASK_A, { wan_busy: false, wan_result: '0' }));
	h.start.click();
	await flush();
	assert.equal(h.count(EXTRA, 'run_wan_speedtest'), 2);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 1);
	assert.equal(h.clock.timers.size, 0);
});

test('Speed: status rejection stops polling and restores the button', async () => {
	const h = speedFixture();
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => Promise.reject(new Error('status offline')));
	h.start.click();
	await flush();
	await h.clock.tick(20000);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 1);
	assert.equal(h.clock.timers.size, 0);
	assert.equal(h.start.disabled, false);
	assert.match(h.notifications.at(-1).text, /status offline/);
});

test('Speed: a nonzero completed result is an error, not success', async () => {
	const h = speedFixture();
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => status(TASK_A, { wan_busy: false, wan_result: '7', wan_log: 'tool failed' }));
	h.start.click();
	await flush();
	assert.equal(h.start.disabled, false);
	assert.equal(h.clock.timers.size, 0);
	assert.equal(h.log.textContent, 'tool failed');
	assert.equal(h.notifications.at(-1).level, 'error');
	assert.match(h.notifications.at(-1).text, /未正常完成/);
});

test('Speed: a different task is rejected rather than mixing its output', async () => {
	const h = speedFixture();
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => status(TASK_B, { wan_log: 'foreign output' }));
	h.start.click();
	await flush();
	assert.notEqual(h.log.textContent, 'foreign output');
	assert.match(h.notifications.at(-1).text, /任务已变化/);
	assert.equal(h.start.disabled, false);
	assert.equal(h.clock.timers.size, 0);
});

test('Speed: an unresolved status request times out and ignores a late response when idle', async () => {
	const h = speedFixture();
	const request = deferred();
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => request.promise);
	h.start.click();
	await flush();
	await h.clock.tick(14999);
	assert.equal(h.start.disabled, true);
	assert.equal(h.notifications.length, 0);
	await h.clock.tick(1);
	assert.equal(h.start.disabled, false);
	assert.equal(h.clock.timers.size, 0);
	assert.match(h.notifications.at(-1).text, /状态请求超时/);
	const log = h.log.textContent;
	request.resolve(status(TASK_A, { wan_log: 'late output' }));
	await flush();
	assert.equal(h.log.textContent, log);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 1);
});

test('Speed: retries after watchdog timeout must not create overlapping status requests', async () => {
	const h = speedFixture();
	const old = deferred(), current = deferred();
	let launches = 0, polls = 0;
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: ++launches === 1 ? TASK_A : TASK_B }));
	h.rpc(EXTRA, 'speedtest_status', () => ++polls === 1 ? old.promise : current.promise);
	h.start.click();
	await flush();
	await h.clock.tick(15000);
	h.start.click();
	await flush();
	const maximum = h.metric(EXTRA, 'speedtest_status').maxActive;
	old.resolve(status());
	current.resolve(status(TASK_B, { wan_busy: false, wan_result: '0' }));
	await flush();
	assert.equal(maximum, 1, 'watchdog must retain the in-flight guard until settlement or transport cancellation');
});

test('Speed: a timed-out old response must not stop or overwrite a newer task', async () => {
	const h = speedFixture();
	const old = deferred(), current = deferred();
	let launches = 0, polls = 0;
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: ++launches === 1 ? TASK_A : TASK_B }));
	h.rpc(EXTRA, 'speedtest_status', () => ++polls === 1 ? old.promise : current.promise);
	h.start.click();
	await flush();
	await h.clock.tick(15000);
	h.start.click();
	await flush();
	const errors = h.notifications.length;
	old.resolve(status(TASK_A, { wan_log: 'stale task' }));
	await flush();
	const disabled = h.start.disabled;
	const laterErrors = h.notifications.length;
	current.resolve(status(TASK_B, { wan_busy: false, wan_result: '0', wan_log: 'new task finished' }));
	await flush();
	assert.equal(laterErrors, errors, 'an obsolete callback must not fail the current generation');
	assert.equal(disabled, true, 'the current task must remain active until its own response');
	assert.equal(h.log.textContent, 'new task finished');
});

test('Speed: an always-busy task stops at the overall deadline', async () => {
	const h = speedFixture();
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => status());
	h.start.click();
	await flush();
	await h.clock.tick(151000);
	assert.equal(h.start.disabled, false);
	assert.equal(h.clock.timers.size, 0);
	assert.match(h.notifications.at(-1).text, /等待测速超时/);
	assert.equal(h.metric(EXTRA, 'speedtest_status').maxActive, 1);
});

test('Speed: pagehide clears a scheduled poll and makes no further status RPCs', async () => {
	const h = speedFixture();
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => status());
	h.start.click();
	await flush();
	h.window.dispatch('pagehide');
	assert.equal(h.clock.timers.size, 0);
	await h.clock.tick(20000);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 1);
	assert.equal(h.notifications.length, 0);
});

test('Speed: pagehide while a status RPC is pending clears its watchdog too', async () => {
	const h = speedFixture();
	const request = deferred();
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => request.promise);
	h.start.click();
	await flush();
	h.window.dispatch('pagehide');
	const remaining = h.clock.timers.size;
	await h.clock.tick(15000);
	const errors = h.notifications.length;
	request.resolve(status());
	await flush();
	assert.equal(remaining, 0, 'pagehide must clear the in-flight request watchdog');
	assert.equal(errors, 0, 'leaving the page must not later emit a timeout notification');
});

test('Speed: a pending start response cannot restart polling after pagehide (connected BFCache DOM)', async () => {
	const h = speedFixture();
	const launch = deferred();
	h.rpc(EXTRA, 'run_wan_speedtest', () => launch.promise);
	h.rpc(EXTRA, 'speedtest_status', () => status());
	h.start.click();
	h.window.dispatch('pagehide');
	// pagehide does not imply disconnected DOM; a BFCache page stays connected.
	assert.equal(h.start.isConnected, true);
	launch.resolve({ ok: true, task: TASK_A });
	await flush();
	assert.equal(h.count(EXTRA, 'speedtest_status'), 0, 'late launch callback must respect page lifetime');
	assert.equal(h.clock.timers.size, 0);
});

test('Speed: disconnecting the view stops its next scheduled poll', async () => {
	const h = speedFixture();
	h.rpc(EXTRA, 'run_wan_speedtest', () => ({ ok: true, task: TASK_A }));
	h.rpc(EXTRA, 'speedtest_status', () => status());
	h.start.click();
	await flush();
	h.root.connect(false);
	await h.clock.tick(1000);
	assert.equal(h.count(EXTRA, 'speedtest_status'), 1);
	assert.equal(h.clock.timers.size, 0);
	assert.equal(h.start.disabled, false);
});

// Mesh: invoke the actual callback captured by poll.add during real render().
test('Mesh: initial host hints failure degrades without rejecting page load', async () => {
	const h = await meshFixture();
	h.hintImpl.get = () => Promise.reject(new Error('hints offline'));
	const data = await h.view.load();
	assert.equal(data[0].running, true);
	assert.equal(Object.keys(data[1]).length, 0);
	const root = h.mount(await h.view.render(data));
	assert.match(root.querySelector('#zte-mesh-status').textContent, /Running/);
	assert.equal(h.callbacks.length, 1);
});

test('Mesh: subsequent hints failure still updates the latest core status', async () => {
	const h = await meshFixture();
	const root = h.mount(await h.view.render(await h.view.load()));
	h.hintImpl.get = () => Promise.reject(new Error('hints offline'));
	h.rpc('luci.zte-mesh', 'status', () => ({ ...meshStatus(), running: false, state: null }));
	assert.equal(h.callbacks[0].interval, 5);
	await h.callbacks[0].fn();
	assert.match(root.querySelector('#zte-mesh-status').textContent, /Stopped/);
	assert.doesNotMatch(root.querySelector('#zte-mesh-status').textContent, /未知/);
});

test('Mesh: failed status poll replaces old online state with unknown, then recovers', async () => {
	const h = await meshFixture();
	const root = h.mount(await h.view.render(await h.view.load()));
	const box = root.querySelector('#zte-mesh-status');
	const nodes = root.querySelector('#zte-mesh-nodes');
	assert.match(box.textContent, /Running/);
	h.rpc('luci.zte-mesh', 'status', () => Promise.reject(new Error('status timeout')));
	await h.callbacks[0].fn();
	assert.match(box.textContent, /通信失败.*未知/);
	assert.doesNotMatch(box.textContent, /Running/);
	assert.match(nodes.textContent, /操作暂不可用/);
	assert.equal(nodes.querySelectorAll('button').length, 0);
	h.rpc('luci.zte-mesh', 'status', () => meshStatus());
	await h.callbacks[0].fn();
	assert.match(box.textContent, /Running/);
	assert.doesNotMatch(box.textContent, /未知/);
});
