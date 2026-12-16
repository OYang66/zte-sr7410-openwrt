#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu

OTA_SRC="${1:?Usage: test_ota_cancel.sh <path-to-sr7410-ota>}"
TMP="$(mktemp -d /tmp/sr7410-ota-test.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

mkdir -p "$TMP/bin" "$TMP/run"
cat > "$TMP/bin/curl" <<'EOF'
#!/bin/sh
# Ignore SIGTERM once to simulate curl stalled in TLS/network cleanup, or exit cleanly on SIGKILL
trap '' TERM
while true; do
    sleep 1
done
EOF
cat > "$TMP/bin/sr7410-webflash" <<'EOF'
#!/bin/sh
if [ "${1:-}" = "probe" ]; then
    printf '{"ok":true,"profile_id":"7B4"}\n'
    exit 0
fi
if [ "${1:-}" = "verify" ]; then
    printf '{"ok":true,"profile_id":"7B4","payload_sha256":"deadbeef","build_date":"20261216","soft_version":"V1.0.0.7B4.8000"}\n'
    exit 0
fi
exit 1
EOF
cat > "$TMP/bin/df" <<'EOF'
#!/bin/sh
printf 'Filesystem 1K-blocks Used Available Use%% Mounted on\ntmpfs 524288 0 524288 0%% /tmp\n'
EOF
cat > "$TMP/bin/uci" <<'EOF'
#!/bin/sh
exit 1
EOF
chmod +x "$TMP/bin/curl" "$TMP/bin/sr7410-webflash" "$TMP/bin/df" "$TMP/bin/uci"

sed \
    -e "s|^RUN=/tmp/sr7410-ota|RUN=$TMP/run|" \
    -e "s|^WEBFLASH=/usr/sbin/sr7410-webflash|WEBFLASH=$TMP/bin/sr7410-webflash|" \
    -e "s|/tmp/sr7410-upload.bin|$TMP/upload.bin|g" \
    "$OTA_SRC" > "$TMP/sr7410-ota"
chmod +x "$TMP/sr7410-ota"

export PATH="$TMP/bin:$PATH"

# 1. Start background download
OUT="$("$TMP/sr7410-ota" download "https://github.com/OYang66/zte-sr7410-openwrt/releases/download/v5r24-2258-full/SR7410-WEB-7B4-V5R24.bin" 59506768 "v5r24-2258-full" "SR7410-WEB-7B4-V5R24.bin")"
printf '%s\n' "$OUT" | grep -F '"started":true' >/dev/null
sleep 1

# Confirm worker + curl hold work.lock
printf 'dummy' > "$TMP/upload.bin"
if "$TMP/sr7410-ota" verify-local "$TMP/upload.bin" >/dev/null 2>&1; then
    echo "FAIL: verify-local succeeded while download active" >&2
    exit 1
fi
printf 'ok 1 - verify-local rejects while download active\n'

# 2. Simulate missing worker.pid (the exact reparented/missing-pid bug!) AND curl ignoring SIGTERM
rm -f "$TMP/run/worker.pid"
C_OUT="$("$TMP/sr7410-ota" cancel)"
printf '%s\n' "$C_OUT" | grep -F '"ok":true' >/dev/null
printf 'ok 2 - cancel kills lock-holding processes even when worker.pid is missing and curl ignores SIGTERM\n'

# 3. Verify lock is truly released and verify-local now works cleanly
if flock -n "$TMP/run/work.lock" -c true; then
    printf 'ok 3 - work.lock released immediately after cancel\n'
else
    echo "FAIL: work.lock still locked after cancel" >&2
    exit 1
fi

printf 'dummy' > "$TMP/upload.bin"
V_OUT="$("$TMP/sr7410-ota" verify-local "$TMP/upload.bin")"
printf '%s\n' "$V_OUT" | grep -F '"ok":true' >/dev/null
printf 'ok 4 - local firmware verify succeeds cleanly after cancel\n'

printf 'OTA_CANCEL_TESTS_PASSED=4\n'
