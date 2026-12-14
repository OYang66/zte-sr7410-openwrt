'use strict';
'require view';
'require rpc';
'require uci';
'require ui';

var callStatus = rpc.declare({
	object: 'luci.sr7410-wifi-adv',
	method: 'status'
});

var callOptAudit = rpc.declare({
	object: 'luci.sr7410-wifi-adv',
	method: 'opt_audit',
	params: [ 'mode_5g' ]
});

var callOptApply = rpc.declare({
	object: 'luci.sr7410-wifi-adv',
	method: 'opt_apply',
	params: [ 'band', 'mode_5g', 'target_2g', 'target_5g' ]
});

var callOptConfig = rpc.declare({
	object: 'luci.sr7410-wifi-adv',
	method: 'opt_config',
	params: [ 'auto_enabled', 'auto_hour', 'mode_5g', 'util_threshold_2g', 'util_threshold_5g', 'csa_prefer', 'protect_mesh' ]
});

function replaceDom(el, children) {
	if (!el)
		return;
	if (typeof el.replaceChildren === 'function') {
		var list = Array.isArray(children) ? children : [ children ];
		el.replaceChildren.apply(el, list.filter(function(x) { return x != null; }));
		return;
	}
	if (typeof el.replace === 'function') {
		el.replace(children);
		return;
	}
	el.textContent = '';
	var arr = Array.isArray(children) ? children : [ children ];
	for (var i = 0; i < arr.length; i++) {
		if (arr[i] != null)
			el.appendChild(arr[i]);
	}
}

function makeToggle(id, checked, onChange) {
	var input = E('input', {
		'type': 'checkbox',
		'id': id,
		'style': 'position:absolute;opacity:0;width:0;height:0;'
	});
	input.checked = !!checked;

	var knob = E('span', {
		'style': 'position:absolute;top:3px;left:' + (checked ? '25px' : '3px') +
			';width:20px;height:20px;border-radius:50%;background:#fff;' +
			'box-shadow:0 1px 3px rgba(0,0,0,0.28);transition:left .18s ease;'
	});
	var track = E('span', {
		'style': 'position:relative;display:inline-block;width:48px;height:26px;' +
			'border-radius:13px;cursor:pointer;transition:background .18s ease;' +
			'background:' + (checked ? '#2593fc' : '#94a3b8') + ';'
	}, [ input, knob ]);

	function syncStyle() {
		track.style.background = input.checked ? '#2593fc' : '#94a3b8';
		knob.style.left = input.checked ? '25px' : '3px';
	}

	track.addEventListener('click', function() {
		input.checked = !input.checked;
		syncStyle();
		if (onChange)
			onChange(input.checked);
	});

	return { el: track, input: input };
}

function utilColor(pct) {
	if (pct >= 30)
		return '#dc2626';
	if (pct >= 18)
		return '#d97706';
	return '#16a34a';
}

function scoreColor(score) {
	if (score >= 45)
		return '#dc2626';
	if (score >= 22)
		return '#d97706';
	return '#16a34a';
}

function makeBandCard(title, b) {
	if (!b || !b.enabled) {
		return E('div', {
			'style': 'flex:1;min-width:260px;padding:14px 16px;border-radius:10px;' +
				'border:1px solid rgba(148,163,184,0.35);background:rgba(148,163,184,0.06);'
		}, [
			E('div', { 'style': 'font-weight:600;font-size:14px;margin-bottom:6px;' }, title),
			E('div', { 'style': 'opacity:0.7;font-size:13px;' }, _('射频未开启或正在初始化'))
		]);
	}
	var util = b.utilization_pct || 0;
	var sigText = (b.sta_count > 0 && b.avg_signal != null)
		? (b.sta_count + _(' 台（均值 ') + b.avg_signal + ' dBm / 最弱 ' + b.min_signal + ' dBm）')
		: (b.sta_count + _(' 台'));
	var powerText = (b.txpower || 0) + ' dBm' + (b.max_txpower ? (' / 上限 ' + b.max_txpower + ' dBm') : '');
	return E('div', {
		'style': 'flex:1;min-width:260px;padding:14px 16px;border-radius:10px;' +
			'border:1px solid rgba(148,163,184,0.35);background:rgba(148,163,184,0.06);'
	}, [
		E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;' }, [
			E('span', { 'style': 'font-weight:600;font-size:14px;' }, title + ' · ' + (b.ssid || b.iface || '')),
			E('span', {
				'style': 'padding:2px 8px;border-radius:10px;font-size:12px;font-weight:600;color:#fff;background:' + utilColor(util) + ';'
			}, _('空口 ') + util + '%')
		]),
		E('div', { 'style': 'font-size:12.5px;line-height:1.75;' }, [
			E('div', {}, _('当前信道：') + 'CH ' + (b.channel || '-') + ' (' + (b.htmode || b.width || '-') + ' · ' + (b.freq || '-') + ' MHz)'),
			E('div', {}, _('发射功率：') + powerText + ' · BSS Color=' + (b.bss_color || '-')),
			E('div', {}, _('底噪水平：') + (b.noise_dbm != null ? (b.noise_dbm + ' dBm') : '-') + ' · ' + _('在线终端：') + sigText)
		])
	]);
}

return view.extend({
	load: function() {
		return Promise.all([
			uci.load('wireless'),
			callStatus()
		]);
	},

	render: function(results) {
		var status = results[1] || {};
		var radios = status.radios || [];
		var hostapdMap = status.hostapd || {};
		var optState = status.optimizer || null;

		var muEnabled = true;
		var punctEnabled = false;
		var punctThresh = 75;
		var punctBitmap = 0;

		for (var i = 0; i < radios.length; i++) {
			var r = radios[i];
			if (r.he_mu_beamformer === '0' || r.mu_beamformer === '0')
				muEnabled = false;
			if (r.band === '5g') {
				var th = parseInt(r.punct_acs_threshold || '0', 10) || 0;
				var bm = parseInt(r.punct_bitmap || '0', 10) || 0;
				if (th > 0 || bm > 0) {
					punctEnabled = true;
					if (th > 0)
						punctThresh = th;
					if (bm > 0)
						punctBitmap = bm;
				}
			}
		}

		var threshInput = E('input', {
			'type': 'number',
			'min': '1',
			'max': '100',
			'value': String(punctThresh),
			'style': 'width:84px;padding:4px 8px;border-radius:6px;border:1px solid #cbd5e1;'
		});

		var advRow = E('div', {
			'style': 'margin-top:10px;padding:10px 14px;border-radius:8px;' +
				'background:rgba(148,163,184,0.10);display:' + (punctEnabled ? 'flex' : 'none') +
				';align-items:center;gap:12px;flex-wrap:wrap;font-size:13px;'
		}, [
			E('span', { 'style': 'font-weight:500;' }, _('干扰打孔灵敏度阈值 (1~100，默认 75)：')),
			threshInput,
			E('span', { 'style': 'opacity:0.75;font-size:12px;' }, _('数值越低越容易对受干扰的 20MHz 子信道执行打孔（仅 5GHz EHT80/EHT160 生效）'))
		]);

		var muToggle = makeToggle('sr7410_mu_mimo', muEnabled);
		var punctToggle = makeToggle('sr7410_punct', punctEnabled, function(on) {
			advRow.style.display = on ? 'flex' : 'none';
		});

		var infoStyle = 'margin-top:10px;padding:12px 16px;border-radius:8px;' +
			'background:rgba(37,147,252,0.10);border:1px solid rgba(37,147,252,0.35);' +
			'display:flex;align-items:flex-start;gap:10px;line-height:1.6;font-size:13px;';
		var badgeStyle = 'display:inline-flex;align-items:center;justify-content:center;' +
			'width:18px;height:18px;border-radius:50%;background:#2593fc;color:#fff;' +
			'font-size:12px;font-weight:700;flex-shrink:0;margin-top:2px;';

		var initialMu = muEnabled;
		var initialPunct = punctEnabled;
		var initialThreshold = punctThresh;
		var btnSubmit = E('button', {
			'class': 'btn cbi-button-action',
			'style': 'min-width:140px;height:38px;border-radius:19px;font-size:14px;font-weight:600;' +
				'background:#2593fc;border-color:#2593fc;color:#fff;cursor:pointer;',
			'click': function() {
				if (btnSubmit.disabled)
					return;
				var useMu = muToggle.input.checked ? '1' : '0';
				var usePunct = punctToggle.input.checked;
				var thVal = parseInt(threshInput.value, 10);
				if (usePunct && (isNaN(thVal) || thVal < 1 || thVal > 100)) {
					ui.addNotification(null, E('p', {}, _('阈值必须为 1～100。')), 'error');
					return;
				}
				if ((useMu === '1') === initialMu && usePunct === initialPunct && (!usePunct || thVal === initialThreshold)) {
					ui.addNotification(null, E('p', {}, _('设置未变化，无需重载无线。')), 'info');
					return;
				}

				var devs = uci.sections('wireless', 'wifi-device');
				for (var j = 0; j < devs.length; j++) {
					var sec = devs[j]['.name'];
					var band = uci.get('wireless', sec, 'band') || '';
					uci.set('wireless', sec, 'mu_beamformer', useMu);
					uci.set('wireless', sec, 'mu_beamformee', useMu);
					uci.set('wireless', sec, 'su_beamformer', useMu);
					uci.set('wireless', sec, 'he_mu_beamformer', useMu);
					uci.set('wireless', sec, 'he_su_beamformer', useMu);
					if (band === '5g') {
						uci.set('wireless', sec, 'eht_mu_beamformer', useMu);
						uci.set('wireless', sec, 'eht_su_beamformer', useMu);
						uci.set('wireless', sec, 'eht_su_beamformee', useMu);
						if (usePunct) {
							uci.set('wireless', sec, 'punct_acs_threshold', String(thVal));
						} else {
							uci.unset('wireless', sec, 'punct_acs_threshold');
							uci.unset('wireless', sec, 'punct_bitmap');
						}
					}
				}

				btnSubmit.disabled = true;
				btnSubmit.textContent = _('正在保存并应用无线…');
				return uci.save().then(function() {
					return uci.apply();
				}).then(function() {
					initialMu = useMu === '1';
					initialPunct = usePunct;
					initialThreshold = thVal;
					ui.addNotification(null, E('p', {}, _('Wi-Fi 高级特性已保存；无线由系统应用一次，5 GHz 如需 DFS 检测，请等待检测完成。')), 'info');
				}).catch(function(err) {
					ui.addNotification(null, E('p', {}, _('保存失败：') + (err && err.message ? err.message : String(err))), 'error');
				}).finally(function() {
					btnSubmit.disabled = false;
					btnSubmit.textContent = _('提交');
				});
			}
		}, _('提交'));

		/* ===== Smart Channel Anti-Interference & Signal Optimizer Section ===== */
		var optCfg = (optState && optState.config) || {
			auto_enabled: false,
			auto_hour: 4,
			mode_5g: 'speed160',
			util_threshold_2g: 28,
			util_threshold_5g: 30,
			csa_prefer: true,
			protect_mesh: true
		};

		var optSummaryBox = E('div', {
			'id': 'sr7410_wifi_opt_summary',
			'style': 'display:flex;gap:12px;flex-wrap:wrap;margin-top:12px;'
		});

		function renderOptSummary(st) {
			if (!st || !st.ok) {
				replaceDom(optSummaryBox, E('p', { 'style': 'opacity:0.75;margin:4px 0;' }, _('暂未读取到无线空口数据，点击下方「立即扫描周边干扰」获取实时体检报告。')));
				return;
			}
			replaceDom(optSummaryBox, [
				makeBandCard('5 GHz', st.band5),
				makeBandCard('2.4 GHz', st.band2)
			]);
		}
		renderOptSummary(optState);

		var selMode5g = E('select', {
			'id': 'sr7410_opt_mode_5g',
			'style': 'padding:5px 10px;border-radius:6px;border:1px solid #cbd5e1;min-width:260px;'
		}, [
			E('option', { 'value': 'speed160', 'selected': optCfg.mode_5g === 'speed160' ? 'selected' : null }, _('极速 160MHz（CH 36~48 + Wi-Fi 7 打孔，23 dBm）')),
			E('option', { 'value': 'power80', 'selected': optCfg.mode_5g === 'power80' ? 'selected' : null }, _('强穿墙高功率 80MHz（CH 149~161，法规上限 33 dBm，免 DFS）')),
			E('option', { 'value': 'auto', 'selected': optCfg.mode_5g === 'auto' ? 'selected' : null }, _('保持当前频宽，仅避开同频干扰'))
		]);
		selMode5g.value = optCfg.mode_5g || 'speed160';

		var autoToggle = makeToggle('sr7410_opt_auto', !!optCfg.auto_enabled);
		var hourOpts = [];
		for (var hr = 0; hr < 24; hr++) {
			var hLabel = (hr < 10 ? '0' : '') + hr + ':15';
			hourOpts.push(E('option', {
				'value': String(hr),
				'selected': (optCfg.auto_hour === hr) ? 'selected' : null
			}, hLabel));
		}
		var selHour = E('select', {
			'id': 'sr7410_opt_hour',
			'style': 'padding:4px 8px;border-radius:6px;border:1px solid #cbd5e1;'
		}, hourOpts);
		selHour.value = String(optCfg.auto_hour == null ? 4 : optCfg.auto_hour);

		var chkCsa = E('input', { 'type': 'checkbox', 'id': 'sr7410_opt_csa' });
		chkCsa.checked = optCfg.csa_prefer !== false;
		var chkMesh = E('input', { 'type': 'checkbox', 'id': 'sr7410_opt_mesh' });
		chkMesh.checked = optCfg.protect_mesh !== false;

		var auditBox = E('div', { 'id': 'sr7410_wifi_opt_audit', 'style': 'margin-top:14px;' });
		var optBusy = false;

		function renderAuditResult(data) {
			if (!data || !data.ok || !data.audit) {
				replaceDom(auditBox, E('div', {
					'style': 'padding:10px 14px;border-radius:8px;background:#fce8e6;color:#c5221f;font-size:13px;'
				}, _('干扰扫描失败：') + ((data && data.error) || _('未知错误'))));
				return;
			}
			renderOptSummary(data);
			var a2 = data.audit.band2 || {};
			var a5 = data.audit.band5 || {};
			var nodes = [];

			nodes.push(E('div', {
				'style': 'padding:12px 14px;border-radius:8px;border:1px solid rgba(37,147,252,0.35);background:rgba(37,147,252,0.06);font-size:13px;line-height:1.7;'
			}, [
				E('div', { 'style': 'font-weight:600;margin-bottom:4px;' }, _('智能信道体检结论')),
				E('div', {}, [
					E('strong', {}, '2.4 GHz：'),
					E('span', { 'style': 'color:' + (a2.should_switch ? '#d97706' : '#16a34a') + ';font-weight:500;' }, a2.reason || '-')
				]),
				E('div', {}, [
					E('strong', {}, '5 GHz：'),
					E('span', { 'style': 'color:' + (a5.should_switch ? '#d97706' : '#16a34a') + ';font-weight:500;' }, a5.reason || '-')
				]),
				a5.scan_note ? E('div', { 'style': 'font-size:12px;opacity:0.78;margin-top:4px;' }, _('提示：') + a5.scan_note) : null
			]));

			var candRows = [];
			var c2 = a2.candidates || [];
			for (var idx2 = 0; idx2 < c2.length; idx2++) {
				var x2 = c2[idx2];
				var tag2 = (x2.is_current ? _('当前') : '') + (x2.channel === a2.recommended_channel ? (x2.is_current ? ' / ' : '') + _('推荐') : '');
				candRows.push(E('tr', { 'class': 'tr' }, [
					E('td', { 'class': 'td' }, '2.4 GHz'),
					E('td', { 'class': 'td' }, 'CH ' + x2.channel + (tag2 ? (' [' + tag2 + ']') : '')),
					E('td', { 'class': 'td', 'style': 'font-weight:600;color:' + scoreColor(x2.score) + ';' }, String(x2.score) + ' / 100'),
					E('td', { 'class': 'td' }, String(x2.co_aps) + ' / ' + String(x2.adj_aps) + (x2.same_ssid_peers > 0 ? (' (含兄弟路由 ' + x2.same_ssid_peers + ')') : '')),
					E('td', { 'class': 'td' }, (x2.noise_dbm != null ? x2.noise_dbm + ' dBm' : '-') + ' / ' + x2.busy_pct + '%')
				]));
			}
			var c5 = a5.candidates || [];
			for (var idx5 = 0; idx5 < c5.length; idx5++) {
				var x5 = c5[idx5];
				var tag5 = (x5.is_current ? _('当前') : '') + (x5.channel === a5.recommended_channel ? (x5.is_current ? ' / ' : '') + _('推荐') : '');
				candRows.push(E('tr', { 'class': 'tr' }, [
					E('td', { 'class': 'td' }, '5 GHz (' + (a5.recommended_htmode || '-') + ')'),
					E('td', { 'class': 'td' }, 'CH ' + x5.channel + (tag5 ? (' [' + tag5 + ']') : '') + ' · 上限 ' + x5.max_txpower + ' dBm'),
					E('td', { 'class': 'td', 'style': 'font-weight:600;color:' + scoreColor(x5.score) + ';' }, String(x5.score) + ' / 100'),
					E('td', { 'class': 'td' }, String(x5.co_aps) + ' / 0' + (x5.same_ssid_peers > 0 ? (' (含兄弟路由 ' + x5.same_ssid_peers + ')') : '')),
					E('td', { 'class': 'td' }, (x5.noise_dbm != null ? x5.noise_dbm + ' dBm' : '-') + ' / ' + x5.busy_pct + '%')
				]));
			}

			if (candRows.length) {
				nodes.push(E('div', { 'style': 'margin-top:12px;' }, [
					E('div', { 'style': 'font-weight:600;font-size:13px;margin-bottom:6px;' }, _('候选信道干扰评分（分值越低越干净）')),
					E('table', { 'class': 'table' }, [
						E('tr', { 'class': 'tr table-titles' }, [
							E('th', { 'class': 'th' }, _('频段')),
							E('th', { 'class': 'th' }, _('候选信道')),
							E('th', { 'class': 'th' }, _('干扰评分')),
							E('th', { 'class': 'th' }, _('同频 / 邻频 AP')),
							E('th', { 'class': 'th' }, _('底噪 / 繁忙度'))
						])
					].concat(candRows))
				]));
			}

			var nbRows = [];
			var allNbs = [].concat(a2.neighbors || [], a5.neighbors || []);
			for (var ni = 0; ni < allNbs.length && ni < 15; ni++) {
				var ap = allNbs[ni];
				nbRows.push(E('tr', { 'class': 'tr' }, [
					E('td', { 'class': 'td' }, (ap.ssid || _('(隐藏 SSID)')) + (ap.same_ssid ? _(' [同SSID兄弟路由]') : '')),
					E('td', { 'class': 'td' }, 'CH ' + ap.channel + ' (' + ap.freq + ' MHz)'),
					E('td', { 'class': 'td' }, ap.signal + ' dBm'),
					E('td', { 'class': 'td' }, ap.bssid || '-')
				]));
			}
			if (nbRows.length) {
				nodes.push(E('div', { 'style': 'margin-top:12px;' }, [
					E('div', { 'style': 'font-weight:600;font-size:13px;margin-bottom:6px;' }, _('扫描到的周边 Wi-Fi（按信号强弱排序）')),
					E('table', { 'class': 'table' }, [
						E('tr', { 'class': 'tr table-titles' }, [
							E('th', { 'class': 'th' }, 'SSID'),
							E('th', { 'class': 'th' }, _('信道 / 频率')),
							E('th', { 'class': 'th' }, _('信号强度')),
							E('th', { 'class': 'th' }, 'BSSID')
						])
					].concat(nbRows))
				]));
			}

			replaceDom(auditBox, nodes);
		}

		function setOptButtonsDisabled(dis) {
			optBusy = dis;
			btnScan.disabled = dis;
			btnOpt2g.disabled = dis;
			btnOpt5g.disabled = dis;
			btnOptAll.disabled = dis;
			btnSaveOpt.disabled = dis;
		}

		var btnScan = E('button', {
			'id': 'sr7410_opt_scan',
			'class': 'btn cbi-button-action',
			'click': function() {
				if (optBusy)
					return;
				setOptButtonsDisabled(true);
				replaceDom(auditBox, E('p', { 'class': 'spinning', 'style': 'margin:6px 0;' }, _('正在扫描周边 Wi-Fi 同频干扰并计算最优信道…')));
				return callOptAudit(selMode5g.value).then(function(res) {
					renderAuditResult(res);
				}).catch(function(err) {
					renderAuditResult({ ok: false, error: err && err.message ? err.message : String(err) });
				}).finally(function() {
					setOptButtonsDisabled(false);
				});
			}
		}, _('立即扫描周边干扰'));

		function runOptimize(band, label) {
			if (optBusy)
				return;
			setOptButtonsDisabled(true);
			return callOptApply(band, selMode5g.value, '', '').then(function(res) {
				if (!res || res.ok !== true)
					throw new Error((res && res.error) || _('优化失败'));
				ui.addNotification(null, E('p', {}, label + '：' + (res.message || _('已完成'))), 'info');
				return callStatus().then(function(st) {
					if (st && st.optimizer)
						renderOptSummary(st.optimizer);
				}).catch(function() {});
			}).catch(function(err) {
				ui.addNotification(null, E('p', {}, label + _('失败：') + (err && err.message ? err.message : String(err))), 'error');
			}).finally(function() {
				setOptButtonsDisabled(false);
			});
		}

		var btnOpt2g = E('button', {
			'id': 'sr7410_opt_apply_2g',
			'class': 'btn cbi-button-positive',
			'click': function() { return runOptimize('2g', _('2.4G 信道优化')); }
		}, _('一键优化 2.4G 信道'));

		var btnOpt5g = E('button', {
			'id': 'sr7410_opt_apply_5g',
			'class': 'btn cbi-button-positive',
			'click': function() { return runOptimize('5g', _('5G 信道与信号优化')); }
		}, _('一键优化 5G 信道与信号'));

		var btnOptAll = E('button', {
			'id': 'sr7410_opt_apply_all',
			'class': 'btn cbi-button-apply',
			'click': function() { return runOptimize('all', _('双频一键抗干扰优化')); }
		}, _('一键全部优化'));

		var btnSaveOpt = E('button', {
			'id': 'sr7410_opt_save_cfg',
			'class': 'btn',
			'click': function() {
				if (optBusy)
					return;
				setOptButtonsDisabled(true);
				return callOptConfig(
					autoToggle.input.checked ? 1 : 0,
					parseInt(selHour.value, 10) || 4,
					selMode5g.value,
					optCfg.util_threshold_2g || 28,
					optCfg.util_threshold_5g || 30,
					chkCsa.checked ? 1 : 0,
					chkMesh.checked ? 1 : 0
				).then(function(res) {
					if (!res || res.ok !== true)
						throw new Error((res && res.error) || _('保存策略失败'));
					renderOptSummary(res);
					ui.addNotification(null, E('p', {}, _('智能信道优化策略已保存（') + (autoToggle.input.checked ? (_('已开启每日 ') + selHour.value + _(':15 低峰自动巡检')) : _('定时自动巡检已关闭')) + '）。'), 'info');
				}).catch(function(err) {
					ui.addNotification(null, E('p', {}, _('保存策略失败：') + (err && err.message ? err.message : String(err))), 'error');
				}).finally(function() {
					setOptButtonsDisabled(false);
				});
			}
		}, _('保存优化策略'));

		var liveRows = [];
		var phys = Object.keys(hostapdMap).sort();
		for (var k = 0; k < phys.length; k++) {
			var phy = phys[k];
			var h = hostapdMap[phy];
			var bandLabel = (h.hw_mode === 'a') ? '5 GHz' : '2.4 GHz';
			var muOn = (h.he_mu_beamformer === '1' || h.eht_mu_beamformer === '1' || h.vht_mu_beamformer === '1');
			var pTh = parseInt(h.punct_acs_threshold || '0', 10) || 0;
			var pBm = parseInt(h.punct_bitmap || '0', 10) || 0;
			var punctDesc = (h.hw_mode !== 'a')
				? _('2.4 GHz 协议不支持')
				: (pTh > 0 || pBm > 0
					? _('已启用') + ' (threshold=' + pTh + (pBm > 0 ? ', bitmap=0x' + pBm.toString(16) : '') + ')'
					: _('未启用'));
			liveRows.push(E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td' }, phy + ' (' + bandLabel + ' · CH ' + (h.channel || '-') + ')'),
				E('td', { 'class': 'td' }, h.ieee80211be === '1' ? 'Wi-Fi 7 (EHT)' : (h.ieee80211ax === '1' ? 'Wi-Fi 6 (HE)' : 'Legacy')),
				E('td', { 'class': 'td', 'style': 'font-weight:600;color:' + (muOn ? '#16a34a' : '#64748b') },
					muOn ? _('已启用') + ' (HE=' + h.he_mu_beamformer + (h.hw_mode === 'a' ? ', EHT=' + h.eht_mu_beamformer : '') + ')' : _('已关闭')),
				E('td', { 'class': 'td', 'style': 'font-weight:600;color:' + ((pTh > 0 || pBm > 0) ? '#16a34a' : '#64748b') }, punctDesc)
			]));
		}

		return E('div', { 'class': 'cbi-map', 'style': 'max-width:920px;' }, [
			E('h2', {}, _('Wi-Fi 高级特性')),
			E('div', { 'class': 'cbi-section', 'style': 'padding:20px 24px;' }, [
				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;' }, [
					E('span', { 'style': 'font-size:15px;font-weight:600;' }, 'MU-MIMO'),
					muToggle.el
				]),
				E('div', { 'style': infoStyle }, [
					E('span', { 'style': badgeStyle }, '!'),
					E('span', {}, _('MU-MIMO：“多用户，多输入，多输出”技术，路由器允许多个天线同时发送和接收多个信号（同时控制 VHT / Wi-Fi 6 HE / Wi-Fi 7 EHT MU-MIMO）。'))
				]),

				E('div', { 'style': 'display:flex;justify-content:space-between;align-items:center;margin-top:26px;' }, [
					E('span', { 'style': 'font-size:15px;font-weight:600;' }, 'Preamble Puncturing'),
					punctToggle.el
				]),
				E('div', { 'style': infoStyle }, [
					E('span', { 'style': badgeStyle }, '!'),
					E('span', {}, _('前导码打孔技术，Wi-Fi 7 路由器可以在信道内某些子信道被干扰或阻塞时“打孔”，自动跳过干扰子信道，继续利用未受干扰的部分传输数据，在高干扰环境下仍然提供稳定的高速连接，提高网络传输效率和连接稳定性。'))
				]),
				advRow,

				E('div', { 'style': 'text-align:center;margin-top:26px;' }, [ btnSubmit ])
			]),

			E('div', { 'class': 'cbi-section', 'id': 'sr7410_wifi_opt_section', 'style': 'margin-top:16px;padding:20px 24px;' }, [
				E('h3', { 'style': 'margin-top:0;margin-bottom:6px;' }, _('智能信道体检与同频抗干扰优化')),
				E('div', { 'style': infoStyle }, [
					E('span', { 'style': badgeStyle }, '!'),
					E('span', {}, _('自动扫描周边同频/邻频 Wi-Fi 与空口占用率：2.4 GHz 在 1 / 6 / 11 互不重叠信道间避让拥堵并保持智能家居兼容；5 GHz 支持在「极速 160MHz + 前导码打孔」与「强穿墙高功率 80MHz（高频 149~161，法规上限 33 dBm，免 DFS）」间按需切换，同频宽换信道优先使用 802.11h CSA 无感切换。'))
				]),

				optSummaryBox,

				E('div', { 'style': 'margin-top:14px;padding:12px 14px;border-radius:8px;background:rgba(148,163,184,0.08);display:flex;flex-direction:column;gap:10px;font-size:13px;' }, [
					E('div', { 'style': 'display:flex;align-items:center;gap:10px;flex-wrap:wrap;' }, [
						E('strong', {}, _('5 GHz 信道与信号策略：')),
						selMode5g
					]),
					E('div', { 'style': 'display:flex;align-items:center;gap:12px;flex-wrap:wrap;' }, [
						E('strong', {}, _('每日低峰自动巡检避干扰：')),
						autoToggle.el,
						E('span', {}, _('巡检时间：')),
						selHour,
						E('span', { 'style': 'font-size:12px;opacity:0.75;' }, _('（仅在空口高负载或同频冲突且距上次超过 4 小时时平滑切换，绝不擅自改动 5G 频宽）'))
					]),
					E('div', { 'style': 'display:flex;align-items:center;gap:18px;flex-wrap:wrap;' }, [
						E('label', { 'style': 'display:inline-flex;align-items:center;gap:6px;cursor:pointer;' }, [
							chkCsa,
							E('span', {}, _('优先使用 802.11h CSA 无感切信道（客户端不断线）'))
						]),
						E('label', { 'style': 'display:inline-flex;align-items:center;gap:6px;cursor:pointer;' }, [
							chkMesh,
							E('span', {}, _('自动错开同 SSID 兄弟路由信道（防止主/副路由互扰）'))
						]),
						btnSaveOpt
					])
				]),

				E('div', { 'style': 'margin-top:14px;display:flex;gap:10px;flex-wrap:wrap;align-items:center;' }, [
					btnScan,
					btnOpt2g,
					btnOpt5g,
					btnOptAll
				]),

				auditBox
			]),

			E('div', { 'class': 'cbi-section', 'style': 'margin-top:16px;padding:16px 20px;' }, [
				E('h3', { 'style': 'margin-top:0;' }, _('当前 hostapd 实时生效状态')),
				liveRows.length
					? E('table', { 'class': 'table' }, [
						E('tr', { 'class': 'tr table-titles' }, [
							E('th', { 'class': 'th' }, _('射频 / 频段')),
							E('th', { 'class': 'th' }, _('协议模式')),
							E('th', { 'class': 'th' }, _('MU-MIMO 实时状态')),
							E('th', { 'class': 'th' }, _('Preamble Puncturing 实时状态'))
						])
					].concat(liveRows))
					: E('p', { 'style': 'opacity:0.75;' }, _('未检测到运行中的 hostapd 配置（请确认无线已开启）。'))
			])
		]);
	},

	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
