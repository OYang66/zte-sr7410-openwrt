#!/bin/sh
# Run only against temporary files: never touches CPU sysfs, flash or system configuration.
set -eu
SRC=${1:?Usage: test_cpu_runtime.sh path-to-sr7410-cpu}
ROOT=$(mktemp -d)
trap 'rm -rf "$ROOT"' EXIT
export CPU_TEST_ROOT="$ROOT"
mkdir -p "$ROOT/sys/devices/system/cpu/cpufreq/policy0" "$ROOT/sys/class/watchdog/watchdog0/device" "$ROOT/driver" "$ROOT/proc/sys/kernel/random" "$ROOT/etc" "$ROOT/var/lock" "$ROOT/bin"
P=$ROOT/sys/devices/system/cpu/cpufreq/policy0
STATE=$ROOT/etc/sr7410-cpu/state
sed -e "s|/sys/devices/|$ROOT/sys/devices/|g" -e "s|/sys/class/|$ROOT/sys/class/|g" -e "s|/proc/|$ROOT/proc/|g" -e "s|/etc/sr7410-cpu|$ROOT/etc/sr7410-cpu|g" -e "s|/var/lock|$ROOT/var/lock|g" "$SRC" > "$ROOT/engine"
ln -s "$ROOT/driver" "$ROOT/sys/class/watchdog/watchdog0/device/driver"
printf 'ZX279133 hardware watchdog\n' > "$ROOT/sys/class/watchdog/watchdog0/identity"
printf 'active\n' > "$ROOT/sys/class/watchdog/watchdog0/state"
printf 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa\n' > "$ROOT/proc/sys/kernel/random/boot_id"
printf '/dev/sda1 /overlay ext4 rw 0 0\n' > "$ROOT/proc/mounts"
printf running > "$ROOT/watchdog"
cat > "$ROOT/bin/ubus" <<'EOF'
#!/bin/sh
printf '{"status":"%s"}\n' "$(cat "$CPU_TEST_ROOT/watchdog")"
EOF
cat > "$ROOT/bin/sync" <<'EOF'
#!/bin/sh
printf '%s|%s\n' "$(cat "$CPU_TEST_ROOT/etc/sr7410-cpu/state")" "$(cat "$CPU_TEST_ROOT/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq")" >> "$CPU_TEST_ROOT/sync.log"
EOF
chmod 0755 "$ROOT/bin/ubus" "$ROOT/bin/sync"
export PATH="$ROOT/bin:$PATH"
command -v flock >/dev/null
command -v jsonfilter >/dev/null
checks=0
check() { checks=$((checks + 1)); "$@" || { printf 'FAILED check %s: %s\n' "$checks" "$*" >&2; exit 1; }; }
run() { sh "$ROOT/engine" "$@" > "$ROOT/result"; }
reject() { if run "$@"; then printf 'Expected failure: %s\n' "$*" >&2; exit 1; fi; }
field() { jsonfilter -i "$ROOT/result" -e "$1"; }
reset() {
    mkdir -p "$(dirname "$STATE")"
    printf 'v1 1000000 - default\n' > "$STATE"
    for n in scaling_min_freq scaling_max_freq scaling_cur_freq; do printf '1000000\n' > "$P/$n"; done
    printf 'performance\n' > "$P/scaling_governor"
    printf '500000 688128 900000 1000000 1100000 1200000 1300000 1400000\n' > "$P/scaling_available_frequencies"
    printf running > "$ROOT/watchdog"
    printf '/dev/sda1 /overlay ext4 rw 0 0\n' > "$ROOT/proc/mounts"
}
reset
run status
check test "$(field '@.phase')" = safe
check test "$(field '@.guard_ready')" = true
reject set 1500000
check test "$(field '@.error')" = invalid_frequency
reject set '1100000;touch BAD'
check test "$(cat "$P/scaling_max_freq")" = 1000000
printf '500000 688128 900000 1000000\n' > "$P/scaling_available_frequencies"
reject set 1100000
check test "$(field '@.error')" = unsupported_frequency
check test "$(cat "$STATE")" = 'v1 1000000 - default'
reset
printf offline > "$ROOT/watchdog"
reject set 1100000
check test "$(field '@.error')" = watchdog_unavailable
check test "$(cat "$P/scaling_max_freq")" = 1000000
reset
printf 'tmpfs /overlay tmpfs rw 0 0\n' > "$ROOT/proc/mounts"
reject set 1200000
check test "$(field '@.error')" = storage_unavailable
reset
printf 'Software Watchdog\n' > "$ROOT/sys/class/watchdog/watchdog0/identity"
reject set 1200000
check test "$(field '@.error')" = watchdog_unavailable
printf 'ZX279133 hardware watchdog\n' > "$ROOT/sys/class/watchdog/watchdog0/identity"
for freq in 1100000 1200000 1300000 1400000; do
    reset
    run set "$freq"
    check test "$(field '@.ok')" = true
    check test "$(field '@.status.max_khz')" = "$freq"
    check test "$(field '@.status.armed')" = true
    check test "$(tail -n 1 "$ROOT/sync.log")" = "v1 $freq aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa selected|1000000"
    run boot
    check test "$(field '@.status.reason')" = unclean_restart
    check test "$(field '@.status.requested_khz')" = 1000000
    check test "$(field '@.status.armed')" = false
    run boot
    check test "$(field '@.status.max_khz')" = 1000000
done
reset
run set 1300000
run stop
check test "$(field '@.status.max_khz')" = 1000000
check test "$(field '@.status.requested_khz')" = 1300000
check test "$(field '@.status.armed')" = false
run boot
check test "$(field '@.status.max_khz')" = 1300000
check test "$(field '@.status.armed')" = true
printf offline > "$ROOT/watchdog"
run set 1000000
check test "$(field '@.ok')" = true
check test "$(field '@.status.armed')" = false
reset
printf 'v1 1400000 - selected\n' > "$STATE"
printf offline > "$ROOT/watchdog"
run boot
check test "$(field '@.status.reason')" = watchdog_unavailable
check test "$(field '@.status.requested_khz')" = 1000000
reset
printf 'v1 1400000 - selected\n' > "$STATE"
printf '1000000\n' > "$P/scaling_available_frequencies"
run boot
check test "$(field '@.status.reason')" = unsupported_frequency
reset
printf 'invalid "bad" broken\n' > "$STATE"
run boot
run status
check test "$(field '@.requested_khz')" = 1000000
check test "$(field '@.reason')" = invalid_state
reset
rm "$P/scaling_governor"
mkdir "$P/scaling_governor"
reject set 1400000
check test "$(field '@.error')" = restore_failed
check test "$(field '@.status.armed')" = true
rmdir "$P/scaling_governor"
printf 'performance\n' > "$P/scaling_governor"
run boot
check test "$(field '@.status.max_khz')" = 1000000
check test "$(field '@.status.reason')" = unclean_restart
reset
(
    exec 8> "$ROOT/var/lock/sr7410-cpu.lock"
    flock -n 8
    reject set 1100000
    check test "$(field '@.error')" = busy
)
check test "$(cat "$P/scaling_max_freq")" = 1000000
printf 'PASS: %s CPU runtime assertions; all sysfs and state paths isolated in tmpfs fixture.\n' "$checks"
