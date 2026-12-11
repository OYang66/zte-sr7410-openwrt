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

python3 -I - "$ROOT" "$WORK" <<'PY'
import crypt, hashlib, json, os, stat, sys
from pathlib import Path
root, work = map(Path, sys.argv[1:])
module = root/'lib/modules/6.18.38+/ath12k.ko'
assert hashlib.sha256(module.read_bytes()).hexdigest() == '8d132d9d9b26b4b421359d82908f0b9f92cf08d5e30e21d5367ea7d0c0e9ad84'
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
assert len(padded) <= 0x3840000
(work/'B-root-V5R17-Opt.bin').write_bytes(padded)
manifest = {'rootfs_size':len(padded),'rootfs_sha256':hashlib.sha256(padded).hexdigest(),
            'squashfs_size':len(data),'squashfs_block_size':524288,'compression':'xz',
            'profile':'7B4','kernel_build':2258,'privacy_checked':True}
(work/'root-build.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps(manifest))
PY
printf 'ROOT_BUILD_OK\n' >"$WORK/complete"
chmod 0755 "$WORK"
chmod 0644 "$WORK"/{root-build.json,root-files.json,B-root-V5R17-Opt.bin,complete}
