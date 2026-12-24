'use strict';
'require view';
'require rpc';
'require ui';

var callStatus = rpc.declare({ object: 'luci.sr7410-cpu', method: 'status' });
var callSet = rpc.declare({ object: 'luci.sr7410-cpu', method: 'set', params: ['frequency', 'confirm'] });
var frequencies = [1000000, 1100000, 1200000, 1300000, 1400000];
var errors = {
	unsupported_frequency: _('当前内核未提供这个频率档位，需要配套内核支持，不能仅靠后台解锁。'),
	watchdog_unavailable: _('硬件看门狗未运行，无法在整机卡死时自动重启，因此禁止超频。'),
	storage_unavailable: _('没有可用的持久存储，无法可靠保存失败回退标记。'),
	unclean_restart: _('检测到超频期间异常重启或断电，已取消超频并回退 1.0 GHz。'),
	apply_failed: _('频率写入或读回失败，已尝试恢复 1.0 GHz，请查看实际运行状态。'),
	restore_failed: _('无法确认已恢复 1.0 GHz，不要继续超频，请查看实际运行状态。'),
	invalid_state: _('保存的超频状态无效，采用 1.0 GHz 安全设置。'),
	invalid_frequency: _('只能选择 1.0、1.1、1.2、1.3 或 1.4 GHz。'),
	confirmation_required: _('启用超频前请确认风险。'),
	busy: _('另一个调频操作正在执行，请稍后刷新。'),
	backend_unavailable: _('CPU 控制后端不可用。'),
	backend_failed: _('CPU 控制后端执行失败。'),
	backend_invalid_response: _('未取得有效的 CPU 运行状态。'),
	boot_id_unavailable: _('无法读取本次启动标识，未启用超频。')
};

function errorText(code) { return errors[code] || code || _('未知错误'); }
function ghz(khz) { return typeof khz === 'number' && khz > 0 ? (khz / 1000000).toFixed(2) + ' GHz' : _('未知'); }

return view.extend({
	load: function() { return callStatus().catch(function(e) { return { error: e.message }; }); },

	render: function(initial) {
		var busy = false, data = initial || {};
		var status = E('div', { 'id': 'sr-cpu-status', 'role': 'status', 'aria-live': 'polite' });
		var select = E('select', { 'id': 'sr-cpu-frequency', 'class': 'cbi-input-select' });
		var confirm = E('input', { 'id': 'sr-cpu-confirm', 'type': 'checkbox' });
		var apply, refresh;

		function redraw(next) {
			data = next || {};
			var known = Array.isArray(data.supported_khz);
			select.replaceChildren.apply(select, frequencies.map(function(frequency) {
				var supported = known && data.supported_khz.indexOf(frequency) >= 0;
				var blocked = frequency > 1000000 && (!supported || data.guard_ready !== true);
				return E('option', {
					'value': String(frequency), 'disabled': blocked ? 'disabled' : null
				}, (frequency / 1000000).toFixed(1) + ' GHz' + (frequency === 1000000 ? _('（默认安全）') :
					!supported ? _('（内核不支持）') : blocked ? _('（保护未就绪）') : ''));
			}));
			select.value = String(frequencies.indexOf(data.requested_khz) >= 0 ? data.requested_khz : 1000000);
			if (select.selectedOptions && select.selectedOptions[0] && select.selectedOptions[0].disabled)
				select.value = '1000000';
			var phase = data.phase === 'safe' ? _('正在运行 1.0 GHz 安全设置。') :
				data.phase === 'active' ? _('超频已生效，异常重启回退标记已保存；这不代表稳定性认证。') : _('运行状态未确认。');
			status.replaceChildren(
				E('p', {}, phase),
				E('p', {}, _('当前频率：') + ghz(data.current_khz) + _('；设置上限：') + ghz(data.max_khz) + _('；保存的选择：') + ghz(data.requested_khz)),
				E('p', {}, data.guard_ready === true ? _('硬件看门狗与持久存储检查通过。') : errorText(data.guard_error || data.error || 'backend_invalid_response')),
				E('p', { 'class': 'warning' }, data.reason && ['default', 'selected'].indexOf(data.reason) < 0 ? errorText(data.reason) : '')
			);
		}

		function setBusy(value) {
			busy = value;
			select.disabled = confirm.disabled = apply.disabled = refresh.disabled = value;
		}

		function readStatus() {
			return callStatus().then(function(next) { redraw(next); }).catch(function(e) {
				redraw({ error: e.message });
				ui.addNotification(null, E('p', {}, _('刷新失败：') + e.message), 'error');
			});
		}

		apply = E('button', {
			'id': 'sr-cpu-apply', 'class': 'btn cbi-button-apply',
			'click': function() {
				if (busy) return Promise.resolve();
				var target = Number(select.value);
				if (target > 1000000 && !confirm.checked) {
					ui.addNotification(null, E('p', {}, errorText('confirmation_required')), 'error');
					return Promise.resolve();
				}
				setBusy(true);
				return callSet(target, confirm.checked).then(function(result) {
					if (!result || result.ok !== true)
						ui.addNotification(null, E('p', {}, _('应用失败：') + errorText(result && result.error)), 'error');
					else
						ui.addNotification(null, E('p', {}, target === 1000000 ? _('已恢复 1.0 GHz。') : _('频率已生效，异常重启保护标记已保存。')), 'info');
					confirm.checked = false;
					return readStatus();
				}).catch(function(e) {
					ui.addNotification(null, E('p', {}, _('请求失败：') + e.message), 'error');
					return readStatus();
				}).finally(function() { setBusy(false); });
			}
		}, _('应用频率'));
		refresh = E('button', {
			'id': 'sr-cpu-refresh', 'class': 'btn',
			'click': function() {
				if (busy) return Promise.resolve();
				setBusy(true);
				return readStatus().finally(function() { setBusy(false); });
			}
		}, _('刷新状态'));
		redraw(initial);

		return E('div', { 'class': 'cbi-map' }, [
			E('h2', {}, _('CPU 超频与启动保护')),
			E('div', { 'class': 'cbi-section' }, [
				E('h3', {}, _('实际运行状态')), status,
				E('p', {}, _('可选 1.1～1.4 GHz，默认 1.0 GHz（长期高负载稳定推荐不超过 1.3 GHz；1.4 GHz @ 881 mV 已达硬件 PWM 供电上限，满速测速/高发射功率/OpenClash 高负载下可能因压降触及稳态边界或看门狗保护重启）。每次先以默认频率启动，再在系统服务启动后应用选择；不修改 U-Boot 或启动时钟。')),
				E('div', { 'class': 'cbi-value' }, [E('label', { 'class': 'cbi-value-title', 'for': 'sr-cpu-frequency' }, _('CPU 频率')), E('div', { 'class': 'cbi-value-field' }, select)]),
				E('p', {}, E('label', { 'for': 'sr-cpu-confirm' }, [confirm, ' ', _('我理解超频可能造成卡死、重启、发热或数据损坏，并确认启用。')])),
				E('p', { 'class': 'warning' }, _('超频期间异常重启后，下次启动取消超频并保存 1.0 GHz，不循环重试。正常关机先降频并保留选择；直接断电也会保守回退。')),
				E('p', {}, _('保护依赖可工作的硬件看门狗与持久存储，不能修复供电故障、闪存损坏或尚未进入系统的引导故障。当前内核未提供的档位不可选。')),
				E('div', { 'class': 'cbi-page-actions' }, [refresh, ' ', apply])
			])
		]);
	},
	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
