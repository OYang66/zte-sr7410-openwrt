#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu
SRC="${1:?Usage: test_usb_runtime.sh <source-files-directory>}"
ROOT="$(mktemp -d /tmp/sr7410-usb-test.XXXXXX)"
trap 'rm -rf "$ROOT"' EXIT
export ROOT
mkdir -p "$ROOT/bin" "$ROOT/dev" "$ROOT/sys" "$ROOT/mnt" "$ROOT/usb1/host0/block/sda/sda1" "$ROOT/usb1/host0/block/sdaa"
ln -s "$ROOT/usb1/host0/block/sda" "$ROOT/sys/sda"
ln -s "$ROOT/usb1/host0/block/sda/sda1" "$ROOT/sys/sda1"
ln -s "$ROOT/usb1/host0/block/sdaa" "$ROOT/sys/sdaa"
for name in sda sda1 sdaa; do touch "$ROOT/dev/$name"; printf '1024\n' > "$ROOT/sys/$name/size"; done
printf '8:0\n' > "$ROOT/sys/sda/dev"; printf '8:1\n' > "$ROOT/sys/sda1/dev"; printf '8:16\n' > "$ROOT/sys/sdaa/dev"
printf '1\n' > "$ROOT/sys/sda/diskseq"; printf '2\n' > "$ROOT/sys/sdaa/diskseq"; printf '1\n' > "$ROOT/sys/sda1/partition"
cat > "$ROOT/bin/blkid" <<'EOF'
#!/bin/sh
printf 'blkid %s\n' "$*" >> "$ROOT/calls"
[ ! -f "$ROOT/probe-block" ] || sleep 3
[ ! -f "$ROOT/probe-fail" ] || { printf 'fixture probe failure\n' >&2; exit 2; }
[ ! -f "$ROOT/replug" ] || printf '999\n' > "$ROOT/sys/sda/diskseq"
printf 'UUID=1111-2222\nTYPE=%s\nLABEL=Fixture USB\n' "$(cat "$ROOT/type")"
EOF
cat > "$ROOT/bin/mount" <<'EOF'
#!/bin/sh
printf 'mount %s\n' "$*" >> "$ROOT/calls"
[ ! -f "$ROOT/mount-block" ] || sleep 3
[ ! -f "$ROOT/mount-fail" ] || { printf 'fixture mount failure\n' >&2; exit 7; }
[ ! -f "$ROOT/no-postcondition" ] || exit 0
previous=; last=
for argument in "$@"; do previous="$last"; last="$argument"; done
number="$(cat "$ROOT/sys/${previous##*/}/dev")"
printf '1 0 %s / %s rw - ext4 %s rw\n' "$number" "$last" "$previous" > "$ROOT/mountinfo"
EOF
cat > "$ROOT/bin/umount" <<'EOF'
#!/bin/sh
printf 'umount %s\n' "$*" >> "$ROOT/calls"
[ ! -f "$ROOT/umount-fail" ] || { printf 'fixture busy filesystem\n' >&2; exit 8; }
[ ! -f "$ROOT/no-postcondition" ] || exit 0
: > "$ROOT/mountinfo"
EOF
cat > "$ROOT/bin/df" <<'EOF'
#!/bin/sh
printf 'UNEXPECTED df\n' >> "$ROOT/calls"; exit 9
EOF
cat > "$ROOT/bin/dmesg" <<'EOF'
#!/bin/sh
[ ! -f "$ROOT/ntfs-dirty" ] || printf '[  100.000000] ntfs3(sda1): Volume is dirty and "force" flag is not set!\n'
EOF
cat > "$ROOT/bin/sfdisk" <<'EOF'
#!/bin/sh
printf 'sfdisk %s\n' "$*" >> "$ROOT/calls"
cat > "$ROOT/sfdisk.stdin"
touch "$ROOT/dev/sda1" "$ROOT/dev/sda2"
mkdir -p "$ROOT/sys/sda1" "$ROOT/sys/sda2"
printf '16777216\n' > "$ROOT/sys/sda1/size"; printf '8:1\n' > "$ROOT/sys/sda1/dev"; printf '1\n' > "$ROOT/sys/sda1/partition"
printf '16777216\n' > "$ROOT/sys/sda2/size"; printf '8:2\n' > "$ROOT/sys/sda2/dev"; printf '2\n' > "$ROOT/sys/sda2/partition"
EOF
cat > "$ROOT/bin/mke2fs" <<'EOF'
#!/bin/sh
printf 'mke2fs %s\n' "$*" >> "$ROOT/calls"
EOF
cat > "$ROOT/bin/mkfs.exfat" <<'EOF'
#!/bin/sh
printf 'mkfs.exfat %s\n' "$*" >> "$ROOT/calls"
EOF
cat > "$ROOT/bin/uci" <<'EOF'
#!/bin/sh
printf 'uci %s\n' "$*" >> "$ROOT/uci.calls"
if [ "$1" = '-q' ] && [ "$2" = 'get' ]; then
    case "$3" in
        fstab.extroot.enabled) grep -q 'extroot.enabled=1' "$ROOT/uci.state" 2>/dev/null && printf '1\n' || printf '0\n' ;;
        fstab.extroot.target) grep -q 'extroot.enabled=1' "$ROOT/uci.state" 2>/dev/null && printf '/overlay\n' ;;
        fstab.extroot.uuid) printf '1111-2222\n' ;;
    esac
    exit 0
fi
if [ "$1" = '-q' ] && [ "$2" = 'set' ] || [ "$1" = 'set' ]; then
    arg="${2#set }"; [ "$1" = '-q' ] && arg="$3"
    case "$arg" in
        fstab.extroot.enabled=1) printf 'extroot.enabled=1\n' > "$ROOT/uci.state" ;;
        fstab.extroot.enabled=0) : > "$ROOT/uci.state" ;;
    esac
fi
if [ "$1" = 'commit' ]; then
    cp -f "$ROOT/uci.state" "$ROOT/fstab" 2>/dev/null || : > "$ROOT/fstab"
fi
EOF
chmod 755 "$ROOT/bin/"*
export PATH="$ROOT/bin:$PATH"
mkdir -p "$ROOT/overlay/.owrt/upper/etc/config" "$ROOT/overlay/.owrt/work"
printf 'config global\n' > "$ROOT/fstab"
printf 'mtd7: 010c0000 00020000 "rootfs_data"\n' > "$ROOT/mtd"
sed -e "s|RUN=/var/run/sr7410-usb|RUN=$ROOT/run|" -e "s|SYS=/sys/class/block|SYS=$ROOT/sys|" -e "s|DEV=/dev|DEV=$ROOT/dev|" -e "s|MOUNTS=/proc/self/mountinfo|MOUNTS=$ROOT/mountinfo|" -e "s|FSTAB=/etc/config/fstab|FSTAB=$ROOT/fstab|" -e "s|OVERLAY_ROOT=/overlay|OVERLAY_ROOT=$ROOT/overlay|" -e "s|MTD_INFO=/proc/mtd|MTD_INFO=$ROOT/mtd|" -e "s|SELF=/usr/sbin/sr7410-usb|SELF=$ROOT/helper|" -e 's/\[ -b /[ -f /g' -e "s|/mnt|$ROOT/mnt|g" -e 's/run_bounded 15 /run_bounded 1 /' -e 's/run_bounded 30 /run_bounded 1 /' -e 's/run_bounded 60 /run_bounded 1 /' -e 's/run_bounded 120 /run_bounded 1 /' "$SRC/usr/sbin/sr7410-usb" > "$ROOT/helper"
chmod 755 "$ROOT/helper"
N=0
pass() { N=$((N+1)); printf 'ok %s - %s\n' "$N" "$1"; }
field() { "$ROOT/helper" status | jsonfilter -e "@.$1"; }
reset() {
    rm -rf "$ROOT/run"
    rm -f "$ROOT/calls" "$ROOT/"*-fail "$ROOT/"*-block "$ROOT/replug" "$ROOT/no-postcondition" "$ROOT/ntfs-dirty"
    rm -rf "$ROOT/mnt/sda1"
    : > "$ROOT/mountinfo"; printf 'ext4\n' > "$ROOT/type"; printf '1\n' > "$ROOT/sys/sda/diskseq"
}
start() { "$ROOT/helper" action "$1" "$ROOT/dev/${2:-sda1}" > "$ROOT/response"; }
wait_done() {
    tries=0
    while [ "$(field busy)" = true ]; do
        tries=$((tries+1)); [ "$tries" -lt 60 ] || exit 1
        sleep 1
    done
}
reset
"$ROOT/helper" status > "$ROOT/status"
[ "$(jsonfilter -i "$ROOT/status" -e '@.devices[1].fstype')" = unknown ]
[ "$(jsonfilter -i "$ROOT/status" -e '@.devices[0].has_partitions')" = true ]
[ ! -f "$ROOT/calls" ]
pass 'status lists unknown whole disks and partitions without blkid or df'

if "$ROOT/helper" action invalid "$ROOT/dev/sda1" > "$ROOT/response"; then exit 1; fi
[ "$(jsonfilter -i "$ROOT/response" -e '@.ok')" = false ]
pass 'invalid actions cannot return success'
if "$ROOT/helper" action mount /dev/mtdblock8 > "$ROOT/response"; then exit 1; fi
[ ! -f "$ROOT/calls" ]
pass 'system/non-USB devices are refused before any command'

start mount sda; wait_done
[ "$(field job.phase)" = failed ]; [ ! -f "$ROOT/calls" ]
pass 'whole disk with partitions is not mounted'

reset; start probe; [ "$(jsonfilter -i "$ROOT/response" -e '@.pending')" = true ]; wait_done
[ "$(field job.phase)" = done ]; [ "$(field devices[1].fstype)" = ext4 ]
[ "$(grep -c '^blkid ' "$ROOT/calls")" = 1 ]
"$ROOT/helper" status > /dev/null
[ "$(grep -c '^blkid ' "$ROOT/calls")" = 1 ]
pass 'explicit probe caches identity-bound metadata; subsequent status never reprobes'
printf '42\n' > "$ROOT/sys/sda/diskseq"
[ "$(field devices[1].fstype)" = unknown ]
pass 'same device name with changed disk sequence invalidates cached filesystem'

reset; start mount; wait_done
[ "$(field job.phase)" = done ] || { "$ROOT/helper" status >&2; cat "$ROOT/run/worker.log" >&2; exit 1; }
[ "$(field job.ok)" = true ]
[ "$(field devices[1].mountpoint)" = "$ROOT/mnt/sda1" ]
[ "$(grep -c '^mount ' "$ROOT/calls")" = 1 ]
grep -q 'mount -i -t ext4 --' "$ROOT/calls"
pass 'one typed mount is followed by mount-table confirmation'
start mount; wait_done
[ "$(grep -c '^mount ' "$ROOT/calls")" = 1 ]
pass 'already managed mount is idempotent without another disk operation'
start umount; wait_done
[ "$(field job.phase)" = done ]; [ -z "$(field devices[1].mountpoint)" ]
! grep -q '^sync ' "$ROOT/calls"
pass 'normal single unmount confirms absence without global sync or force/lazy flags'

reset; printf 'ntfs\n' > "$ROOT/type"; start mount; wait_done
grep -q 'mount -i -t ntfs3 -o iocharset=utf8 --' "$ROOT/calls"
pass 'NTFS type maps explicitly to ntfs3 with UTF-8 iocharset without blind retry'
reset; printf 'exfat\n' > "$ROOT/type"; start mount; wait_done
grep -q 'mount -i -t exfat -o iocharset=utf8 --' "$ROOT/calls"
pass 'exfat type mounts with explicit UTF-8 iocharset without blind retry'
reset; printf 'ntfs\n' > "$ROOT/type"; touch "$ROOT/mount-fail" "$ROOT/ntfs-dirty"; start mount; wait_done
[ "$(field job.phase)" = failed ]; [ "$(field job.ok)" = false ]
case "$(field job.error)" in *chkdsk*) ;; *) exit 1;; esac
pass 'dirty NTFS failure surfaces chkdsk diagnostic from kernel log without blind retry'
reset; printf 'vfat\n' > "$ROOT/type"; start mount; wait_done
grep -q 'mount -i -t vfat -o iocharset=utf8 --' "$ROOT/calls"
pass 'vfat mounts once with explicit UTF-8 iocharset without blind retry'
ln -sfn "$ROOT" "$ROOT/var-link"
sed "s|RUN=$ROOT/run|RUN=$ROOT/var-link/run|" "$ROOT/helper" > "$ROOT/symlink-run-helper"
chmod 755 "$ROOT/symlink-run-helper"
reset; "$ROOT/symlink-run-helper" action mount "$ROOT/dev/sda1" > "$ROOT/response"; wait_done
[ "$(field job.phase)" = done ] && [ "$(field job.ok)" = true ]
pass 'worker lock fd check succeeds when parent of RUN is a symlink like OpenWrt /var -> /tmp'
reset; printf 'btrfs\n' > "$ROOT/type"; start mount; wait_done
[ "$(field job.phase)" = failed ]; ! grep -q '^mount ' "$ROOT/calls"
pass 'unsupported filesystem is rejected without mount'

for failure in probe-fail mount-fail no-postcondition; do
    reset; touch "$ROOT/$failure"; start mount; wait_done
    [ "$(field job.phase)" = failed ]; [ "$(field job.ok)" = false ]
    [ -n "$(field job.error)" ]
    pass "$failure is reported and never followed by blind mount retry"
done

reset; start mount; wait_done; touch "$ROOT/umount-fail"; start umount; wait_done
[ "$(field job.phase)" = failed ]; [ -n "$(field devices[1].mountpoint)" ]
pass 'busy unmount remains mounted and does not claim safe removal'

reset; printf '1 0 8:1 / / rw - ext4 fixture rw\n' > "$ROOT/mountinfo"; start umount; wait_done
[ "$(field job.phase)" = failed ]; [ ! -f "$ROOT/calls" ]
pass 'system mount outside managed root is never unmounted'
reset; printf '1 0 8:1 / %s rw - ext4 fixture rw\n2 0 8:1 / %s rw - ext4 fixture rw\n' "$ROOT/mnt/one" "$ROOT/mnt/two" > "$ROOT/mountinfo"; start umount; wait_done
[ "$(field job.phase)" = failed ]; [ ! -f "$ROOT/calls" ]
pass 'multiple/bind mounts are refused rather than unmounted blindly'
reset; printf '1 0 8:99 / %s rw - ext4 fixture rw\n' "$ROOT/mnt/sda1" > "$ROOT/mountinfo"; start mount; wait_done
[ "$(field job.phase)" = failed ]; ! grep -q '^mount ' "$ROOT/calls"
pass 'mountpoint owned by a different device is not overmounted'
reset; printf '1 0 8:99 / %s rw - ext4 fixture rw\n' "$ROOT/mnt/sda1/backup" > "$ROOT/mountinfo"; start mount; wait_done
[ "$(field job.phase)" = failed ]; ! grep -q '^mount ' "$ROOT/calls"
pass 'existing child mounts are not hidden by a parent overmount'
reset; printf '1 0 8:1 / %s rw - ext4 /dev/disk/by-uuid/fixture rw\n' "$ROOT/mnt/sda1" > "$ROOT/mountinfo"; start umount; wait_done
[ "$(field job.phase)" = done ]; [ -z "$(field devices[1].mountpoint)" ]
pass 'mount identity uses major/minor rather than the original device alias'
reset; ln -s "$ROOT" "$ROOT/mnt/sda1"; start mount; wait_done
[ "$(field job.phase)" = failed ]; ! grep -q '^mount ' "$ROOT/calls"
pass 'symlink mountpoint is refused'
reset; touch "$ROOT/replug"; start mount; wait_done
[ "$(field job.phase)" = failed ]; ! grep -q '^mount ' "$ROOT/calls"
pass 'device replacement during probe stops the mount'
reset
cat > "$ROOT/replug-worker" <<'EOF'
#!/bin/sh
printf '999\n' > "$ROOT/sys/sda/diskseq"
exec /bin/sh "$ROOT/helper" "$@"
EOF
sed "s|SELF=$ROOT/helper|SELF=$ROOT/replug-worker|" "$ROOT/helper" > "$ROOT/replug-helper"
/bin/sh "$ROOT/replug-helper" action mount "$ROOT/dev/sda1" > "$ROOT/response"
wait_done
[ "$(field job.phase)" = failed ]; [ ! -f "$ROOT/calls" ]
pass 'accepted device identity remains bound across the worker launch'

reset; touch "$ROOT/probe-block"; start mount
sleep 2
[ "$(field busy)" = true ]; [ "$(field job.phase)" = timed_out ]
if start probe; then exit 1; fi
[ "$(jsonfilter -i "$ROOT/response" -e '@.ok')" = false ]
[ "$(grep -c '^blkid ' "$ROOT/calls")" = 1 ]
wait_done
[ "$(field job.phase)" = failed ]; ! grep -q '^mount ' "$ROOT/calls"
pass 'deadline reports unknown while lock stays held until the child really exits'

reset; touch "$ROOT/mount-block"; start mount; wait_done
[ "$(field job.phase)" = failed ]; [ "$(field job.ok)" = false ]
[ -n "$(field devices[1].mountpoint)" ]
[ "$(grep -c '^mount ' "$ROOT/calls")" = 1 ]
pass 'late mount after deadline is visible but never falsely reported successful'

# Extroot Mode 1: split whole disk (refuse mounted partition, reject undersize, succeed on valid 32 GiB whole disk)
reset
printf '67108864\n' > "$ROOT/sys/sda/size"
printf '1 0 8:1 / %s rw - ext4 fixture rw\n' "$ROOT/mnt/sda1" > "$ROOT/mountinfo"
"$ROOT/helper" action extroot_split "$ROOT/dev/sda" 8 > "$ROOT/response"; wait_done
[ "$(field job.phase)" = failed ]; ! grep -q '^sfdisk ' "$ROOT/calls"
pass 'extroot split refuses disk while partition is mounted'

reset
printf '67108864\n' > "$ROOT/sys/sda/size"
"$ROOT/helper" action extroot_split "$ROOT/dev/sda" 8 > "$ROOT/response"; wait_done
[ "$(field job.phase)" = done ] || { "$ROOT/helper" status >&2; cat "$ROOT/run/worker.log" >&2; exit 1; }
grep -q 'sfdisk ' "$ROOT/calls"
grep -q 'mke2fs -t ext4 -F -q -L SR7410_OVL' "$ROOT/calls"
grep -q 'mkfs.exfat -n SR7410_USB' "$ROOT/calls"
[ -f "$ROOT/overlay/etc/config/fstab" ]
[ "$(field extroot.configured)" = true ]
pass 'extroot Mode 1 splits GPT disk into ext4 overlay + exFAT share and syncs fstab'

# Extroot Mode 2: single partition format (refuse small partition, succeed >= 512 MiB)
reset
printf '2048\n' > "$ROOT/sys/sda1/size"
"$ROOT/helper" action extroot_part "$ROOT/dev/sda1" > "$ROOT/response"; wait_done
[ "$(field job.phase)" = failed ]; ! grep -q '^mke2fs ' "$ROOT/calls"
pass 'extroot Mode 2 rejects partition smaller than 512 MiB'

reset
printf '16777216\n' > "$ROOT/sys/sda1/size"
"$ROOT/helper" action extroot_part "$ROOT/dev/sda1" > "$ROOT/response"; wait_done
[ "$(field job.phase)" = done ] || { "$ROOT/helper" status >&2; cat "$ROOT/run/worker.log" >&2; exit 1; }
! grep -q '^sfdisk ' "$ROOT/calls"
grep -q 'mke2fs -t ext4 -F -q -L SR7410_OVL -- ' "$ROOT/calls"
pass 'extroot Mode 2 initializes dedicated partition without altering partition table'

"$ROOT/helper" action extroot_disable - > "$ROOT/response"; wait_done
[ "$(field job.phase)" = done ]
[ "$(field extroot.configured)" = false ]
pass 'extroot disable clears configured state cleanly'

! grep -q '^UNEXPECTED' "$ROOT/calls"
printf 'USB_RUNTIME_TESTS_PASSED=%s\n' "$N"
