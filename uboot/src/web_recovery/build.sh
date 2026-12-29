#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Reproducible build script for SR7410 Web U-Boot Recovery prefix (6B3 / 7B4 / 8B4).
# CRITICAL: -ffixed-x18 -mgeneral-regs-only MUST be passed so ARM64 GCC never
# clobbers U-Boot's global_data pointer register (x18) inside SHA256/CRC32/net.
set -euo pipefail

if [ "$#" -lt 2 ]; then
    echo "Usage: $0 <6B3|7B4|8B4> <stock-uboot-prefix.bin> [output.bin]" >&2
    exit 64
fi

PROFILE="$1"
STOCK_PREFIX="$(realpath "$2")"
OUT_BIN="${3:-UBOOT-B-PREFIX-WEB-${PROFILE}.bin}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

case "$PROFILE" in
    6B3) TARGET_FLAG="-DTARGET_6B3" ;;
    7B4) TARGET_FLAG="-DTARGET_7B4" ;;
    8B4) TARGET_FLAG="-DTARGET_8B4" ;;
    *) echo "Unsupported profile: $PROFILE" >&2; exit 64 ;;
esac

CC="${CROSS_COMPILE:-aarch64-linux-gnu-}gcc"
LD="${CROSS_COMPILE:-aarch64-linux-gnu-}ld"
OBJCOPY="${CROSS_COMPILE:-aarch64-linux-gnu-}objcopy"
CFLAGS="-ffreestanding -nostdlib -nostartfiles -fno-pie -fno-stack-protector -mstrict-align -mgeneral-regs-only -ffixed-x18 -march=armv8-a -O2 -Wall -Wextra ${TARGET_FLAG}"

cd "$SCRIPT_DIR"
$CC $CFLAGS -c web_main.c -o web_main.o
$CC $CFLAGS -c web_net.c -o web_net.o
$CC $CFLAGS -c web_flash.c -o web_flash.o
$CC $CFLAGS -c ../module/sha256.c -o sha256.o
$LD -T web_recovery.ld -nostdlib web_main.o web_net.o web_flash.o sha256.o -o web_blob.elf
$OBJCOPY -O binary web_blob.elf web_blob.bin

python3 - "$STOCK_PREFIX" <<'PY'
import sys, zlib
from pathlib import Path
stock = Path(sys.argv[1]).read_bytes()
blob = Path("web_blob.bin").read_bytes()
assert len(blob) <= 0x8000, f"blob too large: {len(blob)}"
orig = stock[0xc774:0xc784]
hdr = (
    "#ifndef WEB_BOOTSTRAP_BINDINGS_H\n"
    "#define WEB_BOOTSTRAP_BINDINGS_H\n"
    "#include <stdint.h>\n"
    "#define LOOP_OFFSET 0xc774u\n"
    "#define WEB_BLOB_SOURCE 0x840f0000ull\n"
    "#define WEB_BLOB_DEST   0x88000000ull\n"
    f"#define WEB_BLOB_SIZE   {len(blob)}u\n"
    f"#define WEB_BLOB_CRC32  0x{(zlib.crc32(blob) & 0xffffffff):08x}u\n"
    f"static const uint8_t original_loop[16] = {{{','.join(f'0x{b:02x}' for b in orig)}}};\n"
    "#endif\n"
)
Path("web_bootstrap_bindings.h").write_text(hdr)
PY

$CC $CFLAGS -c web_bootstrap.c -o web_bootstrap.o
$LD -T web_bootstrap.ld -nostdlib web_bootstrap.o -o web_boot.elf
$OBJCOPY -O binary web_boot.elf web_boot.bin

python3 - "$STOCK_PREFIX" "$OUT_BIN" <<'PY'
import hashlib, sys, zlib
from pathlib import Path
stock = bytearray(Path(sys.argv[1]).read_bytes())
orig_crc = zlib.crc32(stock) & 0xffffffff
blob = Path("web_blob.bin").read_bytes()
boot = Path("web_boot.bin").read_bytes()
assert len(blob) <= 0x8000 and len(boot) <= 0x8000
stock[0xc774:0xc784] = bytes.fromhex("100090d2f081b0f200021fd61f2003d5")
stock[0xf0000:0xf0000 + len(blob)] = blob
stock[0xf8000:0xf8000 + len(boot)] = boot

def compensate_tail(buf, target_crc):
    z = zlib.crc32(buf[:-4] + b"\x00\x00\x00\x00") & 0xffffffff
    diff = target_crc ^ z
    cols = []
    for byte_i in range(4):
        for bit_i in range(8):
            arr = bytearray(4)
            arr[byte_i] = 1 << bit_i
            cols.append((zlib.crc32(buf[:-4] + bytes(arr)) & 0xffffffff) ^ z)
    mat = [[(cols[c_i] >> r) & 1 for c_i in range(32)] + [(diff >> r) & 1] for r in range(32)]
    for col in range(32):
        piv = next(r for r in range(col, 32) if mat[r][col])
        mat[col], mat[piv] = mat[piv], mat[col]
        for r in range(32):
            if r != col and mat[r][col]:
                for k in range(col, 33):
                    mat[r][k] ^= mat[col][k]
    out = bytearray(4)
    for i in range(32):
        if mat[i][32]:
            out[i // 8] |= 1 << (i % 8)
    return bytes(out)

stock[0x17fffc:0x180000] = compensate_tail(stock, orig_crc)
assert (zlib.crc32(stock) & 0xffffffff) == orig_crc
out_path = Path(sys.argv[2])
out_path.write_bytes(stock)
print(f"BUILT {out_path}: size={len(stock)} crc32=0x{orig_crc:08x} sha256={hashlib.sha256(stock).hexdigest()}")
PY
