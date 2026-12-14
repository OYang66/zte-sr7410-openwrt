'use strict';
'require view';
'require dom';
'require form';
'require rpc';
'require poll';
'require ui';
'require uci';
'require network';

var callStatus = rpc.declare({
	object: 'luci.zte-mesh',
	method: 'status',
	expect: { '': {} }
});

var callRestart = rpc.declare({
	object: 'luci.zte-mesh',
	method: 'restart',
	expect: { '': {} }
});

var callRebootNode = rpc.declare({
	object: 'luci.zte-mesh',
	method: 'reboot_node',
	params: [ 'mac' ],
	expect: { '': {} }
});

var callLightNode = rpc.declare({
	object: 'luci.zte-mesh',
	method: 'light_node',
	params: [ 'mac', 'on' ],
	expect: { '': {} }
});

/* Use elapsed time independently of adjustments to the browser's wall clock. */
function statusTime() {
	return typeof performance !== 'undefined' && typeof performance.now === 'function'
		? performance.now() : Date.now();
}

/* Timestamp the status reply before host hints or other loading work can delay it. */
function readStatus() {
	return callStatus().then(function(info) {
		return { info: info, receivedAt: statusTime() };
	});
}

/* Zero means sent; neither it nor a timeout confirms execution on the child. */
function actionProblem(res) {
	var r = res ? res.result : undefined;
	if (r === 0)
		return null;
	if (r === null || r === undefined)
		return _('控制器尚未返回有效结果，执行结果未知；请求可能稍后生效，请先查看状态。');
	return {
		'-2': _('The request was malformed.'),
		'-3': _('That router is not online or is not a ZTE router.'),
		'-4': _('控制器状态尚未就绪或已过期，请刷新状态后重试。'),
		'-5': _('控制器未运行或 Mesh 运行环境不完整，无法确认请求执行结果。'),
		'3': _('控制器守护进程拒绝了请求。'),
		'-1000': _('控制器无法启动请求助手。'),
		'-1001': _('请求助手等待超时，执行结果未知，请先查看状态。'),
		'127': _('请求助手无法正常运行。')
	}[String(r)] || _('控制器返回错误（%s），无法确认请求执行结果。').format(r);
}

function utf8Value(section_id, value, maximum, optional) {
	if (!value)
		return optional || _('A network name is required.');
	if (/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(value))
		return _('Control characters are not allowed.');
	try {
		var bytes = encodeURIComponent(value).replace(/%[0-9a-f]{2}/gi, 'x').length;
		return bytes <= maximum || _('The name must not exceed %d UTF-8 bytes.').format(maximum);
	} catch (e) {
		return _('The name must be valid UTF-8 text.');
	}
}

function normMac(mac) {
	return (mac || '').toLowerCase();
}

function reportAge(info, receivedAt) {
	if (!info || typeof info.age !== 'number' || !isFinite(info.age) || info.age < 0)
		return -1;
	var elapsed = typeof receivedAt === 'number' ? Math.max(0, statusTime() - receivedAt) / 1000 : 0;
	return info.age + elapsed;
}

function meshRunning(info, receivedAt) {
	var age = reportAge(info, receivedAt);
	return info && info.installed === true && info.running === true &&
		info.state && info.state.running === true && age >= 0 && age <= 10;
}

function nodeActionReady(info, node, receivedAt) {
	return meshRunning(info, receivedAt) && info.role !== 'slave' && node.online === true && node.zte === true &&
		typeof node.mac === 'string' && /^([0-9a-f]{2}:){5}[0-9a-f]{2}$/i.test(node.mac);
}

/* This is the child's protocol report, not a local GPIO readback or an action acknowledgement. */
function lightReport(info, node, receivedAt) {
	var age = reportAge(info, receivedAt);
	if ((node.light !== 0 && node.light !== 1) || typeof node.light_age !== 'number' ||
		!isFinite(node.light_age) || node.light_age < 0 || age < 0)
		return _('未知（无有效子端上报）');
	if (node.light_age + age > 10)
		return node.light === 1 ? _('上次上报：开启（已过期）') : _('上次上报：关闭（已过期）');
	if (!meshRunning(info, receivedAt) || node.online !== true)
		return _('未知（节点或控制器状态不可确认）');
	return node.light === 1 ? _('子端上报：开启') : _('子端上报：关闭');
}

/* Node 1905 AL MAC -> IPv4 address, using whatever the router has learned (luci-rpc keys its hosts by upper-case MAC). */
function lookupAddress(hints, mac) {
	var host = hints && hints.hosts ? hints.hosts[(mac || '').toUpperCase()] : null;
	if (host && host.ipaddrs && host.ipaddrs.length)
		return host.ipaddrs[0];
	return null;
}

function badge(text, cls) {
	return E('span', { 'class': 'ifacebadge', 'style': cls ? 'background:' + cls : null }, text);
}

/*
 * A table section whose edit dialog says why it does not close. LuCI saves the
 * dialog silently and drops the error, so a missing required field only shows
 * as a red frame, often on a field that is out of sight.
 */
var ReportingGridSection = form.GridSection.extend({
	handleModalSave: function(modalMap, ev) {
		var self = this, args = arguments;
		var mapNode = this.getActiveModalMap();
		var activeMap = dom.findClassInstance(mapNode);

		return activeMap.parse().then(function() {
			return self.super('handleModalSave', args);
		}).catch(function(e) {
			var box = mapNode.querySelector('.zte-mesh-modal-error');

			if (!box) {
				box = E('div', { 'class': 'alert-message warning zte-mesh-modal-error' });
				mapNode.insertBefore(box, mapNode.firstChild);
			}
			dom.content(box, E('p', [ _('Not saved: '), e.message ]));
		});
	}
});

return view.extend({
	load: function() {
		return Promise.all([
			readStatus().catch(function() { return { info: { status_error: true }, receivedAt: statusTime() }; }),
			network.getHostHints().catch(function() { return {}; }),
			uci.load('zte_mesh')
		]).then(function(data) {
			return [ data[0].info, data[1], data[2], data[0].receivedAt ];
		});
	},

	renderStatus: function(info, receivedAt) {
		var state = info.state;
		var rows = [];
		var age = reportAge(info, receivedAt);
		var stale = age < 0 || age > 10;

		function row(label, value) {
			rows.push(E('div', { 'class': 'tr' }, [
				E('div', { 'class': 'td left', 'width': '33%' }, label),
				E('div', { 'class': 'td left' }, value)
			]));
		}

		if (info.status_error)
			return E('div', { 'class': 'alert-message warning' }, _('Mesh 状态通信失败，当前状态未知。'));

		if (!info.installed) {
			return E('div', { 'class': 'alert-message warning' },
				_('The ZTE Mesh runtime is not installed on this router.'));
		}

		var child = info.role === 'slave';
		var local = info.role === 'main';   /* controller that also puts the profile on the air (rpcd reports "auto" as this) */
		var running = meshRunning(info, receivedAt);
		row(child ? _('Child router') : local ? _('Main router') : _('Controller'), running
			? badge(_('Running'), '#46a546')
			: badge(info.running ? _('Starting or stalled') : _('Stopped'), '#b94a48'));
		if (child)
			row(_('Device role'), _('Child router, managed by the controller'));
		else if (!local)
			row(_('Device role'), _('Controller only: this router\'s own radios are not managed here'));

		if (running) {
			row(_('Controller address (AL MAC)'), state.al_mac || '-');
			if (!child) {
				row(_('Self-organizing network'), uci.get('zte_mesh', 'main', 'mesh_v2') === '1'
					? _('On (ZTE enhanced)') : _('Off (ZTE compatible)'));
				row(_('Wi-Fi updates sent'), String(state.config_applied));
			}
			row(_('Wired port'), info.attached ? badge(_('Attached to the LAN bridge'), '#46a546')
			                                   : badge(_('Not attached'), '#b94a48'));
		}

		/* Both roles that put a profile into /etc/config/wireless report it: a child gets the profile from the
		 * controller, a main router from its own configuration. wlan-sync runs outside the sandbox, so its last run is
		 * reported from the file it leaves behind, not from the service state. */
		if ((child || local) && info.sync) {
			var sy = info.sync, syAge = sy.epoch > 0 ? Math.max(0, Math.round(Date.now() / 1000 - sy.epoch)) : -1;
			row(_('Wi-Fi synchronisation'), [
				sy.result === 'ok' ? badge(_('Applied'), '#46a546') : badge(_('Failed'), '#b94a48'),
				syAge >= 0 ? ' ' + _('%d s ago').format(syAge) : '',
				sy.bands ? ' · ' + sy.bands : '',
				sy.message ? ' · ' + sy.message : ''
			]);
		}

		if (state && state.config_error)
			row(_('Last configuration problem'), E('span', { 'style': 'color:#b94a48' }, state.config_error));
		if (state && state.restart_required)
			row(_('Pending'), _('A setting changed that the controller reads only at start; restart the controller to apply it.'));
		if (stale && info.running)
			row(_('Report'), age >= 0
				? _('No fresh status for %d s').format(Math.floor(age)) : _('No status report is available yet.'));

		return E('div', { 'class': 'table' }, rows);
	},

	/* Restart and LED buttons of one child router (ZTE routers only; the controller tunnels them to the router). */
	renderNodeActions: function(node, title) {
		var self = this;
		/* A confirmation dialog may outlive the row that opened it. Recheck the latest poll before sending. */
		var ready = function() {
			var info = self.meshInfo, nodes = info && info.state && info.state.nodes;
			if (Array.isArray(nodes) && nodes.some(function(current) {
				return nodeActionReady(info, current, self.meshInfoReceivedAt) && normMac(current.mac) === normMac(node.mac);
			}))
				return true;
			ui.addNotification(null, E('p', _('Cannot confirm that this router is online; refresh the status and try again.')), 'warning');
			return false;
		};
		var done = function(res, okText) {
			var problem = actionProblem(res);
			ui.addNotification(null, E('p', problem || okText), problem ? 'warning' : 'info');
		};
		var failed = function() {
			ui.addNotification(null, E('p', _('与控制器通信失败，执行结果未知；请求可能已发送，请先查看状态。')), 'warning');
		};
		var led = function(on) {
			return ui.createHandlerFn(this, function() {
				if (!ready())
					return;
				return callLightNode(node.mac, on).then(function(res) {
					done(res, on
						? _('开启指示灯请求已发送给控制器守护进程；子路由执行及实际灯状态尚未确认。')
						: _('关闭指示灯请求已发送给控制器守护进程；子路由执行及实际灯状态尚未确认。'));
				}).catch(failed);
			});
		};
		return E('div', { 'class': 'cbi-section-actions' }, [
			E('button', {
				'class': 'btn cbi-button cbi-button-negative',
				'click': ui.createHandlerFn(this, function() {
					if (!ready())
						return;
					ui.showModal(_('Restart router'), [
						E('p', _('Restart %s? Its Wi-Fi and the devices connected through it are offline for a few minutes.').format(title)),
						E('div', { 'class': 'right' }, [
							E('button', { 'class': 'btn', 'click': ui.hideModal }, _('Cancel')), ' ',
							E('button', {
								'class': 'btn cbi-button cbi-button-negative important',
								'click': ui.createHandlerFn(this, function() {
									ui.hideModal();
									if (!ready())
										return;
									return callRebootNode(node.mac).then(function(res) {
										done(res, _('The restart request was sent.'));
									}).catch(failed);
								})
							}, _('Restart'))
						])
					]);
				})
			}, _('Restart')), ' ',
			E('button', { 'class': 'btn cbi-button', 'click': led(true) }, _('Light on')), ' ',
			E('button', { 'class': 'btn cbi-button', 'click': led(false) }, _('Light off'))
		]);
	},

	renderNodes: function(info, hints, receivedAt) {
		this.meshInfo = info;
		this.meshInfoReceivedAt = receivedAt = typeof receivedAt === 'number' ? receivedAt : statusTime();
		if (info.status_error)
			return E('p', {}, _('无法确认节点在线状态，操作暂不可用。'));
		var state = info.state;
		var nodes = state && Array.isArray(state.nodes) ? state.nodes : [];
		var running = meshRunning(info, receivedAt) && info.role !== 'slave';
		var table = E('table', { 'class': 'table cbi-section-table' }, [
			E('tr', { 'class': 'tr table-titles' }, [
				E('th', { 'class': 'th' }, _('Name')),
				E('th', { 'class': 'th' }, _('Model')),
				E('th', { 'class': 'th' }, _('Address')),
				E('th', { 'class': 'th' }, _('MAC')),
				E('th', { 'class': 'th' }, _('Software')),
				E('th', { 'class': 'th' }, _('Type')),
				E('th', { 'class': 'th' }, _('Light')),
				E('th', { 'class': 'th' }, _('Clients')),
				E('th', { 'class': 'th' }, _('State')),
				E('th', { 'class': 'th' }, _('Actions'))
			])
		]);
		var self = this;

		var identities = {};
		uci.sections('zte_mesh', 'zte_mesh_node').forEach(function(sec) {
			if (sec.mac)
				identities[normMac(sec.mac)] = sec;
		});

		nodes.forEach(function(node) {
			var identity = identities[normMac(node.mac)] || {};
			var reportedName = node.name === 'zte-shim-public-lab' ? null : node.name;
			var title = identity.name || reportedName || _('Child router') + ' · ' + node.mac;
			var model = identity.model || _('未核实（兼容型号：%s）').format(node.model || '-');
			var ip = lookupAddress(hints, node.mac);
			var statusBadge;
			if (!running)
				statusBadge = badge(_('Unknown'), '#999');
			else if (node.online)
				statusBadge = badge(_('Online'), '#46a546');
			else
				statusBadge = badge(_('Offline'), '#999');
			table.appendChild(E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td' }, title),
				E('td', { 'class': 'td', 'title': _('兼容协议型号：%s').format(node.model || '-') }, model),
				E('td', { 'class': 'td' }, ip
					? E('a', { 'href': 'http://' + ip + '/', 'target': '_blank', 'rel': 'noreferrer' }, ip)
					: '-'),
				E('td', { 'class': 'td' }, node.mac),
				E('td', { 'class': 'td' }, node.software || '-'),
				E('td', { 'class': 'td' }, node.zte ? 'ZTE' : _('Standard')),
				E('td', { 'class': 'td' }, lightReport(info, node, receivedAt)),
				E('td', { 'class': 'td' }, (running && node.online && node.stations >= 0) ? String(node.stations) : '-'),
				E('td', { 'class': 'td' }, statusBadge),
				E('td', { 'class': 'td' }, nodeActionReady(info, node, receivedAt) ? self.renderNodeActions(node, title) : '-')
			]));
		});

		if (!nodes.length)
			table.appendChild(E('tr', { 'class': 'tr placeholder' }, [
				E('td', { 'class': 'td', 'colspan': 10 },
					E('em', _('No child routers have been discovered yet.')))
			]));

		return table;
	},

	render: function(data) {
		var info = data[0], hints = data[1], receivedAt = data[3];
		var statusBox = E('div', { 'id': 'zte-mesh-status' }, this.renderStatus(info, receivedAt));
		var nodesBox = E('div', { 'id': 'zte-mesh-nodes' }, this.renderNodes(info, hints, receivedAt));
		var self = this;

		poll.add(function() {
			return Promise.all([ readStatus(), network.getHostHints().catch(function() { return {}; }) ]).then(function(res) {
				dom.content(statusBox, self.renderStatus(res[0].info, res[0].receivedAt));
				dom.content(nodesBox, self.renderNodes(res[0].info, res[1], res[0].receivedAt));
			}).catch(function() {
				var unknown = { status_error: true };
				dom.content(statusBox, self.renderStatus(unknown));
				dom.content(nodesBox, self.renderNodes(unknown, {}));
			});
		}, 5);

		/* The role decides which half of this page applies. A child takes its Wi-Fi profile, roaming thresholds and extra
		 * networks from the controller, so those settings are not rendered there at all: an option that silently does
		 * nothing is worse than a missing one, and one typed by accident is worse still. Changing the role reloads the
		 * page (Save and Apply does), which is also when the service restarts, so the form is built once per role. */
		/* uci.load() resolves to the list of package names it loaded, not to a
		 * cursor: the data is in the module cache and is read back through
		 * uci.get(). data[2] is only awaited for that side effect. */
		var role = uci.get('zte_mesh', 'main', 'mesh_role') || 'master';
		var child = (role === 'slave');
		/* Main router: the controller that also broadcasts. "auto" is the name this role had before it was split into
		 * three, and it still means the same thing, so a configuration written then is not shown as something else. */
		var local = (role === 'main' || role === 'auto');

		var m = new form.Map('zte_mesh', _('ZTE Mesh'), child
			? _('This router is a mesh child: the controller manages it and gives it the Wi-Fi name, password and security.')
			: local
			? _('The main router: this router is the mesh controller and also broadcasts the Wi-Fi profile below, so it and its child routers put the same network on the air.')
			: _('A controller without Wi-Fi of its own: it manages the child routers and gives them the Wi-Fi profile below. This router\'s own radios are left alone.'));
		var s = m.section(form.NamedSection, 'main', 'zte_mesh');
		s.addremove = false;
		var o;

		s.tab('general', _('General'));
		if (!child) {
			s.tab('wifi', _('Wi-Fi profile'));
			s.tab('policy', _('Roaming and steering'));
		}

		o = s.taboption('general', form.Flag, 'enabled', _('Enable'));
		o.default = '1';
		o.rmempty = false;

		o = s.taboption('general', form.Value, 'bridge', _('LAN bridge'));
		o.default = 'br-lan';
		o.datatype = 'maxlength(15)';
		o.rmempty = false;
		o.description = _('The bridge the child routers are cabled to (up to 15 characters, default br-lan).');

		o = s.taboption('general', form.ListValue, 'mesh_role', _('Device role'));
		o.value('master', _('Controller only'));
		o.value('main', _('Main router'));
		o.value('slave', _('Child router'));
		o.default = 'master';
		o.optional = true;
		/* Display the legacy role as main and migrate it on save, even if the selection is unchanged. */
		o.forcewrite = role === 'auto';
		o.cfgvalue = function(section_id) {
			var value = this.super('cfgvalue', [ section_id ]);
			return value === 'auto' ? 'main' : value;
		};
		o.description = _('Controller only: this router manages the child routers and gives them the Wi-Fi profile, but its own radios are left exactly as they are. That is the shape of most wired OpenWrt boxes at the head of a mesh, so it is the default. Main router: the same controller that also broadcasts the profile itself -- pick this when the box has Wi-Fi and should put the network on the air too. Child router: this router is a mesh agent, it hands nothing out and the controller gives it the Wi-Fi name, key and security. A child starts from the wireless network this router already broadcasts until the controller sends its own, so nothing has to be filled in here: the Wi-Fi, roaming and extra-network settings are hidden while the child role is selected. On the two roles that apply a profile here, a radio device that was switched off is switched on when the band is enabled, because a disabled radio puts nothing on the air; a radio switched off afterwards stays off until a different profile arrives. Changing the role restarts the service and reloads this page, and the child routers drop out of the topology for a short while.');

		/* This configures AP BSS markings only, not an upstream station connection. */
		if (child) {
		o = s.taboption('general', form.ListValue, 'backhaul', _('Multi-AP backhaul BSS'));
		o.value('off', _('Off (main SSIDs only)'));
		o.value('multi_ap', _('Multi-AP (4-address)'));
		o.default = 'off';
		o.optional = true;
		o.description = _('Off: only the main SSIDs are applied. Multi-AP: when the controller sends a backhaul network, wlan-sync creates an AP BSS marked multi_ap=2 and marks the main AP BSSs as fronthaul. This does not create a station (STA) connection to the controller and does not automatically establish wireless backhaul. Requires hostapd with Multi-AP support (full wpad, not wpad-basic). Use an existing wired link or a separately configured, compatible upstream connection.');

		}

		/* Controller side: what this router pushes to its child routers. Not rendered on a child, where the service runs
		 * with these features off (a child has no agents of its own) and changing a value only invites misconfiguration. */
		if (!child) {
		o = s.taboption('general', form.Flag, 'mesh_v2', _('Self-organizing network'));
		o.default = '0';
		o.rmempty = false;
		o.description = _('The factory MESH switch. On (ZTE enhanced): only ZTE child routers with the same market code are accepted. Off (ZTE compatible, default): any child router is accepted. Switching restarts the mesh daemon (the child routers drop out of the topology for up to a minute).');

		o = s.taboption('general', form.Flag, 'mlo_enable', _('Wi-Fi 7 MLO'));
		o.optional = true;
		o.default = '1';
		o.description = _('Tell child routers whether multi-link operation is on (factory default: on). Only Wi-Fi 7 children act on it.');

		o = s.taboption('wifi', form.Flag, 'wifi_dual_band_sync', _('Same name and password on both bands'));
		o.default = '1';
		o.rmempty = false;
		o.description = _('On: the 5 GHz band uses the 2.4 GHz name, password, security, hidden setting and MAC filter policy. Off: the 5 GHz name is the 2.4 GHz name plus the suffix below unless a 5 GHz name is given.');

		function profile(band, label) {
			var id = 'wifi_' + band;
			var five = band === '5g';

			o = s.taboption('wifi', form.Flag, id + '_enabled', _('%s enabled').format(label));
			o.default = '1';
			o.rmempty = false;
			o.description = local
				? _('Off switches the main network of this band off here and on the child routers.')
				: _('Off switches the main network of this band off on the child routers.');

			o = s.taboption('wifi', form.Value, id + '_ssid', _('%s network name (SSID)').format(label));
			o.datatype = 'and(minlength(1),maxlength(31))';
			o.validate = function(section_id, value) { return utf8Value(section_id, value, 31, five); };
			if (five) {
				o.rmempty = true;
				o.depends('wifi_dual_band_sync', '0');
				o.placeholder = _('2.4 GHz name + suffix');
				o.description = _('1 to 31 UTF-8 bytes. Empty: the 2.4 GHz name plus the suffix below.');
			} else {
				o.rmempty = false;
				o.default = 'ImmortalWrt';
				o.description = _('1 to 31 UTF-8 bytes. Required.');
			}

			o = s.taboption('wifi', form.Value, id + '_key', _('%s password').format(label));
			o.password = true;
			o.datatype = 'and(minlength(8),maxlength(63))';
			if (five) {
				o.rmempty = true;
				o.depends('wifi_dual_band_sync', '0');
				o.placeholder = _('Same as 2.4 GHz');
				o.description = _('8 to 63 characters. Empty: the 2.4 GHz password.');
			} else {
				o.rmempty = false;
				o.default = 'Ztemesh2631!';
				o.placeholder = _('8 to 63 characters');
				o.description = _('8 to 63 characters, default Ztemesh2631!. Required: the controller does not start without one.');
			}

			if (five) {
				o = s.taboption('wifi', form.Value, 'wifi_5g_suffix', _('5 GHz name suffix'));
				o.datatype = 'and(minlength(1),maxlength(8))';
					o.validate = function(section_id, value) { return utf8Value(section_id, value, 8, true); };
				o.default = '-5G';
				o.optional = true;
				o.depends('wifi_dual_band_sync', '0');
				o.description = _('1 to 8 characters, appended to the 2.4 GHz name when no 5 GHz name is given (factory default -5G). The whole name must stay within 31 characters.');
			}

			o = s.taboption('wifi', form.Flag, id + '_hidden', _('%s hidden network name').format(label));
			o.optional = true;
			o.default = '0';
			if (five)
				o.depends('wifi_dual_band_sync', '0');

			o = s.taboption('wifi', form.ListValue, id + '_security', _('%s security').format(label));
			o.value('psk2', 'WPA2-PSK');
			o.value('psk-mixed', 'WPA/WPA2-PSK');
			o.value('sae-mixed', 'WPA2/WPA3');
			o.value('sae', 'WPA3');
			o.value('none', _('None (open network)'));
			o.default = five ? 'psk-mixed' : 'sae-mixed';
			o.optional = true;
			o.description = _('Child routers without WPA3 treat WPA2/WPA3 as WPA2 and ignore WPA3-only. "None" makes the main network open.');
			if (five)
				o.depends('wifi_dual_band_sync', '0');

			o = s.taboption('wifi', form.Value, id + '_beacon_interval', _('%s beacon interval (ms)').format(label));
			o.datatype = 'range(20,1000)';
			o.default = '100';
			o.optional = true;
			o.description = _('20 to 1000 ms, factory default 100. Changing it restarts the radio of the child routers for a few seconds.');

			o = s.taboption('wifi', form.Value, id + '_channel', _('%s channel').format(label));
			o.datatype = five ? 'or(range(0,0),range(36,165))' : 'range(0,13)';
			o.default = '0';
			o.optional = true;
			o.description = five
				? _('0 = automatic (factory default). Fixed: 36, 40, 44, 48, 52 to 64, 100 to 144 and 149 to 165 in steps of 4. Empty: keep the child routers\' setting.')
				: _('0 = automatic (factory default). Fixed: 1 to 13. Empty: keep the child routers\' setting.');

			o = s.taboption('wifi', form.Value, id + '_tx_power', _('%s transmit power (dBm, EIRP)').format(label));
			o.datatype = 'range(0,30)';
			o.default = five ? '23' : '20';
			o.optional = true;
			o.description = five
				? _('0 to 30 dBm. The child routers round it to one of five levels: above 21 is full power (factory default), 20 to 21, 16 to 19, 10 to 15, below 10. Empty: keep the child routers\' setting.')
				: _('0 to 30 dBm. The child routers round it to one of five levels: above 19 is full power (factory default), 16 to 19, 12 to 15, 8 to 11, below 8. Empty: keep the child routers\' setting.');

			o = s.taboption('wifi', form.ListValue, id + '_acl_policy', _('%s MAC filter policy').format(label));
			o.value('', _('Keep the child routers\' setting'));
			o.value('disabled', _('Off'));
			o.value('ban', _('Block listed devices'));
			o.value('allow', _('Allow only listed devices'));
			o.optional = true;
			if (five)
				o.depends('wifi_dual_band_sync', '0');
		}
		profile('24g', _('2.4 GHz'));
		profile('5g', _('5 GHz'));

		o = s.taboption('policy', form.Flag, 'band_steer', _('Band steering'));
		o.optional = true;
		o.default = '1';
		o.description = _('Move capable devices to the better band (factory default: on while both bands share a name). The factory turns this off together with the dual-band switch; here it is a separate choice.');

		o = s.taboption('policy', form.Value, 'band_steer_rssi_24g', _('Band steering threshold, 2.4 GHz (dBm)'));
		o.datatype = 'range(-110,-30)';
		o.default = '-60';
		o.optional = true;
		o.description = _('-110 to -30 dBm, factory default -60. The controller\'s own decision threshold; set both bands or neither.');
		o = s.taboption('policy', form.Value, 'band_steer_rssi_5g', _('Band steering threshold, 5 GHz (dBm)'));
		o.datatype = 'range(-110,-30)';
		o.default = '-110';
		o.optional = true;
		o.description = _('-110 to -30 dBm, factory default -110. Set both bands or neither.');

		o = s.taboption('policy', form.Value, 'roam_rssi_24g', _('Roaming threshold, 2.4 GHz (dBm)'));
		o.datatype = 'range(-110,-30)';
		o.default = '-60';
		o.optional = true;
		o.description = _('-110 to -30 dBm, factory default -60 (the factory page allows -110 to -40). A device weaker than this is moved to a better router. Sent to the child routers; some models, the Z506 among them, ignore it. Set both bands or neither.');
		o = s.taboption('policy', form.Value, 'roam_rssi_5g', _('Roaming threshold, 5 GHz (dBm)'));
		o.datatype = 'range(-110,-30)';
		o.default = '-70';
		o.optional = true;
		o.description = _('-110 to -30 dBm, factory default -70. Set both bands or neither.');

		o = s.taboption('policy', form.Flag, 'roam_force', _('Force roaming on weak signal'));
		o.optional = true;
		o.default = '0';
		o.description = _('Kick devices that stay on a weak signal (factory default: off).');

		var b = m.section(ReportingGridSection, 'zte_mesh_bss', _('Extra Wi-Fi networks'),
			_('Guest, spare and hidden backhaul networks of the child routers. The slots of one band must be 1, 2, 3 in order without a gap: removing slot 1 while slot 2 exists is refused. Adding or removing a slot makes the child routers drop out of the topology for up to a minute; switching one on or off does not.'));
		b.addremove = true;
		b.anonymous = true;
		b.nodescriptions = true;

		o = b.option(form.ListValue, 'band', _('Band'));
		o.value('24g', '2.4 GHz');
		o.value('5g', '5 GHz');
		o.default = '24g';
		o.rmempty = false;

		o = b.option(form.ListValue, 'slot', _('Slot'));
		o.value('1', _('1 (guest)'));
		o.value('2', _('2 (spare)'));
		o.value('3', _('3 (hidden backhaul)'));
		o.default = '1';
		o.rmempty = false;

		o = b.option(form.Flag, 'enabled', _('Enabled'));
		o.default = '1';
		o.rmempty = false;

		o = b.option(form.Value, 'ssid', _('Network name (SSID)'));
		o.datatype = 'and(minlength(1),maxlength(31))';
		o.validate = function(section_id, value) { return utf8Value(section_id, value, 31, false); };
		o.rmempty = false;
		o.placeholder = _('1 to 31 characters');
		o.description = _('1 to 31 UTF-8 bytes. Required.');

		o = b.option(form.Value, 'key', _('Password'));
		o.password = true;
		o.datatype = 'and(minlength(8),maxlength(63))';
		o.rmempty = false;
		o.modalonly = true;
		o.placeholder = _('8 to 63 characters');
		o.description = _('8 to 63 characters. Required, also for an open network (it is kept for when security is switched on).');

		o = b.option(form.Flag, 'hidden', _('Hidden network name'));
		o.optional = true;
		o.modalonly = true;

		o = b.option(form.ListValue, 'security', _('Security'));
		o.value('psk2', 'WPA2-PSK');
		o.value('psk-mixed', 'WPA/WPA2-PSK');
		o.value('sae-mixed', 'WPA2/WPA3');
		o.value('sae', 'WPA3');
		o.value('none', _('None (open network)'));
		o.default = 'psk2';
		o.optional = true;
		o.modalonly = true;

		o = b.option(form.Value, 'access_minutes', _('Switch off after (minutes)'));
		o.datatype = 'range(1,10080)';
		o.optional = true;
		o.modalonly = true;
		o.placeholder = _('Empty: no time limit');
		o.description = _('1 to 10080 minutes (7 days); empty = no time limit. Guest time limit: the network is switched off this long after it came on. Switching it off and on again, or changing this value, restarts the countdown. Not kept across a controller restart.');

		o = b.option(form.Flag, 'force_wifi5', _('Wi-Fi 5 compatible network'));
		o.optional = true;
		o.modalonly = true;
		o.description = _('Announces the network as Wi-Fi 5 only to child routers that understand it; many models ignore it.');

		o = b.option(form.ListValue, 'acl_policy', _('MAC filter policy'));
		o.value('', _('Keep the child routers\' setting'));
		o.value('disabled', _('Off'));
		o.value('ban', _('Block listed devices'));
		o.value('allow', _('Allow only listed devices'));
		o.optional = true;
		o.modalonly = true;

		var nm = m.section(ReportingGridSection, 'zte_mesh_node', _('Router names'),
			_('设置子路由的显示名称和已核实的实际型号。信息只保存在本机，不修改子路由名称、无线 MAC 或厂商协议标识；未核实的协议型号会明确标注。'));
		nm.addremove = true;
		nm.anonymous = true;
		nm.nodescriptions = true;

		o = nm.option(form.Value, 'mac', _('MAC address'));
		o.datatype = 'macaddr';
		o.rmempty = false;
		o.placeholder = 'aa:bb:cc:dd:ee:ff';
		o.description = _('The MAC address shown for the router in the list above.');

		o = nm.option(form.Value, 'name', _('Name'));
		o.datatype = 'and(minlength(1),maxlength(63))';
		o.rmempty = false;
		o.description = _('1 to 63 characters.');

		o = nm.option(form.Value, 'model', _('实际型号（已核实）'));
		o.optional = true;
		o.datatype = 'maxlength(63)';
		o.description = _('填写系统或设备铭牌确认的型号；留空时不会把厂商兼容协议型号当成实际型号。');
		o.validate = function(section_id, value) {
			return utf8Value(section_id, value, 63, true);
		};

		var t = m.section(ReportingGridSection, 'zte_mesh_timer', _('Wi-Fi schedule'),
			_('Switch Wi-Fi off during these windows on every child router. "All Wi-Fi" turns off the main networks and the guest and spare networks (the hidden backhaul network stays on); "Guest network" turns off guest network 1 only. A window that ends before it starts runs past midnight. Times are in the router\'s time zone (the zone in effect when the settings were saved).'));
		t.addremove = true;
		t.anonymous = true;
		t.nodescriptions = true;

		function timeOfDay(section_id, value) {
			return /^([01][0-9]|2[0-3]):[0-5][0-9]$/.test(value) || _('Use the form HH:MM, for example 23:00');
		}

		o = t.option(form.Value, 'start', _('Off from'));
		o.default = '23:00';
		o.rmempty = false;
		o.validate = timeOfDay;
		o.description = _('HH:MM, 00:00 to 23:59.');

		o = t.option(form.Value, 'end', _('Back on at'));
		o.default = '07:00';
		o.rmempty = false;
		o.validate = timeOfDay;
		o.description = _('HH:MM, 00:00 to 23:59. Earlier than the start: the window runs past midnight.');

		o = t.option(form.MultiValue, 'days', _('On the days that start on'));
		o.value('mon', _('Mon'));
		o.value('tue', _('Tue'));
		o.value('wed', _('Wed'));
		o.value('thu', _('Thu'));
		o.value('fri', _('Fri'));
		o.value('sat', _('Sat'));
		o.value('sun', _('Sun'));
		o.default = 'mon tue wed thu fri sat sun';
		o.rmempty = false;

		o = t.option(form.ListValue, 'scope', _('Switch off'));
		o.value('all', _('All Wi-Fi'));
		o.value('guest', _('Guest network'));
		o.default = 'all';

		var a = m.section(ReportingGridSection, 'zte_mesh_acl', _('MAC filter list'),
			_('Up to 16 devices. A rule applies to the main network of the chosen band or to one of its extra networks; the policy above decides whether listed devices are blocked or the only ones allowed.'));
		a.addremove = true;
		a.anonymous = true;
		a.nodescriptions = true;

		o = a.option(form.Value, 'mac', _('MAC address'));
		o.datatype = 'macaddr';
		o.rmempty = false;
		o.placeholder = 'aa:bb:cc:dd:ee:ff';
		o.description = _('The address the device uses now: phones often use a private MAC per network.');

		o = a.option(form.Value, 'name', _('Name'));
		o.datatype = 'maxlength(20)';
		o.optional = true;
		o.description = _('Up to 20 characters: letters, digits and _ . -. Empty: acl1, acl2 and so on.');
		o.validate = function(section_id, value) {
			if (value === '' || /^[A-Za-z0-9_.-]+$/.test(value))
				return true;
			return _('Only letters, digits and _ . - are allowed');
		};

		o = a.option(form.ListValue, 'band', _('Band'));
		o.value('', _('Both'));
		o.value('24g', '2.4 GHz');
		o.value('5g', '5 GHz');
		o.optional = true;

		o = a.option(form.ListValue, 'bss', _('Network'));
		o.value('', _('Main network'));
		o.value('1', _('Extra network 1'));
		o.value('2', _('Extra network 2'));
		o.value('3', _('Extra network 3'));
		o.optional = true;

		}

		var restart = E('button', {
			'class': 'btn cbi-button cbi-button-action',
			'click': ui.createHandlerFn(this, function() {
				return callRestart().then(function(res) {
					var problem = actionProblem(res);
					ui.addNotification(null, E('p', problem || _('控制器重启请求已发送；是否完成尚未确认。')), problem ? 'warning' : 'info');
				}).catch(function() {
					ui.addNotification(null, E('p', _('与控制器通信失败，执行结果未知；请求可能已发送，请先查看状态。')), 'warning');
				});
			})
		}, _('Restart controller'));

		return m.render().then(function(formNode) {
			var sections = [
				E('div', { 'class': 'cbi-section' }, [
					E('h3', _('Status')), statusBox,
					E('div', { 'class': 'cbi-page-actions', 'style': 'text-align:left' }, restart)
				])
			];

			/* dom.create() calls itself on every element of an array and takes html.charCodeAt(0) on what it
			 * gets, so a null slot in this list is a TypeError ("Cannot read properties of null (reading
			 * 'charCodeAt')") and the whole page comes up empty: exactly what happened on a child, where this
			 * section does not exist. The section is left out of the list, not nulled out of it. */
			if (!child)
				sections.push(E('div', { 'class': 'cbi-section' }, [ E('h3', _('Child routers')), nodesBox ]));

			sections.push(formNode);
			return E(sections);
		});
	}
});
