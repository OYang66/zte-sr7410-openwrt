'use strict';
'require view';
'require rpc';
'require ui';

var callStatus = rpc.declare({ object: 'luci.sr7410-extra', method: 'nat_iptv_status' });
var callSetNat = rpc.declare({ object: 'luci.sr7410-extra', method: 'set_nat', params: ['fullcone'] });
var callSetMc  = rpc.declare({ object: 'luci.sr7410-extra', method: 'set_multicast', params: ['igmp_snooping', 'igmp_proxy', 'mld_proxy'] });
var callSetIptv = rpc.declare({ object: 'luci.sr7410-extra', method: 'set_iptv', params: ['enabled', 'port', 'vlan'] });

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
	load: function() { return callStatus(); },
	render: function(st) {
		st = st || {};
		var natStd = E('input', { 'type': 'radio', 'name': 'sr_nat', 'value': '0' });
		var natFc  = E('input', { 'type': 'radio', 'name': 'sr_nat', 'value': '1' });
		natStd.checked = !st.fullcone;
		natFc.checked  = !!st.fullcone;

		var natStatus = E('div', { 'id': 'sr-nat-status', 'role': 'status', 'aria-live': 'polite' });
		function showNatStatus(data) {
			var phase = data.nat_phase || 'unknown';
			var phases = {
				active: _('Fullcone IPv4 UDP 规则已运行'),
				standard: _('标准 NAT 规则已运行'),
				pending: _('等待 WAN / 防火墙就绪；暂用标准 NAT'),
				fallback: _('Fullcone 未生效，已回退标准 NAT'),
				error: _('NAT 配置或运行状态异常'),
				unknown: _('未取得 NAT 运行状态')
			};
			natStatus.replaceChildren(
				E('p', {}, phases[phase] || phases.unknown),
				E('p', {}, _('内核模块：') + (data.fullcone_mod ? _('已加载（不等于 NAT1 验证成功）') : _('未加载'))),
				E('p', {}, _('软件流表：') + (data.flow_active ? _('运行中') : _('未运行')) + _('；硬件流表：') + (data.flow_hw_active ? _('已启用') : _('未启用'))),
				E('p', { 'class': 'warning' }, data.nat_error || '')
			);
		}
		showNatStatus(st);
		var natBusy = false;
		var natButton = E('button', { 'id': 'sr-nat-submit', 'class': 'btn', 'click': function() {
			if (natBusy) return;
			natBusy = true;
			natButton.disabled = natStd.disabled = natFc.disabled = true;
			return callSetNat(natFc.checked).then(function(result) {
				if (!result || result.ok !== true)
					throw new Error(result && result.nat_error || _('NAT 应用失败，请检查运行状态和系统日志。'));
				ui.addNotification(null, E('p', {}, _('NAT 选择已保存并应用；无需为保存配置而重启路由器。')), 'info');
			}).catch(function(error) {
				ui.addNotification(null, E('p', {}, error.message || String(error)), 'error');
			}).then(function() {
				return callStatus().then(function(data) {
					showNatStatus(data);
					natStd.checked = !data.fullcone;
					natFc.checked = !!data.fullcone;
				}).catch(function(error) {
					showNatStatus({ nat_phase: 'unknown', nat_error: _('读取 NAT 状态失败：') + (error.message || String(error)) });
				});
			}).finally(function() {
				natBusy = false;
				natButton.disabled = natStd.disabled = natFc.disabled = false;
			});
		} }, _('提交'));

		var tgIgmpProxy = mkToggle(st.igmp_proxy);
		var tgIgmpSnoop = mkToggle(st.igmp_snooping);
		var tgMldProxy  = mkToggle(st.mld_proxy);
		var tgIptv      = mkToggle(st.iptv_enabled);

		var selPort = E('select', { 'class': 'cbi-input-select', 'style': 'max-width:220px;' }, [
			E('option', { 'value': 'lan-cpu1', 'selected': st.iptv_port === 'lan-cpu1' ? 'selected' : null }, 'LAN4 (1G 推荐)'),
			E('option', { 'value': 'lan-cpu2', 'selected': st.iptv_port === 'lan-cpu2' ? 'selected' : null }, 'LAN3 (1G)'),
			E('option', { 'value': 'lan-cpu0', 'selected': st.iptv_port === 'lan-cpu0' ? 'selected' : null }, 'LAN2 (1G)'),
			E('option', { 'value': 'lan1',     'selected': st.iptv_port === 'lan1'     ? 'selected' : null }, 'LAN1 (2.5G)')
		]);
		var inpVlan = E('input', { 'type': 'text', 'class': 'cbi-input-text', 'value': st.iptv_vlan || '', 'placeholder': '留空=直通，或填 VLAN ID 如 43', 'style': 'max-width:220px;' });

		var btnStyle = 'min-width:130px;height:36px;border-radius:18px;background:#2593fc;border-color:#2593fc;color:#fff;font-weight:600;cursor:pointer;';

		natButton.style.cssText = btnStyle;

		return E('div', { 'class': 'cbi-map', 'style': 'max-width:860px;' }, [
			E('h2', {}, _('NAT 类型、组播与 IPTV 配置')),

			E('div', { 'class': 'cbi-section', 'style': 'padding:20px 24px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('NAT 类型配置')),
				E('div', { 'style': 'display:flex;align-items:center;gap:28px;margin:14px 0;' }, [
					E('span', { 'style': 'font-weight:600;' }, _('NAT 类型：')),
					E('label', { 'style': 'display:inline-flex;align-items:center;gap:6px;cursor:pointer;' }, [natStd, _('端口受限 NAT (默认)')]),
					E('label', { 'style': 'display:inline-flex;align-items:center;gap:6px;cursor:pointer;' }, [natFc,  _('全锥型 NAT (FullCone / NAT1)')])
				]),
				natStatus,
				E('p', { 'style': 'font-size:12px;opacity:.8;' }, _('Fullcone 仅支持无 masquerade 范围限制的主 WAN IPv4 UDP；多 WAN/自定义 SNAT 保留标准 NAT。TCP/IPv6 保留原有加速策略，IPv4 UDP 不进入流表。上级路由器或运营商 NAT 仍可能限制端到端 NAT1。')),
				E('div', { 'style': 'text-align:center;margin-top:12px;' }, [natButton])
			]),

			E('div', { 'class': 'cbi-section', 'style': 'padding:20px 24px;margin-top:16px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('组播（IPv4 IGMP / IPv6 MLD）')),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [E('span', {}, _('IPv4 IGMP 代理 (igmpproxy)')), tgIgmpProxy.el]),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [E('span', {}, _('IPv4 / IPv6 组播侦听 (IGMP / MLD Snooping)')), tgIgmpSnoop.el]),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [E('span', {}, _('IPv6 MLD 代理 (omcproxy)')), tgMldProxy.el]),
				E('div', { 'style': 'text-align:center;margin-top:14px;' }, [
					E('button', { 'class': 'btn', 'style': btnStyle, 'click': function() {
						callSetMc(tgIgmpSnoop.input.checked, tgIgmpProxy.input.checked, tgMldProxy.input.checked).then(function() {
							ui.addNotification(null, E('p', {}, _('组播配置已应用。')), 'info');
							setTimeout(function() { location.reload(); }, 1200);
						});
					} }, _('提交'))
				])
			]),

			E('div', { 'class': 'cbi-section', 'style': 'padding:20px 24px;margin-top:16px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('IPTV 专线桥接')),
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;padding:8px 0;' }, [E('span', {}, _('开启 IPTV 专线口')), tgIptv.el]),
				E('div', { 'style': 'display:flex;align-items:center;gap:14px;padding:8px 0;flex-wrap:wrap;' }, [
					E('span', {}, _('指定 IPTV 物理网口：')), selPort,
					E('span', {}, _('IPTV VLAN ID（可选）：')), inpVlan
				]),
				E('div', { 'style': 'text-align:center;margin-top:14px;' }, [
					E('button', { 'class': 'btn', 'style': btnStyle, 'click': function() {
						callSetIptv(tgIptv.input.checked, selPort.value, inpVlan.value).then(function() {
							ui.addNotification(null, E('p', {}, _('IPTV 桥接配置已保存，网络正在重载…')), 'info');
							setTimeout(function() { location.reload(); }, 2500);
						});
					} }, _('提交'))
				])
			])
		]);
	},
	handleSaveApply: null, handleSave: null, handleReset: null
});
