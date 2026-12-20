# SPDX-License-Identifier: GPL-2.0-only
#
# ZTE SR7410 (ZX279133) B-slot sysupgrade platform hooks.
# Uses the kernel-fenced sr7410_bfw.ko partition [0x05980000, b_header_off)
# and static sr7410-webflash to perform Header-Last SPI-NAND upgrades inside
# stage2 RAMFS without ever touching mtd0..mtd4 or the 1.5 MiB Immortal U-Boot.

RAMFS_COPY_BIN='/usr/sbin/sr7410-webflash /sbin/insmod /sbin/rmmod'
RAMFS_COPY_DATA='/lib/modules/6.18.38+/sr7410_bfw.ko'

platform_check_image() {
	[ "$#" -gt 1 ] && return 1
	local img="$1"
	local out
	[ -x /usr/sbin/sr7410-webflash ] || {
		echo "sr7410-webflash not found" >&2
		return 1
	}
	out="$(/usr/sbin/sr7410-webflash verify "$img" 2>&1)" || {
		echo "SR7410 image verification failed: $out" >&2
		return 1
	}
	return 0
}

platform_do_upgrade() {
	local img="$1"
	local bfw_ko="/lib/modules/6.18.38+/sr7410_bfw.ko"
	local rc=0
	local tries=0

	if ! grep -q '"b_firmware"' /proc/mtd 2>/dev/null; then
		if [ ! -f "$bfw_ko" ]; then
			v "ERROR: missing $bfw_ko; aborting upgrade without touching flash"
			return 1
		fi
		insmod "$bfw_ko" || {
			v "ERROR: failed to load sr7410_bfw.ko; aborting upgrade"
			return 1
		}
		while ! grep -q '"b_firmware"' /proc/mtd 2>/dev/null; do
			tries=$((tries + 1))
			[ "$tries" -lt 20 ] || {
				v "ERROR: b_firmware partition did not appear"
				rmmod sr7410_bfw 2>/dev/null || true
				return 1
			}
			sleep 1
		done
	fi

	# Ensure /dev/mtdN node exists in RAMFS for newly registered b_firmware
	local bfw_idx ov_idx
	bfw_idx="$(awk -F: '/"b_firmware"/ { sub(/^mtd/, "", $1); print $1; exit }' /proc/mtd)"
	if [ -n "$bfw_idx" ] && [ ! -e "/dev/mtd$bfw_idx" ]; then
		mknod "/dev/mtd$bfw_idx" c 90 "$((bfw_idx * 2))" 2>/dev/null || true
	fi
	# Ensure /dev/mtdblockN node exists in RAMFS for rootfs_data JFFS2 staging
	ov_idx="$(awk -F: '/"rootfs_data"/ { sub(/^mtd/, "", $1); print $1; exit }' /proc/mtd)"
	if [ -n "$ov_idx" ] && [ ! -e "/dev/mtdblock$ov_idx" ]; then
		mknod "/dev/mtdblock$ov_idx" b 31 "$ov_idx" 2>/dev/null || true
	fi

	# In OpenWrt procd stage2, SAVE_CONFIG is not propagated into the RAMFS
	# environment; UPGRADE_BACKUP is set and points to /tmp/sysupgrade.tgz iff
	# sysupgrade was invoked to keep configuration (without -n).
	if [ -n "${UPGRADE_BACKUP:-}" ]; then
		if [ ! -s "$UPGRADE_BACKUP" ]; then
			v "ERROR: UPGRADE_BACKUP ($UPGRADE_BACKUP) is missing or empty; aborting keep-config upgrade"
			rmmod sr7410_bfw 2>/dev/null || true
			return 1
		fi
		v "SR7410 keep-config backup detected: $UPGRADE_BACKUP ($(wc -c < "$UPGRADE_BACKUP" 2>/dev/null || echo 0) bytes)"
		/usr/sbin/sr7410-webflash flash "$img" --keep-config --backup "$UPGRADE_BACKUP" || rc=$?
	else
		/usr/sbin/sr7410-webflash flash "$img" --wipe-config || rc=$?
	fi

	rmmod sr7410_bfw 2>/dev/null || true
	return "$rc"
}
