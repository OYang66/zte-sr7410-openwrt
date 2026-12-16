'use strict';
'require view';
'require dom';
'require form';
'require rpc';
'require fs';
'require ui';

const isReadonlyView = !L.hasViewPermission();

const callOtaStatus      = rpc.declare({ object: 'luci.sr7410-system', method: 'ota_status' });
const callOtaConfig      = rpc.declare({ object: 'luci.sr7410-system', method: 'ota_config', params: ['repo', 'mirror'] });
const callOtaCheck       = rpc.declare({ object: 'luci.sr7410-system', method: 'ota_check' });
const callOtaDownload    = rpc.declare({ object: 'luci.sr7410-system', method: 'ota_download', params: ['url', 'size', 'tag', 'asset_name'] });
const callOtaVerifyLocal = rpc.declare({ object: 'luci.sr7410-system', method: 'ota_verify_local', params: ['path'] });
const callOtaCancel      = rpc.declare({ object: 'luci.sr7410-system', method: 'ota_cancel' });
const callOtaFlash       = rpc.declare({ object: 'luci.sr7410-system', method: 'ota_flash', params: ['keep_config'] });

function fmtMiB(bytes) {
	if (!bytes || bytes <= 0) return '0 MiB';
	return (bytes / (1024 * 1024)).toFixed(2) + ' MiB';
}

const mapdata = { actions: {}, config: {} };

return view.extend({
	_pollTimer: null,
	_destroyed: false,

	_stopPoll() {
		if (this._pollTimer) {
			clearTimeout(this._pollTimer);
			this._pollTimer = null;
		}
	},

	load() {
		return Promise.all([
			L.resolveDefault(fs.stat('/lib/upgrade/platform.sh'), {}),
			fs.trimmed('/proc/sys/kernel/hostname'),
			fs.trimmed('/proc/mtd'),
			fs.trimmed('/proc/partitions'),
			fs.trimmed('/proc/mounts'),
			L.resolveDefault(callOtaStatus(), {})
		]);
	},

	handleBackup(ev) {
		const formEl = E('form', {
			method: 'post',
			action: L.env.cgi_base + '/cgi-backup',
			enctype: 'application/x-www-form-urlencoded'
		}, E('input', { type: 'hidden', name: 'sessionid', value: rpc.getSessionID() }));
		ev.currentTarget.parentNode.appendChild(formEl);
		formEl.submit();
		formEl.parentNode.removeChild(formEl);
	},

	handleFirstboot(ev) {
		if (!confirm(_('Do you really want to erase all settings?')))
			return;
		ui.showModal(_('Erasing...'), [
			E('p', { 'class': 'spinning' }, _('The system is erasing the configuration partition now and will reboot itself when finished.'))
		]);
		fs.exec('/sbin/firstboot', ['-r', '-y']);
		ui.awaitReconnect('192.168.5.1', 'sr7410.lan', window.location.host);
	},

	handleRestore(ev) {
		return ui.uploadFile('/tmp/backup.tar.gz', ev.target).then(L.bind(function(btn) {
			btn.firstChild.data = _('Checking archive…');
			return fs.exec('/bin/tar', ['-tzf', '/tmp/backup.tar.gz']);
		}, this, ev.target)).then(L.bind(function(btn, res) {
			if (res.code != 0) {
				ui.addNotification(null, E('p', _('The uploaded backup archive is not readable')));
				return fs.remove('/tmp/backup.tar.gz');
			}
			ui.showModal(_('Apply backup?'), [
				E('p', _('The uploaded backup archive appears to be valid and contains the files listed below. Press "Continue" to restore the backup and reboot, or "Cancel" to abort the operation.')),
				E('pre', {}, [res.stdout]),
				E('div', { 'class': 'right' }, [
					E('button', {
						'class': 'btn',
						'click': ui.createHandlerFn(this, function() {
							return fs.remove('/tmp/backup.tar.gz').finally(ui.hideModal);
						})
					}, [_('Cancel')]),
					' ',
					E('button', {
						'class': 'btn cbi-button-action important',
						'click': ui.createHandlerFn(this, 'handleRestoreConfirm', btn)
					}, [_('Continue')])
				])
			]);
		}, this, ev.target)).catch(function(e) {
			ui.addNotification(null, E('p', e.message));
		}).finally(L.bind(function(btn) {
			btn.firstChild.data = _('Upload archive...');
		}, this, ev.target));
	},

	handleRestoreConfirm(btn) {
		return fs.exec('/sbin/sysupgrade', ['--restore-backup', '/tmp/backup.tar.gz']).then(L.bind(function(b, res) {
			if (res.code != 0) {
				ui.addNotification(null, [
					E('p', _('The restore command failed with code %d').format(res.code)),
					res.stderr ? E('pre', {}, [res.stderr]) : ''
				]);
				L.raise('Error', 'Unpack failed');
			}
			b.firstChild.data = _('Rebooting…');
			return fs.exec('/sbin/reboot');
		}, this, btn)).then(L.bind(function(res) {
			if (res.code != 0) {
				ui.addNotification(null, E('p', _('The reboot command failed with code %d').format(res.code)));
				L.raise('Error', 'Reboot failed');
			}
			ui.showModal(_('Rebooting…'), [
				E('p', { 'class': 'spinning' }, _('The system is rebooting now. If the restored configuration changed the current LAN IP address, you might need to reconnect manually.'))
			]);
			ui.awaitReconnect(window.location.host, '192.168.5.1', 'sr7410.lan');
		}, this)).catch(function(e) {
			ui.addNotification(null, E('p', e.message));
		}).finally(function() {
			btn.firstChild.data = _('Upload archive...');
		});
	},

	handleBlock(hostname, ev) {
		const mtdblock = dom.parent(ev.target, '.cbi-section').querySelector('[data-name="mtdselect"] select');
		const mtdnumber = mtdblock.value;
		const mtdname = mtdblock.selectedOptions[0].text.replace(/([^a-zA-Z0-9]+)/g, '-');
		const formEl = E('form', {
			'method': 'post',
			'action': L.env.cgi_base + '/cgi-download',
			'enctype': 'application/x-www-form-urlencoded'
		}, [
			E('input', { 'type': 'hidden', 'name': 'sessionid', 'value': rpc.getSessionID() }),
			E('input', { 'type': 'hidden', 'name': 'path', 'value': '/dev/mtdblock%d'.format(mtdnumber) }),
			E('input', { 'type': 'hidden', 'name': 'filename', 'value': '%s.mtd%d.%s.bin'.format(hostname, mtdnumber, mtdname) })
		]);
		ev.currentTarget.parentNode.appendChild(formEl);
		formEl.submit();
		formEl.parentNode.removeChild(formEl);
	},

	handleBackupList() {
		return fs.exec('/sbin/sysupgrade', ['--list-backup']).then(function(res) {
			if (res.code != 0) {
				ui.addNotification(null, [
					E('p', _('The sysupgrade command failed with code %d').format(res.code)),
					res.stderr ? E('pre', {}, [res.stderr]) : ''
				]);
				L.raise('Error', 'Sysupgrade failed');
			}
			ui.showModal(_('Backup file list'), [
				E('p', _('Below is the determined list of files to backup. It consists of changed configuration files marked by opkg, essential base files and the user defined backup patterns.')),
				E('ul', {}, (res.stdout || '').trim().split(/\n/).map(function(ln) { return E('li', {}, ln); })),
				E('div', { 'class': 'right' }, [
					E('button', { 'class': 'btn', 'click': ui.hideModal }, [_('Dismiss')])
				])
			], 'cbi-modal');
		});
	},

	handleBackupSave(m) {
		return m.save(function() {
			return fs.write('/etc/sysupgrade.conf', mapdata.config.editlist.trim().replace(/\r\n/g, '\n') + '\n');
		}).then(function() {
			ui.addNotification(null, E('p', _('Contents have been saved.')), 'info');
		}).catch(function(e) {
			ui.addNotification(null, E('p', _('Unable to save contents: %s').format(e)));
		});
	},

	_buildSr7410UpgradePanel(initial) {
		const self = this;
		let state = initial || {};
		const dev = state.device || {};
		const cur = state.current || {};
		const releaseListEl = E('div', { 'id': 'sr-ota-releases', 'style': 'margin-top:12px;' });
		const stageBoxEl = E('div', { 'id': 'sr-ota-stage', 'style': 'margin-top:12px;' });

		const badgeStyleOk = 'display:inline-block;padding:2px 10px;border-radius:12px;background:#e6f4ea;color:#137333;font-weight:600;font-size:12px;';
		const badgeStyleWarn = 'display:inline-block;padding:2px 10px;border-radius:12px;background:#fce8e6;color:#c5221f;font-weight:600;font-size:12px;';

		const inpRepo = E('input', {
			'type': 'text',
			'class': 'cbi-input-text',
			'value': state.repo || 'OYang66/zte-sr7410-openwrt',
			'placeholder': 'owner/repo',
			'disabled': isReadonlyView || null,
			'style': 'width:250px;'
		});
		const inpMirror = E('input', {
			'type': 'text',
			'class': 'cbi-input-text',
			'value': state.mirror || '',
			'placeholder': '留空=直连 GitHub，或填 https://ghfast.top/',
			'disabled': isReadonlyView || null,
			'style': 'width:260px;'
		});

		const keepCheckbox = E('input', {
			'id': 'sr-keep-config',
			'type': 'checkbox',
			'checked': 'checked',
			'disabled': isReadonlyView || null,
			'style': 'width:16px;height:16px;cursor:pointer;'
		});
		const keepHintEl = E('div', { 'style': 'font-size:12px;margin-top:6px;opacity:.85;' });

		function updateKeepHint() {
			if (keepCheckbox.checked) {
				keepHintEl.textContent = _('已勾选「保留本机配置」：升级前自动备份网口/WAN/PPPoE/光猫口/IPTV、Wi-Fi 名称与密码、EasyMesh 主从、OpenClash 订阅、全锥 NAT/防火墙、DHCP、SSH 密钥与密码，重启后无残留自动恢复（同时屏蔽旧默认脚本防止覆盖）。');
			} else {
				keepHintEl.textContent = _('未勾选：刷写时将清空 Overlay 分区，重启后恢复固件默认出厂配置（不影响不死 U-Boot 与原厂 A 槽）。');
			}
		}

		function renderStage(st) {
			state = st || state;
			const job = state.job || {};
			const phase = job.phase || 'idle';
			const nodes = [];

			if (phase === 'downloading' || phase === 'verifying') {
				const total = job.total_bytes || 0;
				const done = job.done_bytes || 0;
				const pct = total > 0 ? Math.min(100, Math.round(done * 100 / total)) : 0;
				nodes.push(E('div', { 'style': 'padding:14px;border:1px solid #cce3ff;border-radius:8px;background:#f0f7ff;' }, [
					E('p', { 'style': 'margin:0 0 8px;font-weight:600;' },
						phase === 'downloading'
							? _('正在下载固件：') + (job.asset_name || '') + ' (' + fmtMiB(done) + ' / ' + fmtMiB(total) + ' · ' + pct + '%)'
							: _('下载完成，正在执行 SHA-256 / CRC32 / 机型基线全量校验…')),
					E('div', { 'style': 'height:10px;background:#dbeafe;border-radius:5px;overflow:hidden;' }, [
						E('div', { 'style': 'height:100%;width:' + (phase === 'verifying' ? 100 : pct) + '%;background:#2593fc;transition:width .3s;' })
					]),
					E('div', { 'style': 'margin-top:10px;' }, [
						E('button', {
							'id': 'sr-ota-cancel',
							'class': 'btn',
							'disabled': isReadonlyView || null,
							'click': function(ev) {
								const cbtn = ev && ev.currentTarget;
								if (cbtn) {
									cbtn.disabled = true;
									cbtn.textContent = _('正在取消…');
								}
								self._stopPoll();
								callOtaCancel().then(function(cres) {
									if (!cres || cres.ok !== true) {
										ui.addNotification(null, E('p', {}, _('取消下载失败：') + ((cres && cres.error) || _('未知错误'))), 'error');
									} else {
										ui.addNotification(null, E('p', {}, _('已取消后台下载并清理暂存文件。')), 'info');
									}
									return refreshStatus();
								}).catch(function(err) {
									ui.addNotification(null, E('p', {}, _('取消下载异常：') + (err && err.message ? err.message : String(err))), 'error');
									refreshStatus();
								});
							}
						}, _('取消下载'))
					])
				]));
			} else if (phase === 'ready') {
				nodes.push(E('div', { 'style': 'padding:14px;border:1px solid #81c995;border-radius:8px;background:#f0fdf4;' }, [
					E('div', { 'style': 'font-weight:700;color:#137333;margin-bottom:6px;' }, _('✔ 固件校验 100% 通过，已就绪（刷写全程不触碰不死 U-Boot）')),
					E('p', { 'style': 'margin:4px 0;font-size:13px;' }, _('来源 / 文件：') + (job.source === 'github' ? 'GitHub Release (' + (job.tag || '') + ')' : _('本地上传')) + ' · ' + (job.asset_name || '')),
					E('p', { 'style': 'margin:4px 0;font-size:13px;' }, _('匹配基线：') + (job.profile_id || '') + _(' · 文件大小：') + fmtMiB(job.total_bytes || 0) + (job.build_date ? _(' · 构建时间：') + job.build_date : '')),
					E('p', { 'style': 'margin:4px 0;font-size:12px;font-family:monospace;word-break:break-all;' }, 'Payload SHA-256: ' + (job.sha256 || '')),
					E('p', { 'style': 'margin:8px 0 10px;font-size:13px;font-weight:600;' }, _('当前配置策略：') + (keepCheckbox.checked ? _('保留本机配置（网口 / Wi-Fi / Mesh / NAT / OpenClash 等）') : _('清空配置全新刷写'))),
					E('div', { 'style': 'display:flex;gap:10px;align-items:center;' }, [
						E('button', { 'class': 'btn cbi-button-negative important', 'disabled': isReadonlyView || null, 'click': confirmFlash }, _('开始安全刷写')),
						E('button', {
							'class': 'btn',
							'disabled': isReadonlyView || null,
							'click': function() {
								callOtaCancel().then(function() { refreshStatus(); });
							}
						}, _('清除暂存'))
					])
				]));
			} else if (phase === 'flashing') {
				nodes.push(E('div', { 'style': 'padding:14px;border:1px solid #f59e0b;border-radius:8px;background:#fffbeb;' }, [
					E('p', { 'class': 'spinning', 'style': 'margin:0;font-weight:600;' }, _('正在 RAMFS 安全刷写 B 槽固件（请勿断电），约 90 秒后自动重启…'))
				]));
			} else if (phase === 'error') {
				nodes.push(E('div', { 'style': 'padding:12px;border:1px solid #f28b82;border-radius:8px;background:#fce8e6;color:#c5221f;' }, [
					E('strong', {}, _('操作失败：')),
					E('span', {}, job.error || _('未知错误'))
				]));
			}
			stageBoxEl.replaceChildren.apply(stageBoxEl, nodes);
		}

		function confirmFlash() {
			const keep = !!keepCheckbox.checked;
			const job = (state && state.job) || {};
			ui.showModal(_('最终确认：刷写 SR7410 B 槽固件'), [
				E('p', {}, _('即将通过 OpenWrt 原生 RAMFS stage2 与内核安全围栏模块刷写以下固件：')),
				E('ul', {}, [
					E('li', {}, _('固件文件：') + (job.asset_name || 'firmware.bin')),
					E('li', {}, _('匹配基线：') + (job.profile_id || '') + _('（已与本机硬件交叉核验）')),
					E('li', {}, _('配置策略：') + (keep ? _('保留本机配置（网口 / Wi-Fi / Mesh / NAT / OpenClash / 密码）') : _('清空所有配置（恢复出厂默认）'))),
					E('li', { 'style': 'color:#137333;font-weight:600;' }, _('安全保障：内核围栏严格限定仅写入 0x05980000 之后的 B 槽内核/RootFS，全程物理隔离 1.5 MiB 不死 U-Boot 与原厂 A 槽。'))
				]),
				E('p', { 'style': 'color:#c5221f;font-weight:600;' }, _('刷写期间请切勿断电，完成后路由器将自动重启（约 60–90 秒）。')),
				E('div', { 'class': 'right' }, [
					E('button', { 'class': 'btn', 'click': ui.hideModal }, _('取消')),
					' ',
					E('button', {
						'class': 'btn cbi-button-negative important',
						'click': function() {
							ui.hideModal();
							ui.showModal(_('正在进入安全刷写流程…'), [
								E('p', { 'class': 'spinning' }, _('正在校验暂存固件并切换至 RAMFS 刷写，请勿断电，完成后将自动重连…'))
							]);
							callOtaFlash(keep).then(function(res) {
								if (!res || res.ok !== true) {
									ui.hideModal();
									ui.addNotification(null, E('p', {}, _('刷写启动失败：') + ((res && res.error) || _('未知错误'))), 'error');
									refreshStatus();
									return;
								}
								if (keep)
									ui.awaitReconnect(window.location.host);
								else
									ui.awaitReconnect('192.168.5.1', 'sr7410.lan', window.location.host);
							}).catch(function(err) {
								ui.hideModal();
								ui.addNotification(null, E('p', {}, _('刷写请求异常：') + (err.message || String(err))), 'error');
							});
						}
					}, _('确认刷写并重启'))
				])
			]);
		}

		function schedulePoll() {
			self._stopPoll();
			if (self._destroyed) return;
			self._pollTimer = setTimeout(function() {
				if (self._destroyed) return;
				refreshStatus();
			}, 1200);
		}

		function refreshStatus() {
			return callOtaStatus().then(function(st) {
				if (self._destroyed) return;
				renderStage(st);
				const ph = st && st.job && st.job.phase;
				if (ph === 'downloading' || ph === 'verifying' || st.busy)
					schedulePoll();
			}).catch(function() {});
		}

		function renderReleases(res) {
			if (!res || res.ok !== true) {
				releaseListEl.replaceChildren(E('div', { 'style': 'padding:10px;border-radius:6px;background:#fce8e6;color:#c5221f;' },
					_('检测失败：') + ((res && res.error) || _('无法连接 GitHub'))));
				return;
			}
			const latest = res.latest || {};
			const items = (res.releases || []).slice(0, 5);
			const headerMsg = res.update_available
				? E('span', { 'style': badgeStyleOk }, _('发现可用更新：') + (latest.tag || ''))
				: E('span', { 'style': 'display:inline-block;padding:2px 10px;border-radius:12px;background:#e8f0fe;color:#1967d2;font-weight:600;font-size:12px;' }, _('当前已是仓库最新匹配版本：') + (latest.tag || ''));

			const rows = items.map(function(r) {
				return E('div', { 'style': 'padding:10px 12px;margin-top:8px;border:1px solid #e2e8f0;border-radius:8px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;' }, [
					E('div', { 'style': 'flex:1;min-width:220px;' }, [
						E('div', { 'style': 'font-weight:600;' }, (r.name || r.tag) + (r.prerelease ? ' [Pre-release]' : '')),
						E('div', { 'style': 'font-size:12px;opacity:.8;margin-top:2px;' },
							_('标签：') + r.tag + _(' · 固件：') + r.asset_name + ' (' + fmtMiB(r.asset_size) + ')' +
							(r.published_at ? _(' · 发布：') + r.published_at.slice(0, 10) : ''))
					]),
					E('button', {
						'class': 'btn cbi-button-action important',
						'disabled': isReadonlyView || null,
						'click': function() {
							callOtaDownload(r.download_url, r.asset_size, r.tag, r.asset_name).then(function(dres) {
								if (!dres || dres.ok !== true) {
									ui.addNotification(null, E('p', {}, (dres && dres.error) || _('启动下载失败')), 'error');
									return;
								}
								refreshStatus();
							}).catch(function(err) {
								ui.addNotification(null, E('p', {}, _('下载请求失败：') + (err.message || String(err))), 'error');
							});
						}
					}, _('下载并校验'))
				]);
			});

			releaseListEl.replaceChildren(
				E('div', { 'style': 'margin-bottom:6px;' }, [
					headerMsg,
					' ',
					E('span', { 'style': 'font-size:12px;opacity:.75;' }, _('（已自动匹配本机基线：') + (res.profile_id || '') + '）')
				]),
				E('div', {}, rows)
			);
		}

		keepCheckbox.addEventListener('change', function() {
			updateKeepHint();
			if (state && state.job && state.job.phase === 'ready') renderStage(state);
		});
		updateKeepHint();

		const btnSaveCfg = E('button', {
			'class': 'btn',
			'disabled': isReadonlyView || null,
			'click': function() {
				btnSaveCfg.disabled = true;
				callOtaConfig(inpRepo.value.trim(), inpMirror.value.trim()).then(function(res) {
					if (!res || res.ok !== true)
						throw new Error((res && res.error) || _('保存失败'));
					ui.addNotification(null, E('p', {}, _('GitHub 仓库配置已保存。')), 'info');
				}).catch(function(err) {
					ui.addNotification(null, E('p', {}, err.message || String(err)), 'error');
				}).finally(function() { btnSaveCfg.disabled = isReadonlyView; });
			}
		}, _('保存仓库设置'));

		const btnCheck = E('button', {
			'id': 'sr-ota-check',
			'class': 'btn cbi-button-action important',
			'click': function() {
				btnCheck.disabled = true;
				releaseListEl.replaceChildren(E('p', { 'class': 'spinning' }, _('正在连接 GitHub Releases 检测匹配固件…')));
				callOtaCheck().then(function(res) {
					renderReleases(res);
				}).catch(function(err) {
					renderReleases({ ok: false, error: err.message || String(err) });
				}).finally(function() { btnCheck.disabled = false; });
			}
		}, _('检测 GitHub 更新'));

		const btnUpload = E('button', {
			'id': 'sr-ota-upload',
			'class': 'btn cbi-button-action important',
			'disabled': isReadonlyView || null,
			'click': function(ev) {
				const phNow = state && state.job && state.job.phase;
				if (state && (state.busy || phNow === 'downloading' || phNow === 'verifying')) {
					ui.addNotification(null, E('p', {}, _('当前有下载或校验任务正在运行，请先点击“取消下载”并等待结束。')), 'error');
					refreshStatus();
					return;
				}
				ui.uploadFile('/tmp/sr7410-upload.bin', ev.target).then(function() {
					stageBoxEl.replaceChildren(E('p', { 'class': 'spinning' }, _('上传完成，正在校验 SHA-256 / CRC32 与硬件基线…')));
					return callOtaVerifyLocal('/tmp/sr7410-upload.bin');
				}).then(function(res) {
					if (!res || res.ok !== true) {
						ui.addNotification(null, E('p', {}, _('固件校验未通过：') + ((res && res.error) || _('未知错误'))), 'error');
					} else {
						ui.addNotification(null, E('p', {}, _('本地固件校验通过，请核对信息后点击“开始安全刷写”。')), 'info');
					}
					return refreshStatus();
				}).catch(function(err) {
					if (err && String(err.message || err).indexOf('cancelled') >= 0) return;
					ui.addNotification(null, E('p', {}, _('上传或校验失败：') + (err && err.message ? err.message : String(err))), 'error');
					refreshStatus();
				});
			}
		}, _('本地上传刷写固件…'));

		renderStage(state);
		if (state.busy || (state.job && (state.job.phase === 'downloading' || state.job.phase === 'verifying')))
			schedulePoll();

		window.addEventListener('pagehide', function() {
			self._destroyed = true;
			self._stopPoll();
		}, { once: true });

		const ubootOk = !!(dev.ok && dev.uboot_prefix_ok && dev.kernel2_readonly && dev.bfw_module_ready);

		return E('div', { 'style': 'padding:4px 0 8px;' }, [
			E('div', { 'style': 'display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px;font-size:13px;margin-bottom:10px;' }, [
				E('div', {}, [E('strong', {}, _('当前版本：')), cur.version || _('未知'), cur.tag ? ' (' + cur.tag + ')' : '']),
				E('div', {}, [E('strong', {}, _('硬件基线：')), dev.profile_id ? (dev.profile_id + ' · ' + dev.profile_label) : _('未识别')]),
				E('div', {}, [E('strong', {}, _('可用内存 (/tmp)：')), (dev.tmp_free_mib || 0) + ' MiB']),
				E('div', {}, [E('strong', {}, _('A/B 序号：')), 'A=' + (dev.a_serial || 0) + ' / B=' + (dev.b_serial || 0)])
			]),
			E('div', { 'style': 'margin-bottom:12px;' }, [
				E('span', { 'style': ubootOk ? badgeStyleOk : badgeStyleWarn },
					ubootOk
						? _('✔ 不死 U-Boot 已受内核硬围栏保护（前缀 CRC32 ') + (dev.uboot_prefix_crc32 || '') + _('，刷写全程物理隔离 0x05800000..0x05980000）')
						: _('⚠ 安全条件未完全就绪：') + (dev.error || (!dev.bfw_module_ready ? _('缺少 sr7410_bfw.ko') : _('U-Boot 前缀校验未通过'))))
			]),
			E('div', { 'style': 'padding:12px 14px;border:1px solid #e2e8f0;border-radius:8px;background:rgba(37,147,252,.04);margin-bottom:12px;' }, [
				E('label', { 'style': 'display:inline-flex;align-items:center;gap:8px;font-weight:600;cursor:pointer;' }, [
					keepCheckbox,
					_('刷写固件时保留本机配置（网口 / Wi-Fi / Mesh / NAT / OpenClash / 密码等）')
				]),
				keepHintEl
			]),
			stageBoxEl,
			E('div', { 'style': 'margin-top:12px;padding:12px 14px;border:1px solid #e2e8f0;border-radius:8px;' }, [
				E('div', { 'style': 'font-weight:600;margin-bottom:8px;' }, _('GitHub 仓库在线更新')),
				E('div', { 'style': 'display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:10px;' }, [
					E('label', {}, [_('GitHub 仓库：'), inpRepo]),
					E('label', {}, [_('加速镜像前缀（可选）：'), inpMirror])
				]),
				E('div', { 'style': 'display:flex;gap:10px;align-items:center;flex-wrap:wrap;' }, [
					btnCheck,
					btnSaveCfg,
					btnUpload
				]),
				E('div', { 'style': 'font-size:12px;opacity:.75;margin-top:8px;' },
					_('本地上传与在线更新均支持单文件 SR7410-WEB-6B3-*.bin / SR7410-WEB-7B4-*.bin（与不死 Web U-Boot 通用），上传或下载后自动执行 SHA-256 / CRC32 / 基线交叉校验。')),
				releaseListEl
			])
		]);
	},

	render([p_fstat, hostname, procmtd, procpart, procmounts, otaState]) {
		const has_sysupgrade = (p_fstat.type == 'file');
		const has_rootfs_data = (procmtd.match(/"rootfs_data"/) != null) || (procmounts.match('overlayfs:/overlay / ') != null);
		const m = new form.JSONMap(mapdata, _('Flash operations'));
		m.tabbed = true;
		m.readonly = isReadonlyView;

		let s, o, ss;

		s = m.section(form.NamedSection, 'actions', _('Actions'));

		/* 1. Native Backup */
		o = s.option(form.SectionValue, 'actions', form.NamedSection, 'actions', 'actions',
			_('Backup'),
			_('Click "Generate archive" to download a tar archive of the current configuration files.'));
		ss = o.subsection;
		o = ss.option(form.Button, 'dl_backup', _('Download backup'));
		o.inputstyle = 'action important';
		o.inputtitle = _('Generate archive');
		o.onclick = this.handleBackup;

		/* 2. Native Restore & Reset */
		o = s.option(form.SectionValue, 'actions', form.NamedSection, 'actions', 'actions',
			_('Restore'),
			_('To restore configuration files, you can upload a previously generated backup archive here. To reset the firmware to its initial state, click "Perform reset" (only possible with squashfs images).'));
		ss = o.subsection;
		if (has_rootfs_data) {
			o = ss.option(form.Button, 'reset', _('Reset to defaults'));
			o.inputstyle = 'negative important';
			o.inputtitle = _('Perform reset');
			o.onclick = this.handleFirstboot;
		}
		o = ss.option(form.Button, 'restore', _('Restore backup'),
			_('Custom files (certificates, scripts) may remain on the system. To prevent this, perform a factory-reset first.'));
		o.inputstyle = 'action important';
		o.inputtitle = _('Upload archive...');
		o.onclick = L.bind(this.handleRestore, this);

		/* 3. Native Save mtdblock contents */
		const mtdblocks = [];
		procmtd.split(/\n/).forEach(function(ln) {
			const match = ln.match(/^mtd(\d+): .+ "(.+?)"$/);
			if (match) mtdblocks.push(match[1], match[2]);
		});
		if (mtdblocks.length) {
			o = s.option(form.SectionValue, 'actions', form.NamedSection, 'actions', 'actions',
				_('Save mtdblock contents'),
				_('Click "Save mtdblock" to download specified mtdblock file. (NOTE: THIS FEATURE IS FOR PROFESSIONALS! )'));
			ss = o.subsection;
			o = ss.option(form.ListValue, 'mtdselect', _('Choose mtdblock'));
			for (let i = 0; i < mtdblocks.length; i += 2)
				o.value(mtdblocks[i], mtdblocks[i + 1]);
			o = ss.option(form.Button, 'mtddownload', _('Download mtdblock'));
			o.inputstyle = 'action important';
			o.inputtitle = _('Save mtdblock');
			o.onclick = L.bind(this.handleBlock, this, hostname);
		}

		/* Tab 2: Native Configuration (sysupgrade.conf & backup file list) */
		s = m.section(form.NamedSection, 'config', 'config', _('Configuration'),
			_('This is a list of shell glob patterns for matching files and directories to include during sysupgrade. Modified files in /etc/config/ and certain other configurations are automatically preserved.'));
		s.render = L.bind(function(viewObj) {
			return form.NamedSection.prototype.render.apply(this, this.varargs(arguments, 1)).then(L.bind(function(node) {
				node.appendChild(E('div', { 'class': 'cbi-page-actions' }, [
					E('button', {
						'class': 'cbi-button cbi-button-save',
						'click': ui.createHandlerFn(viewObj, 'handleBackupSave', this.map),
						'disabled': isReadonlyView || null
					}, [_('Save')])
				]));
				return node;
			}, this));
		}, s, this);
		o = s.option(form.Button, 'showlist', _('Show current backup file list'));
		o.inputstyle = 'action';
		o.inputtitle = _('Open list...');
		o.onclick = L.bind(this.handleBackupList, this);
		o = s.option(form.TextValue, 'editlist');
		o.forcewrite = true;
		o.rows = 30;
		o.load = function() {
			return L.resolveDefault(fs.read('/etc/sysupgrade.conf'), '');
		};

		return m.render().then(L.bind(function(mapNode) {
			const actionsTab = mapNode.querySelector('.cbi-map-tabbed > .cbi-section') || mapNode.querySelector('.cbi-section') || mapNode;
			const upgradeSection = E('div', { 'class': 'cbi-section', 'id': 'sr7410-upgrade-section' }, [
				E('h3', {}, _('刷写新固件与 GitHub 在线更新（不死 U-Boot 安全保护）')),
				E('div', { 'class': 'cbi-section-descr' },
					has_sysupgrade
						? _('支持直接检测 GitHub 仓库在线更新或本地上传 SR7410-WEB-*.bin 固件包；全程经 RAMFS 与内核硬围栏刷写，不触碰不死 U-Boot 与原厂 A 槽。')
						: _('当前未检测到 /lib/upgrade/platform.sh。')),
				this._buildSr7410UpgradePanel(otaState)
			]);
			actionsTab.insertBefore(upgradeSection, actionsTab.firstChild);
			return mapNode;
		}, this));
	},

	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
