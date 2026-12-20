#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Regression tests for:
1. Lossless switch to stock A-slot preserving Immortal Web U-Boot
   (sr7410_uboot_env.c, sr7410_webflash.c boot-target, sr7410-switch-stock,
    sr7410_system RPC, switch-stock.js).
2. Keep-config firmware upgrade staging compatible with libfstools
   fstools-shared-overlay (.owrt/sysupgrade.tgz, 96-byte .rom_id, .fs_state -> 2,
   uci-defaults whiteouts, extroot fstab cleanup, platform.sh & sr7410-ota).
"""

import json
import os
import re
import stat
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def make_uboot_env_blob(pairs, size=0x20000):
    body = bytearray(size - 4)
    pos = 0
    for k, v in pairs:
        entry = f"{k}={v}\x00".encode("ascii")
        body[pos : pos + len(entry)] = entry
        pos += len(entry)
    body[pos] = 0
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return struct.pack("<I", crc) + bytes(body)


def parse_uboot_env_blob(blob):
    assert len(blob) == 0x20000
    crc_stored = struct.unpack_from("<I", blob, 0)[0]
    crc_calc = zlib.crc32(blob[4:]) & 0xFFFFFFFF
    assert crc_stored == crc_calc, f"CRC mismatch: {crc_stored:#x} != {crc_calc:#x}"
    data = blob[4:]
    end = data.find(b"\x00\x00")
    assert end >= 0
    raw = data[:end]
    result = {}
    if raw:
        for item in raw.split(b"\x00"):
            k, v = item.decode("ascii").split("=", 1)
            result[k] = v
    return result


class TestSwitchStockPreservesUboot(unittest.TestCase):
    def test_kernel_uboot_env_fence_bounds(self):
        src = (REPO / "src/webflash/sr7410_uboot_env.c").read_text(encoding="utf-8")
        self.assertIn("#define SR7410_UBOOT_ENV_OFF   0x00080000ULL", src)
        self.assertIn("#define SR7410_UBOOT_ENV_LEN   0x00020000ULL", src)
        self.assertIn('mtd_add_partition(master_hdr, "u-boot-env", SR7410_UBOOT_ENV_OFF, SR7410_UBOOT_ENV_LEN)', src)
        # Must validate both bootloader and b_header on same writable master
        self.assertIn('get_mtd_device_nm("bootloader")', src)
        self.assertIn('get_mtd_device_nm("b_header")', src)
        self.assertIn("bl->erasesize != SR7410_EB_SIZE || hdr->erasesize != SR7410_EB_SIZE", src)
        # Must NOT expose SPL [0..0x80000) or kernel partitions
        self.assertNotIn('mtd_add_partition(master_hdr, "bootloader"', src)

    def test_makefile_and_packaging_include_uboot_env_ko(self):
        mk = (REPO / "src/webflash/Makefile").read_text(encoding="utf-8")
        self.assertIn("sr7410_uboot_env.o", mk)
        apply_sh = (REPO / "scripts/apply_overlay.sh").read_text(encoding="utf-8")
        self.assertIn("lib/modules/6.18.38+/sr7410_uboot_env.ko", apply_sh)
        repack_sh = (REPO / "scripts/repack_optimized_rootfs.sh").read_text(encoding="utf-8")
        self.assertIn("'sr7410_uboot_env.ko'", repack_sh)

    def test_rpcd_switch_stock_modes_and_status(self):
        rpc_src = (REPO / "files/usr/share/rpcd/ucode/sr7410_system").read_text(encoding="utf-8")
        self.assertIn("args: { mode: 'string' }", rpc_src)
        self.assertIn("req.args.mode : 'keep_uboot'", rpc_src)
        self.assertIn("--keep-uboot", rpc_src)
        self.assertIn("--uninstall-uboot", rpc_src)
        self.assertIn("--check-json", rpc_src)
        self.assertIn("keep_uboot_ready", rpc_src)
        self.assertIn("uninstall_ready", rpc_src)

    def test_switch_stock_cli_keep_uboot_never_erases_b_header(self):
        script = REPO / "files/usr/sbin/sr7410-switch-stock"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "bin").mkdir()
            (tmp / "sys/mtd6").mkdir(parents=True)
            (tmp / "sys/mtd6/flags").write_text("0x400\n", encoding="utf-8", newline="\n")
            (tmp / "proc_mtd").write_text(
                'dev:    size   erasesize  name\n'
                'mtd0: 00100000 00020000 "bootloader"\n'
                'mtd4: 05000000 00020000 "kernel1"\n'
                'mtd5: 03f20000 00020000 "kernel2"\n'
                'mtd6: 00020000 00020000 "b_header"\n'
                'mtd7: 010c0000 00020000 "rootfs_data"\n',
                encoding="utf-8",
                newline="\n",
            )
            (tmp / "sr7410_uboot_env.ko").write_bytes(b"fake-ko")
            log_file = tmp / "calls.log"
            env_state = tmp / "boot_target.txt"
            env_state.write_text("openwrt", encoding="utf-8", newline="\n")

            # Fake sr7410-webflash
            (tmp / "bin/webflash").write_text(
                "#!/bin/sh\n"
                f'echo "webflash $*" >> "{log_file.as_posix()}"\n'
                'if [ "$1" = "boot-target" ] && [ "$2" = "get" ]; then\n'
                f'  bt="$(cat "{env_state.as_posix()}")"\n'
                '  printf \'{"ok":true,"web_uboot_installed":true,"b_header_valid":true,"env_ok":true,"env_crc32":"0x8fc42831","uboot_env_module_ready":true,"boot_target":"%s"}\\n\' "$bt"\n'
                '  exit 0\n'
                'fi\n'
                'if [ "$1" = "boot-target" ] && [ "$2" = "set" ]; then\n'
                f'  printf "%s" "$3" > "{env_state.as_posix()}"\n'
                '  printf \'{"ok":true,"changed":true,"boot_target":"%s"}\\n\' "$3"\n'
                '  exit 0\n'
                'fi\n'
                'exit 1\n',
                encoding="utf-8",
                newline="\n",
            )
            (tmp / "bin/mtd").write_text(
                f'#!/bin/sh\necho "mtd $*" >> "{log_file.as_posix()}"\n',
                encoding="utf-8",
                newline="\n",
            )
            (tmp / "bin/insmod").write_text(
                f'#!/bin/sh\necho "insmod $*" >> "{log_file.as_posix()}"\n'
                f'printf \'mtd9: 00020000 00020000 "u-boot-env"\\n\' >> "{(tmp / "proc_mtd").as_posix()}"\n',
                encoding="utf-8",
                newline="\n",
            )
            (tmp / "bin/rmmod").write_text(
                f'#!/bin/sh\necho "rmmod $*" >> "{log_file.as_posix()}"\n',
                encoding="utf-8",
                newline="\n",
            )
            (tmp / "bin/reboot").write_text(
                f'#!/bin/sh\necho "reboot" >> "{log_file.as_posix()}"\n',
                encoding="utf-8",
                newline="\n",
            )
            (tmp / "bin/mknod").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="\n")
            (tmp / "bin/logger").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="\n")
            for p in (tmp / "bin").iterdir():
                p.chmod(0o755)

            env = os.environ.copy()
            env.update(
                {
                    "SR7410_WEBFLASH": (tmp / "bin/webflash").as_posix(),
                    "SR7410_UBOOT_ENV_KO": (tmp / "sr7410_uboot_env.ko").as_posix(),
                    "SR7410_MTD_PROC": (tmp / "proc_mtd").as_posix(),
                    "SR7410_MTD_SYS": (tmp / "sys").as_posix(),
                    "SR7410_MTD_CMD": (tmp / "bin/mtd").as_posix(),
                    "SR7410_INSMOD": (tmp / "bin/insmod").as_posix(),
                    "SR7410_RMMOD": (tmp / "bin/rmmod").as_posix(),
                    "SR7410_REBOOT": (tmp / "bin/reboot").as_posix(),
                    "SR7410_MKNOD": (tmp / "bin/mknod").as_posix(),
                    "SR7410_LOGGER": (tmp / "bin/logger").as_posix(),
                }
            )

            # 1) --check-json
            r = subprocess.run(
                ["sh", script.as_posix(), "--check-json"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            st = json.loads(r.stdout)
            self.assertTrue(st["keep_uboot_ready"])
            self.assertTrue(st["uninstall_ready"])
            self.assertTrue(st["web_uboot_installed"])
            self.assertEqual(st["boot_target"], "openwrt")

            # 2) --confirm (alias of --keep-uboot): MUST set sr7410_boot=stock, MUST NOT erase b_header
            r = subprocess.run(
                ["sh", script.as_posix(), "--confirm", "--no-reboot"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            calls = log_file.read_text(encoding="utf-8").splitlines()
            self.assertTrue(any("webflash boot-target set stock" in c for c in calls), calls)
            self.assertTrue(any(c.startswith("insmod ") for c in calls), calls)
            self.assertTrue(any(c == "rmmod sr7410_uboot_env" for c in calls), calls)
            self.assertFalse(any("mtd erase b_header" in c for c in calls), f"MUST NOT erase b_header: {calls}")
            self.assertEqual(env_state.read_text(encoding="utf-8"), "stock")

            # 3) --uninstall-uboot: clears sr7410_boot and erases b_header
            log_file.write_text("", encoding="utf-8")
            r = subprocess.run(
                ["sh", script.as_posix(), "--uninstall-uboot", "--no-reboot"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            calls = log_file.read_text(encoding="utf-8").splitlines()
            self.assertTrue(any("webflash boot-target set openwrt" in c for c in calls), calls)
            self.assertTrue(any("mtd erase b_header" in c for c in calls), calls)
            self.assertEqual(env_state.read_text(encoding="utf-8"), "openwrt")


class TestKeepConfigFirmwareUpgrade(unittest.TestCase):
    def test_webflash_stages_sysupgrade_at_owrt_root_with_rom_id_and_fs_state(self):
        src = (REPO / "src/webflash/sr7410_webflash.c").read_text(encoding="utf-8")
        # Strip C comments before checking code strings
        code_only = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
        # Must NOT stage to .owrt/upper/sysupgrade.tgz (the root cause of zte-overlay-rescue wipe!)
        self.assertNotIn(".owrt/upper/sysupgrade.tgz", code_only)
        # Must NOT use system("/bin/rm -rf ...") inside stage2 RAMFS
        self.assertNotIn("rm_rf_cmd", src)
        # Must stage to .owrt/sysupgrade.tgz, update .owrt/.rom_id, and set .owrt/.fs_state -> 2
        self.assertIn("%s/.owrt/sysupgrade.tgz", src)
        self.assertIn("%s/.owrt/.rom_id", src)
        self.assertIn("%s/.owrt/.fs_state", src)
        self.assertIn('symlink("2", p)', src)
        # Must clean stale mtd7 extroot fstab copies so mount_extroot does not preempt config restore
        self.assertIn('"etc/config/fstab"', src)
        self.assertIn('"upper"', src)
        # Must whiteout legacy first-boot scripts
        for script_name in (
            "99zz-sr7410-optimized-defaults",
            "50-root-passwd",
            "98-sr1010-defaults",
            "99-zx279133-theme",
            "99-sr1010-netled",
        ):
            self.assertIn(script_name, src)
        # Must support retry / EBUSY remount fallback when mounting JFFS2 in stage2
        self.assertIn("MS_REMOUNT", src)

    def test_platform_sh_and_ota_and_keep_d_hardening(self):
        plat = (REPO / "files/lib/upgrade/platform.sh").read_text(encoding="utf-8")
        self.assertIn('mknod "/dev/mtdblock$ov_idx" b 31 "$ov_idx"', plat)
        self.assertIn('if [ ! -s "$UPGRADE_BACKUP" ]; then', plat)
        self.assertIn("--keep-config --backup \"$UPGRADE_BACKUP\"", plat)

        ota = (REPO / "files/usr/sbin/sr7410-ota").read_text(encoding="utf-8")
        self.assertIn("worker_flash()", ota)
        self.assertIn('"$0" _worker_flash "$keep" "$staged_sha"', ota)
        self.assertIn('/sbin/sysupgrade "$PKG" >"$slog" 2>&1', ota)

        keep_extra = (REPO / "files/lib/upgrade/keep.d/sr7410-extra").read_text(encoding="utf-8")
        self.assertIn("/etc/sysupgrade.conf", keep_extra)
        self.assertIn("/etc/sr7410-defaults-installed", keep_extra)

    def test_5ghz_guardrails_preserved(self):
        opt = (REPO / "files/etc/uci-defaults/99-sr7410-opt-defaults").read_text(encoding="utf-8")
        self.assertIn("packet_steering='2'", opt)
        self.assertIn("steering_flows='2048'", opt)

    def test_uboot_env_blob_roundtrip_helper(self):
        blob = make_uboot_env_blob([("bootcmd", "zx_boot"), ("ipaddr", "192.168.5.1")])
        parsed = parse_uboot_env_blob(blob)
        self.assertEqual(parsed, {"bootcmd": "zx_boot", "ipaddr": "192.168.5.1"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
