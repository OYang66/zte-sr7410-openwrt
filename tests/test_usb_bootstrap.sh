#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu
SRC="${1:?Usage: test_usb_bootstrap.sh <source-files-directory>}"
ROOT="$(mktemp -d /tmp/sr7410-usb-boot.XXXXXX)"
trap 'rm -rf "$ROOT"' EXIT
export ROOT
for path in usr/sbin/sr7410-usb usr/share/rpcd/ucode/sr7410_extra www/luci-static/resources/view/services/sr7410-usb-share.js; do
    mkdir -p "$ROOT/rom/${path%/*}" "$ROOT/live/${path%/*}"
    cp "$SRC/$path" "$ROOT/rom/$path"
    printf 'old overlay\n' > "$ROOT/live/$path"
done
sed -e 's|"/rom/|"$ROOT/rom/|g' -e 's|"/$path"|"$ROOT/live/$path"|g' "$SRC/etc/init.d/sr7410-usb" > "$ROOT/init"
. "$ROOT/init"
start
for path in usr/sbin/sr7410-usb usr/share/rpcd/ucode/sr7410_extra www/luci-static/resources/view/services/sr7410-usb-share.js; do
    cmp -s "$ROOT/rom/$path" "$ROOT/live/$path"
done
printf 'ok 1 - retained old management files refreshed from private ROM\n'
start
printf 'ok 2 - unchanged refresh is idempotent\n'
mv "$ROOT/rom/usr/sbin/sr7410-usb" "$ROOT/helper-backup"
printf 'custom file\n' > "$ROOT/live/usr/sbin/sr7410-usb"
start
grep -Fx 'custom file' "$ROOT/live/usr/sbin/sr7410-usb" >/dev/null
printf 'ok 3 - missing ROM file does not destroy current file\n'
mkdir -p "$ROOT/rom/etc/init.d" "$ROOT/live/etc/init.d"
cat > "$ROOT/rom/etc/init.d/sr7410-usb" <<'EOF'
#!/bin/sh
printf '%s\n' "$1" >> "$ROOT/bootstrap-calls"
EOF
chmod 755 "$ROOT/rom/etc/init.d/sr7410-usb"
printf 'old init\n' > "$ROOT/live/etc/init.d/sr7410-usb"
# Rewrite paths explicitly in the private test copy, never invoke production init.
sed -e "s|/rom/etc/init.d/sr7410-usb|$ROOT/rom/etc/init.d/sr7410-usb|g" -e "s| /etc/init.d/sr7410-usb| $ROOT/live/etc/init.d/sr7410-usb|g" -e "s|^/etc/init.d/sr7410-usb|$ROOT/live/etc/init.d/sr7410-usb|g" "$SRC/etc/uci-defaults/99-z-sr7410-usb-v20" > "$ROOT/defaults"
ash "$ROOT/defaults"
cmp -s "$ROOT/rom/etc/init.d/sr7410-usb" "$ROOT/live/etc/init.d/sr7410-usb"
[ "$(cat "$ROOT/bootstrap-calls")" = "$(printf 'enable\nstart')" ]
printf 'ok 4 - versioned defaults restore and enable private init only\n'
printf 'USB_BOOTSTRAP_TESTS_PASSED=4\n'
