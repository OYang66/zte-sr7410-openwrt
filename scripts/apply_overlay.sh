#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Apply SR7410 userspace overlay to a target rootfs directory and
# enforce strict file permissions (zero world-writable files so rpcd/ucode.so
# never rejects LuCI scripts).
set -eu

if [ "$#" -ne 1 ] || [ ! -d "$1" ]; then
    echo "Usage: $0 <target-rootfs-dir>" >&2
    exit 1
fi

ROOT="$1"
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
REPO_DIR="$(dirname -- "$SCRIPT_DIR")"
SRC="$REPO_DIR/files"

cp -a "$SRC/." "$ROOT/"

# Enforce executable permissions on scripts/init/hotplug/uci-defaults and compiled binaries
for rel in \
    etc/init.d/rpcd \
    etc/init.d/sr7410-rpcd-assets \
    usr/libexec/sr7410-rpcd-sync \
    usr/libexec/sr7410-radio-sync \
    usr/sbin/sr7410-cpu \
    usr/sbin/sr7410-woe-lab \
    usr/sbin/sr7410-openclash-guard \
    etc/uci-defaults/99-z-sr7410-cpu-v1 \
    etc/uci-defaults/99-z-sr7410-stability-v30 \
    usr/sbin/sr7410-ledgpio \
    usr/sbin/sr7410-webflash \
    usr/sbin/sr7410-ota \
    usr/lib/zte-mesh/root/lib/libzte_agent_mm.so \
    usr/lib/zte-mesh/root/bin/db-engine-probe \
    usr/sbin/sr7410-usb \
    usr/sbin/sfdisk \
    usr/sbin/mke2fs \
    usr/sbin/e2fsck \
    usr/sbin/mkfs.exfat \
    usr/lib/libnl-3.so.200.26.0 \
    usr/lib/libnl-genl-3.so.200.26.0 \
    usr/lib/libcom_err.so.0.0 \
    usr/lib/libe2p.so.2.3 \
    usr/lib/libext2fs.so.2.4 \
    usr/lib/libfdisk.so.1.1.0 \
    usr/lib/libsmartcols.so.1.1.0 \
    usr/lib/libss.so.2.0 \
    usr/lib/libuuid.so.1.3.0 \
    etc/init.d/sr7410-usb \
    etc/uci-defaults/99-z-sr7410-usb-v20 \
    sbin/fw4 \
    usr/sbin/sr7410-fullcone-apply \
    etc/init.d/sr7410-nat \
    etc/uci-defaults/99-z-sr7410-nat-v19 \
    bin/genwancfg \
    sbin/tempinfo \
    lib/netifd/proto/ppp.sh \
    usr/libexec/zx279133-wan-ports \
    usr/libexec/zte-mesh/utf8-text \
    usr/libexec/zte-mesh/attach \
    usr/libexec/zte-mesh/wlan-sync \
    usr/libexec/rpcd/luci.zte-mesh \
    usr/sbin/sr7410-status-led \
    usr/sbin/sr7410-switch-stock \
    usr/sbin/sr7410-ota \
    lib/upgrade/platform.sh \
    usr/sbin/sr7410-wifi-watchdog \
    usr/sbin/sr7410-wifi-opt \
    usr/sbin/sr7410-wan-speedtest \
    etc/board.d/99-z-sr7410-physical-ports \
    etc/uci-defaults/98-sr7410-ppu5-eth0-migrate \
    etc/uci-defaults/99-sr7410-opt-defaults \
    etc/uci-defaults/99zz-sr7410-optimized-defaults \
    etc/uci-defaults/99-z-sr7410-auto-dns-dhcp \
    etc/uci-defaults/99-z-sr7410-stability-v18 \
    etc/uci-defaults/99-z-sr7410-netopt-v26 \
    etc/uci-defaults/99-z-sr7410-wifi-irq-v1 \
    etc/uci-defaults/40_luci-adblock-fast \
    etc/uci-defaults/90-adblock-fast \
    etc/uci-defaults/95_adblock-fast-api \
    etc/uci-defaults/luci-i18n-adblock-fast-zh-cn \
    etc/init.d/adblock-fast \
    usr/bin/resolveip \
    etc/openclash/custom/openclash_custom_overwrite.sh \
    usr/sbin/sr7410-wifi-mac-auto \
    etc/init.d/sr7410-wifi-mac \
    etc/hotplug.d/iface/01-dialcheck \
    etc/hotplug.d/iface/01-mvifcreate \
    etc/hotplug.d/iface/95-sr7410-pppoe-rps \
    etc/hotplug.d/iface/99-sr7410-openclash-wan \
    etc/hotplug.d/net/95-sr7410-woe \
    etc/hotplug.d/net/98-sr7410-irq-balance \
    etc/init.d/done \
    etc/init.d/homebox \
    etc/init.d/openclash \
    etc/init.d/sr7410-cpufreq \
    etc/init.d/sr7410-woe \
    etc/init.d/sr7410-feature-guard \
    etc/init.d/sr7410-openclash-guard \
    etc/init.d/sr7410-irq-balance \
    etc/init.d/sr7410-rom-sync \
    etc/init.d/sr7410-status-led \
    etc/init.d/sr7410-wifi-txpower \
    etc/init.d/sr7410-wifi-watchdog \
    etc/init.d/syncdial \
    etc/init.d/turboacc \
    etc/init.d/zte-mesh \
    etc/rc.local
do
    [ -f "$ROOT/$rel" ] && chmod 0755 "$ROOT/$rel"
done

if [ -f "$ROOT/etc/init.d/sr7410-rpcd-assets" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-rpcd-assets" "$ROOT/etc/rc.d/S11sr7410-rpcd-assets"
fi

# Both start and stop hooks are required for the crash journal.
if [ -f "$ROOT/etc/init.d/sr7410-cpufreq" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-cpufreq" "$ROOT/etc/rc.d/S97sr7410-cpufreq"
    ln -sf "../init.d/sr7410-cpufreq" "$ROOT/etc/rc.d/K01sr7410-cpufreq"
fi

if [ -f "$ROOT/etc/init.d/sr7410-woe" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-woe" "$ROOT/etc/rc.d/S96sr7410-woe"
fi

if [ -f "$ROOT/etc/modules.d/05-sr7410-usb-ext4" ]; then
    mkdir -p "$ROOT/etc/modules-boot.d"
    ln -sf "../modules.d/05-sr7410-usb-ext4" "$ROOT/etc/modules-boot.d/05-sr7410-usb-ext4"
fi

if [ -f "$ROOT/etc/init.d/nlbwmon" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/nlbwmon" "$ROOT/etc/rc.d/S60nlbwmon"
fi

if [ -f "$ROOT/etc/init.d/sr7410-openclash-guard" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-openclash-guard" "$ROOT/etc/rc.d/S18sr7410-openclash-guard"
    ln -sf "../init.d/sr7410-openclash-guard" "$ROOT/etc/rc.d/K01sr7410-openclash-guard"
fi

# Ensure syncdial and sr7410-wifi-watchdog init are enabled
if [ -f "$ROOT/etc/init.d/syncdial" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/syncdial" "$ROOT/etc/rc.d/S99syncdial"
fi
if [ -f "$ROOT/etc/init.d/sr7410-wifi-watchdog" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-wifi-watchdog" "$ROOT/etc/rc.d/S99sr7410-wifi-watchdog"
fi

if [ -f "$ROOT/etc/init.d/sr7410-irq-balance" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-irq-balance" "$ROOT/etc/rc.d/S98sr7410-irq-balance"
fi

if [ -f "$ROOT/etc/init.d/sr7410-wifi-mac" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-wifi-mac" "$ROOT/etc/rc.d/S19sr7410-wifi-mac"
fi

if [ -f "$ROOT/etc/init.d/sr7410-nat" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-nat" "$ROOT/etc/rc.d/S18sr7410-nat"
fi

if [ -f "$ROOT/etc/init.d/sr7410-usb" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-usb" "$ROOT/etc/rc.d/S18sr7410-usb"
fi

if [ -f "$ROOT/etc/init.d/sr7410-wifi-txpower" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-wifi-txpower" "$ROOT/etc/rc.d/S08sr7410-wifi-txpower"
fi

if [ -f "$ROOT/etc/init.d/sr7410-rom-sync" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/sr7410-rom-sync" "$ROOT/etc/rc.d/S12sr7410-rom-sync"
fi

if [ -f "$ROOT/etc/init.d/adblock-fast" ]; then
    mkdir -p "$ROOT/etc/rc.d"
    ln -sf "../init.d/adblock-fast" "$ROOT/etc/rc.d/S20adblock-fast"
fi

# Create Linux shared library and mkfs/fsck symlinks cleanly (avoid Windows symlink copies)
if [ -f "$ROOT/usr/lib/libnl-3.so.200.26.0" ]; then
    ln -snf "libnl-3.so.200.26.0" "$ROOT/usr/lib/libnl-3.so.200"
fi
if [ -f "$ROOT/usr/lib/libnl-genl-3.so.200.26.0" ]; then
    ln -snf "libnl-genl-3.so.200.26.0" "$ROOT/usr/lib/libnl-genl-3.so.200"
fi
if [ -f "$ROOT/usr/lib/libcom_err.so.0.0" ]; then
    ln -snf "libcom_err.so.0.0" "$ROOT/usr/lib/libcom_err.so.0"
fi
if [ -f "$ROOT/usr/lib/libe2p.so.2.3" ]; then
    ln -snf "libe2p.so.2.3" "$ROOT/usr/lib/libe2p.so.2"
fi
if [ -f "$ROOT/usr/lib/libext2fs.so.2.4" ]; then
    ln -snf "libext2fs.so.2.4" "$ROOT/usr/lib/libext2fs.so.2"
fi
if [ -f "$ROOT/usr/lib/libfdisk.so.1.1.0" ]; then
    ln -snf "libfdisk.so.1.1.0" "$ROOT/usr/lib/libfdisk.so.1"
fi
if [ -f "$ROOT/usr/lib/libsmartcols.so.1.1.0" ]; then
    ln -snf "libsmartcols.so.1.1.0" "$ROOT/usr/lib/libsmartcols.so.1"
fi
if [ -f "$ROOT/usr/lib/libss.so.2.0" ]; then
    ln -snf "libss.so.2.0" "$ROOT/usr/lib/libss.so.2"
fi
if [ -f "$ROOT/usr/lib/libuuid.so.1.3.0" ]; then
    ln -snf "libuuid.so.1.3.0" "$ROOT/usr/lib/libuuid.so.1"
fi
if [ -f "$ROOT/usr/sbin/mke2fs" ]; then
    ln -snf "mke2fs" "$ROOT/usr/sbin/mkfs.ext4"
    ln -snf "mke2fs" "$ROOT/usr/sbin/mkfs.ext3"
    ln -snf "mke2fs" "$ROOT/usr/sbin/mkfs.ext2"
fi
if [ -f "$ROOT/usr/sbin/e2fsck" ]; then
    ln -snf "e2fsck" "$ROOT/usr/sbin/fsck.ext4"
    ln -snf "e2fsck" "$ROOT/usr/sbin/fsck.ext3"
    ln -snf "e2fsck" "$ROOT/usr/sbin/fsck.ext2"
fi

# Restrict sensitive config files
for rel in     etc/config/wireless     etc/config/network     etc/config/adblock-fast
do
    [ -f "$ROOT/$rel" ] && chmod 0600 "$ROOT/$rel"
done

# Enforce 0644 on LuCI/rpcd/ucode assets
for rel in \
    lib/upgrade/keep.d/sr7410-cpu \
    usr/share/rpcd/ucode/sr7410_cpu \
    usr/share/rpcd/acl.d/luci-app-sr7410-cpu.json \
    usr/share/luci/menu.d/luci-app-sr7410-cpu.json \
    www/luci-static/resources/view/system/sr7410-cpu.js \
    lib/adblock-fast/adblock-fast.uc \
    lib/adblock-fast/cli.uc \
    usr/lib/lua/luci/i18n/adblock-fast.zh-cn.lmo \
    usr/share/luci/menu.d/luci-app-adblock-fast.json \
    usr/share/rpcd/acl.d/adblock-fast-api.json \
    usr/share/rpcd/acl.d/luci-app-adblock-fast.json \
    usr/share/rpcd/ucode/luci.adblock-fast \
    www/luci-static/resources/adblock-fast/status.js \
    www/luci-static/resources/view/adblock-fast/overview.js \
    www/luci-static/resources/view/status/include/70_adblock-fast.js \
    etc/openclash/overwrite/SR7410_Optimize \
    usr/share/ucode/fw4.uc \
    usr/share/firewall4/templates/ruleset.uc \
    usr/share/rpcd/ucode/sr7410_extra \
    www/luci-static/resources/view/network/sr7410-nat-iptv.js \
    www/luci-static/resources/view/services/sr7410-usb-share.js \
    etc/e2fsck.conf \
    lib/functions/fsck/e2fsck.sh \
    lib/preinit/80_mount_root \
    lib/preinit/89-sr7410-radio-params \
    etc/modprobe.d/sr7410-radio.conf \
    etc/board.json \
    etc/sr7410-feature-kernel.json \
    usr/share/rpcd/ucode/sr7410_hw \
    usr/share/rpcd/ucode/sr7410_system \
    usr/share/rpcd/ucode/sr7410_wifi_adv \
    usr/share/rpcd/acl.d/luci-app-sr7410-wifi-adv.json \
    www/luci-static/resources/view/network/wifi-advanced.js \
    usr/share/ucode/luci/sr7410_conntrack.uc \
    www/luci-static/resources/view/status/connections.js \
    usr/share/rpcd/ucode/luci \
    usr/lib/lua/luci/controller/openclash.lua \
    usr/share/ucode/luci/controller/admin/uci.uc \
    usr/share/rpcd/acl.d/luci-mod-status-index-sr7410.json \
    usr/share/rpcd/acl.d/luci-app-zte-mesh.json \
    usr/share/rpcd/acl.d/luci-app-sr7410-system.json \
    usr/share/luci/menu.d/luci-app-sr7410-system.json \
    usr/share/ucitrack/luci-app-syncdial.json \
    www/luci-static/resources/view/status/include/15_sr7410_hw.js \
    www/luci-static/resources/view/status/include/29_ports.js \
    www/luci-static/resources/view/network/zte-mesh.js \
    www/luci-static/resources/view/system/switch-stock.js \
    www/luci-static/resources/view/system/flash.js \
    lib/upgrade/platform.sh \
    lib/upgrade/keep.d/sr7410-extra \
    etc/sr7410-version \
    lib/modules/6.18.38+/sr7410_bfw.ko \
    lib/modules/6.18.38+/sr7410_uboot_env.ko \
    lib/modules/6.18.38+/exfat.ko \
    lib/modules/6.18.38+/fat.ko \
    lib/modules/6.18.38+/ksmbd.ko \
    lib/modules/6.18.38+/nft_fullcone.ko \
    lib/modules/6.18.38+/nls_cp437.ko \
    lib/modules/6.18.38+/nls_cp936.ko \
    lib/modules/6.18.38+/nls_iso8859-1.ko \
    lib/modules/6.18.38+/nls_ucs2_utils.ko \
    lib/modules/6.18.38+/nls_utf8.ko \
    lib/modules/6.18.38+/ntfs3.ko \
    lib/modules/6.18.38+/vfat.ko
do
    [ -f "$ROOT/$rel" ] && chmod 0644 "$ROOT/$rel"
done

# Strip group/world write bits across entire rootfs (critical for rpcd/ucode.so)
find "$ROOT" -type f -perm -0002 -exec chmod go-w {} +

# Verify shell syntax on core scripts
for rel in \
    etc/init.d/rpcd \
    etc/init.d/sr7410-rpcd-assets \
    usr/libexec/sr7410-rpcd-sync \
    usr/libexec/sr7410-radio-sync \
    usr/sbin/sr7410-cpu \
    usr/sbin/sr7410-woe-lab \
    usr/sbin/sr7410-openclash-guard \
    etc/init.d/sr7410-cpufreq \
    etc/init.d/sr7410-openclash-guard \
    etc/uci-defaults/99-z-sr7410-cpu-v1 \
    etc/uci-defaults/99-z-sr7410-stability-v30 \
    usr/sbin/sr7410-usb \
    etc/init.d/sr7410-usb \
    lib/functions/fsck/e2fsck.sh \
    etc/uci-defaults/99-z-sr7410-usb-v20 \
    sbin/fw4 \
    usr/sbin/sr7410-fullcone-apply \
    etc/init.d/sr7410-nat \
    etc/uci-defaults/99-z-sr7410-nat-v19 \
    usr/sbin/sr7410-status-led \
    etc/init.d/zte-mesh \
    usr/libexec/zte-mesh/utf8-text \
    usr/libexec/zte-mesh/attach \
    usr/libexec/zte-mesh/wlan-sync \
    usr/libexec/rpcd/luci.zte-mesh \
    etc/hotplug.d/iface/95-sr7410-pppoe-rps \
    etc/hotplug.d/iface/99-sr7410-openclash-wan \
    etc/hotplug.d/net/95-sr7410-woe \
    etc/hotplug.d/net/98-sr7410-irq-balance \
    bin/genwancfg \
    sbin/tempinfo \
    lib/netifd/proto/ppp.sh \
    usr/libexec/zx279133-wan-ports \
    usr/sbin/sr7410-switch-stock \
    usr/sbin/sr7410-ota \
    lib/upgrade/platform.sh \
    usr/sbin/sr7410-wifi-watchdog \
    usr/sbin/sr7410-wifi-opt \
    usr/sbin/sr7410-wan-speedtest \
    lib/preinit/80_mount_root \
    etc/init.d/sr7410-nat \
    etc/init.d/sr7410-usb \
    etc/init.d/sr7410-woe \
    etc/init.d/sr7410-feature-guard \
    etc/init.d/sr7410-openclash-guard \
    etc/init.d/sr7410-irq-balance \
    etc/init.d/sr7410-rom-sync \
    etc/init.d/sr7410-wifi-txpower \
    etc/init.d/sr7410-wifi-watchdog \
    etc/board.d/99-z-sr7410-physical-ports \
    etc/uci-defaults/98-sr7410-ppu5-eth0-migrate \
    etc/uci-defaults/99-sr7410-opt-defaults \
    etc/uci-defaults/99zz-sr7410-optimized-defaults \
    etc/uci-defaults/99-z-sr7410-auto-dns-dhcp \
    etc/uci-defaults/99-z-sr7410-stability-v18 \
    etc/uci-defaults/99-z-sr7410-netopt-v26 \
    etc/uci-defaults/99-z-sr7410-wifi-irq-v1 \
    etc/uci-defaults/40_luci-adblock-fast \
    etc/uci-defaults/90-adblock-fast \
    etc/uci-defaults/95_adblock-fast-api \
    etc/uci-defaults/luci-i18n-adblock-fast-zh-cn \
    etc/init.d/adblock-fast \
    etc/openclash/custom/openclash_custom_overwrite.sh \
    usr/sbin/sr7410-wifi-mac-auto \
    etc/init.d/sr7410-wifi-mac \
    etc/init.d/done \
    etc/init.d/homebox \
    etc/init.d/openclash \
    etc/init.d/syncdial
do
    if [ -f "$ROOT/$rel" ]; then
        case "$rel" in
            # dash cannot parse ash's multi-digit file descriptor redirections.
            sbin/fw4) bash -n "$ROOT/$rel" ;;
            *) sh -n "$ROOT/$rel" ;;
        esac
    fi
done

WW_COUNT="$(find "$ROOT" -type f -perm -0002 | wc -l)"
if [ "$WW_COUNT" -ne 0 ]; then
    echo "ERROR: Found $WW_COUNT world-writable files in $ROOT" >&2
    exit 1
fi

if [ "$ROOT" = "/" ] && [ -d /rom/etc ]; then
    sha256sum \
        /rom/etc/openwrt_release \
        /rom/etc/banner \
        /rom/etc/sr7410-version \
        /rom/sbin/fw4 \
        /rom/usr/share/ucode/fw4.uc \
        /rom/usr/sbin/sr7410-fullcone-apply \
        /rom/usr/sbin/sr7410-usb \
        /rom/usr/share/rpcd/ucode/sr7410_extra \
        2>/dev/null | sha256sum | awk '{print $1}' > /etc/sr7410-overlay-stamp
    chmod 0644 /etc/sr7410-overlay-stamp
fi

echo "SR7410 overlay applied and verified cleanly."
