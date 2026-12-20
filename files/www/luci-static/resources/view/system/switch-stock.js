'use strict';
'require view';
'require rpc';
'require ui';

var callStatus = rpc.declare({
	object: 'luci.sr7410-system',
	method: 'status'
});

var callSwitchStock = rpc.declare({
	object: 'luci.sr7410-system',
	method: 'switch_stock',
	params: ['mode']
});

return view.extend({
	load: function() {
		return callStatus();
	},

	_executeSwitch: function(mode, modalTitle, spinText) {
		ui.hideModal();
		ui.showModal(modalTitle, [
			E('p', { 'class': 'spinning' }, spinText)
		]);
		callSwitchStock(mode).then(function(res) {
			if (!res || !res.ok) {
				ui.hideModal();
				ui.addNotification(null, E('p', {}, _('切换失败：') + ((res && res.error) ? res.error : _('未知错误'))), 'error');
			}
		}).catch(function(err) {
			ui.hideModal();
			ui.addNotification(null, E('p', {}, _('请求失败：') + (err && err.message ? err.message : String(err))), 'error');
		});
	},

	handleSwitchKeepUboot: function() {
		var self = this;
		ui.showModal(_('确认切回原厂系统（保留不死 Web U-Boot）'), [
			E('p', {}, _('此操作仅在 U-Boot 环境变量区写入 sr7410_boot=stock 并立即重启，不会擦除 b_header，也不会触碰 B 槽不死 Web U-Boot。')),
			E('p', { 'style': 'color:#137333;font-weight:bold;' }, _('不死 Web U-Boot 完整保留：切回原厂后，随时断电按住 Reset 键通电约 3 秒访问 http://192.168.5.1/ 即可一键切回 ImmortalWrt。')),
			E('div', { 'class': 'right' }, [
				E('button', {
					'class': 'btn',
					'click': ui.hideModal
				}, _('取消')),
				' ',
				E('button', {
					'id': 'sr-confirm-keep-uboot',
					'class': 'btn cbi-button-action important',
					'click': function() {
						self._executeSwitch(
							'keep_uboot',
							_('正在切回原厂系统（保留不死 U-Boot）…'),
							_('正在写入 sr7410_boot=stock 并重启路由器至原厂 A 槽，请等待约 60 秒…')
						);
					}
				}, _('确认无损切回原厂'))
			])
		]);
	},

	handleUninstallUboot: function() {
		var self = this;
		ui.showModal(_('危险操作：彻底卸载不死 Web U-Boot 并恢复纯原厂'), [
			E('p', {}, _('此操作将擦除 B 槽启动校验头（b_header，128 KiB）并重启至纯原厂 A 槽系统。')),
			E('p', { 'style': 'color:#c94a4a;font-weight:bold;' }, _('警告：彻底卸载后，按住 Reset 键将无法再进入不死 Web U-Boot，也无法免拆切回 ImmortalWrt，如需重装必须拆机通过串口重新写入！')),
			E('div', { 'class': 'right' }, [
				E('button', {
					'class': 'btn',
					'click': ui.hideModal
				}, _('取消')),
				' ',
				E('button', {
					'id': 'sr-confirm-uninstall-uboot',
					'class': 'btn cbi-button-negative important',
					'click': function() {
						self._executeSwitch(
							'uninstall_uboot',
							_('正在彻底卸载不死 U-Boot 并恢复纯原厂…'),
							_('正在擦除 b_header 并重启至纯原厂 A 槽，请等待约 60 秒…')
						);
					}
				}, _('确认彻底卸载并切回原厂'))
			])
		]);
	},

	render: function(data) {
		var keepReady = !!(data && data.keep_uboot_ready);
		var uninstallReady = !!(data && data.uninstall_ready);
		var webUboot = !!(data && data.web_uboot_installed);
		var envOk = !!(data && data.env_ok);

		return E('div', { 'class': 'cbi-map' }, [
			E('h2', {}, _('双系统切换 — 切回原厂 A 系统')),
			E('div', { 'class': 'cbi-section' }, [
				E('p', {}, _('中兴 SR7410 采用 A/B 双系统设计：原厂 A 槽（kernel1）全程只读保留；当前 B 槽运行 ImmortalWrt。')),
				E('div', { 'style': 'display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px;font-size:13px;margin:10px 0 14px;' }, [
					E('div', {}, [
						E('strong', {}, _('不死 Web U-Boot：')),
						E('span', { 'style': webUboot ? 'color:#2b8a3e;font-weight:bold;' : 'color:#c94a4a;font-weight:bold;' },
							webUboot ? _('已检测到（支持无损双系统切换）') : _('未检测到'))
					]),
					E('div', {}, [
						E('strong', {}, _('U-Boot 环境变量区：')),
						E('span', { 'style': envOk ? 'color:#2b8a3e;font-weight:bold;' : 'color:#c94a4a;font-weight:bold;' },
							envOk ? (_('CRC32 正常') + (data && data.env_crc32 ? ' (' + data.env_crc32 + ')' : '')) : _('校验未通过'))
					]),
					E('div', {}, [
						E('strong', {}, _('当前默认启动槽：')),
						E('span', {}, (data && data.boot_target === 'stock') ? _('原厂 A 槽（stock）') : _('ImmortalWrt B 槽（openwrt）'))
					])
				])
			]),
			E('div', { 'class': 'cbi-section', 'id': 'sr-keep-uboot-card', 'style': 'border:1px solid #81c995;border-radius:8px;padding:14px 16px;background:rgba(43,138,62,.04);' }, [
				E('h3', { 'style': 'margin-top:0;color:#137333;' }, _('切回原厂（保留不死 Web U-Boot · 推荐）')),
				E('p', {}, _('通过受保护的内核围栏写入环境变量 sr7410_boot=stock，不擦除 b_header。重启后直接进入原厂 A 槽系统；日后只需断电按住 Reset 通电 3 秒访问 http://192.168.5.1/ 即可一键切回 ImmortalWrt。')),
				E('p', {}, [
					E('strong', {}, _('无损切换状态：')),
					E('span', {
						'style': keepReady ? 'color:#2b8a3e;font-weight:bold;' : 'color:#c94a4a;font-weight:bold;'
					}, keepReady ? _('就绪（可安全无损切回原厂并保留不死 Web U-Boot）') : _('未就绪：') + ((data && data.keep_uboot_reason) || _('未知')))
				]),
				E('div', { 'class': 'cbi-page-actions' }, [
					E('button', {
						'id': 'sr-btn-keep-uboot',
						'class': 'btn cbi-button-action important',
						'disabled': keepReady ? null : 'disabled',
						'click': ui.createHandlerFn(this, 'handleSwitchKeepUboot')
					}, _('切回原厂（保留不死 U-Boot）'))
				])
			]),
			E('div', { 'class': 'cbi-section', 'id': 'sr-uninstall-uboot-card', 'style': 'margin-top:14px;border:1px solid #f28b82;border-radius:8px;padding:14px 16px;background:rgba(201,74,74,.04);' }, [
				E('h3', { 'style': 'margin-top:0;color:#c94a4a;' }, _('彻底卸载不死 Web U-Boot（危险 · 恢复纯原厂）')),
				E('p', {}, _('擦除 B 槽启动校验头（b_header，128 KiB）后重启。路由器将彻底退回纯原厂单槽启动，不死 Web U-Boot 入口失效，此后无法通过 Reset 键免拆返回 ImmortalWrt，仅适用于送修或永久弃用第三方固件。')),
				E('p', {}, [
					E('strong', {}, _('卸载就绪状态：')),
					E('span', {
						'style': uninstallReady ? 'color:#b45309;font-weight:bold;' : 'color:#c94a4a;font-weight:bold;'
					}, uninstallReady ? _('就绪（b_header 128 KiB 可写）') : _('未就绪：') + ((data && data.uninstall_reason) || _('未知')))
				]),
				E('div', { 'class': 'cbi-page-actions' }, [
					E('button', {
						'id': 'sr-btn-uninstall-uboot',
						'class': 'btn cbi-button-negative',
						'disabled': uninstallReady ? null : 'disabled',
						'click': ui.createHandlerFn(this, 'handleUninstallUboot')
					}, _('彻底卸载不死 U-Boot 并切回原厂'))
				])
			])
		]);
	},

	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
