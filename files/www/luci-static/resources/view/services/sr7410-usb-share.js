'use strict';
'require view';
'require rpc';
'require ui';

var callUsbStatus  = rpc.declare({ object: 'luci.sr7410-extra', method: 'usb_status' });
var callUsbAct     = rpc.declare({ object: 'luci.sr7410-extra', method: 'usb_action', params: ['action', 'device'] });
var callUsbExtroot = rpc.declare({ object: 'luci.sr7410-extra', method: 'usb_extroot', params: ['mode', 'device', 'size_gb'] });
var callSetSmb     = rpc.declare({ object: 'luci.sr7410-extra', method: 'set_samba', params: ['enabled', 'name', 'path', 'readonly'] });
var callSetFtp     = rpc.declare({ object: 'luci.sr7410-extra', method: 'set_ftp', params: ['enabled'] });

var statusInFlight = null;
var actionInFlight = null;
var operationEpoch = 0;
var renderSequence = 0;
var disposeActiveView = null;

function deadline(promise, milliseconds) {
	return new Promise(function(resolve, reject) {
		var timer = setTimeout(function() { reject(new Error(_('USB 请求超时，结果未知；请读取状态，不要重复操作。'))); }, milliseconds);
		promise.then(function(value) { clearTimeout(timer); resolve(value); }, function(error) { clearTimeout(timer); reject(error); });
	});
}

function readUsbStatus() {
	if (!statusInFlight) {
		var epoch = operationEpoch;
		var request = Promise.resolve().then(function() { return callUsbStatus(); }).then(function(data) {
			return data && typeof data === 'object' ? Object.assign({}, data, { _usbEpoch: epoch }) : data;
		});
		statusInFlight = request;
		request.then(function() { if (statusInFlight === request) statusInFlight = null; }, function() { if (statusInFlight === request) statusInFlight = null; });
	}
	return deadline(statusInFlight, 20000);
}

function mkToggle(checked) {
	var inp = E('input', { 'type': 'checkbox', 'style': 'position:absolute;opacity:0;width:0;height:0;' });
	var knob = E('span', { 'style': 'position:absolute;top:3px;left:3px;width:20px;height:20px;border-radius:50%;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.28);transition:left .18s;' });
	var trk = E('span', { 'style': 'position:relative;display:inline-block;width:48px;height:26px;border-radius:13px;cursor:pointer;background:#94a3b8;transition:background .18s;' }, [inp, knob]);
	function setChecked(value) {
		inp.checked = !!value;
		trk.style.background = inp.checked ? '#2593fc' : '#94a3b8';
		knob.style.left = inp.checked ? '25px' : '3px';
	}
	setChecked(checked);
	trk.addEventListener('click', function() { setChecked(!inp.checked); });
	return { el: trk, input: inp, setChecked: setChecked };
}

return view.extend({
	load: function() {
		return readUsbStatus().then(function(status) {
			if (!status || status.ok !== true || !Array.isArray(status.devices)) throw new Error(status && status.error || _('未取得 USB 设备状态'));
			return status;
		}).catch(function(error) { return { ok: false, error: error.message || String(error) }; });
	},
	render: function(st) {
		st = st || {};
		if (disposeActiveView) disposeActiveView();
		var sequence = ++renderSequence;
		var data = st, localBusy = false, unknown = st.ok !== true || !Array.isArray(st.devices);
		var expectedTask = null, notifiedTask = null, timer = null, disposed = false, root;
		var buttons = [], serviceButtons = [], table = E('div', { 'id': 'usb-device-list' });
		var state = E('div', { 'id': 'usb-job-state', 'role': 'status', 'aria-live': 'polite' });
		var extrootState = E('div', { 'id': 'usb-extroot-state', 'style': 'margin:8px 0;padding:10px 12px;border-radius:8px;background:#f8fafc;border:1px solid #e2e8f0;' });
		var extMode = 'split';
		var btnModeSplit = E('button', { 'id': 'usb-extroot-mode-split', 'type': 'button', 'class': 'btn', 'click': function() { extMode = 'split'; syncExtModeUi(data.extroot || {}); } }, _('模式一：清空整盘自动双分区（推荐）'));
		var btnModePart  = E('button', { 'id': 'usb-extroot-mode-part', 'type': 'button', 'class': 'btn', 'click': function() { extMode = 'part'; syncExtModeUi(data.extroot || {}); } }, _('模式二：仅使用指定独立分区'));
		var selDisk = E('select', { 'id': 'usb-extroot-disk', 'class': 'cbi-input-select' });
		var inpSizeGb = E('input', { 'id': 'usb-extroot-size', 'type': 'number', 'min': '1', 'max': '512', 'step': '1', 'class': 'cbi-input-text', 'value': '8', 'style': 'width:90px;' });
		var selPart = E('select', { 'id': 'usb-extroot-part', 'class': 'cbi-input-select' });
		var splitBox = E('div', { 'id': 'usb-extroot-split-box', 'style': 'margin-top:10px;' });
		var partBox  = E('div', { 'id': 'usb-extroot-part-box', 'style': 'margin-top:10px;display:none;' });
		var chkConfirm = E('input', { 'id': 'usb-extroot-confirm', 'type': 'checkbox', 'style': 'margin-right:8px;' });
		var extWarn = E('div', { 'id': 'usb-extroot-warn', 'style': 'margin-top:10px;padding:10px 12px;border-radius:6px;background:#fef2f2;border:1px solid #fecaca;color:#991b1b;font-size:13px;' });
		var extApplyBtn = E('button', { 'id': 'usb-extroot-apply', 'type': 'button', 'class': 'btn', 'style': 'min-width:150px;height:36px;border-radius:18px;background:#2593fc;border-color:#2593fc;color:#fff;font-weight:600;cursor:pointer;', 'click': function() { return operateExtroot(extMode); } }, _('一键执行扩容配置'));
		var extDisableBtn = E('button', { 'id': 'usb-extroot-disable', 'type': 'button', 'class': 'btn', 'style': 'margin-left:10px;', 'click': function() { return operateExtroot('disable'); } }, _('关闭扩容（退回机内闪存）'));
		var smbTitle = E('span', { 'id': 'usb-samba-title' }, '');
		var ftpTitle = E('span', { 'id': 'usb-ftp-title' }, '');
		var tgSmb = mkToggle(st.samba_running);
		var tgRo  = mkToggle(st.samba_readonly);
		var tgFtp = mkToggle(st.ftp_running);
		function syncServiceUi(source) {
			smbTitle.textContent = _('开启 Samba 共享') + ' (' + (source.lan_ip ? '\\\\' + source.lan_ip : _('当前 LAN 地址')) + ')';
			ftpTitle.textContent = _('开启 FTP 服务') + ' (' + (source.lan_ip ? 'ftp://' + source.lan_ip : _('当前 LAN 地址')) + ')';
			if (typeof source.samba_running === 'boolean') tgSmb.setChecked(source.samba_running);
			if (typeof source.ftp_running === 'boolean') tgFtp.setChecked(source.ftp_running);
		}
		syncServiceUi(st);
		function alive() { return !disposed && sequence === renderSequence && root && root.isConnected; }
		function dispose() { disposed = true; if (timer != null) clearTimeout(timer); timer = null; }
		disposeActiveView = dispose;
		if (typeof window !== 'undefined') window.addEventListener('pagehide', dispose, { once: true });

		function schedule() {
			if (timer != null) clearTimeout(timer);
			if ((!data.busy && !actionInFlight) || disposed) return;
			timer = setTimeout(function() {
				timer = null;
				if (alive()) refresh();
			}, data.job && data.job.phase === 'timed_out' ? 3000 : 1000);
		}
		function notify(message, level) { ui.addNotification(null, E('p', {}, message), level); }
		function refresh() {
			return readUsbStatus().then(function(next) {
				if (!alive()) return;
				if (!next || next.ok !== true || !Array.isArray(next.devices))
					throw new Error(next && next.error || _('未取得 USB 设备状态'));
				if (actionInFlight) { schedule(); return; }
				if (next._usbEpoch !== operationEpoch) return refresh();
				data = next; unknown = false;
				syncServiceUi(next);
				var job = next.job || {};
				if (expectedTask && job.task_id !== expectedTask) {
					unknown = true;
					notify(_('任务标识不一致，未确认此前操作的结果；不要重复挂载或直接拔盘。'), 'error');
					expectedTask = null;
				} else if (expectedTask && !job.running && job.phase !== 'pending') {
					if (notifiedTask !== expectedTask) {
						notify(job.phase === 'done' && job.ok === true ? _('USB 操作已由后端状态确认。卸载仅针对所选分区，拔盘前须确认其他分区也已卸载。') : job.error || _('USB 操作失败，结果未确认。'), job.phase === 'done' && job.ok === true ? 'info' : 'error');
						notifiedTask = expectedTask;
					}
					expectedTask = null;
				}
				update(); schedule();
			}).catch(function(error) {
				if (!alive()) return;
				unknown = true;
				state.textContent = error.message || String(error);
				buttons.concat(serviceButtons).forEach(function(button) { button.disabled = true; });
				if (timer != null) clearTimeout(timer);
				timer = null;
			});
		}
		function runAsyncUsb(rpcFn) {
			if (localBusy || data.busy || unknown || actionInFlight) return Promise.resolve();
			localBusy = true;
			operationEpoch++;
			buttons.concat(serviceButtons).forEach(function(button) { button.disabled = true; });
			var request = Promise.resolve().then(rpcFn);
			actionInFlight = request;
			request.then(function() { operationEpoch++; if (actionInFlight === request) actionInFlight = null; }, function() { operationEpoch++; if (actionInFlight === request) actionInFlight = null; });
			return deadline(request, 8000).then(function(result) {
				if (!alive()) return;
				if (!result || result.ok !== true) throw new Error(result && result.error || _('USB 操作提交失败'));
				if (result.pending !== true || !result.task_id) throw new Error(_('后端未返回可核对的任务，未确认操作成功。'));
				expectedTask = result.task_id;
				state.textContent = _('任务已提交，等待后端确认；请勿重复操作或拔盘。');
			}).catch(function(error) {
				if (alive()) { unknown = true; notify(error.message || String(error), 'error'); }
			}).then(function() {
				if (alive()) return refresh();
			}).finally(function() {
				localBusy = false;
				if (alive()) update();
			});
		}
		function operate(action, device) {
			return runAsyncUsb(function() { return callUsbAct(action, device); });
		}
		function operateExtroot(mode) {
			if (mode === 'disable') {
				return runAsyncUsb(function() { return callUsbExtroot('disable', '-', ''); });
			}
			if (!chkConfirm.checked) {
				notify(_('请先勾选下方的格式化确认框后再开始扩容。'), 'error');
				return Promise.resolve();
			}
			if (mode === 'split') {
				var dev = selDisk.value || '';
				var sz = String(inpSizeGb.value || '').trim();
				if (!dev) { notify(_('未检测到可整盘初始化的 USB 磁盘。'), 'error'); return Promise.resolve(); }
				if (!/^[1-9][0-9]*$/.test(sz) || Number(sz) > 512) { notify(_('扩容容量请填写 1 ~ 512 之间的整数（GiB）。'), 'error'); return Promise.resolve(); }
				chkConfirm.checked = false;
				return runAsyncUsb(function() { return callUsbExtroot('split', dev, sz); });
			}
			var pdev = selPart.value || '';
			if (!pdev) { notify(_('未检测到可用作扩容的 USB 分区。'), 'error'); return Promise.resolve(); }
			chkConfirm.checked = false;
			return runAsyncUsb(function() { return callUsbExtroot('part', pdev, ''); });
		}
		function submitService(call, label) {
			if (localBusy || data.busy || unknown || actionInFlight) return Promise.resolve();
			localBusy = true; operationEpoch++; update();
			var request = Promise.resolve().then(call);
			actionInFlight = request;
			request.then(function() { operationEpoch++; if (actionInFlight === request) actionInFlight = null; }, function() { operationEpoch++; if (actionInFlight === request) actionInFlight = null; });
			return deadline(request, 8000).then(function(result) {
				if (!result || result.ok !== true) throw new Error(result && result.error || label + _('配置失败'));
				if (alive()) notify(label + _('配置命令已执行；服务进程状态仅供参考，尚未验证共享访问。'), 'info');
			}).catch(function(error) { if (alive()) notify(error.message || String(error), 'error'); }).then(function() {
				if (alive()) return refresh();
			}).finally(function() { localBusy = false; if (alive()) update(); });
		}
		function update() {
			buttons = [];
			serviceButtons.forEach(function(button) { button.disabled = localBusy || data.busy || unknown || !!actionInFlight; });
			var job = data.job || {};
			if (!unknown) state.textContent = job.error || (data.busy ? _('USB 任务仍在运行，其他操作已锁定。') : _('设备列表只读系统元数据；不会自动探测磁盘。'));
			else if (data.error) state.textContent = data.error;
			var rows = (data.devices || []).map(function(d, index) {
				var mount = E('button', { 'id': 'usb-action-' + index, 'class': 'btn', 'click': function() { return operate(d.mountpoint ? 'umount' : 'mount', d.device); } }, d.mountpoint ? _('卸载分区') : _('挂载'));
				var probe = E('button', { 'id': 'usb-probe-' + index, 'class': 'btn', 'click': function() { return operate('probe', d.device); } }, _('识别文件系统'));
				var blocked = localBusy || data.busy || unknown || !!actionInFlight;
				mount.disabled = blocked || (!d.mountpoint && !!d.has_partitions) || d.mount_count > 1;
				probe.disabled = blocked;
				buttons.push(mount, probe);
				var bytes = Number(d.size_sectors) * 512;
				var size = Number.isFinite(bytes) && bytes >= 0 ? (bytes / 1073741824).toFixed(2) + ' GiB' : '-';
				return E('tr', { 'class': 'tr' }, [
					E('td', { 'class': 'td' }, d.device + (d.label ? ' (' + d.label + ')' : '') + (d.has_partitions ? _('（整盘含分区，请选分区）') : '')),
					E('td', { 'class': 'td' }, (d.fstype || 'unknown') + (d.probe_error ? '：' + d.probe_error : '')),
					E('td', { 'class': 'td' }, d.mountpoint || _('未挂载')),
					E('td', { 'class': 'td' }, size), E('td', { 'class': 'td' }, [mount, probe])
				]);
			});
			if (rows.length) table.replaceChildren(E('table', { 'class': 'table' }, [E('tr', { 'class': 'tr table-titles' }, [
				E('th', {}, _('设备/分区')), E('th', {}, _('文件系统（缓存）')), E('th', {}, _('挂载点')), E('th', {}, _('容量（系统元数据）')), E('th', {}, _('操作'))
			])].concat(rows)));
			else table.replaceChildren(E('p', {}, unknown ? _('设备状态未知，不能据此判断没有硬盘。') : _('未发现 USB 存储设备节点。')));

			var ext = data.extroot || {};
			var extMsg = '';
			if (unknown) extMsg = _('扩容状态未知；请先读取设备状态。');
			else if (ext.active && ext.configured) extMsg = _('当前已启用 USB 扩容（/overlay 来自 ') + (ext.overlay_source || 'USB') + ' · ' + (ext.overlay_fstype || 'ext4') + '）。';
			else if (ext.active && !ext.configured) extMsg = _('当前正运行在 USB 扩容上（') + (ext.overlay_source || 'USB') + _('），但配置已关闭，重启路由器后将退回机内闪存。');
			else if (!ext.active && ext.configured) extMsg = _('已完成 USB 扩容配置（UUID: ') + (ext.configured_uuid || '-') + _('），请重启路由器使扩容生效。');
			else extMsg = _('当前使用机内内置闪存（') + (ext.overlay_source || '/dev/mtdblock7') + '）。';
			if (!unknown && ext.tools_ready === false) extMsg += ' ' + _('（提示：当前系统缺少 sfdisk / mke2fs / mkfs.exfat 工具，需升级 V5R22+ 固件或补齐工具包）');
			extrootState.textContent = extMsg;

			var wholeDisks = (data.devices || []).filter(function(d) {
				if (typeof d.is_partition === 'boolean') return !d.is_partition;
				return !/[0-9]$/.test(d.device || '');
			});
			var partDisks = (data.devices || []).filter(function(d) {
				if (typeof d.is_partition === 'boolean') return d.is_partition;
				return /[0-9]$/.test(d.device || '');
			});
			var prevDisk = selDisk.value, prevPart = selPart.value;
			if (wholeDisks.length) {
				selDisk.replaceChildren.apply(selDisk, wholeDisks.map(function(d) {
					var gb = (Number(d.size_sectors) * 512 / 1073741824).toFixed(2);
					return E('option', { 'value': d.device }, d.device + ' (' + gb + ' GiB)');
				}));
				selDisk.value = wholeDisks.some(function(d) { return d.device === prevDisk; }) ? prevDisk : wholeDisks[0].device;
			} else {
				selDisk.replaceChildren(E('option', { 'value': '' }, _('无可用整盘')));
				selDisk.value = '';
			}
			if (partDisks.length) {
				selPart.replaceChildren.apply(selPart, partDisks.map(function(d) {
					var gb = (Number(d.size_sectors) * 512 / 1073741824).toFixed(2);
					return E('option', { 'value': d.device }, d.device + ' (' + gb + ' GiB' + (d.mountpoint ? _(' · 已挂载，需先卸载') : '') + ')');
				}));
				selPart.value = partDisks.some(function(d) { return d.device === prevPart; }) ? prevPart : partDisks[0].device;
			} else {
				selPart.replaceChildren(E('option', { 'value': '' }, _('无可用分区')));
				selPart.value = '';
			}
			buttons.push(extApplyBtn, extDisableBtn, btnModeSplit, btnModePart);
			syncExtModeUi(ext);
		}
		function syncExtModeUi(ext) {
			var blocked = localBusy || data.busy || unknown || !!actionInFlight;
			var isSplit = extMode === 'split';
			splitBox.style.display = isSplit ? 'block' : 'none';
			partBox.style.display = isSplit ? 'none' : 'block';
			btnModeSplit.style.background = isSplit ? '#2593fc' : '';
			btnModeSplit.style.color = isSplit ? '#fff' : '';
			btnModePart.style.background = !isSplit ? '#2593fc' : '';
			btnModePart.style.color = !isSplit ? '#fff' : '';
			extWarn.textContent = isSplit
				? _('⚠️ 高危提示：模式一会彻底清空所选整块 U 盘的全部数据！第 1 分区按输入容量划出并格为 ext4 用作系统扩容，剩余全部空间格为 exFAT 供局域网共享。')
				: _('提示：模式二仅清空并格式化所选独立分区为 ext4 用作系统扩容（要求未挂载且 ≥ 512 MiB），不会改动同盘其他分区数据。');
			extApplyBtn.disabled = blocked || (ext && ext.tools_ready === false) || (isSplit ? !selDisk.value : !selPart.value);
			extDisableBtn.disabled = blocked || (!ext || (!ext.active && !ext.configured));
			btnModeSplit.disabled = blocked;
			btnModePart.disabled = blocked;
		}
		splitBox.replaceChildren(E('div', { 'style': 'display:flex;gap:12px;align-items:center;flex-wrap:wrap;' }, [
			E('span', {}, _('选择整块 USB 磁盘：')), selDisk,
			E('span', {}, _('划给扩容的空间 (GiB)：')), inpSizeGb
		]));
		partBox.replaceChildren(E('div', { 'style': 'display:flex;gap:12px;align-items:center;flex-wrap:wrap;' }, [
			E('span', {}, _('选择目标分区：')), selPart
		]));
		update();
		var refreshButton = E('button', { 'id': 'usb-refresh', 'class': 'btn', 'click': refresh }, _('读取设备状态（不探测磁盘）'));

		var inpName = E('input', { 'type': 'text', 'class': 'cbi-input-text', 'value': st.samba_name || 'SR7410-USB' });
		var inpPath = E('input', { 'type': 'text', 'class': 'cbi-input-text', 'value': st.samba_path || '/mnt' });
		var btnStyle = 'min-width:130px;height:36px;border-radius:18px;background:#2593fc;border-color:#2593fc;color:#fff;font-weight:600;cursor:pointer;';

		var smbButton = E('button', { 'id': 'usb-samba-submit', 'class': 'btn', 'style': btnStyle, 'click': function() {
			return submitService(function() { return callSetSmb(tgSmb.input.checked, inpName.value, inpPath.value, tgRo.input.checked); }, 'Samba');
		} }, _('提交'));
		var ftpButton = E('button', { 'id': 'usb-ftp-submit', 'class': 'btn', 'style': btnStyle, 'click': function() {
			return submitService(function() { return callSetFtp(tgFtp.input.checked); }, 'FTP');
		} }, _('提交'));
		serviceButtons = [smbButton, ftpButton];

		root = E('div', { 'class': 'cbi-map', 'style': 'max-width:880px;' }, [
			E('h2', {}, _('USB 3.0 存储与文件共享（Samba / FTP）')),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('USB 设备（支持 ext4 / FAT32 / exFAT / NTFS）')),
				refreshButton, state, table,
				E('p', {}, _('不会自动 blkid/df，也不会盲目重试。超时不等于已取消；底层任务结束前保持锁定。卸载仅针对所选分区，不关闭 USB 端口。'))
			]),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;margin-top:16px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('USB 系统空间扩容（Extroot · 双模式可选）')),
				extrootState,
				E('div', { 'style': 'display:flex;gap:10px;flex-wrap:wrap;margin-top:10px;' }, [btnModeSplit, btnModePart]),
				splitBox,
				partBox,
				extWarn,
				E('label', { 'style': 'display:flex;align-items:center;margin-top:10px;cursor:pointer;' }, [
					chkConfirm, E('span', {}, _('我已确认上述格式化风险并备份重要数据'))
				]),
				E('div', { 'style': 'margin-top:12px;' }, [extApplyBtn, extDisableBtn])
			]),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;margin-top:16px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('Samba (SMB3 / ksmbd 局域网共享)')),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [smbTitle, tgSmb.el]),
				E('div', { 'style': 'display:flex;gap:14px;align-items:center;padding:8px 0;flex-wrap:wrap;' }, [
					E('span', {}, _('共享名称：')), inpName, E('span', {}, _('共享目录：')), inpPath
				]),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [E('span', {}, _('仅只读访问')), tgRo.el]),
				E('div', { 'style': 'text-align:center;margin-top:12px;' }, [
					smbButton
				])
			]),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;margin-top:16px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('FTP 文件共享 (vsftpd)')),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [ftpTitle, tgFtp.el]),
				E('div', { 'style': 'text-align:center;margin-top:12px;' }, [
					ftpButton
				])
			])
		]);
		update(); schedule();
		return root;
	},
	handleSaveApply: null, handleSave: null, handleReset: null
});
