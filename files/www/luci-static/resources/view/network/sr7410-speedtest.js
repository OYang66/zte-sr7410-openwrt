'use strict';
'require view';
'require rpc';
'require ui';

var callSpdStatus = rpc.declare({ object: 'luci.sr7410-extra', method: 'speedtest_status' });
var callSetHb     = rpc.declare({ object: 'luci.sr7410-extra', method: 'set_homebox', params: ['enabled', 'port'] });
var callSetIperf  = rpc.declare({ object: 'luci.sr7410-extra', method: 'set_iperf3', params: ['enabled'] });
var callRunWan    = rpc.declare({ object: 'luci.sr7410-extra', method: 'run_wan_speedtest' });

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
	load: function() { return callSpdStatus(); },
	render: function(st) {
		st = st || {};
		var tgHb = mkToggle(st.homebox_running);
		var tgIp = mkToggle(st.iperf3_running);
		var port = st.homebox_port || '3300';
		var host = window.location.hostname || st.lan_ip || '192.168.5.1';
		var hbUrl = 'http://' + host + ':' + port + '/';
		var logPre = E('pre', { 'style': 'background:#0f172a;color:#e2e8f0;padding:14px;border-radius:8px;min-height:110px;max-height:320px;overflow:auto;font-size:12px;' },
			st.wan_log || _('点击下方「开始外网满速测速」直接从路由器 2.5G WAN 口测试真实外网上下行速率。'));
		var btnStyle = 'min-width:140px;height:36px;border-radius:18px;background:#2593fc;border-color:#2593fc;color:#fff;font-weight:600;cursor:pointer;';

		var btnWan = E('button', { 'class': 'btn', 'style': btnStyle }, _('开始全球网测'));
		var polling = false, timer = null, requestTimer = null, task = '', deadline = 0;
		var generation = 0, alive = true, statusRequest = null;
		function stopPolling() {
			polling = false;
			generation++;
			if (timer != null) window.clearTimeout(timer);
			if (requestTimer != null) window.clearTimeout(requestTimer);
			timer = requestTimer = null;
			btnWan.disabled = !alive;
		}
		function fail(err) {
			if (!alive) return;
			stopPolling();
			ui.addNotification(null, E('p', {}, _('测速失败：') + (err && err.message ? err.message : String(err))), 'error');
		}
		function refresh() {
			if (!alive || !polling || !btnWan.isConnected) { stopPolling(); return; }
			if (Date.now() > deadline) { fail(new Error(_('等待测速超时。'))); return; }
			var run = generation;
			var watchdog = window.setTimeout(function() {
				if (alive && polling && run === generation) fail(new Error(_('状态请求超时。')));
			}, 15000);
			requestTimer = watchdog;
			if (statusRequest) {
				var resume = function() {
					window.clearTimeout(watchdog);
					if (requestTimer === watchdog) requestTimer = null;
					if (alive && polling && run === generation) refresh();
				};
				statusRequest.then(resume, resume);
				return;
			}
			statusRequest = callSpdStatus().then(function(cur) {
				if (!alive || !polling || run !== generation) return;
				if (!cur || cur.wan_task !== task) throw new Error(_('测速任务已变化，请重新查看状态。'));
				if (cur.wan_log) logPre.textContent = cur.wan_log;
				if (!cur.wan_busy) {
					if (cur.wan_result !== '0') throw new Error(_('测速未正常完成，请查看日志。'));
					stopPolling();
				} else {
					timer = window.setTimeout(refresh, 1000);
				}
			}).catch(function(err) {
				if (alive && run === generation) fail(err);
			}).finally(function() {
				window.clearTimeout(watchdog);
				if (requestTimer === watchdog) requestTimer = null;
				statusRequest = null;
			});
		}
		btnWan.addEventListener('click', function() {
			if (!alive || btnWan.disabled) return;
			var run = ++generation;
			btnWan.disabled = true;
			logPre.textContent = _('正在启动全球网测…');
			callRunWan().then(function(res) {
				if (!alive || run !== generation) return;
				if (!res || !res.ok || !res.task) throw new Error((res && res.error) || _('无法启动测速。'));
				task = res.task;
				deadline = Date.now() + 150000;
				polling = true;
				refresh();
			}).catch(function(err) {
				if (alive && run === generation) fail(err);
			});
		});
		window.addEventListener('pagehide', function() { alive = false; stopPolling(); });
		window.addEventListener('pageshow', function() { alive = true; stopPolling(); });

		return E('div', { 'class': 'cbi-map', 'style': 'max-width:880px;' }, [
			E('h2', {}, _('满速测速（Homebox 局域网 + 全球网测外网 + iperf3）')),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('① 局域网满速测速（Homebox Web 测速，跑满 Wi-Fi 7 / 2.5G）')),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [
					E('span', {}, _('开启 Homebox 服务（端口 ' + port + '）')), tgHb.el
				]),
				E('div', { 'style': 'display:flex;gap:12px;margin-top:12px;flex-wrap:wrap;' }, [
					E('button', { 'class': 'btn', 'style': btnStyle, 'click': function() {
						callSetHb(tgHb.input.checked, port).then(function(res) {
							if (!res || res.ok === false) {
								ui.addNotification(null, E('p', {}, _('保存失败：') + ((res && res.error) || _('无法修改 Homebox 服务状态。'))), 'error');
								return;
							}
							ui.addNotification(null, E('p', {}, _('Homebox 状态已更新。')), 'info');
							setTimeout(function() { location.reload(); }, 1000);
						}).catch(function(err) {
							ui.addNotification(null, E('p', {}, _('保存失败：') + (err && err.message ? err.message : String(err))), 'error');
						});
					} }, _('保存开关')),
					E('a', { 'class': 'btn cbi-button-positive', 'href': hbUrl, 'target': '_blank', 'style': 'line-height:34px;border-radius:18px;padding:0 18px;' }, _('打开 Homebox 局域网测速页 ↗'))
				])
			]),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;margin-top:16px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('② 外网宽带满速测速（中国信通院 · 全球网测，自动选择本省最近节点）')),
				E('p', { 'style': 'margin:4px 0 10px;padding:8px 12px;border-left:3px solid #f59e0b;background:#fffbeb;color:#92400e;border-radius:4px;font-size:13px;line-height:1.6;' },
					_('提示：本机测速由路由器 CPU 收发数据，不走转发流量的 NPU 硬件卸载；只有测速期间的 CPU 采样才能确认是否达到算力上限。对比原厂时请保持相同终端、节点和接入方式。要验证 1100 Mbps，请使用协商到 2.5G 的 WAN 和 LAN1，或支持 160MHz 的高速无线终端；千兆网卡和 LAN2～LAN4 无法验证超过 1000 Mbps 的吞吐。')),
				logPre,
				E('div', { 'style': 'display:flex;gap:12px;margin-top:10px;' }, [
					btnWan
				])
			]),

			E('div', { 'class': 'cbi-section', 'style': 'padding:18px 22px;margin-top:16px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('③ iperf3 专业测速服务端')),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [
					E('span', {}, _('开启 iperf3 -s（客户端运行：iperf3 -c ' + host + ' -P 4）')), tgIp.el
				]),
				E('div', { 'style': 'margin-top:10px;' }, [
					E('button', { 'class': 'btn', 'style': btnStyle, 'click': function() {
						callSetIperf(tgIp.input.checked).then(function(res) {
							if (!res || res.ok === false) {
								ui.addNotification(null, E('p', {}, _('保存失败：') + ((res && res.error) || _('无法修改 iperf3 状态。'))), 'error');
								return;
							}
							ui.addNotification(null, E('p', {}, _('iperf3 服务端状态已更新。')), 'info');
							setTimeout(function() { location.reload(); }, 800);
						}).catch(function(err) {
							ui.addNotification(null, E('p', {}, _('保存失败：') + (err && err.message ? err.message : String(err))), 'error');
						});
					} }, _('保存开关'))
				])
			])
		]);
	},
	handleSaveApply: null, handleSave: null, handleReset: null
});
