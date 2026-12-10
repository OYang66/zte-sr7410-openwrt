'use strict';
'require view';
'require rpc';
'require ui';

var callUsbStatus = rpc.declare({ object: 'luci.sr7410-extra', method: 'usb_status' });
var callUsbAct    = rpc.declare({ object: 'luci.sr7410-extra', method: 'usb_action', params: ['action', 'device'] });
var callSetSmb    = rpc.declare({ object: 'luci.sr7410-extra', method: 'set_samba', params: ['enabled', 'name', 'path', 'readonly'] });
var callSetFtp    = rpc.declare({ object: 'luci.sr7410-extra', method: 'set_ftp', params: ['enabled'] });

function mkToggle(checked) {
	var inp = E('input', { 'type': 'checkbox', 'style': 'position:absolute;opacity:0;width:0;height:0;' });
	inp.checked = !!checked;
	var knob = E('span', { 'style': 'position:absolute;top:3px;left:' + (checked ? '25px' : '3px') + ';width:20px;height:20px;border-radius:50%;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.28);transition:left .18s;' });
	var trk = E('span', { 'style': 'position:relative;display:inline-block;width:48px;height:26px;border-radius:13px;cursor:pointer;background:' + (checked ? '#2593fc' : '#94a3b8') + ';transition:background .18s;' }, [inp, knob]);
	trk.addEventListener('click', function() {
		inp.checked = !inp.checked;
		trk.style.background = inp.checked ? '#2593fc' : '#94a3b8';
		knob.style.left = inp.checked ? '25px' : '3px';
	});
	return { el: trk, input: inp };
}

return view.extend({
	load: function() { return callUsbStatus(); },
	render: function(st) {
		st = st || {};
		var devs = st.devices || [];
		var rows = devs.map(function(d) {
			return E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td' }, d.device + (d.label ? ' (' + d.label + ')' : '')),
				E('td', { 'class': 'td' }, d.fstype),
				E('td', { 'class': 'td' }, d.mountpoint || _('未挂载')),
				E('td', { 'class': 'td' }, d.usage || '-'),
				E('td', { 'class': 'td' }, [
					d.mountpoint
						? E('button', { 'class': 'btn cbi-button-negative', 'click': function() { callUsbAct('umount', d.device).then(function() { location.reload(); }); } }, _('安全弹出'))
						: E('button', { 'class': 'btn cbi-button-positive', 'click': function() { callUsbAct('mount', d.device).then(function() { location.reload(); }); } }, _('挂载'))
				])
			]);
		});

		var tgSmb = mkToggle(st.samba_running);
		var tgRo  = mkToggle(st.samba_readonly);
		var tgFtp = mkToggle(st.ftp_running);
		var inpName = E('input', { 'type': 'text', 'class': 'cbi-input-text', 'value': st.samba_name || 'SR7410-USB' });
		var inpPath = E('input', { 'type': 'text', 'class': 'cbi-input-text', 'value': st.samba_path || '/mnt' });
		var btnStyle = 'min-width:130px;height:36px;border-radius:18px;background:#2593fc;border-color:#2593fc;color:#fff;font-weight:600;cursor:pointer;';

		return E('div', { 'class': 'cbi-map', 'style': 'max-width:880px;' }, [
			E('h2', {}, _('USB 3.0 存储与文件共享（Samba / FTP）')),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('USB 设备（支持 ext4 / FAT32 / exFAT / NTFS）')),
				rows.length ? E('table', { 'class': 'table' }, [
					E('tr', { 'class': 'tr table-titles' }, [
						E('th', { 'class': 'th' }, _('分区')), E('th', { 'class': 'th' }, _('文件系统')),
						E('th', { 'class': 'th' }, _('挂载点')), E('th', { 'class': 'th' }, _('容量')), E('th', { 'class': 'th' }, _('操作'))
					])
				].concat(rows)) : E('p', { 'style': 'opacity:.75;' }, _('未检测到已插入的 USB 存储设备。'))
			]),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;margin-top:16px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('Samba (SMB3 / ksmbd 局域网共享)')),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [E('span', {}, _('开启 Samba 共享（\\\\192.168.5.1）')), tgSmb.el]),
				E('div', { 'style': 'display:flex;gap:14px;align-items:center;padding:8px 0;flex-wrap:wrap;' }, [
					E('span', {}, _('共享名称：')), inpName, E('span', {}, _('共享目录：')), inpPath
				]),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [E('span', {}, _('仅只读访问')), tgRo.el]),
				E('div', { 'style': 'text-align:center;margin-top:12px;' }, [
					E('button', { 'class': 'btn', 'style': btnStyle, 'click': function() {
						callSetSmb(tgSmb.input.checked, inpName.value, inpPath.value, tgRo.input.checked).then(function() {
							ui.addNotification(null, E('p', {}, _('Samba 配置已生效。')), 'info');
							setTimeout(function() { location.reload(); }, 1200);
						});
					} }, _('提交'))
				])
			]),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;margin-top:16px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('FTP 文件共享 (vsftpd)')),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [E('span', {}, _('开启 FTP 服务（ftp://192.168.5.1，目录 /mnt）')), tgFtp.el]),
				E('div', { 'style': 'text-align:center;margin-top:12px;' }, [
					E('button', { 'class': 'btn', 'style': btnStyle, 'click': function() {
						callSetFtp(tgFtp.input.checked).then(function() {
							ui.addNotification(null, E('p', {}, _('FTP 配置已生效。')), 'info');
							setTimeout(function() { location.reload(); }, 1200);
						});
					} }, _('提交'))
				])
			])
		]);
	},
	handleSaveApply: null, handleSave: null, handleReset: null
});
