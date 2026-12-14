#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Native UCI/jshn/ash; all nft, service and module operations are isolated stubs.
set -eu
SRC="${1:?Usage: test_nat_runtime.sh <source-files-directory>}"
ROOT="$(mktemp -d /tmp/sr7410-nat-test.XXXXXX)"
trap 'rm -rf "$ROOT"' EXIT
trap 'exit 143' HUP INT TERM
UCI_BIN="$(command -v uci)"
export ROOT UCI_BIN UCI_CONFIG_DIR="$ROOT/config" UCI_SAVEDIR="$ROOT/changes"
mkdir -p "$ROOT/bin" "$ROOT/config" "$ROOT/overrides" "$ROOT/changes" "$ROOT/mock" "$ROOT/backup"
export PATH="$ROOT/bin:$PATH"
cat > "$ROOT/bin/uci" <<'EOF'
#!/bin/sh
if [ -f "$ROOT/mock/commit-fail" ] && [ "$1" = commit ]; then exit 1; fi
exec "$UCI_BIN" -c "$ROOT/config" -C "$ROOT/overrides" -t "$ROOT/changes" -p "$ROOT/changes" "$@"
EOF
cat > "$ROOT/bin/logger" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$ROOT/mock/log"
EOF
cat > "$ROOT/bin/ubus" <<'EOF'
#!/bin/sh
if [ "$2" = network.interface.wan2 ] && [ -f "$ROOT/mock/wan2.json" ]; then cat "$ROOT/mock/wan2.json"; else cat "$ROOT/mock/wan.json"; fi
EOF
cat > "$ROOT/bin/modprobe" <<'EOF'
#!/bin/sh
[ ! -f "$ROOT/mock/module-fail" ] || { printf 'module symbol error\n' >&2; exit 1; }
mkdir -p "$ROOT/mock/module"
EOF
cp "$ROOT/bin/modprobe" "$ROOT/bin/insmod"
cat > "$ROOT/bin/fw4" <<'EOF'
#!/bin/sh
printf 'fw4 %s\n' "$*" >> "$ROOT/mock/calls"
[ ! -f "$ROOT/mock/check-fail" ] || { printf 'core rule error\n' >&2; exit 1; }
EOF
cat > "$ROOT/mock/firewall" <<'EOF'
#!/bin/sh
printf 'firewall %s\n' "$*" >> "$ROOT/mock/calls"
[ ! -f "$ROOT/mock/reload-fail" ] || { printf 'core reload error\n' >&2; exit 1; }
rm -f "$ROOT/mock/active"
"$ROOT/helper" apply
EOF
cat > "$ROOT/bin/nft" <<'EOF'
#!/bin/sh
printf 'nft %s\n' "$*" >> "$ROOT/mock/calls"
case "$*" in
    'list chain inet fw4 srcnat_wan')
        [ -f "$ROOT/mock/core" ] || exit 1
        printf 'meta nfproto ipv4 masquerade\n';;
    'list chain inet fw4 srcnat')
        [ -f "$ROOT/mock/core" ] || exit 1
        cat "$ROOT/mock/zone";;
    'list chain inet fw4 forward')
        [ -f "$ROOT/mock/flow" ] || exit 1
        printf 'meta l4proto tcp flow add @ft\n';;
    'list chain inet fw4 forward_wan'|'-a list chain inet fw4 forward_wan')
        [ -f "$ROOT/mock/core" ] || exit 1
        if [ "$(uci -q get 'firewall.@defaults[0].sr7410_fullcone')" = 1 ]; then printf 'ct status dnat accept comment "!sr7410: Fullcone DNAT" # handle 77\n'; fi;;
    'list table ip sr7410_fullcone')
        [ -f "$ROOT/mock/active" ] || exit 1
        if [ -f "$ROOT/mock/unowned" ]; then printf 'table ip sr7410_fullcone {}\n'; else printf 'comment "!sr7410: Fullcone managed"\n'; fi;;
    'list chain ip sr7410_fullcone prerouting')
        [ -f "$ROOT/mock/active" ] || exit 1
        printf 'fullcone comment "!sr7410: Fullcone input"\n';;
    'list chain ip sr7410_fullcone postrouting')
        [ -f "$ROOT/mock/active" ] && [ ! -f "$ROOT/mock/incomplete" ] || exit 1
        printf 'fullcone comment "!sr7410: Fullcone output"\n';;
    'list flowtable inet fw4 ft')
        [ -f "$ROOT/mock/flow" ] || exit 1
        printf 'flags offload\n';;
    '-c -f '*)
        [ ! -f "$ROOT/mock/nft-check-fail" ] || { printf 'unsupported expression\n' >&2; exit 1; }
        cp "$3" "$ROOT/mock/checked.nft";;
    '-f '*)
        if grep -q 'Fullcone output' "$2"; then
            [ ! -f "$ROOT/mock/nft-apply-fail" ] || { printf 'nft transaction error\n' >&2; exit 1; }
            cmp -s "$2" "$ROOT/mock/checked.nft" || exit 2
            touch "$ROOT/mock/active"
        else
            [ ! -f "$ROOT/mock/remove-fail" ] || { printf 'remove error\n' >&2; exit 1; }
            rm -f "$ROOT/mock/active"
        fi;;
    *) printf 'unexpected nft command: %s\n' "$*" >&2; exit 2;;
esac
EOF
chmod 755 "$ROOT/bin/"* "$ROOT/mock/firewall"
sed -e "s|/var/run/sr7410-nat|$ROOT/run|g" -e "s|/etc/nftables.d/95-sr7410-fullcone.nft|$ROOT/legacy.nft|g" -e "s|/etc/sr7410-nat-backup|$ROOT/backup|g" -e "s|/usr/sbin/sr7410-fullcone-apply|$ROOT/helper|g" -e "s|/sys/module/nft_fullcone|$ROOT/mock/module|g" -e "s|/etc/init.d/firewall|$ROOT/mock/firewall|g" "$SRC/usr/sbin/sr7410-fullcone-apply" > "$ROOT/helper"
chmod 755 "$ROOT/helper"

reset() {
    rm -rf "$ROOT/run" "$ROOT/mock/module"
    rm -f "$ROOT/mock/"* "$ROOT/legacy.nft"
    cat > "$ROOT/config/firewall" <<'EOF'
config defaults
    option sr7410_fullcone '0'
    option flow_offloading '1'
    option flow_offloading_hw '1'
config zone
    option name 'wan'
    option network 'wan wan6'
    option masq '1'
EOF
    rm -f "$ROOT/changes/"*
    # Restore the service stub removed by reset.
    cp "$ROOT/firewall-stub" "$ROOT/mock/firewall"
    touch "$ROOT/mock/core" "$ROOT/mock/flow"
    printf '{"up":true,"l3_device":"eth0","ipv4-address":[{"address":"192.0.2.2"}]}\n' > "$ROOT/mock/wan.json"
    printf 'oifname "eth0" jump srcnat_wan\n' > "$ROOT/mock/zone"
}
cp "$ROOT/mock/firewall" "$ROOT/firewall-stub"
N=0
pass() { N=$((N + 1)); printf 'ok %s - %s\n' "$N" "$1"; }
field() { "$ROOT/helper" status | jsonfilter -e "@.$1"; }
want() { uci set 'firewall.@defaults[0].sr7410_fullcone=1'; uci commit firewall; }

reset
"$ROOT/helper" prepare
[ "$(uci get firewall.sr7410_nat_restore.type)" = script ]
[ "$(uci get firewall.sr7410_nat_restore.fw4_compatible)" = 1 ]
[ "$(field nat_phase)" = standard ]
pass 'fresh startup installs a script include without changing NAT preference or offload flags'

reset
printf '# SR7410 FullCone NAT (NAT1) rule injected into firewall4\nchain srcnat_wan { fullcone; }\n' > "$ROOT/legacy.nft"
"$ROOT/helper" prepare
[ ! -e "$ROOT/legacy.nft" ]; [ "$(ls "$ROOT/backup/"*.nft.disabled | wc -l)" -ge 1 ]
"$ROOT/helper" prepare
pass 'legacy inline rule is preserved outside the nft glob before fw4 starts; repeated prepare succeeds'

reset
printf '# custom rule\n' > "$ROOT/legacy.nft"
if "$ROOT/helper" prepare; then exit 1; fi
[ -f "$ROOT/legacy.nft" ]
pass 'unowned legacy-path content is not silently deleted'

reset
uci set firewall.sr7410_nat_restore=zone
if "$ROOT/helper" prepare; then exit 1; fi
[ "$(uci get firewall.sr7410_nat_restore)" = zone ]
pass 'pending firewall edits are preserved'
uci commit firewall
if "$ROOT/helper" prepare; then exit 1; fi
[ "$(uci get firewall.sr7410_nat_restore)" = zone ]
pass 'an occupied include section is preserved'

reset
mkdir -p "$ROOT/mock/module"
"$ROOT/helper" apply
[ "$(field fullcone_active)" = false ]
pass 'loaded module alone is not runtime readiness'

reset
want
"$ROOT/helper" apply
[ "$(field fullcone_active)" = true ]
[ "$(field nat_phase)" = active ]
[ "$(field flow_active)" = true ]
[ "$(uci get 'firewall.@defaults[0].flow_offloading_hw')" = 1 ]
grep -q 'priority -99' "$ROOT/run/candidate.nft"
grep -q 'meta l4proto udp fullcone' "$ROOT/run/candidate.nft"
[ ! -e "$ROOT/legacy.nft" ]
pass 'valid UDP-only candidate applies atomically after validation without a persistent nft include'
"$ROOT/helper" apply
[ "$(grep -c 'Fullcone output' "$ROOT/run/candidate.nft")" = 1 ]
grep -q '^delete table ip sr7410_fullcone' "$ROOT/run/candidate.nft"
! grep -q 'insert rule' "$ROOT/run/candidate.nft"
pass 'repeated apply replaces owned rules without duplicates'

reset
want
touch "$ROOT/mock/module-fail"
"$ROOT/helper" apply
[ "$(field nat_phase)" = fallback ]
[ "$(field nat_core_active)" = true ]
[ "$(field fullcone_active)" = false ]
field nat_error | grep -q 'module symbol error'
pass 'module load failure falls back while fw4 include still returns success'

for failure in nft-check-fail nft-apply-fail incomplete; do
    reset; want; touch "$ROOT/mock/$failure"
    "$ROOT/helper" apply
    [ "$(field nat_phase)" = fallback ]
    [ "$(field nat_core_active)" = true ]
    [ ! -f "$ROOT/mock/active" ]
    pass "$failure cannot remove core NAT or falsely report Fullcone active"
done

reset
want
printf '{"up":false}\n' > "$ROOT/mock/wan.json"
"$ROOT/helper" apply
[ "$(field nat_phase)" = pending ]
[ "$(field nat_core_active)" = true ]
printf '{"up":true,"l3_device":"pppoe-wan","ipv4-address":[{"address":"198.51.100.2"}]}\n' > "$ROOT/mock/wan.json"
printf 'oifname "pppoe-wan" jump srcnat_wan\n' > "$ROOT/mock/zone"
"$ROOT/helper" apply
[ "$(field fullcone_active)" = true ]
grep -q 'oifname "pppoe-wan"' "$ROOT/run/candidate.nft"
pass 'cold-start WAN-not-ready is pending and an interface-ready retry derives the current L3 device'

reset
want
printf '{"up":true,"l3_device":"bad;dev","ipv4-address":[{"address":"192.0.2.2"}]}\n' > "$ROOT/mock/wan.json"
"$ROOT/helper" apply
[ "$(field nat_phase)" = fallback ]; [ ! -f "$ROOT/mock/checked.nft" ]
pass 'unsafe interface names are rejected before nft generation'

reset
want
printf 'oifname "other0" jump srcnat_wan\n' > "$ROOT/mock/zone"
"$ROOT/helper" apply
[ "$(field nat_phase)" = fallback ]
pass 'a WAN device outside the WAN NAT zone is not rewritten'

reset
want
uci add_list firewall.@zone[0].masq_src='!192.0.2.0/24'; uci commit firewall
"$ROOT/helper" apply
[ "$(field nat_phase)" = fallback ] || { "$ROOT/helper" status >&2; uci show firewall >&2; exit 1; }
[ ! -f "$ROOT/mock/checked.nft" ]
pass 'masquerade source exclusions are preserved rather than widened by Fullcone'

reset
want
uci add_list firewall.@zone[0].network=wan2; uci commit firewall
printf '{"up":true,"l3_device":"eth1","ipv4-address":[{"address":"198.51.100.2"}]}\n' > "$ROOT/mock/wan2.json"
"$ROOT/helper" apply
[ "$(field nat_phase)" = fallback ]; [ "$(field fullcone_active)" = false ]
pass 'multiple active IPv4 WANs do not produce a false whole-router Fullcone success'

reset
want
cat > "$ROOT/config/network" <<'EOF'
config interface 'modem'
    option proto 'static'
    option defaultroute '0'
EOF
uci add_list firewall.@zone[0].network=modem; uci commit firewall
printf '{"up":true,"l3_device":"eth1","ipv4-address":[{"address":"192.168.1.250"}],"route":[]}\n' > "$ROOT/mock/modem.json"
"$ROOT/helper" apply
[ "$(field nat_phase)" = active ]; [ "$(field fullcone_active)" = true ]
rm -f "$ROOT/config/network"
pass 'non-default-route modem management interface in wan zone does not block main WAN Fullcone'

reset
want
printf 'oifname "eth0" jump srcnat_wan\nip saddr 192.0.2.0/24 snat to 198.51.100.1\n' > "$ROOT/mock/zone"
"$ROOT/helper" apply
[ "$(field nat_phase)" = fallback ]; [ ! -f "$ROOT/mock/checked.nft" ]
pass 'custom SNAT policy is preserved instead of being bypassed by Fullcone'

reset
want
touch "$ROOT/mock/active" "$ROOT/mock/unowned"
"$ROOT/helper" apply
[ "$(field nat_phase)" = error ]
[ -f "$ROOT/mock/active" ]
! grep -q 'nft -f ' "$ROOT/mock/calls"
pass 'a foreign IPv4 table using the project name is not deleted or reported ready'

reset
want
rm -f "$ROOT/mock/core"
"$ROOT/helper" apply
[ "$(field nat_phase)" = error ]; [ "$(field nat_core_active)" = false ]
pass 'missing standard NAT is an error, not a claimed successful fallback'

reset
"$ROOT/helper" set 1 > "$ROOT/result.json"
[ "$(jsonfilter -i "$ROOT/result.json" -e '@.ok')" = true ]
[ "$(field fullcone_active)" = true ]
"$ROOT/helper" set 0 > "$ROOT/result.json"
[ "$(jsonfilter -i "$ROOT/result.json" -e '@.ok')" = true ]
[ "$(field fullcone_active)" = false ]
pass 'save invokes one core reload and its non-recursive include; disabling restores standard NAT'

for failure in commit-fail check-fail reload-fail module-fail; do
    reset; touch "$ROOT/mock/$failure"
    if "$ROOT/helper" set 1 > "$ROOT/result.json"; then exit 1; fi
    [ "$(jsonfilter -i "$ROOT/result.json" -e '@.ok')" = false ]
    [ -n "$(jsonfilter -i "$ROOT/result.json" -e '@.nat_error')" ]
    [ "$(field nat_core_active)" = true ]
    if [ "$failure" = check-fail ]; then
        [ "$(uci -q get 'firewall.@defaults[0].sr7410_fullcone')" = 0 ]
    fi
    pass "$failure is propagated to RPC output, never a false success"
done

reset
want
"$ROOT/helper" status > /dev/null
(flock -x 9; sleep 1) 9> "$ROOT/run/apply.lock" &
holder=$!
"$ROOT/helper" apply
wait "$holder"
[ "$(field fullcone_active)" = true ]
[ "$(field nat_phase)" = active ]
pass 'apply waits for an in-progress apply lock instead of silently skipping'

reset
want
"$ROOT/helper" apply
touch "$ROOT/mock/nft-check-fail" "$ROOT/mock/remove-fail"
"$ROOT/helper" apply
[ "$(field nat_phase)" = error ]
field nat_error | grep -q '回退失败'
pass 'failed cleanup reports an error instead of claiming standard NAT restored'

reset
uci set 'firewall.@defaults[0].flow_offloading=0'; uci set 'firewall.@defaults[0].flow_offloading_hw=0'; uci commit firewall
rm -f "$ROOT/mock/flow"
"$ROOT/helper" set 1 > "$ROOT/result.json"
[ "$(uci get 'firewall.@defaults[0].flow_offloading')" = 0 ]
[ "$(field flow_active)" = false ]
pass 'existing guard-disabled offload preference is not reenabled by NAT save'

reset
"$ROOT/helper" status > /dev/null
(flock -n 9; "$ROOT/helper" set 1 > "$ROOT/result.json" && exit 1 || [ "$(jsonfilter -i "$ROOT/result.json" -e '@.ok')" = false ]) 9> "$ROOT/run/save.lock"
pass 'concurrent NAT save is rejected with a retryable result'

reset
if "$ROOT/helper" set bad > "$ROOT/result.json"; then exit 1; fi
[ "$(uci get 'firewall.@defaults[0].sr7410_fullcone')" = 0 ]
pass 'invalid CLI choice leaves preference unchanged'

# Exercise S18's kept-overlay refresh without touching actual managed paths.
reset
mkdir -p "$ROOT/rom/usr/sbin" "$ROOT/live/usr/sbin" "$ROOT/rom/sbin" "$ROOT/live/sbin"
printf '#!/bin/sh\nprintf "new:%%s\\n" "$*" >> "$ROOT/mock/boot-order"\n' > "$ROOT/rom/usr/sbin/sr7410-fullcone-apply"
printf '#!/bin/sh\nprintf "old\\n" >> "$ROOT/mock/boot-order"; exit 1\n' > "$ROOT/live/usr/sbin/sr7410-fullcone-apply"
printf 'new fw4\n' > "$ROOT/rom/sbin/fw4"
printf 'old fw4\n' > "$ROOT/live/sbin/fw4"
chmod 755 "$ROOT/rom/usr/sbin/sr7410-fullcone-apply" "$ROOT/live/usr/sbin/sr7410-fullcone-apply"
sed -e "s|\"/rom/|\"$ROOT/rom/|g" -e "s|\"/\$path\"|\"$ROOT/live/\$path\"|g" -e "s|    /usr/sbin/sr7410-fullcone-apply|    $ROOT/live/usr/sbin/sr7410-fullcone-apply|g" "$SRC/etc/init.d/sr7410-nat" > "$ROOT/init-test"
. "$ROOT/init-test"
start
[ "$(cat "$ROOT/mock/boot-order")" = 'new:prepare' ]
cmp -s "$ROOT/rom/sbin/fw4" "$ROOT/live/sbin/fw4"
pass 'S18 refreshes kept helper and fw4 before invoking prepare, never the old recursive applier'

# Exercise the exact fw4 wrapper with stub render/nft, never the real firewall.
sed -e "s|/var/run/fw4.lock|$ROOT/mock/fw4.lock|g" -e "s|/var/run/fw4.state|$ROOT/mock/fw4.state|g" "$SRC/sbin/fw4" > "$ROOT/fw4-wrapper"
cat > "$ROOT/bin/utpl" <<'EOF'
#!/bin/sh
printf 'render:%s\n' "$ACTION" >> "$ROOT/mock/render-calls"
[ "$ACTION" != start ] || printf 'table inet fw4 {}\n'
EOF
cat > "$ROOT/bin/nft" <<'EOF'
#!/bin/sh
if [ "$*" = 'list table ip sr7410_fullcone' ]; then printf 'comment "!sr7410: Fullcone managed"\n'; exit 0; fi
cat > "$ROOT/mock/core-batch"
[ ! -f "$ROOT/mock/core-apply-fail" ]
EOF
chmod 755 "$ROOT/bin/utpl" "$ROOT/bin/nft"
touch "$ROOT/mock/core-apply-fail"
if /bin/sh "$ROOT/fw4-wrapper" start; then exit 1; fi
! grep -q 'render:includes' "$ROOT/mock/render-calls"
pass 'fw4 core nft failure is nonzero and does not execute script includes'
rm -f "$ROOT/mock/core-apply-fail" "$ROOT/mock/render-calls"
/bin/sh "$ROOT/fw4-wrapper" start
grep -q 'render:includes' "$ROOT/mock/render-calls"
pass 'fw4 successful core transaction executes script includes'
/bin/sh "$ROOT/fw4-wrapper" stop
grep -q '^delete table inet fw4$' "$ROOT/mock/core-batch"
grep -q '^delete table ip sr7410_fullcone$' "$ROOT/mock/core-batch"
pass 'fw4 stop atomically removes core and owned Fullcone tables'
printf 'NAT_RUNTIME_TESTS_PASSED=%s\n' "$N"
