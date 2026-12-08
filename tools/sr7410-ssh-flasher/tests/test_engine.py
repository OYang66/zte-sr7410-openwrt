"""
Automated verification tests for SR7410 SSH Flasher engine & native ARM64 binary.
"""

import hashlib
import struct
import tempfile
import zlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware_engine import (
    EXPECTED_PREFIX_CRC32,
    LEN_HEADER,
    LEN_KERNEL,
    adapt_header_serial,
    discover_firmware_bundles,
    materialize_bundle_parts,
    parse_header_bytes,
    validate_bundle,
)
from ssh_flasher import get_embedded_flasher_path
from stock_collector import (
    CollectOptions,
    collect_stock_profile,
    parse_proc_mtd,
    parse_versionstates,
    resolve_header_offsets,
)


def main() -> None:
    rel = Path(r"C:\db\zhongxingluyou\final-release")
    bundles = discover_firmware_bundles(rel)
    print(f"[TEST] Discovered {len(bundles)} bundles in {rel}:")
    for b in bundles:
        print(f"  - {b.display_label()} | k={b.kernel_path} | r={b.root_path} | h={b.header_path}")

    assert len(bundles) >= 4, f"Expected >=4 bundles (V5R14/V5R13 triplets + raw80s), got {len(bundles)}"

    # Validate every discovered bundle mathematically!
    for b in bundles:
        rep = validate_bundle(b, require_kernel=True, require_rootfs=True)
        print(
            f"[TEST] Validate {b.display_label()}: ok={rep.ok} k_match={rep.kernel_match} "
            f"r_match={rep.rootfs_match} errs={rep.errors}"
        )
        assert rep.ok, f"Validation failed for {b.display_label()}: {rep.errors}"
        assert rep.kernel_match and rep.rootfs_match

    # Test 80MiB raw slicing produces exact byte-for-byte match with V5R14 triplet!
    raw14 = next(b for b in bundles if b.source_kind == "raw80" and "V5R14" in b.version_tag)
    with tempfile.TemporaryDirectory() as td:
        k_p, r_p, h_p = materialize_bundle_parts(raw14, Path(td))
        assert k_p and r_p and h_p
        assert k_p.read_bytes() == (rel / "B-kernel-2258-V5R13.bin").read_bytes()
        assert r_p.read_bytes() == (rel / "B-root-2258-V5R14.bin").read_bytes()
        assert h_p.read_bytes() == (rel / "B-header-LAST-2258-V5R14.bin").read_bytes()
        print("[TEST] 80MiB raw slicing matches V5R14 Kernel + RootFS + Header byte-for-byte: PASS")

    # Test header dwVersionSerialNumber adaptation & CRC32 recalculation
    orig_hdr = (rel / "B-header-LAST-2258-V5R14.bin").read_bytes()
    h0 = parse_header_bytes(orig_hdr)
    assert h0.is_valid and h0.version_serial == 4

    # Case 1: A=3 < B=4 -> unchanged
    h_same, ser1, bumped1 = adapt_header_serial(orig_hdr, a_serial=3)
    assert not bumped1 and ser1 == 4 and h_same == orig_hdr

    # Case 2: A=7 >= B=4 -> bumped to 8, outer CRC32 valid, inner CRC32 untouched
    h_bump, ser2, bumped2 = adapt_header_serial(orig_hdr, a_serial=7)
    assert bumped2 and ser2 == 8
    hb = parse_header_bytes(h_bump)
    assert hb.is_valid and hb.version_serial == 8
    assert hb.inner_crc32_stored == h0.inner_crc32_stored
    assert hb.outer_crc32_stored == hb.outer_crc32_calc
    print(f"[TEST] Serial adaptation A=7 -> B={hb.version_serial}, new outer CRC32={hb.outer_crc32_stored:08x}: PASS")

    # Test embedded ARM64 flasher exists and is valid ELF64 AArch64
    bin_path = get_embedded_flasher_path()
    elf = bin_path.read_bytes()
    assert elf[:4] == b"\x7fELF" and elf[4] == 2 and struct.unpack_from("<H", elf, 18)[0] == 183
    print(f"[TEST] Embedded static ARM64 flasher verified: {bin_path} ({len(elf):,} bytes)")

    # Test stock_collector parsing on real V1.0.0.7B4.8000 versionstates & mock full collection
    vs_7b4 = (
        "curverBootStartPhyAddr: 0x00800000\n"
        "currentverphyaddr:      0x00980000\n"
        "curverheaderaddr:       0x04720000\n"
        "curverSerialNumber:     0x00000004\n"
        "backverphyaddr:         0x05980000\n"
        "backverheaderaddr:      0x09720000\n"
        "backverSerialNumber:    0x00000004\n"
    )
    vs_parsed = parse_versionstates(vs_7b4)
    a_off, b_off, active_slot = resolve_header_offsets(vs_parsed)
    assert active_slot == "A", f"Expected active_slot=A, got {active_slot}"
    assert a_off == 0x03F20000 and b_off == 0x03F20000, f"Unexpected offsets: {hex(a_off)}, {hex(b_off)}"

    mtd_txt = (
        'dev:    size   erasesize  name\n'
        'mtd0: 00100000 00020000 "bootloader"\n'
        'mtd6: 05000000 00020000 "kernel1"\n'
        'mtd7: 05000000 00020000 "kernel2"\n'
    )
    mtd_parts = parse_proc_mtd(mtd_txt)
    assert len(mtd_parts) == 3 and mtd_parts[1]["dev"] == "/dev/mtd6"

    import zipfile
    import json

    class _MockSSH:
        is_connected = True

        def log(self, level: str, msg: str) -> None:
            pass

        def exec_cmd(self, cmd: str, timeout: float = 30.0):
            out = (
                "===UNAME===\nLinux SR7410 5.4.196 #2 SMP Sat Feb 28 04:15:55 CST 2026 aarch64 GNU/Linux\n"
                "===ARCH===\naarch64\n"
                "===UID===\n0\n"
                "===CMDLINE===\nconsole=ttyAMA0,115200 root=/dev/mtdblock8\n"
                f"===MTD===\n{mtd_txt}"
                "===SOFTVER===\nV1.0.0.7B4.8000\n"
                "===HARDVER===\nV1.0.0\n"
                "===BOOTVER===\nV1.1.1\n"
                f"===VERSTATES===\n{vs_7b4}"
                "===ETCVER===\nSoftwareVer=V1.0.0.7B4.8000\n"
                "===MEMDF===\ntmpfs 20M 1M 19M 5% /tmp\n"
                "===DFTMPK===\ntmpfs 20480 1024 19456 5% /tmp\n"
                "===TOOLS===\ndd=/bin/dd\nsha256sum=/usr/bin/sha256sum\n"
                "===FDTCHK===\n4096\n"
            )
            return 0, out, ""

        def download_dd_stream(self, dev_path: str, local_out: Path, bs: int = 0x20000, count=None, skip: int = 0):
            if dev_path == "/sys/firmware/fdt":
                data = b"\xd0\x0d\xfe\xed" + b"\x00" * 4092
            elif dev_path == "/dev/mtd0":
                data = b"\xaa" * 0x20000
            elif skip == 505 and count == 1:
                data = orig_hdr
            elif skip == 12 and count == 1:
                data = bytes.fromhex("33333333cccccccc88888888dddddddd") + b"\x55" * (0x20000 - 16)
            else:
                data = b"\x11" * 0x100000 + b"\xff" * 0x80000
            local_out.parent.mkdir(parents=True, exist_ok=True)
            local_out.write_bytes(data)
            return len(data), hashlib.sha256(data).hexdigest(), zlib.crc32(data) & 0xFFFFFFFF

    with tempfile.TemporaryDirectory() as td:
        cres = collect_stock_profile(_MockSSH(), Path(td), CollectOptions(note="unit-test-7B4"))
        assert cres.success and cres.zip_path and cres.zip_path.is_file(), f"Collect failed: {cres.error}"
        with zipfile.ZipFile(cres.zip_path, "r") as zf:
            names = set(zf.namelist())
            assert "REPORT.md" in names and "profile.json" in names
            assert "headers/slotA_header_off_0x03f20000.bin" in names
            assert "headers/slotB_header_off_0x03f20000.bin" in names
            assert "samples/slotA_kernel_head_128k.bin" in names
            assert "dtb/live_fdt.dtb" in names
            assert "bootloader/bootloader.bin" in names
            prof = json.loads(zf.read("profile.json").decode("utf-8"))
            assert prof["system"]["soft_version"] == "V1.0.0.7B4.8000"
            assert prof["system"]["boot_version"] == "V1.1.1"
            assert prof["compatibility_vs_6b3"]["header_offset_matches_6b3"] is False
            assert prof["compatibility_vs_6b3"]["tmp_ge_80mib"] is False
        print(f"[TEST] Stock collector 7B4 mock archive verified: {cres.zip_path.name} ({len(names)} files): PASS")

    print("ALL ENGINE TESTS PASSED!")


if __name__ == "__main__":
    main()
