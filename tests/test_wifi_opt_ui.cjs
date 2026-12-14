'use strict';

// Run with: node tests/test_wifi_opt_ui.cjs
const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const VIEW_PATH = path.join(ROOT, 'files/www/luci-static/resources/view/network/wifi-advanced.js');

async function flush() {
	for (let i = 0; i < 24; i++) await Promise.resolve();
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
		this.value = attrs.value == null ? '' : String(attrs.value);
		this.id = attrs.id || '';
		this.className = attrs.class || '';
		if (typeof attrs.click === 'function') this.addEventListener('click', attrs.click);
		for (const [k, v] of Object.entries(attrs)) {
			if (k !== 'click' && k !== 'style' && k !== 'class') this[k] = v;
		}
		this.append(children);
	}
	append(children) {
		if (Array.isArray(children)) { children.forEach(c => this.append(c)); return; }
		if (children == null) return;
		this.children.push(children);
	}
	appendChild(c) { this.append(c); return c; }
	replace(children) { this.children = []; this.append(children); }
	replaceChildren(...children) { this.children = []; this.append(children); }
	get textContent() {
		return this.children.map(c => c instanceof Element ? c.textContent : String(c)).join('');
	}
	set textContent(v) { this.replace(v); }
	addEventListener(type, fn) {
		const list = this.listeners.get(type) || [];
		list.push(fn);
		this.listeners.set(type, list);
	}
	click() {
		if (this.disabled) return;
		for (const fn of (this.listeners.get('click') || [])) fn({ target: this });
	}
	querySelector(sel) {
		if (sel.startsWith('#')) {
			const id = sel.slice(1);
			if (this.id === id) return this;
		}
		for (const c of this.children) {
			if (c instanceof Element) {
				const found = c.querySelector(sel);
				if (found) return found;
			}
		}
		return null;
	}
}

function loadView(rpcHandlers) {
	const src = fs.readFileSync(VIEW_PATH, 'utf8');
	const notifications = [];
	const rpcCalls = [];
	const uciStore = new Map([
		['wireless.radio0', { '.name': 'radio0', band: '5g', mu_beamformer: '1', he_mu_beamformer: '1', punct_acs_threshold: '75' }],
		['wireless.radio1', { '.name': 'radio1', band: '2g', mu_beamformer: '1', he_mu_beamformer: '1' }],
	]);
	const sandbox = {
		_: s => s,
		E: (tag, attrs, children) => new Element(tag, attrs, children),
		view: { extend: def => def },
		rpc: {
			declare: spec => (...args) => {
				rpcCalls.push({ object: spec.object, method: spec.method, args });
				const key = `${spec.object}.${spec.method}`;
				const fn = rpcHandlers[key];
				return Promise.resolve(fn ? fn(...args) : { ok: true });
			}
		},
		uci: {
			load: () => Promise.resolve(),
			sections: () => [...uciStore.values()],
			get: (cfg, sec, opt) => (uciStore.get(`${cfg}.${sec}`) || {})[opt],
			set: () => {},
			unset: () => {},
			save: () => Promise.resolve(),
			apply: () => Promise.resolve(),
		},
		ui: {
			addNotification: (_t, content, cls) => notifications.push({ text: content.textContent, cls })
		}
	};
	const viewDef = vm.runInNewContext('(function(){\n' + src + '\n})()', sandbox, { filename: VIEW_PATH });
	return { viewDef, notifications, rpcCalls };
}

const sampleStatus = {
	radios: [
		{ section: 'radio0', band: '5g', htmode: 'EHT160', channel: '36', mu_beamformer: '1', he_mu_beamformer: '1', eht_mu_beamformer: '1', punct_acs_threshold: '75', punct_bitmap: '0' },
		{ section: 'radio1', band: '2g', htmode: 'EHT20', channel: '1', mu_beamformer: '1', he_mu_beamformer: '1', eht_mu_beamformer: '0', punct_acs_threshold: '0', punct_bitmap: '0' },
	],
	hostapd: {
		phy0: { hw_mode: 'a', channel: '36', ieee80211ax: '1', ieee80211be: '1', he_mu_beamformer: '1', eht_mu_beamformer: '1', vht_mu_beamformer: '1', punct_acs_threshold: '75', punct_bitmap: '0' },
		phy1: { hw_mode: 'g', channel: '1', ieee80211ax: '1', ieee80211be: '1', he_mu_beamformer: '1', eht_mu_beamformer: '0', vht_mu_beamformer: '0', punct_acs_threshold: '0', punct_bitmap: '0' },
	},
	optimizer: {
		ok: true,
		config: { auto_enabled: false, auto_hour: 4, mode_5g: 'speed160', util_threshold_2g: 28, util_threshold_5g: 30, csa_prefer: true, protect_mesh: true },
		band2: { enabled: true, ssid: 'Test-2G', channel: 1, freq: 2412, htmode: 'EHT20', txpower: 20, max_txpower: 20, bss_color: 33, noise_dbm: -91, utilization_pct: 32, sta_count: 16, avg_signal: -48, min_signal: -66 },
		band5: { enabled: true, ssid: 'Test-5G', channel: 36, freq: 5180, htmode: 'EHT160', txpower: 23, max_txpower: 23, bss_color: 19, noise_dbm: -98, utilization_pct: 0, sta_count: 6, avg_signal: -48, min_signal: -55 },
	}
};

test('Smart WiFi Optimizer: renders 5G & 2.4G realtime summary cards', async () => {
	const { viewDef } = loadView({
		'luci.sr7410-wifi-adv.status': () => sampleStatus,
	});
	const root = viewDef.render(await viewDef.load());
	const summary = root.querySelector('#sr7410_wifi_opt_summary');
	assert.ok(summary, 'summary box exists');
	assert.match(summary.textContent, /Test-5G/);
	assert.match(summary.textContent, /Test-2G/);
	assert.match(summary.textContent, /空口 32%/);
	assert.match(summary.textContent, /BSS Color=33/);
});

test('Smart WiFi Optimizer: audit button renders channel scores and neighbors', async () => {
	const { viewDef, rpcCalls } = loadView({
		'luci.sr7410-wifi-adv.status': () => sampleStatus,
		'luci.sr7410-wifi-adv.opt_audit': (mode5g) => ({
			...sampleStatus.optimizer,
			audit: {
				band2: {
					recommended_channel: 11,
					should_switch: true,
					reason: '当前信道 1 检出 8 个同频 AP，建议切换至信道 11',
					candidates: [
						{ channel: 1, score: 82, co_aps: 8, adj_aps: 0, same_ssid_peers: 0, noise_dbm: -91, busy_pct: 32, is_current: true },
						{ channel: 11, score: 15, co_aps: 0, adj_aps: 0, same_ssid_peers: 0, noise_dbm: -90, busy_pct: 0, is_current: false },
					],
					neighbors: [
						{ ssid: 'Neighbor-1404', channel: 1, freq: 2412, signal: -73, bssid: '30:07:a3:a5:a3:49', same_ssid: false }
					]
				},
				band5: {
					recommended_channel: 149,
					recommended_htmode: 'EHT80',
					should_switch: mode5g === 'power80',
					reason: '建议切换至高频信道 149（上限 33 dBm）',
					scan_note: '160MHz+DFS 运行态跳过扫频',
					candidates: [
						{ channel: 149, score: 0, co_aps: 0, same_ssid_peers: 0, noise_dbm: -96, busy_pct: 0, max_txpower: 33, is_current: false }
					],
					neighbors: []
				}
			}
		})
	});
	const root = viewDef.render(await viewDef.load());
	root.querySelector('#sr7410_opt_mode_5g').value = 'power80';
	root.querySelector('#sr7410_opt_scan').click();
	await flush();

	const auditCall = rpcCalls.find(c => c.method === 'opt_audit');
	assert.deepEqual(auditCall.args, ['power80']);
	const auditBox = root.querySelector('#sr7410_wifi_opt_audit');
	assert.match(auditBox.textContent, /建议切换至信道 11/);
	assert.match(auditBox.textContent, /Neighbor-1404/);
	assert.match(auditBox.textContent, /上限 33 dBm/);
});

test('Smart WiFi Optimizer: apply 2.4G and save config invoke proper RPC args', async () => {
	const { viewDef, rpcCalls, notifications } = loadView({
		'luci.sr7410-wifi-adv.status': () => sampleStatus,
		'luci.sr7410-wifi-adv.opt_apply': () => ({ ok: true, changed: true, message: '2.4G 已无感切信道 1->11' }),
		'luci.sr7410-wifi-adv.opt_config': () => sampleStatus.optimizer,
	});
	const root = viewDef.render(await viewDef.load());
	root.querySelector('#sr7410_opt_apply_2g').click();
	await flush();

	const applyCall = rpcCalls.find(c => c.method === 'opt_apply');
	assert.deepEqual(applyCall.args, ['2g', 'speed160', '', '']);
	assert.ok(notifications.some(n => n.text.includes('2.4G 已无感切信道 1->11')));

	root.querySelector('#sr7410_opt_auto').checked = true;
	root.querySelector('#sr7410_opt_hour').value = '3';
	root.querySelector('#sr7410_opt_mode_5g').value = 'power80';
	root.querySelector('#sr7410_opt_save_cfg').click();
	await flush();

	const cfgCall = rpcCalls.find(c => c.method === 'opt_config');
	assert.deepEqual(cfgCall.args, [1, 3, 'power80', 28, 30, 1, 1]);
	assert.ok(notifications.some(n => n.text.includes('已开启每日 3:15')));
});
