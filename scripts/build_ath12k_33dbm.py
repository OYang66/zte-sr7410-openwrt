#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Deterministically build the 33 dBm reg_power-unlocked #2258 ath12k.ko."""

import hashlib
import os
import sys
from pathlib import Path

ORIG_SHA256 = "8d132d9d9b26b4b421359d82908f0b9f92cf08d5e30e21d5367ea7d0c0e9ad84"
UNLOCKED_SHA256 = "2b4a03836144372ed34aead9706bca235cf68d91dcdda142b6a266f7d8571ada"

# Inside ath12k_reg_build_regd() (.text + 0x29258, file offset 0x29298):
#   original: 4d 1a 40 39  (ldrb w13, [x18, #6])
#   patched:  2d 04 80 52  (mov  w13, #0x21  ; 33 dBm regulatory power ceiling)
PATCH_OFFSET = 0x29298
ORIG_INSN = bytes.fromhex("4d1a4039")
PATCH_INSN = bytes.fromhex("2d048052")


def build_unlocked_ath12k(src_ko: Path, dst_ko: Path) -> str:
    raw = bytearray(src_ko.read_bytes())
    src_sha = hashlib.sha256(raw).hexdigest()
    if src_sha != ORIG_SHA256:
        raise ValueError(f"Unexpected source ath12k.ko SHA256: {src_sha} != {ORIG_SHA256}")
    found = bytes(raw[PATCH_OFFSET : PATCH_OFFSET + 4])
    if found != ORIG_INSN:
        raise ValueError(f"Unexpected instruction at {PATCH_OFFSET:#x}: {found.hex()} != {ORIG_INSN.hex()}")
    raw[PATCH_OFFSET : PATCH_OFFSET + 4] = PATCH_INSN
    out_bytes = bytes(raw)
    out_sha = hashlib.sha256(out_bytes).hexdigest()
    if out_sha != UNLOCKED_SHA256:
        raise ValueError(f"Unexpected output SHA256: {out_sha} != {UNLOCKED_SHA256}")
    dst_ko.parent.mkdir(parents=True, exist_ok=True)
    dst_ko.write_bytes(out_bytes)
    os.chmod(dst_ko, 0o644)
    return out_sha


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(f"Usage: {sys.argv[0]} <orig-ath12k.ko> <out-ath12k-2258-33dbm.ko>")
    digest = build_unlocked_ath12k(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"BUILT_ATH12K_33DBM sha256={digest}")
