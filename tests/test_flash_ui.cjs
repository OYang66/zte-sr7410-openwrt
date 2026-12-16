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
		checked: !!(attrs && attrs.checked),
		value: (attrs && attrs.value) || '',
		disabled: !!(attrs && attrs.disabled),
		style: { cssText: (attrs && attrs.style) || '' },
		id: (attrs && attrs.id) || '',
		className: (attrs && attrs.class) || '',
		appendChild(ch) {
			if (ch != null) this.children.push(ch);
			return ch;
		},
		insertBefore(ch, ref) {
			const idx = this.children.indexOf(ref);
			if (idx >= 0) this.children.splice(idx, 0, ch);
			else this.children.unshift(ch);
			return ch;
		},
		get firstChild() { return this.children[0] || null; },
		replaceChildren(...nodes) { this.children = nodes.filter(Boolean); },
		addEventListener(ev, fn) {
			(this.listeners[ev] = this.listeners[ev] || []).push(fn);
		},
		querySelector(sel) {
			if (sel === '.cbi-map-tabbed > .cbi-section') {
				const tabbed = this.querySelector('.cbi-map-tabbed');
				if (tabbed) return tabbed.children.find(c => c && c.className && c.className.includes('cbi-section')) || null;
				return null;
			}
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

function loadFlashView(rpcHandlers) {
	const src = fs.readFileSync(path.join(__dirname, '..', 'files/www/luci-static/resources/view/system/flash.js'), 'utf8');
	const cleaned = src.replace(/^'require [^']+';\s*$/gm, '');
	const modals = [];
	const notifs = [];
	const sandbox = {
		E: makeEl,
		_: (s) => s,
		setTimeout,
		clearTimeout,
		window: {
			location: { host: '192.168.5.1' },
			addEventListener() {}
		},
		L: {
			hasViewPermission: () => true,
			resolveDefault: (p, d) => Promise.resolve(p).catch(() => d),
			bind: (fn, ctx, ...args) => fn.bind(ctx, ...args),
			env: { cgi_base: '/cgi-bin' }
		},
		view: { extend: (obj) => obj },
		dom: { parent: () => null },
		fs: {
			stat: () => Promise.resolve({ type: 'file' }),
			trimmed: (p) => Promise.resolve(p === '/proc/mtd' ? 'mtd6: 00020000 00020000 "b_header"\nmtd7: 010c0000 00020000 "rootfs_data"\n' : ''),
			read: () => Promise.resolve(''),
			write: () => Promise.resolve(),
			exec: () => Promise.resolve({ code: 0, stdout: '' }),
			remove: () => Promise.resolve()
		},
		rpc: {
			getSessionID: () => 'sid',
			declare: (spec) => (...args) => Promise.resolve((rpcHandlers[spec.method] || (() => ({ ok: true })))(...args))
		},
		ui: {
			modals,
			notifs,
			showModal: (t, b) => modals.push({ t, b }),
			hideModal: () => {},
			addNotification: (t, b, cls) => notifs.push({ t, b, cls }),
			awaitReconnect: () => {},
			uploadFile: () => Promise.resolve({ size: 58000000 })
		},
		form: {
			JSONMap: class {
				constructor() { this.sections = []; }
				section() {
					const sec = {
						option: () => ({ subsection: { option: () => ({ value() {} }) } })
					};
					this.sections.push(sec);
					return sec;
				}
				render() {
					const act = makeEl('div', { class: 'cbi-section' }, [makeEl('div', { id: 'native-backup' })]);
					const tabbed = makeEl('div', { class: 'cbi-map-tabbed' }, [act]);
					return Promise.resolve(makeEl('div', { class: 'cbi-map' }, [tabbed]));
				}
			},
			NamedSection: class {},
			SectionValue: class {},
			Button: class {},
			ListValue: class {},
			TextValue: class {}
		}
	};
	const fn = vm.runInNewContext('(function(){ ' + cleaned + '\n})', sandbox);
	return { viewObj: fn(), modals, notifs };
}

test('merged flash.js renders SR7410 upgrade section inside Actions tab with keep-config checked', async () => {
	let flashedKeep = null;
	const { viewObj } = loadFlashView({
		ota_status: () => ({
			ok: true, busy: false, repo: 'OYang66/zte-sr7410-openwrt', mirror: '',
			current: { version: 'V5R20-Mesh-Fix', tag: 'v5r20-mesh-fix' },
			device: { ok: true, profile_id: '7B4', profile_label: 'V1.0.0.7B4.8000', uboot_prefix_ok: true, uboot_prefix_crc32: '0xa8c44231', kernel2_readonly: true, bfw_module_ready: true, tmp_free_mib: 470, a_serial: 3, b_serial: 15 },
			job: { phase: 'idle' }
		}),
		ota_check: () => ({
			ok: true, profile_id: '7B4', update_available: false,
			latest: { tag: 'v5r17-2258-full', name: 'V5R17', asset_name: 'SR7410-WEB-7B4-V5R17.bin', asset_size: 58589264, download_url: 'https://github.com/OYang66/zte-sr7410-openwrt/releases/download/v5r17-2258-full/SR7410-WEB-7B4-V5R17.bin' },
			releases: [{ tag: 'v5r17-2258-full', name: 'V5R17', asset_name: 'SR7410-WEB-7B4-V5R17.bin', asset_size: 58589264, download_url: 'https://github.com/OYang66/zte-sr7410-openwrt/releases/download/v5r17-2258-full/SR7410-WEB-7B4-V5R17.bin' }]
		}),
		ota_flash: (keep) => { flashedKeep = keep; return { ok: true }; }
	});

	const loaded = await viewObj.load();
	const node = await viewObj.render(loaded);

	const sec = node.querySelector('#sr7410-upgrade-section');
	assert.ok(sec, 'SR7410 upgrade section must be inserted into Actions tab');
	assert.ok(node.querySelector('#native-backup'), 'Native backup section must remain intact');
	const keepCb = node.querySelector('#sr-keep-config');
	assert.ok(keepCb && keepCb.checked === true, 'Keep config checkbox must be checked by default');
	const checkBtn = node.querySelector('#sr-ota-check');
	assert.ok(checkBtn, 'GitHub check button must exist');
	assert.ok(node.querySelector('#sr-ota-upload'), 'Local upload button must exist');

	// Trigger GitHub check click
	await checkBtn.listeners.click[0]();
	await new Promise(r => setTimeout(r, 10));
	const rels = node.querySelector('#sr-ota-releases');
	assert.ok(rels && rels.children.length > 0, 'Releases list must render after check');
	assert.equal(flashedKeep, null);
});

test('flash.js cancels download properly and blocks local upload while download is active', async () => {
	let phase = 'downloading';
	let busy = true;
	let cancelCalls = 0;
	let uploadCalls = 0;
	let cancelShouldFail = false;

	const { viewObj, notifs } = loadFlashView({
		ota_status: () => ({
			ok: true, busy, repo: 'OYang66/zte-sr7410-openwrt', mirror: '',
			current: { version: 'V5R24', tag: 'v5r24-2258-full' },
			device: { ok: true, profile_id: '7B4', profile_label: 'V1.0.0.7B4.8000', uboot_prefix_ok: true, uboot_prefix_crc32: '0xa8c44231', kernel2_readonly: true, bfw_module_ready: true, tmp_free_mib: 470, a_serial: 3, b_serial: 17 },
			job: { phase, asset_name: 'SR7410-WEB-7B4-V5R24.bin', total_bytes: 59506768, done_bytes: 10485760 }
		}),
		ota_cancel: () => {
			cancelCalls++;
			if (cancelShouldFail) return { ok: false, error: '后台进程仍在释放中' };
			phase = 'idle';
			busy = false;
			return { ok: true };
		}
	});
	// Spy on ui.uploadFile via sandbox? Override uploadBtn behavior check via loaded view
	const loaded = await viewObj.load();
	const node = await viewObj.render(loaded);
	viewObj._stopPoll();

	const uploadBtn = node.querySelector('#sr-ota-upload');
	assert.ok(uploadBtn, 'Upload button must exist');
	uploadBtn.listeners.click[0]({ target: uploadBtn });
	await new Promise(r => setTimeout(r, 10));
	assert.ok(notifs.some(n => n.cls === 'error'), 'Uploading during active download must show error immediately');

	// Failed cancel surfaces error notification
	cancelShouldFail = true;
	const cancelBtnFail = node.querySelector('#sr-ota-cancel');
	assert.ok(cancelBtnFail, 'Cancel button must exist during downloading');
	cancelBtnFail.listeners.click[0]({ currentTarget: cancelBtnFail });
	await new Promise(r => setTimeout(r, 10));
	assert.equal(cancelCalls, 1);
	assert.ok(notifs.some(n => n.b && n.b.textContent.includes('后台进程仍在释放中')), 'Failed cancel must show backend error');

	// Successful cancel transitions state back to idle
	cancelShouldFail = false;
	const cancelBtnOk = node.querySelector('#sr-ota-cancel');
	assert.ok(cancelBtnOk, 'Cancel button must remain available after failed cancel');
	cancelBtnOk.listeners.click[0]({ currentTarget: cancelBtnOk });
	await new Promise(r => setTimeout(r, 10));
	assert.equal(cancelCalls, 2);
	assert.equal(phase, 'idle');
	assert.equal(uploadCalls, 0);
	viewObj._stopPoll();
});
