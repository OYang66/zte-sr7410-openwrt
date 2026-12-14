#!/bin/sh
# Run on OpenWrt: all UCI writes are confined to a new temporary configuration directory.
set -eu
FILES="$(readlink -f "$1")"
UCI_BIN="$(command -v uci)"
ROOT="$(mktemp -d /tmp/sr7410-defaults-test.XXXXXX)"
trap 'rm -rf "$ROOT"' EXIT
mkdir "$ROOT/bin" "$ROOT/config" "$ROOT/changes" "$ROOT/overrides"
export UCI_CONFIG_DIR="$ROOT/config" UCI_SAVEDIR="$ROOT/changes"
export UCI_BIN TEST_ROOT="$ROOT"
cat > "$ROOT/bin/uci" <<'SH'
#!/bin/sh
case "${UCI_FAIL:-}:$*" in
 commit:commit\ *) exit 1 ;;
esac
exec "$UCI_BIN" -c "$TEST_ROOT/config" -C "$TEST_ROOT/overrides" -t "$TEST_ROOT/changes" -p "$TEST_ROOT/changes" "$@"
SH
cat > "$ROOT/bin/ethtool" <<'SH'
#!/bin/sh
printf 'Permanent address: %s\n' "$(cat "$TEST_ROOT/factory-mac")"
SH
cat > "$ROOT/bin/logger" <<'SH'
#!/bin/sh
printf '%s\n' "$*" >> "$TEST_ROOT/log"
SH
chmod 755 "$ROOT/bin/"*
export PATH="$ROOT/bin:/usr/sbin:/usr/bin:/sbin:/bin"
DNS_SCRIPT="$FILES/etc/uci-defaults/99-z-sr7410-auto-dns-dhcp"
sed "s|/etc/sr7410-wifi-mac.seed|$ROOT/wifi.seed|g; s|/etc/.sr7410-wifi-mac.XXXXXX|$ROOT/.wifi-mac.XXXXXX|g" \
 "$FILES/usr/sbin/sr7410-wifi-mac-auto" > "$ROOT/mac-auto"
MAC_SCRIPT="$ROOT/mac-auto"
passed=0
pass() { passed=$((passed + 1)); printf 'PASS %s\n' "$1"; }
expect_absent() { ! uci -q get "$1" >/dev/null; }
reset_changes() { rm -f "$ROOT/changes/"*; }
legacy_dns() {
 reset_changes
 cat > "$ROOT/config/dhcp" <<'CFG'
config dnsmasq 'main'
 list address '/sr7410.lan/192.168.5.1'
 list address '/printer.lan/192.168.123.10'
 list server '9.9.9.9'
config dhcp 'lan'
 option interface 'lan'
 list dhcp_option '3,192.168.5.1'
 list dhcp_option '6,192.168.5.1'
 list dhcp_option '42,192.168.123.10'
 list dhcp_option_force '6,192.168.5.1'
 list dhcp_option_force '66,boot.lan'
CFG
}
wireless_config() {
 reset_changes
 cp "$FILES/etc/config/wireless" "$ROOT/config/wireless"
 printf 'option macaddr "02:03:7f:12:e0:e0"\n' >> "$ROOT/config/wireless"
 uci set wireless.default_radio0.macaddr=02:03:7f:12:ae:ae
 uci set wireless.radio0.macaddr_base=02:03:7f:12:ae:ae
 uci set wireless.radio0.macaddr=00:03:7f:12:ae:ae
 uci set wireless.guest=wifi-iface
 uci set wireless.guest.device=radio0
 uci set wireless.guest.macaddr=02:99:88:77:66:55
 uci commit wireless
}

cp "$FILES/etc/config/dhcp" "$ROOT/config/dhcp"
cp "$FILES/etc/config/network" "$ROOT/config/network"
cp "$FILES/etc/config/nlbwmon" "$ROOT/config/nlbwmon"
uci export dhcp >/dev/null
uci export network >/dev/null
uci export nlbwmon >/dev/null
expect_absent dhcp.@dnsmasq[0].address
expect_absent dhcp.lan.dhcp_option
expect_absent dhcp.lan.force
[ "$(uci get dhcp.lan.interface_name)" = sr7410.lan ]
[ "$(uci get network.wan.peerdns)" = 1 ]
[ "$(uci get network.globals.packet_steering)" = 2 ]
[ "$(uci get network.globals.steering_flows)" = 2048 ]
[ "$(uci get nlbwmon.@nlbwmon[0].netlink_buffer_size)" = 2097152 ]
pass fresh_defaults
before="$(sha256sum "$ROOT/config/dhcp")"
ash "$DNS_SCRIPT"
[ "$before" = "$(sha256sum "$ROOT/config/dhcp")" ]
pass fresh_migration_noop

legacy_dns
ash "$DNS_SCRIPT"
[ "$(uci get dhcp.main.address)" = /printer.lan/192.168.123.10 ]
[ "$(uci get dhcp.main.server)" = 9.9.9.9 ]
[ "$(uci get dhcp.lan.dhcp_option)" = 42,192.168.123.10 ]
[ "$(uci get dhcp.lan.dhcp_option_force)" = 66,boot.lan ]
[ "$(uci get dhcp.lan.interface_name)" = sr7410.lan ]
pass legacy_migration_preserves_custom_lists
before="$(sha256sum "$ROOT/config/dhcp")"
ash "$DNS_SCRIPT"
[ "$before" = "$(sha256sum "$ROOT/config/dhcp")" ]
pass migration_idempotent

legacy_dns
uci set 'dhcp.main.address=/sr7410.lan/192.168.123.200'
uci set 'dhcp.lan.dhcp_option=3,192.168.123.254'
uci delete dhcp.lan.dhcp_option_force
uci commit dhcp
before="$(sha256sum "$ROOT/config/dhcp")"
ash "$DNS_SCRIPT"
[ "$before" = "$(sha256sum "$ROOT/config/dhcp")" ]
pass custom_same_domain_and_gateway_preserved

legacy_dns
uci set dhcp.lan.ignore=1
uci commit dhcp
ash "$DNS_SCRIPT"
[ "$(uci get dhcp.lan.ignore)" = 1 ]
expect_absent dhcp.lan.force
pass bridge_ignore_preserved

legacy_dns
uci set dhcp.lan.leasetime=24h
before="$(uci changes dhcp)"
if ash "$DNS_SCRIPT"; then exit 1; fi
[ "$before" = "$(uci changes dhcp)" ]
pass pending_dhcp_changes_refused
uci revert dhcp

legacy_dns
before="$(sha256sum "$ROOT/config/dhcp")"
if UCI_FAIL=commit ash "$DNS_SCRIPT"; then exit 1; fi
[ "$before" = "$(sha256sum "$ROOT/config/dhcp")" ]
[ -z "$(uci changes dhcp)" ]
ash "$DNS_SCRIPT"
[ "$(uci get dhcp.lan.interface_name)" = sr7410.lan ]
pass failed_dhcp_commit_retry

cat > "$ROOT/bin/mac-prepare" <<'SH'
#!/bin/sh
printf 'prepared\n' >> "$TEST_ROOT/mac-prepare-calls"
SH
chmod 755 "$ROOT/bin/mac-prepare"
sed "s|/rom/etc/hotplug.d/iface/99-sr7410-openclash-wan|$ROOT/rom-hook|g; s|/etc/hotplug.d/iface/99-sr7410-openclash-wan|$ROOT/live-hook|g; s|/usr/sbin/sr7410-wifi-mac-auto|$ROOT/bin/mac-prepare|g" \
 "$FILES/etc/uci-defaults/99-z-sr7410-stability-v18" > "$ROOT/bootstrap"
cp "$FILES/etc/hotplug.d/iface/99-sr7410-openclash-wan" "$ROOT/rom-hook"
printf 'old-hook\n' > "$ROOT/live-hook"
before="$(sha256sum "$ROOT/config/network" "$ROOT/config/nlbwmon")"
ash "$ROOT/bootstrap"
[ "$before" = "$(sha256sum "$ROOT/config/network" "$ROOT/config/nlbwmon")" ]
cmp -s "$ROOT/rom-hook" "$ROOT/live-hook"
[ -s "$ROOT/mac-prepare-calls" ]
pass versioned_bootstrap_fresh_no_config_writes

cat > "$ROOT/config/network" <<'CFG'
config interface 'lan'
 option proto 'static'
 option ipaddr '192.168.123.1'
config interface 'wan'
 option proto 'pppoe'
 option username 'test-user'
 option password 'test-only'
CFG
cat > "$ROOT/config/nlbwmon" <<'CFG'
config nlbwmon 'main'
 option netlink_buffer_size '524288'
 option database_directory '/var/lib/custom-statistics'
CFG
ash "$ROOT/bootstrap"
[ "$(uci get network.globals.packet_steering)" = 2 ]
[ "$(uci get network.globals.steering_flows)" = 2048 ]
[ "$(uci get nlbwmon.main.netlink_buffer_size)" = 2097152 ]
[ "$(uci get network.lan.ipaddr)" = 192.168.123.1 ]
[ "$(uci get network.wan.proto)" = pppoe ]
[ "$(uci get network.wan.username)" = test-user ]
[ "$(uci get network.wan.password)" = test-only ]
[ "$(uci get nlbwmon.main.database_directory)" = /var/lib/custom-statistics ]
pass versioned_bootstrap_kept_config_migration

uci delete network.globals
uci set network.custom_globals=globals
uci set network.custom_globals.ula_prefix=fd12:3456:789a::/48
uci set network.custom_globals.packet_steering=1
uci set network.custom_globals.steering_flows=128
uci commit network
ash "$ROOT/bootstrap"
[ "$(uci get network.custom_globals.packet_steering)" = 2 ]
[ "$(uci get network.custom_globals.steering_flows)" = 2048 ]
[ "$(uci get network.custom_globals.ula_prefix)" = fd12:3456:789a::/48 ]
expect_absent network.globals
pass versioned_bootstrap_preserves_existing_globals

printf 'old-hook\n' > "$ROOT/live-hook"
uci set network.lan.ipaddr=192.168.124.1
before="$(uci changes network)"
if ash "$ROOT/bootstrap"; then exit 1; fi
[ "$before" = "$(uci changes network)" ]
[ "$(cat "$ROOT/live-hook")" = old-hook ]
pass versioned_bootstrap_pending_changes_refused
uci revert network

uci set network.custom_globals.packet_steering=1
uci commit network
before="$(sha256sum "$ROOT/config/network")"
if UCI_FAIL=commit ash "$ROOT/bootstrap"; then exit 1; fi
[ "$before" = "$(sha256sum "$ROOT/config/network")" ]
[ -z "$(uci changes network)" ]
[ "$(cat "$ROOT/live-hook")" = old-hook ]
ash "$ROOT/bootstrap"
[ "$(uci get network.custom_globals.packet_steering)" = 2 ]
cmp -s "$ROOT/rom-hook" "$ROOT/live-hook"
pass versioned_bootstrap_failed_commit_retry

wireless_config
before_ssid="$(uci get wireless.default_radio0.ssid)"
before_key="$(uci get wireless.default_radio0.key)"
before_rx="$(uci get wireless.radio1.rxantenna)"
printf '58:11:22:33:44:50\n' > "$ROOT/factory-mac"
ash "$MAC_SCRIPT"
a0="$(uci get wireless.radio0.macaddr_base)"
a1="$(uci get wireless.radio1.macaddr_base)"
[ "$a0" != "$a1" ]
[ "$((0x${a0%%:*} & 3))" = 2 ]
[ "$((0x${a1%%:*} & 3))" = 2 ]
expect_absent wireless.default_radio0.macaddr
expect_absent wireless.default_radio1.macaddr
expect_absent wireless.radio0.macaddr
[ "$(uci get wireless.guest.macaddr)" = 02:99:88:77:66:55 ]
[ "$(uci get wireless.default_radio0.ssid)" = "$before_ssid" ]
[ "$(uci get wireless.default_radio0.key)" = "$before_key" ]
[ "$(uci get wireless.radio1.rxantenna)" = "$before_rx" ]
pass per_radio_unicast_local_macs_and_config_preservation
before="$(sha256sum "$ROOT/config/wireless")"
ash "$MAC_SCRIPT"
[ "$before" = "$(sha256sum "$ROOT/config/wireless")" ]
pass same_device_mac_idempotent

printf '58:11:22:33:44:51\n' > "$ROOT/factory-mac"
ash "$MAC_SCRIPT"
b0="$(uci get wireless.radio0.macaddr_base)"
b1="$(uci get wireless.radio1.macaddr_base)"
[ "$a0" != "$b0" ] && [ "$a1" != "$b1" ]
[ "$b0" != "$b1" ]
pass cloned_config_rebased_on_new_device

printf '00:03:7f:12:ae:ae\n' > "$ROOT/factory-mac"
ash "$MAC_SCRIPT"
c0="$(uci get wireless.radio0.macaddr_base)"
c1="$(uci get wireless.radio1.macaddr_base)"
[ "$c0" != "$b0" ] && [ "$c0" != "$c1" ]
[ "$(wc -c < "$ROOT/wifi.seed")" = 65 ]
[ "$(ls -l "$ROOT/wifi.seed" | cut -c1-10)" = '-rw-------' ]
ash "$MAC_SCRIPT"
[ "$(uci get wireless.radio0.macaddr_base)" = "$c0" ]
pass persistent_random_fallback_not_dummy_mac

uci set wireless.radio0.channel=36
before="$(uci changes wireless)"
if ash "$MAC_SCRIPT"; then exit 1; fi
[ "$before" = "$(uci changes wireless)" ]
pass pending_wireless_changes_refused
uci revert wireless

printf '58:11:22:33:44:52\n' > "$ROOT/factory-mac"
before="$(sha256sum "$ROOT/config/wireless")"
if UCI_FAIL=commit ash "$MAC_SCRIPT"; then exit 1; fi
[ "$before" = "$(sha256sum "$ROOT/config/wireless")" ]
[ -z "$(uci changes wireless)" ]
ash "$MAC_SCRIPT"
[ "$(uci get wireless.radio0.macaddr_base)" != "$c0" ]
pass failed_wireless_commit_retry

printf '%s\n' invalid > "$ROOT/wifi.seed"
printf '00:03:7f:12:ae:ae\n' > "$ROOT/factory-mac"
before="$(sha256sum "$ROOT/config/wireless")"
if ash "$MAC_SCRIPT"; then exit 1; fi
[ "$before" = "$(sha256sum "$ROOT/config/wireless")" ]
pass invalid_seed_rejected_without_config_write

reset_changes
cp "$FILES/etc/config/wireless" "$ROOT/config/wireless"
if ash "$MAC_SCRIPT"; then exit 1; fi
[ "$(uci get wireless.default_radio0.macaddr)" = random ]
[ "$(uci get wireless.default_radio1.macaddr)" = random ]
pass fresh_init_failure_retains_random_not_shared_mac

for pair in "phy0 $a0" "phy1 $a1" "phy0 $b0" "phy1 $b1"; do
 set -- $pair
 ucode /usr/share/hostap/wdev.uc "$1" get_macaddr id=0 num_global=1 mbssid=0 "macaddr_base=$2" >> "$ROOT/wdev-macs"
done
[ "$(sort -u "$ROOT/wdev-macs" | wc -l)" = 4 ]
pass native_wdev_consumes_unique_radio_bases
printf 'RUNTIME_DEFAULTS_OK %s\n' "$passed"
