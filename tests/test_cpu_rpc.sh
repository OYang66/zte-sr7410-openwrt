#!/bin/sh
# Exercise native RPC against a temporary helper, never the router CPU controller.
set -eu
SRC=${1:?Usage: test_cpu_rpc.sh source-files-directory}
ROOT=$(mktemp -d)
trap 'rm -rf "$ROOT"' EXIT
export CPU_RPC_ROOT="$ROOT"
sed "s|/usr/sbin/sr7410-cpu|$ROOT/helper|g" "$SRC/usr/share/rpcd/ucode/sr7410_cpu" > "$ROOT/rpc.uc"
cat > "$ROOT/helper" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$CPU_RPC_ROOT/calls"
cat "$CPU_RPC_ROOT/payload"
exit "$(cat "$CPU_RPC_ROOT/code")"
EOF
chmod 0755 "$ROOT/helper"
printf 0 > "$ROOT/code"
printf '{"ok":true}' > "$ROOT/payload"
checks=0
check() { checks=$((checks + 1)); "$@" || { printf 'FAILED RPC check %s\n' "$checks" >&2; exit 1; }; }
set_rpc() {
    ucode -e 'let m=loadfile(ARGV[0])()["luci.sr7410-cpu"]; printf("%J\n", m.set.call({args:{frequency:json(ARGV[1]),confirm:json(ARGV[2])}}));' "$ROOT/rpc.uc" "$1" "$2" > "$ROOT/result"
}
field() { jsonfilter -i "$ROOT/result" -e "$1"; }
for value in 1500000 '"1100000"' '"1100000;touch BAD"' null; do
    set_rpc "$value" true
    check test "$(field '@.error')" = invalid_frequency
done
check test ! -e "$ROOT/calls"
set_rpc 1100000 false
check test "$(field '@.error')" = confirmation_required
check test ! -e "$ROOT/calls"
set_rpc 1000000 false
check test "$(field '@.ok')" = true
check test "$(cat "$ROOT/calls")" = 'set 1000000'
rm "$ROOT/calls"
set_rpc 1400000 true
check test "$(field '@.ok')" = true
check test "$(cat "$ROOT/calls")" = 'set 1400000'
for payload in '' not-json null '[]'; do
    printf '%s' "$payload" > "$ROOT/payload"
    set_rpc 1000000 false
    check test "$(field '@.ok')" = false
done
printf '{"ok":true}' > "$ROOT/payload"
printf 1 > "$ROOT/code"
set_rpc 1000000 false
check test "$(field '@.ok')" = false
check test "$(field '@.error')" = backend_failed
printf 0 > "$ROOT/code"
printf '{"ok":false,"error":"restore_failed"}' > "$ROOT/payload"
set_rpc 1000000 false
check test "$(field '@.error')" = restore_failed
printf '{"phase":"safe","supported_khz":[1000000]}' > "$ROOT/payload"
ucode -e 'printf("%J\n",loadfile(ARGV[0])()["luci.sr7410-cpu"].status.call());' "$ROOT/rpc.uc" > "$ROOT/result"
check test "$(field '@.phase')" = safe
printf 'PASS: %s native CPU RPC assertions; helper isolated in temporary directory.\n' "$checks"
