#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Regression tests for OTA ROM version detection and Extroot/overlay ROM sync."""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


class TestOtaVersionAndRomSync(unittest.TestCase):
    def test_ota_prefers_rom_version_file(self):
        ota_src = (REPO / "files/usr/sbin/sr7410-ota").read_text(encoding="utf-8")
        m = re.search(r"current_version_json\(\)\s*\{(.*?)\n\}", ota_src, flags=re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        rom_pos = body.find("/rom/etc/sr7410-version")
        etc_pos = body.find("/etc/sr7410-version", rom_pos + len("/rom/etc/sr7410-version"))
        self.assertGreaterEqual(rom_pos, 0)
        self.assertGreater(etc_pos, rom_pos)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "rom/etc").mkdir(parents=True)
            (root / "etc").mkdir(parents=True)
            (root / "rom/etc/sr7410-version").write_text('{"version":"V5R29","tag":"v5r29-2258-full"}\n', encoding="utf-8")
            (root / "etc/sr7410-version").write_text('{"version":"V5R17-Hotfix","tag":"v5r17-2258-full"}\n', encoding="utf-8")

            replaced = re.sub(
                r"/rom/etc/sr7410-version|/etc/sr7410-version",
                lambda hit: (root / hit.group(0).lstrip("/")).as_posix(),
                body,
            )
            fn_code = "current_version_json() {" + replaced + "\n}\ncurrent_version_json\n"
            res = subprocess.run(["sh", "-c", fn_code], capture_output=True, text=True, check=True)
            self.assertIn('"V5R29"', res.stdout)
            self.assertNotIn("V5R17", res.stdout)

    def test_rom_sync_refreshes_shadowed_version_and_binaries(self):
        sync_src = (REPO / "files/etc/init.d/sr7410-rom-sync").read_text(encoding="utf-8")
        self.assertIn("START=12", sync_src)
        self.assertIn("etc/sr7410-version", sync_src)
        self.assertIn("usr/sbin/sr7410-ota", sync_src)
        self.assertIn("usr/sbin/sr7410-webflash", sync_src)
        self.assertIn("lib/upgrade/platform.sh", sync_src)
        self.assertIn("usr/share/rpcd/ucode/sr7410_system", sync_src)
        self.assertNotIn("etc/config/", sync_src)
        self.assertNotIn("etc/shadow", sync_src)
        self.assertNotIn("etc/passwd", sync_src)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for d in [
                "rom/etc", "rom/sbin", "rom/usr/share/ucode", "rom/usr/sbin",
                "rom/usr/share/rpcd/ucode", "rom/lib/upgrade", "etc",
                "usr/sbin", "usr/share/rpcd/ucode", "lib/upgrade",
            ]:
                (root / d).mkdir(parents=True, exist_ok=True)
            (root / "rom/etc/openwrt_release").write_text("REL=25.12.1\n", encoding="utf-8")
            (root / "rom/etc/banner").write_text("SR7410\n", encoding="utf-8")
            (root / "rom/etc/sr7410-version").write_text('{"version":"V5R29"}\n', encoding="utf-8")
            (root / "rom/sbin/fw4").write_text("fw4\n", encoding="utf-8")
            (root / "rom/usr/share/ucode/fw4.uc").write_text("fw4uc\n", encoding="utf-8")
            (root / "rom/usr/sbin/sr7410-fullcone-apply").write_text("fc\n", encoding="utf-8")
            (root / "rom/usr/sbin/sr7410-usb").write_text("usb\n", encoding="utf-8")
            (root / "rom/usr/share/rpcd/ucode/sr7410_extra").write_text("extra\n", encoding="utf-8")
            (root / "rom/usr/sbin/sr7410-ota").write_text("ota-v29\n", encoding="utf-8")
            (root / "rom/usr/sbin/sr7410-webflash").write_text("wf-v29\n", encoding="utf-8")
            (root / "rom/lib/upgrade/platform.sh").write_text("plat-v29\n", encoding="utf-8")
            (root / "rom/usr/share/rpcd/ucode/sr7410_system").write_text("sys-v29\n", encoding="utf-8")

            (root / "etc/sr7410-version").write_text('{"version":"V5R17-Hotfix"}\n', encoding="utf-8")
            (root / "usr/sbin/sr7410-ota").write_text("ota-old\n", encoding="utf-8")
            (root / "etc/config").mkdir(parents=True)
            (root / "etc/config/network").write_text("user-pppoe-kept\n", encoding="utf-8")

            env = os.environ.copy()
            env["SR7410_SYSROOT"] = root.as_posix()
            script = sync_src.replace("#!/bin/sh /etc/rc.common", "#!/bin/sh") + "\nstart\n"
            subprocess.run(["sh", "-e", "-c", script], env=env, check=True)

            self.assertEqual((root / "etc/sr7410-version").read_text(encoding="utf-8"), '{"version":"V5R29"}\n')
            self.assertEqual((root / "usr/sbin/sr7410-ota").read_text(encoding="utf-8"), "ota-v29\n")
            self.assertEqual((root / "usr/sbin/sr7410-webflash").read_text(encoding="utf-8"), "wf-v29\n")
            self.assertEqual((root / "lib/upgrade/platform.sh").read_text(encoding="utf-8"), "plat-v29\n")
            self.assertEqual((root / "etc/config/network").read_text(encoding="utf-8"), "user-pppoe-kept\n")
            self.assertTrue((root / "etc/sr7410-rom-sync-stamp").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
