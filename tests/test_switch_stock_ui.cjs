'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function makeEl(tag, attrs, children) {
	const el = {
		tagName: String(tag || 'div').toUpperCase(),
		attrs: Object.assign({}, attrs || {}),
		children: [],
		listeners: {},
		textContent: '',
		disabled: !!(attrs && attrs.disabled),
		style: { cssText: (attrs && attrs.style) || '' },
		id: (attrs && attrs.id) || '',
		className: (attrs && attrs.class) || '',
		addEventListener(ev, fn) {
			(this.listeners[ev] = this.listeners[ev] || []).push(fn);
		},
		allText() {
			let out = this.textContent || '';
			for (const ch of this.children || []) {
				if (ch && typeof ch.allText === 'function') out += ch.allText();
				else if (ch && typeof ch.textContent === 'string') out += ch.textContent;
			}
			return out;
		},
		querySelector(sel) {
			const walk = (node) => {
				if (!node || typeof node !== 'object') return null;
				if (sel.startsWith('#') && node.id === sel.slice(1)) return node;
				if (sel.startsWith('.') && node.className && node.className.split(/\s+/).includes(sel.slice(1))) return node;
				for (const ch of node.children || []) {
					const f = walk(ch);
					if (f) return f;
				}
				return null;
			};
			return walk(this);
		}
	};
	if (attrs && typeof attrs.click === 'function') el.addEventListener('click', attrs.click);
	const flat = Array.isArray(children) ? children : (children !== undefined ? [children] : []);
	for (const ch of flat) {
		if (typeof ch === 'string') { el.textContent += ch; el.children.push({ textContent: ch }); }
		else if (ch && typeof ch === 'object') el.children.push(ch);
	}
	return el;
}

function loadSwitchStockView(rpcHandlers) {
	const src = fs.readFileSync(path.join(__dirname, '..', 'files/www/luci-static/resources/view/system/switch-stock.js'), 'utf8');
	const cleaned = src.replace(/^'require [^']+';\s*$/gm, '');
	const modals = [];
	const notifs = [];
	const sandbox = {
		E: makeEl,
		_: (s) => s,
		view: { extend: (obj) => obj },
		rpc: {
			declare: (spec) => (...args) => Promise.resolve((rpcHandlers[spec.method] || (() => ({ ok: true })))(...args))
		},
		ui: {
			modals,
			notifs,
			showModal: (t, b) => modals.push({ t, b: makeEl('div', {}, b) }),
			hideModal: () => {},
			addNotification: (t, b, cls) => notifs.push({ t, b, cls }),
			createHandlerFn: (ctx, name) => (...args) => ctx[name](...args)
		}
	};
	const fn = vm.runInNewContext('(function(){ ' + cleaned + '\n})', sandbox);
	return { viewObj: fn(), modals, notifs };
}

test('switch-stock.js separates lossless keep-uboot and destructive uninstall actions cleanly', async () => {
	const switchCalls = [];
	const { viewObj, modals } = loadSwitchStockView({
		status: () => ({
			ready: true,
			keep_uboot_ready: true,
			keep_uboot_reason: '',
			uninstall_ready: true,
			uninstall_reason: '',
			web_uboot_installed: true,
			b_header_valid: true,
			env_ok: true,
			env_crc32: '0x8fc42831',
			boot_target: 'openwrt'
		}),
		switch_stock: (mode) => {
			switchCalls.push(mode);
			return { ok: true, mode };
		}
	});

	const data = await viewObj.load();
	const root = viewObj.render(data);

	const keepCard = root.querySelector('#sr-keep-uboot-card');
	const uninstallCard = root.querySelector('#sr-uninstall-uboot-card');
	const keepBtn = root.querySelector('#sr-btn-keep-uboot');
	const uninstallBtn = root.querySelector('#sr-btn-uninstall-uboot');

	assert.ok(keepCard && uninstallCard, 'Both lossless and uninstall cards must be rendered');
	assert.ok(keepBtn && !keepBtn.disabled, 'Lossless keep-uboot button must be enabled when ready');
	assert.ok(uninstallBtn && !uninstallBtn.disabled, 'Uninstall button must be enabled when b_header is writable');
	assert.ok(keepCard.allText().includes('192.168.5.1'), 'Lossless card must document Reset -> 192.168.5.1 recovery');

	// Trigger lossless switch
	keepBtn.listeners.click[0]();
	assert.equal(modals.length, 1);
	assert.ok(modals[0].b.allText().includes('sr7410_boot=stock'), 'Lossless modal must state sr7410_boot=stock');
	const confirmKeep = modals[0].b.querySelector('#sr-confirm-keep-uboot');
	assert.ok(confirmKeep, 'Confirm button for keep_uboot must exist');
	confirmKeep.listeners.click[0]();
	await new Promise(r => setTimeout(r, 10));
	assert.deepEqual(switchCalls, ['keep_uboot']);

	// Trigger destructive uninstall
	uninstallBtn.listeners.click[0]();
	const uninstallModal = modals[modals.length - 1];
	assert.ok(uninstallModal.b.allText().includes('b_header'), 'Uninstall modal must warn about erasing b_header');
	const confirmUninstall = uninstallModal.b.querySelector('#sr-confirm-uninstall-uboot');
	assert.ok(confirmUninstall, 'Confirm button for uninstall_uboot must exist');
	confirmUninstall.listeners.click[0]();
	await new Promise(r => setTimeout(r, 10));
	assert.deepEqual(switchCalls, ['keep_uboot', 'uninstall_uboot']);
});

test('switch-stock.js disables lossless switch when Immortal Web U-Boot is absent while keeping status explicit', async () => {
	const { viewObj } = loadSwitchStockView({
		status: () => ({
			ready: true,
			keep_uboot_ready: false,
			keep_uboot_reason: '当前 B 槽未检测到不死 Web U-Boot',
			uninstall_ready: true,
			uninstall_reason: '',
			web_uboot_installed: false,
			b_header_valid: true,
			env_ok: true,
			env_crc32: '0x8fc42831',
			boot_target: 'openwrt'
		})
	});

	const data = await viewObj.load();
	const root = viewObj.render(data);
	const keepBtn = root.querySelector('#sr-btn-keep-uboot');
	const uninstallBtn = root.querySelector('#sr-btn-uninstall-uboot');

	assert.equal(keepBtn.disabled, true, 'Keep-uboot button must be disabled when Web U-Boot is not installed');
	assert.equal(uninstallBtn.disabled, false, 'Uninstall button remains independently enabled when b_header is writable');
	assert.ok(root.querySelector('#sr-keep-uboot-card').allText().includes('未检测到不死 Web U-Boot'));
});
