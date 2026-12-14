#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Test the actual ucode RPC with a private CLI fixture, not the live NAT service.
set -eu
SRC="${1:?Usage: test_nat_rpc.sh <source-files-directory>}"
ROOT="$(mktemp -d /tmp/sr7410-nat-rpc.XXXXXX)"
trap 'rm -rf "$ROOT"' EXIT
export ROOT
sed "s|/usr/sbin/sr7410-fullcone-apply|$ROOT/helper|g" "$SRC/usr/share/rpcd/ucode/sr7410_extra" > "$ROOT/rpc.uc"
cat > "$ROOT/helper" <<'EOF'
#!/bin/sh
cat "$ROOT/payload"
exit "$(cat "$ROOT/code")"
EOF
chmod 755 "$ROOT/helper"
N=0
run() {
    ucode -e 'let m = loadfile(ARGV[0])(); printf("%J\n", m["luci.sr7410-extra"].set_nat.call({args:{fullcone:true}}));' "$ROOT/rpc.uc" > "$ROOT/result"
}
for payload in '{"ok":true,"fullcone_active":true}' '{"ok":false,"nat_error":"rule error"}' '[]' 'null' 'not-json' ''; do
    printf '%s' "$payload" > "$ROOT/payload"
    printf '0' > "$ROOT/code"
    run
    if [ "$payload" = '{"ok":true,"fullcone_active":true}' ]; then expected=true; else expected=false; fi
    [ "$(jsonfilter -i "$ROOT/result" -e '@.ok')" = "$expected" ]
    N=$((N + 1)); printf 'ok %s - RPC payload %s\n' "$N" "$N"
done
printf '{"ok":true,"fullcone_active":true}' > "$ROOT/payload"
printf '1' > "$ROOT/code"
run
[ "$(jsonfilter -i "$ROOT/result" -e '@.ok')" = false ]
N=$((N + 1)); printf 'ok %s - process exit failure overrides claimed success\n' "$N"
printf 'NAT_RPC_TESTS_PASSED=%s\n' "$N"
