#!/bin/bash
set -euo pipefail

if [ "$#" -ne 2 ]; then
    printf 'Usage: %s <base-root.bin> <new-work-directory>\n' "$0" >&2
    exit 64
fi
BASE=$(realpath "$1")
WORK=$(realpath -m "$2")
REPO=$(cd "$(dirname "$0")/.." && pwd)
[ -f "$BASE" ] && [ ! -e "$WORK" ] || exit 1
mkdir -m 700 "$WORK"
ROOT="$WORK/root"
unsquashfs -d "$ROOT" "$BASE"
/bin/sh "$REPO/scripts/apply_overlay.sh" "$ROOT"
if [ -f "$ROOT/lib/modules/6.18.38+/ath12k.ko" ]; then
    cur_sha=$(sha256sum "$ROOT/lib/modules/6.18.38+/ath12k.ko" | awk '{print $1}')
    if [ "$cur_sha" = "8d132d9d9b26b4b421359d82908f0b9f92cf08d5e30e21d5367ea7d0c0e9ad84" ]; then
        python3 -I "$REPO/scripts/build_ath12k_33dbm.py" "$ROOT/lib/modules/6.18.38+/ath12k.ko" "$ROOT/etc/sr7410-wifi/ath12k-2258-33dbm.ko"
    elif [ "$cur_sha" = "ba99320ed4dfefd592b3822dfdc6e681f9250e72f6fc4f594874ac9b96afcd02" ]; then
        install -d -m 0755 "$ROOT/etc/sr7410-wifi"
        install -m 0644 "$ROOT/lib/modules/6.18.38+/ath12k.ko" "$ROOT/etc/sr7410-wifi/ath12k-2258-33dbm.ko"
    fi
fi

python3 -I - "$ROOT" "$WORK" <<'PY'
import crypt, hashlib, json, os, stat, sys
from pathlib import Path
root, work = map(Path, sys.argv[1:])
module = root/'lib/modules/6.18.38+/ath12k.ko'
assert hashlib.sha256(module.read_bytes()).hexdigest() == 'ba99320ed4dfefd592b3822dfdc6e681f9250e72f6fc4f594874ac9b96afcd02'
txp_mod = root/'etc/sr7410-wifi/ath12k-2258-33dbm.ko'
assert txp_mod.is_file() and (txp_mod.stat().st_mode & 0o777) == 0o644, 'Missing or bad mode on ath12k-2258-33dbm.ko'
assert hashlib.sha256(txp_mod.read_bytes()).hexdigest() == 'ba99320ed4dfefd592b3822dfdc6e681f9250e72f6fc4f594874ac9b96afcd02'
assert (root/'etc/rc.d/S08sr7410-wifi-txpower').readlink() == Path('../init.d/sr7410-wifi-txpower')
assert (root/'etc/init.d/sr7410-wifi-txpower').stat().st_mode & 0o111
assert (root/'etc/rc.d/S12sr7410-rom-sync').readlink() == Path('../init.d/sr7410-rom-sync')
assert (root/'etc/init.d/sr7410-rom-sync').stat().st_mode & 0o111
for dirname in ['etc/dropbear', 'etc/ssl/private', 'root']:
    path = root/dirname
    assert not any(path.iterdir()) if path.exists() else True, f'Unexpected private files in {dirname}'
examples = {'SR7410-example.yaml':'194097307b19d7624c0242251995bf5c74baa62e777e914732da850e3d6eb3fd'}
for path in (root/'etc/openclash/config').iterdir():
    assert path.name in examples and hashlib.sha256(path.read_bytes()).hexdigest() == examples[path.name], 'Unexpected OpenClash configuration in public rootfs'
for path in root.rglob('*'):
    if path.is_file() and not path.is_symlink():
        assert not (path.stat().st_mode & stat.S_IWOTH), f'World-writable file: {path.relative_to(root)}'
network = (root/'etc/config/network').read_text()
assert "option proto 'dhcp'" in network and 'username' not in network and 'password' not in network
wireless = (root/'etc/config/wireless').read_text()
assert "option ssid 'SR7410-5G'" in wireless and "option ssid 'SR7410-2.4G'" in wireless
assert all(line.strip() == "option macaddr 'random'" for line in wireless.splitlines() if 'macaddr' in line), 'Fixed MAC address in public wireless config'
assert "list interface_name 'sr7410.lan'" in (root/'etc/config/dhcp').read_text()
dhcp = (root/'etc/config/dhcp').read_text()
assert '/sr7410.lan/192.168.5.1' not in dhcp
assert 'dhcp_option' not in dhcp
assert "option force '1'" not in dhcp
assert not (root/'etc/sr7410-wifi-mac.seed').exists(), 'Private fallback MAC seed in public rootfs'
assert not (root/'etc/nftables.d/95-sr7410-fullcone.nft').exists(), 'Legacy Fullcone in core nft glob'
assert (root/'etc/rc.d/S18sr7410-nat').is_symlink()
assert (root/'etc/rc.d/S18sr7410-nat').readlink() == Path('../init.d/sr7410-nat')
assert 'START=18' in (root/'etc/init.d/sr7410-nat').read_text()
assert (root/'etc/rc.d/S97sr7410-cpufreq').readlink() == Path('../init.d/sr7410-cpufreq')
assert (root/'etc/rc.d/K01sr7410-cpufreq').readlink() == Path('../init.d/sr7410-cpufreq')
assert (root/'usr/sbin/sr7410-cpu').stat().st_mode & 0o111
assert not (root/'etc/sr7410-cpu/state').exists(), 'Device-specific CPU journal in public rootfs'
assert (root/'etc/rc.d/S18sr7410-usb').is_symlink()
assert (root/'etc/rc.d/S18sr7410-usb').readlink() == Path('../init.d/sr7410-usb')
assert (root/'etc/rc.d/S19sr7410-wifi-mac').is_symlink()
assert (root/'etc/rc.d/S19sr7410-wifi-mac').readlink() == Path('../init.d/sr7410-wifi-mac')
assert 'sr7410_fullcone' in (root/'usr/share/firewall4/templates/ruleset.uc').read_text()
for rel, elf_class in (
    ('usr/sbin/sr7410-ledgpio', 2),
    ('usr/sbin/sr7410-webflash', 2),
    ('usr/lib/zte-mesh/root/lib/libzte_agent_mm.so', 1),
    ('usr/lib/zte-mesh/root/bin/db-engine-probe', 1),
):
    target = root/rel
    assert target.is_file() and target.stat().st_mode & 0o111, f'Missing or non-executable binary: {rel}'
    head = target.read_bytes()[:5]
    assert head[:4] == b'\x7fELF' and head[4] == elf_class, f'Unexpected ELF header for {rel}'
for ko_name in (
    'exfat.ko', 'fat.ko', 'ksmbd.ko', 'nft_fullcone.ko',
    'nls_cp437.ko', 'nls_cp936.ko', 'nls_iso8859-1.ko',
    'nls_ucs2_utils.ko', 'nls_utf8.ko', 'ntfs3.ko', 'vfat.ko',
    'sr7410_bfw.ko', 'sr7410_uboot_env.ko',
):
    ko = root/'lib/modules/6.18.38+'/ko_name
    assert ko.is_file() and (ko.stat().st_mode & 0o777) == 0o644, f'Missing or bad mode on kmod: {ko_name}'
    raw = ko.read_bytes()
    assert raw[:5] == b'\x7fELF\x02', f'Unexpected ELF64 header on kmod: {ko_name}'
    assert b'vermagic=6.18.38+ SMP mod_unload aarch64\x00' in raw, f'Unexpected vermagic on kmod: {ko_name}'
shadow = root/'etc/shadow'
if shadow.exists():
    for line in shadow.read_text().splitlines():
        fields = line.split(':')
        assert len(fields) > 1, 'Invalid shadow record'
        if fields[0] == 'root' and fields[1] not in ['', '*', '!', '!!', 'x']:
            assert crypt.crypt('Sr7410#Owrt2026', fields[1]) == fields[1], 'Unknown password hash in public rootfs'
        else:
            assert fields[1] in ['', '*', '!', '!!', 'x'], 'Unexpected password hash in public rootfs'
files = {}
for path in root.rglob('*'):
    if path.is_file() and not path.is_symlink():
        files[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
(work/'root-files.json').write_text(json.dumps(files, indent=2, sort_keys=True))
print('Rootfs privacy, permissions and native module checks passed')
PY

mksquashfs "$ROOT" "$WORK/root.squashfs" -noappend -all-root -comp xz -b 524288 \
    -Xdict-size 100% -mkfs-time 0 -all-time 0 -no-xattrs -nopad -processors 4
python3 -I - "$WORK" <<'PY'
import hashlib, json, struct, sys
from pathlib import Path
work = Path(sys.argv[1])
data = (work/'root.squashfs').read_bytes()
assert data[:4] == b'hsqs'
assert struct.unpack_from('<I', data, 12)[0] == 524288
padded = data + b'\xff' * (-len(data) % 0x20000)
assert len(padded) <= 0x3540000
(work/'B-root-V5R30.bin').write_bytes(padded)
manifest = {'rootfs_size':len(padded),'rootfs_sha256':hashlib.sha256(padded).hexdigest(),
            'squashfs_size':len(data),'squashfs_block_size':524288,'compression':'xz',
            'profiles':['6B3','7B4'],'version':'V5R30','kernel_build':2260,'privacy_checked':True}
(work/'root-build.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps(manifest))
PY
printf 'ROOT_BUILD_OK\n' >"$WORK/complete"
chmod 0755 "$WORK"
chmod 0644 "$WORK"/{root-build.json,root-files.json,B-root-V5R30.bin,complete}
