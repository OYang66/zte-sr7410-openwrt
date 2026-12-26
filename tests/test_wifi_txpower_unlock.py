#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Regression tests for SR7410 Wi-Fi 33 dBm reg_power unlock integration."""

import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load_builder():
    spec = importlib.util.spec_from_file_location(
        "build_ath12k_33dbm", REPO / "scripts/build_ath12k_33dbm.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestWifiTxpowerUnlock(unittest.TestCase):
    def test_init_script_and_packaging_wiring(self):
        init_sh = (REPO / "files/etc/init.d/sr7410-wifi-txpower").read_text(encoding="utf-8")
        self.assertIn("START=08", init_sh)
        self.assertIn('MOD_SRC="/etc/sr7410-wifi/ath12k-2258-33dbm.ko"', init_sh)
        self.assertIn('MOD_DST="/lib/modules/6.18.38+/ath12k.ko"', init_sh)
        self.assertIn(
            'MOD_SHA="dfa59085123cdcb5654297ba2799f9662c5fdc7c52febc3c4120f75bc90d2d55"',
            init_sh,
        )
        self.assertIn('"#2261 "', init_sh)
        self.assertIn('mount --bind "$MOD_SRC" "$MOD_DST"', init_sh)

        # Preinit 90-sr7410-qualified-wifi must verify #2261 ROM ath12k.ko digest
        preinit = (REPO / "files/lib/preinit/90-sr7410-qualified-wifi").read_text(encoding="utf-8")
        self.assertIn("0123429e8618c8f1be89d4b937e39cf6f03ca4e7661ccf02f895472a3ae3a0ec", preinit)
        self.assertIn("'#2261 '", preinit)

        apply_sh = (REPO / "scripts/apply_overlay.sh").read_text(encoding="utf-8")
        self.assertIn("etc/init.d/sr7410-wifi-txpower", apply_sh)
        self.assertIn("S08sr7410-wifi-txpower", apply_sh)

        repack_sh = (REPO / "scripts/repack_optimized_rootfs.sh").read_text(encoding="utf-8")
        self.assertIn("dfa59085123cdcb5654297ba2799f9662c5fdc7c52febc3c4120f75bc90d2d55", repack_sh)
        self.assertIn("S08sr7410-wifi-txpower", repack_sh)

    def test_patch_builder_rejects_wrong_digest_or_instruction(self):
        mod = load_builder()
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bad = td / "bad.ko"
            bad.write_bytes(b"\x00" * (mod.PATCH_OFFSET + 16))
            with self.assertRaises(ValueError):
                mod.build_unlocked_ath12k(bad, td / "out.ko")

    def test_builder_exact_4byte_patch_constants(self):
        mod = load_builder()
        self.assertEqual(mod.PATCH_OFFSET, 0x29298)
        self.assertEqual(mod.ORIG_INSN, bytes.fromhex("4d1a4039"))
        self.assertEqual(mod.PATCH_INSN, bytes.fromhex("2d048052"))
        # Also verify against live/cached module if present locally
        local_rom = REPO / "files/lib/modules/6.18.38+/ath12k.ko"
        if local_rom.is_file() and hashlib.sha256(local_rom.read_bytes()).hexdigest() == mod.ORIG_SHA256:
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / "ath12k-2258-33dbm.ko"
                sha = mod.build_unlocked_ath12k(local_rom, out)
                self.assertEqual(sha, mod.UNLOCKED_SHA256)
                self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(), mod.UNLOCKED_SHA256)


if __name__ == "__main__":
    unittest.main(verbosity=2)
