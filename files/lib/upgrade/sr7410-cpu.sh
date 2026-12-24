# Clear active boot_id lock before saving sysupgrade backup so reflash does not trip unclean_restart.
sr7410_cpu_pre_upgrade_hook() {
	if [ -n "${IMAGE:-}" ] && [ "${TEST:-0}" = "0" ] && [ "${CONF_BACKUP_LIST:-0}" = "0" ] && [ -z "${CONF_BACKUP:-}" ]; then
		[ -x /usr/sbin/sr7410-cpu ] && /usr/sbin/sr7410-cpu stop >/dev/null 2>&1 || true
		[ -x /usr/sbin/sr7410-openclash-guard ] && /usr/sbin/sr7410-openclash-guard stop >/dev/null 2>&1 || true
	fi
}
append sysupgrade_init_conffiles sr7410_cpu_pre_upgrade_hook
