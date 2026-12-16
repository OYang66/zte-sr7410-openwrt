#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -e
FIXTURE="${1:?Usage: test_usb_rpc.sh <generated-stubbed-fixture.uc>}"
ROOT="$(mktemp -d /tmp/sr7410-usb-rpc.XXXXXX)"
trap 'rm -rf "$ROOT"' EXIT
N=0
run() { ucode "$FIXTURE" "$1" > "$ROOT/result"; }
check() {
    [ "$(jsonfilter -i "$ROOT/result" -e '@.result.ok')" = "$1" ] || { cat "$ROOT/result"; exit 1; }
    N=$((N + 1)); printf 'ok %s - %s\n' "$N" "$2"
}
for payload in '[]' 'null' 'not-json' '' '{"ok":true}' '{"ok":true,"pending":true}' '{"ok":true,"pending":true,"task_id":""}'; do
    printf '%s' "$payload" > "$ROOT/payload"
    . /usr/share/libubox/jshn.sh
    json_init; json_add_string method usb_action; json_add_object args; json_add_string action mount; json_add_string device /dev/sda1; json_close_object; json_add_string output "$payload"
    run "$(json_dump)"; check false 'malformed or untracked helper response rejected'
done
run '{"method":"usb_action","args":{"action":"mount","device":"/dev/sdaa12"},"output":"{\"ok\":true,\"pending\":true,\"task_id\":\"task\"}"}'
check true 'accepted task permits multi-letter USB disk name'
run '{"method":"usb_action","args":{"action":"probe","device":"/dev/sda1"},"output":"{\"ok\":true,\"pending\":true,\"task_id\":\"task\"}","rc":17}'
check false 'helper exit failure overrides claimed success'
run '{"method":"usb_action","args":{"action":"umount","device":"/dev/sda1"},"output":"{\"ok\":false,\"error\":\"busy disk\"}"}'
check false 'helper error is preserved'
[ "$(jsonfilter -i "$ROOT/result" -e '@.result.error')" = 'busy disk' ]
for args in '{"action":"bad","device":"/dev/sda1"}' '{"action":"mount","device":"/dev/mtdblock8"}' '{"action":"mount","device":"/dev/sda1;id"}' '{"action":"mount","device":"/dev/sda1\n"}'; do
    run "{\"method\":\"usb_action\",\"args\":$args}"
    check false 'invalid action or device rejected before spawning helper'
    [ -z "$(jsonfilter -i "$ROOT/result" -e '@.commands[*]')" ]
done
run '{"method":"usb_action","args":{"action":"mount","device":"/dev/sda1"},"no_process":true}'
check false 'spawn failure is reported'
run '{"method":"usb_status","output":"{\"ok\":true,\"devices\":[{\"device\":\"/dev/sda1\",\"fstype\":\"unknown\"}]}"}'
check true 'unknown filesystem device survives RPC status'
[ "$(jsonfilter -i "$ROOT/result" -e '@.result.devices[0].device')" = /dev/sda1 ]
[ "$(jsonfilter -i "$ROOT/result" -e '@.result.lan_ip')" = 192.0.2.1 ]
[ "$(jsonfilter -i "$ROOT/result" -e '@.commands[0]')" = '/usr/sbin/sr7410-usb status' ]
run '{"method":"usb_status","output":"{\"ok\":true}"}'
check false 'missing device list is not an empty successful inventory'
run '{"method":"usb_status","output":"{\"devices\":[]}"}'
check false 'missing explicit status success is unknown, not no devices'
run '{"method":"set_samba","args":{"enabled":true,"name":"evil;id","path":"/mnt"}}'
check false 'Samba name injection rejected'
[ -z "$(jsonfilter -i "$ROOT/result" -e '@.commands[*]')" ]
for path in '/etc' '/mnt/../etc' '/mnt/disk\nother' '/mnt/disk\u0000other' '/mnt/disk\tother'; do
    run "{\"method\":\"set_samba\",\"args\":{\"enabled\":true,\"name\":\"share\",\"path\":\"$path\"}}"
    check false 'Samba traversal or newline path rejected'
done
run '{"method":"set_samba","args":{"enabled":true,"name":"share","path":"/mnt"},"changes":"ksmbd.other=x"}'
check false 'pending sharing changes are not overwritten'
run '{"method":"set_samba","args":{"enabled":true,"name":"share","path":"/mnt"},"rc":23,"output":"restart failed"}'
check false 'Samba command failure is not success'
[ "$(jsonfilter -i "$ROOT/result" -e '@.result.error')" = 'restart failed' ]
run '{"method":"set_samba","args":{"enabled":true,"name":"share","path":"/mnt"},"running":false}'
check false 'Samba success needs running-state confirmation'
run '{"method":"set_samba","args":{"enabled":false},"running":true}'
check false 'Samba stop needs stopped-state confirmation'
run '{"method":"set_samba","args":{"enabled":true,"name":"share","path":"/mnt"},"running":true}'
check true 'Samba confirmed success'
run '{"method":"set_ftp","args":{"enabled":true},"write_failure":true}'
check false 'FTP configuration write failure prevents service command'
[ -z "$(jsonfilter -i "$ROOT/result" -e '@.commands[*]')" ]
run '{"method":"set_ftp","args":{"enabled":true},"rc":19,"output":"restart failed"}'
check false 'FTP command failure is not success'
run '{"method":"set_ftp","args":{"enabled":true},"running":false}'
check false 'FTP success needs running-state confirmation'
run '{"method":"set_ftp","args":{"enabled":false},"running":true}'
check false 'FTP stop needs stopped-state confirmation'
run '{"method":"set_ftp","args":{"enabled":true},"running":true}'
check true 'FTP confirmed success'
run "$(cat <<'JSON'
{"method":"set_samba","args":{"enabled":true,"name":"share","path":"/mnt/O'Brien;$(touch SENTINEL)"},"running":true}
JSON
)"
check true 'Samba path quote/metacharacters are data'
jsonfilter -i "$ROOT/result" -e '@.commands[1]' > "$ROOT/quoted-command"
# Parse only the captured command, with every executable replaced by a function.
export ROOT
cat > "$ROOT/parse.sh" <<'EOF'
#!/bin/sh
set -eu
modprobe() { :; }
uci() {
    printf '%s\n' "$*" >> "$ROOT/uci-arguments"
    if [ "${FAIL_SETTINGS:-0}" = 1 ] && [ "$1" = set ]; then
        case "$2" in ksmbd.sr7410_usb.path=*) return 19;; esac
    fi
}
ksmbd_fixture() { printf '%s\n' "$*" >> "$ROOT/service-arguments"; }
EOF
sed 's|/etc/init.d/ksmbd|ksmbd_fixture|g' "$ROOT/quoted-command" >> "$ROOT/parse.sh"
(cd "$ROOT" && ash "$ROOT/parse.sh")
[ ! -e "$ROOT/SENTINEL" ]
grep -F "set ksmbd.sr7410_usb=share" "$ROOT/uci-arguments" >/dev/null
grep -F "set ksmbd.sr7410_usb.force_root=1" "$ROOT/uci-arguments" >/dev/null
grep -F "set ksmbd.sr7410_usb.path=/mnt/O'Brien;\$(touch SENTINEL)" "$ROOT/uci-arguments" >/dev/null
N=$((N + 1)); printf 'ok %s - shell quoting preserves literal path and never executes substitution\n' "$N"
rm -f "$ROOT/uci-arguments" "$ROOT/service-arguments"
if (cd "$ROOT" && FAIL_SETTINGS=1 ash "$ROOT/parse.sh"); then exit 1; fi
grep -Fx 'revert ksmbd.sr7410_usb' "$ROOT/uci-arguments" >/dev/null
[ ! -e "$ROOT/service-arguments" ]
N=$((N + 1)); printf 'ok %s - partial UCI failure reverts own section and skips service start\n' "$N"

for args in '{"mode":"bad","device":"/dev/sda","size_gb":"8"}' '{"mode":"split","device":"/dev/sda1","size_gb":"8"}' '{"mode":"split","device":"/dev/sda","size_gb":"0"}' '{"mode":"split","device":"/dev/sda","size_gb":"8;id"}' '{"mode":"part","device":"/dev/sda","size_gb":""}' '{"mode":"part","device":"/dev/mtdblock8","size_gb":""}'; do
    run "{\"method\":\"usb_extroot\",\"args\":$args}"
    check false 'invalid usb_extroot arguments rejected before spawning helper'
    [ -z "$(jsonfilter -i "$ROOT/result" -e '@.commands[*]')" ]
done
run '{"method":"usb_extroot","args":{"mode":"split","device":"/dev/sda","size_gb":"8"},"output":"{\"ok\":true,\"pending\":true,\"task_id\":\"task\"}"}'
check true 'usb_extroot split mode dispatches valid whole-disk command'
[ "$(jsonfilter -i "$ROOT/result" -e '@.commands[0]')" = '/usr/sbin/sr7410-usb action extroot_split /dev/sda 8' ]
run '{"method":"usb_extroot","args":{"mode":"part","device":"/dev/sda2","size_gb":""},"output":"{\"ok\":true,\"pending\":true,\"task_id\":\"task\"}"}'
check true 'usb_extroot partition mode dispatches valid partition command'
[ "$(jsonfilter -i "$ROOT/result" -e '@.commands[0]')" = '/usr/sbin/sr7410-usb action extroot_part /dev/sda2' ]
run '{"method":"usb_extroot","args":{"mode":"disable","device":"-","size_gb":""},"output":"{\"ok\":true,\"pending\":true,\"task_id\":\"task\"}"}'
check true 'usb_extroot disable mode dispatches cleanly'
[ "$(jsonfilter -i "$ROOT/result" -e '@.commands[0]')" = '/usr/sbin/sr7410-usb action extroot_disable -' ]
printf 'USB_RPC_TESTS_PASSED=%s\n' "$N"
printf 'USB_RPC_TESTS_PASSED=%s\n' "$N"
