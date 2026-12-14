'use strict';

// Run the actual LuCI view in a Node VM; no packages, source rewriting or router.
// Run with: node tests/test_mesh_ui.cjs
const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Element {
	constructor(tag, attrs = {}, children) {
		this.tagName = tag;
		this.attributes = attrs;
		this.children = [];
		this.append(children);
	}
	append(child) {
		if (Array.isArray(child)) return child.forEach(item => this.append(item));
		if (child != null) this.children.push(child);
	}
	appendChild(child) { this.append(child); return child; }
	get textContent() { return this.children.map(child => child instanceof Element ? child.textContent : String(child)).join(''); }
	querySelectorAll(selector) {
		const result = [];
		for (const child of this.children) {
			if (!(child instanceof Element)) continue;
			if (selector.startsWith('#') ? child.attributes.id === selector.slice(1) : child.tagName === selector)
				result.push(child);
			result.push(...child.querySelectorAll(selector));
		}
		return result;
	}
	querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
	click() { return this.attributes.click?.({ currentTarget: this }); }
}

function E(tag, attrs, children) {
	if (Array.isArray(tag)) return new Element('fragment', {}, tag);
	if (attrs instanceof Element || Array.isArray(attrs) || attrs == null || typeof attrs !== 'object') {
		children = attrs;
		attrs = {};
	}
	return new Element(tag, attrs, children);
}

const MAC = 'aa:bb:cc:dd:ee:ff';
function status(extra = {}) {
	return { installed: true, running: true, attached: true, role: 'master', age: 0,
		state: { running: true, config_applied: 1,
			nodes: [{ mac: MAC, name: 'Child A', online: true, zte: true, stations: 3 }] }, ...extra };
}

function harness(role = 'master', monotonic = true) {
	const storage = { mesh_role: role };
	const clock = { now: 200000, wallOffset: 0, advance(ms) { this.now += ms; } };
	class TestDate extends Date { static now() { return clock.now + clock.wallOffset; } }
	const maps = [], polls = [], calls = [], notifications = [], writes = [], identities = [];
	const handlers = { status: () => status({ role: role === 'auto' ? 'main' : role }),
		restart: () => ({ result: 0 }), reboot_node: () => ({ result: 0 }), light_node: () => ({ result: 0 }) };
	const hints = { get: () => Promise.resolve({}) };
	const modal = { node: null };
	const uci = {
		load: () => Promise.resolve(['zte_mesh']),
		get: (config, section, option) => storage[option],
		sections: (config, type) => type === 'zte_mesh_node' ? identities : [],
		set: (config, section, option, value) => { writes.push({ option, value }); storage[option] = value; }
	};
	class Option {
		constructor(section, name) { this.section = section; this.option = name; this.choices = []; }
		value(value, label) { this.choices.push({ value, label }); }
		depends() {}
		super(method, args) {
			assert.equal(method, 'cfgvalue');
			return uci.get('zte_mesh', args[0], this.option);
		}
		cfgvalue(sid) { return this.super('cfgvalue', [sid]); }
		write(sid, value) { uci.set('zte_mesh', sid, this.option, value); }
	}
	class Section {
		constructor(type) { this.type = type; this.options = []; this.tabs = []; }
		tab(name) { this.tabs.push(name); }
		option(type, name) { const option = new Option(this, name); this.options.push(option); return option; }
		taboption(tab, type, name) { return this.option(type, name); }
	}
	class FormMap {
		constructor(config, title, description) { this.description = description; this.sections = []; maps.push(this); }
		section(type, name) { const section = new Section(name); this.sections.push(section); return section; }
		render() { return Promise.resolve(E('div', { class: 'form-stub' })); }
	}
	const context = vm.createContext({
		E, Promise, console, Date: TestDate, performance: monotonic ? { now: () => clock.now } : undefined,
		view: { extend: object => object },
		form: { Map: FormMap, NamedSection: Section, GridSection: { extend: object => object },
			Value: Option, Flag: Option, ListValue: Option, MultiValue: Option },
		uci, network: { getHostHints: () => hints.get() },
		dom: { content(node, children) { node.children = []; node.append(children); } },
		poll: { add(fn, interval) { polls.push({ fn, interval }); } },
		ui: {
			createHandlerFn: (owner, fn) => (...args) => fn.apply(owner, args),
			addNotification: (title, node, level) => notifications.push({ text: node.textContent, level }),
			showModal: (title, children) => { modal.node = E('div', {}, children); },
			hideModal: () => { modal.node = null; }
		},
		rpc: { declare: spec => (...args) => {
			calls.push({ method: spec.method, args });
			return Promise.resolve().then(() => handlers[spec.method](...args));
		} }
	});
	vm.runInContext(`function _(s) { return s; }
		String.prototype.format = function() {
			var args = arguments, i = 0;
			return this.replace(/%[sd]/g, function() { return String(args[i++]); });
		};`, context);
	const filename = path.resolve(__dirname, '../files/www/luci-static/resources/view/network/zte-mesh.js');
	const view = new vm.Script('(function() {\n' + fs.readFileSync(filename, 'utf8') + '\n})()', { filename }).runInContext(context);
	return { view, maps, polls, calls, handlers, hints, modal, notifications, writes, identities, clock,
		mount: async () => view.render(await view.load()) };
}

test('verified device identity overrides compatibility model without changing protocol state', () => {
	const h = harness();
	h.identities.push({ mac: MAC.toUpperCase(), name: '子路由器', model: 'ZTE SR7410' });
	const info = status();
	Object.assign(info.state.nodes[0], { name: 'zte-shim-public-lab', model: 'ZXSLC SR1010' });
	const before = JSON.stringify(info);
	const table = h.view.renderNodes(info, {});
	assert.match(table.textContent, /子路由器/);
	assert.match(table.textContent, /ZTE SR7410/);
	assert.doesNotMatch(table.textContent, /zte-shim-public-lab|ZXSLC SR1010/);
	const model = table.querySelectorAll('td').find(node => node.textContent === 'ZTE SR7410');
	assert.match(model.attributes.title, /兼容协议型号：ZXSLC SR1010/);
	assert.equal(JSON.stringify(info), before);
	assert.equal(h.writes.length, 0);
	assert.equal(table.querySelectorAll('button').length, 3);
});

test('unverified protocol model is labeled and public lab name is not presented as a device name', () => {
	const h = harness(), info = status();
	Object.assign(info.state.nodes[0], { name: 'zte-shim-public-lab', model: 'ZXSLC SR1010' });
	const table = h.view.renderNodes(info, {});
	assert.match(table.textContent, /Child router/);
	assert.match(table.textContent, /未核实（兼容型号：ZXSLC SR1010）/);
	assert.doesNotMatch(table.textContent, /zte-shim-public-lab|ZTE SR7410/);
	assert.equal(h.writes.length, 0);
});

test('confirmed model preserves a non-placeholder reported name and stays keyed to the correct AL MAC', () => {
	const h = harness();
	h.identities.push({ mac: MAC, model: 'ZTE SR7410' });
	h.identities.push({ mac: '00:11:22:33:44:55', name: 'Other router', model: 'Other model' });
	const info = status();
	info.state.nodes[0].model = 'ZXSLC SR1010';
	const table = h.view.renderNodes(info, {});
	assert.match(table.textContent, /Child A/);
	assert.match(table.textContent, /ZTE SR7410/);
	assert.doesNotMatch(table.textContent, /Other router|Other model/);
});

test('optional actual model validates UTF-8 bytes and rejects controls', async () => {
	const h = harness();
	await h.mount();
	const identitySection = h.maps[0].sections.find(section => section.type === 'zte_mesh_node');
	const model = identitySection.options.find(option => option.option === 'model');
	assert.ok(model.optional);
	assert.equal(model.validate('node', ''), true);
	assert.equal(model.validate('node', '中兴 SR7410'), true);
	assert.equal(model.validate('node', '中'.repeat(21)), true);
	assert.notEqual(model.validate('node', '中'.repeat(21) + 'x'), true);
	assert.notEqual(model.validate('node', 'bad\nmodel'), true);
	assert.notEqual(model.validate('node', 'bad\ud800model'), true);
});

function button(root, title) {
	const node = root.querySelectorAll('button').find(node => node.textContent === title);
	assert.ok(node, 'missing button: ' + title);
	return node;
}

test('UTF-8 SSID validation counts bytes and rejects malformed text', async () => {
	const h = harness('main');
	await h.mount();
	const options = h.maps.flatMap(map => map.sections.flatMap(section => section.options));
	for (const name of ['wifi_24g_ssid', 'wifi_5g_ssid', 'ssid']) {
		const option = options.find(o => o.option === name);
		assert.ok(option && option.validate, name);
		assert.equal(option.validate('main', '中兴家庭网络'), true);
		assert.equal(option.validate('main', '中文中文中文中文中文x'), true);
		assert.notEqual(option.validate('main', '中文中文中文中文中文xx'), true);
		assert.notEqual(option.validate('main', 'bad\nname'), true);
		assert.notEqual(option.validate('main', 'bad\ud800name'), true);
	}
	const suffix = options.find(o => o.option === 'wifi_5g_suffix');
	assert.equal(suffix.validate('main', '高速'), true);
	assert.notEqual(suffix.validate('main', '高速网络'), true);
});

for (const [label, patch] of [
	['stale', { age: 11 }], ['no report', { age: -1 }], ['missing age', { age: undefined }],
	['non-finite age', { age: Infinity }], ['NaN age', { age: NaN }],
	['stopped procd controller', { running: false }], ['missing runtime', { installed: false }],
	['stopped state', { state: { ...status().state, running: false } }], ['child role', { role: 'slave' }]
]) {
	test('cached nodes cannot be acted on when ' + label, () => {
		const h = harness();
		const table = h.view.renderNodes(status(patch), {});
		assert.equal(table.querySelectorAll('button').length, 0, label + ' must not retain action buttons');
		assert.doesNotMatch(table.textContent, /Online/);
		assert.equal(h.calls.length, 0);
	});
}

test('fresh online ZTE node exposes actions; offline and standard nodes do not', async () => {
	const h = harness();
	const table = h.view.renderNodes(status(), {});
	assert.equal(table.querySelectorAll('button').length, 3);
	await button(table, 'Light on').click();
	assert.deepEqual(h.calls, [{ method: 'light_node', args: [MAC, true] }]);
	assert.equal(h.notifications.at(-1).level, 'info');
	for (const patch of [{ online: false }, { zte: false }]) {
		const info = status();
		Object.assign(info.state.nodes[0], patch);
		assert.equal(h.view.renderNodes(info, {}).querySelectorAll('button').length, 0);
	}
});

test('a stopped or stale poll removes previously available actions and can recover', async () => {
	const h = harness(), root = await h.mount();
	const box = root.querySelector('#zte-mesh-nodes');
	for (const patch of [{ running: false }, { age: 20 }]) {
		h.handlers.status = () => status(patch);
		await h.polls[0].fn();
		assert.equal(box.querySelectorAll('button').length, 0);
		assert.doesNotMatch(box.textContent, /Online/);
		h.handlers.status = () => status();
		await h.polls[0].fn();
		assert.equal(box.querySelectorAll('button').length, 3);
	}
});

test('initial status rejection leaves settings and recovery poll available', async () => {
	const h = harness();
	h.handlers.status = () => Promise.reject(new Error('initial status failed'));
	const root = await h.mount();
	assert.match(root.querySelector('#zte-mesh-status').textContent, /通信失败.*未知/);
	assert.match(root.querySelector('#zte-mesh-nodes').textContent, /操作暂不可用/);
	assert.equal(h.maps.length, 1);
	assert.equal(h.polls.length, 1);
	h.handlers.status = () => status();
	await h.polls[0].fn();
	assert.match(root.querySelector('#zte-mesh-status').textContent, /Running/);
	assert.equal(root.querySelector('#zte-mesh-nodes').querySelectorAll('button').length, 3);
});

test('failed poll invalidates a retained reboot confirmation and LED handler', async () => {
	const h = harness(), root = await h.mount();
	const oldLed = button(root, 'Light off');
	await button(root, 'Restart').click();
	const confirm = button(h.modal.node, 'Restart');
	h.handlers.status = () => Promise.reject(new Error('status failed'));
	await h.polls[0].fn();
	await confirm.click();
	await oldLed.click();
	assert.equal(h.calls.filter(call => /_node$/.test(call.method)).length, 0);
	assert.equal(root.querySelector('#zte-mesh-nodes').querySelectorAll('button').length, 0);
});

for (const role of ['master', 'main', 'slave', 'auto']) {
	test('role ' + role + ' renders the matching form without writing UCI', async () => {
		const h = harness(role), root = await h.mount();
		const general = h.maps[0].sections[0];
		const choice = general.options.find(option => option.option === 'mesh_role');
		assert.equal(choice.cfgvalue('main'), role === 'auto' ? 'main' : role);
		assert.equal(choice.forcewrite, role === 'auto', 'legacy role must be written on save, not skipped as unchanged');
		assert.deepEqual(choice.choices.map(item => item.value), ['master', 'main', 'slave']);
		assert.equal(general.tabs.includes('wifi'), role !== 'slave');
		assert.equal(!!root.querySelector('#zte-mesh-nodes'), role !== 'slave');
		assert.equal(h.writes.length, 0, 'render must not migrate or commit configuration');
		if (role === 'auto') {
			assert.match(h.maps[0].description, /main router/);
			choice.write('main', choice.cfgvalue('main'));
			assert.deepEqual(h.writes, [{ option: 'mesh_role', value: 'main' }]);
		}
		if (role === 'slave') {
			const backhaul = general.options.find(option => option.option === 'backhaul');
			assert.match(backhaul.description, /does not create.*STA|does not create.*station/i);
			assert.match(backhaul.description, /does not automatically.*backhaul/i);
			assert.doesNotMatch(backhaul.description, /control traffic crosses the radio/);
		}
	});
}

test('restart dependency failure is not presented as success', async () => {
	const h = harness(), root = await h.mount();
	h.handlers.restart = () => ({ result: -5 });
	await button(root, 'Restart controller').click();
	assert.equal(h.notifications.at(-1).level, 'warning');
	assert.doesNotMatch(h.notifications.at(-1).text, /is restarting/);
});

test('controller restart reports dispatch rather than completion', async () => {
	const h = harness(), root = await h.mount();
	await button(root, 'Restart controller').click();
	assert.equal(h.notifications.at(-1).level, 'info');
	assert.match(h.notifications.at(-1).text, /重启请求已发送.*是否完成尚未确认/);
});

test('controller restart communication rejection leaves execution unknown', async () => {
	const h = harness(), root = await h.mount();
	h.handlers.restart = () => Promise.reject(new Error('RPC transport failed'));
	await button(root, 'Restart controller').click();
	assert.equal(h.notifications.at(-1).level, 'warning');
	assert.match(h.notifications.at(-1).text, /通信失败.*执行结果未知.*可能已发送/);
});

test('fresh report at the 10-second boundary still permits a confirmed reboot', async () => {
	const h = harness();
	h.handlers.status = () => status({ age: 10 });
	const root = await h.mount();
	await button(root, 'Restart').click();
	await button(h.modal.node, 'Restart').click();
	assert.deepEqual(h.calls.filter(call => call.method === 'reboot_node'), [{ method: 'reboot_node', args: [MAC] }]);
	assert.equal(h.notifications.at(-1).level, 'info');
});

test('node action error and pending replies are warnings, never success', async () => {
	const h = harness(), root = await h.mount();
	for (const result of [-2, -3, -4, -5, 3, -1000, -1001, 127, -2015, 42, null, undefined]) {
		h.handlers.light_node = () => ({ result });
		await button(root, 'Light on').click();
		assert.equal(h.notifications.at(-1).level, 'warning');
		assert.doesNotMatch(h.notifications.at(-1).text, /switched on|请求已发送给/);
		if (result == null)
			assert.match(h.notifications.at(-1).text, /执行结果未知.*可能稍后生效/);
		if (result === 42 || result === -2015)
			assert.ok(h.notifications.at(-1).text.includes(String(result)));
	}
});

test('negative report age is described without claiming a negative elapsed time', () => {
	const h = harness();
	const report = h.view.renderStatus(status({ age: -1 }));
	assert.doesNotMatch(report.textContent, /-1 s/);
	assert.match(report.textContent, /No status report/);
});

function lightCell(table) { return table.querySelectorAll('td')[6].textContent; }
function withLight(light, light_age, extra = {}) {
	const info = status(extra);
	Object.assign(info.state.nodes[0], { light, light_age });
	return info;
}
function deferred() {
	let resolve;
	const promise = new Promise(done => { resolve = done; });
	return { promise, resolve };
}
const flush = () => new Promise(resolve => setImmediate(resolve));

for (const [on, label] of [[true, '开启'], [false, '关闭']]) {
	test('light ' + label + ' reply zero means sent, never applied or read back', async () => {
		const h = harness(), info = withLight(on ? 1 : 0, 6001);
		h.handlers.status = () => info;
		const before = JSON.stringify(info), root = await h.mount();
		await button(root, on ? 'Light on' : 'Light off').click();
		const notification = h.notifications.at(-1);
		assert.equal(notification.level, 'info');
		assert.match(notification.text, new RegExp(label + '指示灯请求已发送给控制器守护进程'));
		assert.match(notification.text, /执行及实际灯状态尚未确认/);
		assert.doesNotMatch(notification.text, /switched on|switched off|已开启|已关闭|硬件已确认/);
		assert.match(lightCell(root.querySelector('table')), /上次上报.*已过期/);
		assert.equal(JSON.stringify(info), before);
		assert.equal(h.writes.length, 0);
	});
}

for (const [light, label] of [[0, '关闭'], [1, '开启']]) {
	test('fresh light ' + light + ' is labeled as a child report, not hardware confirmation', () => {
		const h = harness();
		assert.equal(lightCell(h.view.renderNodes(withLight(light, 0), {})), '子端上报：' + label);
	});
}

for (const light of [-1, 2, '0', null, undefined, NaN]) {
	test('invalid light value ' + String(light) + ' is unknown', () => {
		const h = harness();
		assert.match(lightCell(h.view.renderNodes(withLight(light, 0), {})), /未知/);
	});
}

for (const light_age of [-1, undefined, null, '0', NaN, Infinity, -Infinity]) {
	test('invalid light report age ' + String(light_age) + ' is unknown but does not block sending', () => {
		const h = harness(), table = h.view.renderNodes(withLight(0, light_age), {});
		assert.match(lightCell(table), /未知/);
		assert.equal(table.querySelectorAll('button').length, 3);
	});
}

for (const patch of [{ running: false }, { installed: false }, { age: undefined }]) {
	test('unavailable controller ' + JSON.stringify(patch) + ' cannot present current light state', () => {
		const h = harness();
		assert.match(lightCell(h.view.renderNodes(withLight(1, 0, patch), {})), /未知/);
	});
}

test('offline child cannot present current light state', () => {
	const h = harness(), info = withLight(0, 0);
	info.state.nodes[0].online = false;
	assert.match(lightCell(h.view.renderNodes(info, {})), /未知/);
});

test('light report freshness includes snapshot age and the exact 10-second boundary', () => {
	const h = harness();
	assert.equal(lightCell(h.view.renderNodes(withLight(0, 9, { age: 1 }), {})), '子端上报：关闭');
	assert.match(lightCell(h.view.renderNodes(withLight(0, 10, { age: 1 }), {})), /上次上报.*已过期/);
	assert.match(lightCell(h.view.renderNodes(withLight(1, 0, { age: 11 }), {})), /上次上报.*已过期/);
});

test('light report freshness includes actual elapsed time without mutating the snapshot', () => {
	const h = harness(), info = withLight(1, 5, { age: 2 }), receivedAt = h.clock.now;
	const before = JSON.stringify(info);
	h.clock.advance(3000);
	assert.equal(lightCell(h.view.renderNodes(info, {}, receivedAt)), '子端上报：开启');
	h.clock.advance(1);
	assert.match(lightCell(h.view.renderNodes(info, {}, receivedAt)), /上次上报.*已过期/);
	assert.equal(JSON.stringify(info), before);
});

test('retained LED and reboot confirmation expire without another poll', async () => {
	const h = harness(), root = await h.mount(), oldLed = button(root, 'Light off');
	await button(root, 'Restart').click();
	const confirm = button(h.modal.node, 'Restart');
	h.clock.advance(10001);
	await oldLed.click();
	await confirm.click();
	assert.equal(h.calls.filter(call => /_node$/.test(call.method)).length, 0);
	assert.equal(h.notifications.at(-1).level, 'warning');
});

test('elapsed-time guard remains available without the Performance API', async () => {
	const h = harness('master', false), root = await h.mount(), oldLed = button(root, 'Light on');
	h.clock.advance(10000);
	await oldLed.click();
	assert.equal(h.calls.filter(call => call.method === 'light_node').length, 1);
	h.clock.advance(1);
	await oldLed.click();
	assert.equal(h.calls.filter(call => call.method === 'light_node').length, 1);
	assert.equal(h.notifications.at(-1).level, 'warning');
});

test('browser wall clock rollback cannot extend a retained handler lifetime', async () => {
	const h = harness(), root = await h.mount(), oldLed = button(root, 'Light on');
	h.clock.wallOffset = -60000;
	h.clock.advance(10001);
	await oldLed.click();
	assert.equal(h.calls.filter(call => call.method === 'light_node').length, 0);
	assert.equal(h.notifications.at(-1).level, 'warning');
});

test('retained handler adds elapsed time to an already aged snapshot', async () => {
	const h = harness();
	h.handlers.status = () => status({ age: 9 });
	const root = await h.mount(), oldLed = button(root, 'Light on');
	h.clock.advance(1000);
	await oldLed.click();
	assert.equal(h.calls.filter(call => call.method === 'light_node').length, 1);
	h.clock.advance(1);
	await oldLed.click();
	assert.equal(h.calls.filter(call => call.method === 'light_node').length, 1);
});

for (const phase of ['initial load', 'poll']) {
	test(phase + ' timestamps the status reply before delayed host hints finish', async () => {
		const h = harness(), hints = deferred();
		let root;
		if (phase === 'poll') root = await h.mount();
		h.hints.get = () => hints.promise;
		h.handlers.status = () => withLight(0, 0);
		const pending = phase === 'poll' ? h.polls[0].fn() : h.mount();
		await flush();
		h.clock.advance(11000);
		hints.resolve({});
		const result = await pending;
		if (phase === 'initial load') root = result;
		assert.equal(root.querySelector('#zte-mesh-nodes').querySelectorAll('button').length, 0);
		assert.match(lightCell(root.querySelector('table')), /已过期/);
		assert.match(root.querySelector('#zte-mesh-status').textContent, /No fresh status for 11 s/);
	});
}

test('elapsed light age can expire while global status still allows node actions', async () => {
	const h = harness(), hints = deferred();
	h.hints.get = () => hints.promise;
	h.handlers.status = () => withLight(0, 9);
	const pending = h.mount();
	await flush();
	h.clock.advance(2000);
	hints.resolve({});
	const root = await pending;
	assert.match(lightCell(root.querySelector('table')), /已过期/);
	await button(root, 'Light on').click();
	assert.equal(h.calls.filter(call => call.method === 'light_node').length, 1);
});

for (const method of ['light_node', 'reboot_node']) {
	test(method + ' communication rejection warns that execution is unknown', async () => {
		const h = harness(), root = await h.mount();
		h.handlers[method] = () => Promise.reject(new Error('RPC transport failed'));
		if (method === 'light_node') await button(root, 'Light on').click();
		else {
			await button(root, 'Restart').click();
			await button(h.modal.node, 'Restart').click();
		}
		assert.equal(h.notifications.at(-1).level, 'warning');
		assert.match(h.notifications.at(-1).text, /通信失败.*执行结果未知.*可能已发送/);
	});
}
