"""
Read-only Stock Firmware Information Collector for ZTE SR7410 (BE7200 Pro+).

Purpose:
  Safely collects non-sensitive system, MTD layout, versionstates, U-Boot prefix,
  A/B slot headers, kernel head sample, live FDT, and bootloader metadata from
  stock firmware over SSH (no NAND writes; a small RAM-only dump helper may be needed).
  Packages everything into a single .zip archive + human-readable REPORT.md + profile.json
  for multi-version firmware & flasher adaptation.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import struct
import tempfile
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from firmware_engine import (
    EB_SIZE,
    EXPECTED_PREFIX_CRC32,
    KERNEL_MAGIC,
    LEN_HEADER,
    LEN_PREFIX,
    OFF_HEADER,
    STOCK_PROFILES,
    SlotProfile,
    parse_header_bytes,
)

CollectProgressCb = Callable[[float, str], None]  # (fraction 0..1, detail)

# Known stock slot base physical addresses on SR7410 256MiB NAND
STOCK_A_PHY_BASE = 0x00800000
STOCK_B_PHY_BASE = 0x05800000
STOCK_SLOT_SIZE = 0x05000000
# Identification is independent of write-engine support. Never register these
# entries in firmware_engine: recognizing a collection does not enable writes.
COLLECTOR_PROFILES = {
    "6B3": STOCK_PROFILES["6B3"],
    "7B4": STOCK_PROFILES["7B4"],
    "8B4": SlotProfile(
        id="8B4", label="V1.0.0.8B4.8000", expected_prefix_crc32=0x955E3C9C,
        off_kernel=0x00180000, len_kernel=0x00560000,
        off_rootfs=0x006E0000, len_rootfs_max=0x03940000,
        hdr_rootfs_off=0x006E0314, off_header=0x04020000,
        off_overlay=0x04040000, len_overlay=0x00FC0000,
        a_hdr_phy=0x04820000, b_hdr_phy=0x09820000,
    ),
}
COMMON_HEADER_OFFSETS = tuple(p.off_header for p in COLLECTOR_PROFILES.values())
STOCK_8B4_PREFIX_SHA256 = "78a726c652d244f720059a6ce1957c80a0b61c17ea57e743e0bfe9e1a3496ff6"


def identify_stock_layout(prefix_crc: int, header_offset: int, soft_version: str) -> Optional[SlotProfile]:
    """Bind only an exact version + prefix CRC + observed header address."""
    return next((p for p in COLLECTOR_PROFILES.values()
                 if p.expected_prefix_crc32 == prefix_crc and p.off_header == header_offset
                 and p.label == soft_version.strip()), None)


def _valid_header_geometries(layout: SlotProfile) -> tuple[tuple[int, int, int, int], ...]:
    """Return allowed (len_kernel, off_rootfs, hdr_rootfs_off, len_rootfs_max) geometries for on-flash headers."""
    geoms = [(layout.len_kernel, layout.off_rootfs, layout.hdr_rootfs_off, layout.len_rootfs_max)]
    # Factory V1.0.0.6B3.8000 ships a 0x560000 kernel slot (+0x6e0000 rootfs, max 0x3500000)
    # while OpenWrt 6B3 packages compact kernel to 0x520000 (+0x6a0000 rootfs, max 0x3540000);
    # both share prefix=c605f32e and off_header=0x03be0000.
    if layout.id == "6B3":
        geoms.append((0x00560000, 0x006E0000, 0x006E0314, 0x03500000))
    return tuple(geoms)


def header_matches_layout(header: HeaderAnalysis, layout: SlotProfile) -> bool:
    # Stock kernel payload starts inside its encrypted envelope; do not confuse
    # its raw length with the padded partition length used by image builders.
    if not (
        header.inner_crc_ok and header.outer_crc_ok
        and header.board_magic == "ZXSLC SR7410"
        and header.soft_version == layout.label
        and header.mtd_offset == layout.off_header
        and header.uboot_prefix_crc32 == f"{layout.expected_prefix_crc32:08x}"
        and header.kernel_offset == layout.off_kernel + 0x334
        and header.kernel_len > 0
        and header.kernel_len % 16 == 0
    ):
        return False
    return any(
        header.kernel_len <= k_cap - 0x20
        and header.kernel_offset + header.kernel_len <= r_off
        and header.rootfs_offset == hdr_r_off
        and header.rootfs_len == r_len_max
        for k_cap, r_off, hdr_r_off, r_len_max in _valid_header_geometries(layout)
    )


def parse_df_k(text: str, mountpoint: str) -> tuple[Optional[int], Optional[int]]:
    """Return total/free BYTES, preserving unknown instead of inventing zero."""
    # POSIX df may wrap the filesystem name onto a separate line.
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 5 and fields[-1] == mountpoint:
            nums = fields[-5:-2]
            if len(nums) == 3 and all(n.isdigit() for n in nums):
                total, used, available = map(int, nums)
                if used <= total and available <= total:
                    return total * 1024, available * 1024
    return None, None


def tmpfs_mount_sizes(text: str) -> dict[str, int]:
    """Mount size= describes a ceiling, NOT measured free capacity."""
    sizes = {}
    for mount, opts in re.findall(r"^tmpfs on (\S+) type tmpfs \(([^)]*)\)", text, re.M):
        m = re.search(r"(?:^|,)size=(\d+)([kKmMgG]?)(?:,|$)", opts)
        if m:
            sizes[mount] = int(m[1]) * {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}[m[2].lower()]
    return sizes


@dataclasses.dataclass
class CollectOptions:
    include_prefixes: bool = True      # Save 1.5MiB U-Boot prefix bin(s) in zip
    include_fdt: bool = True           # Save /sys/firmware/fdt if present
    include_bootloader: bool = True    # Save mtd0/mtd1 bootloader (1MiB) if present
    include_kernel_head: bool = True   # Save 128KiB kernel head sample from mtd6
    note: str = ""                     # Optional tester note / device label


@dataclasses.dataclass
class HeaderAnalysis:
    slot: str
    mtd_dev: str
    mtd_offset: int
    phy_addr: int
    block_index: int
    sha256: str
    crc32: str
    board_magic: str
    soft_version: str
    build_date: str
    kernel_offset: int
    kernel_len: int
    kernel_crc32: str
    rootfs_offset: int
    rootfs_len: int
    rootfs_crc32: str
    uboot_prefix_crc32: str
    inner_crc32_stored: str
    inner_crc32_calc: str
    inner_crc_ok: bool
    outer_crc32_stored: str
    outer_crc32_calc: str
    outer_crc_ok: bool
    version_serial: int
    raw_first_512_hex: str


@dataclasses.dataclass
class CollectResult:
    success: bool
    zip_path: Optional[Path] = None
    profile: dict = dataclasses.field(default_factory=dict)
    report_md: str = ""
    error: str = ""


def parse_versionstates(text: str) -> dict[str, int]:
    """Parse hex/decimal fields from /proc/zte/verinfo/versionstates."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([A-Za-z0-9_]+)\s*[:=]\s*(0x[0-9a-fA-F]+|\d+)\b", line)
        if m:
            try:
                out[m.group(1)] = int(m.group(2), 0)
            except ValueError:
                pass
    return out


def parse_proc_mtd(text: str) -> list[dict]:
    """Parse /proc/mtd lines into structured partition descriptors."""
    parts: list[dict] = []
    for line in text.splitlines():
        m = re.match(r'^(mtd\d+):\s*([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+"([^"]*)"', line.strip())
        if m:
            parts.append(
                {
                    "dev": f"/dev/{m.group(1)}",
                    "name": m.group(4),
                    "size": int(m.group(2), 16),
                    "erasesize": int(m.group(3), 16),
                }
            )
    return parts


def compute_chunk_crc32s(data: bytes, chunk_size: int = EB_SIZE) -> list[dict]:
    """Compute per-erase-block CRC32 table for a buffer."""
    rows: list[dict] = []
    for off in range(0, len(data), chunk_size):
        blk = data[off : off + chunk_size]
        rows.append(
            {
                "offset": f"0x{off:06x}",
                "length": len(blk),
                "crc32": f"{zlib.crc32(blk) & 0xFFFFFFFF:08x}",
                "all_ff": all(b == 0xFF for b in blk),
            }
        )
    return rows


def analyze_header_bytes(
    hdr: bytes, slot: str, mtd_dev: str, mtd_offset: int, phy_base: int
) -> HeaderAnalysis:
    """Parse and analyze a 128KiB ZTE SR7410 slot header."""
    if len(hdr) != LEN_HEADER:
        raise ValueError(f"Header 读取长度异常: {len(hdr)} != {LEN_HEADER}")
    hi = parse_header_bytes(hdr)
    return HeaderAnalysis(
        slot=slot,
        mtd_dev=mtd_dev,
        mtd_offset=mtd_offset,
        phy_addr=phy_base + mtd_offset,
        block_index=mtd_offset // EB_SIZE,
        sha256=hi.file_sha256,
        crc32=f"{hi.file_crc32:08x}",
        board_magic=hi.board_magic,
        soft_version=hi.soft_version,
        build_date=hi.build_date,
        kernel_offset=hi.kernel_offset,
        kernel_len=hi.kernel_len,
        kernel_crc32=f"{hi.kernel_crc32:08x}",
        rootfs_offset=hi.rootfs_offset,
        rootfs_len=hi.rootfs_len,
        rootfs_crc32=f"{hi.rootfs_crc32:08x}",
        uboot_prefix_crc32=f"{hi.uboot_prefix_crc32:08x}",
        inner_crc32_stored=f"{hi.inner_crc32_stored:08x}",
        inner_crc32_calc=f"{hi.inner_crc32_calc:08x}",
        inner_crc_ok=(hi.inner_crc32_stored == hi.inner_crc32_calc),
        outer_crc32_stored=f"{hi.outer_crc32_stored:08x}",
        outer_crc32_calc=f"{hi.outer_crc32_calc:08x}",
        outer_crc_ok=(hi.outer_crc32_stored == hi.outer_crc32_calc),
        version_serial=hi.version_serial,
        raw_first_512_hex=hdr[:512].hex(),
    )


def resolve_header_offsets(vs: dict[str, int]) -> tuple[int, int, str]:
    """Resolve explicit, aligned A/B addresses; no guessed 6B3 or mirrored slot."""
    def slot_at(addr: int) -> str:
        if STOCK_A_PHY_BASE <= addr < STOCK_B_PHY_BASE:
            return "A"
        if STOCK_B_PHY_BASE <= addr < STOCK_B_PHY_BASE + STOCK_SLOT_SIZE:
            return "B"
        raise ValueError(f"Header 地址越界: 0x{addr:x}")

    offsets = {}
    for key in ("curverheaderaddr", "backverheaderaddr"):
        addr = vs.get(key)
        if addr is None:
            raise ValueError(f"versionstates 缺少 {key}；停止读取 Header，禁止默认 6B3 地址")
        slot = slot_at(addr)
        base = STOCK_A_PHY_BASE if slot == "A" else STOCK_B_PHY_BASE
        off = addr - base
        if off % EB_SIZE or not LEN_PREFIX <= off <= STOCK_SLOT_SIZE - LEN_HEADER:
            raise ValueError(f"{key} 未对齐或超出 Header 范围: 0x{addr:x}")
        if slot in offsets:
            raise ValueError("versionstates 的当前/备用 Header 指向同一槽")
        offsets[slot] = off

    active_slot = slot_at(vs["curverheaderaddr"])
    for key in ("curverBootStartPhyAddr", "currentverphyaddr"):
        addr = vs.get(key)
        if addr is None:
            continue
        allowed = ((STOCK_A_PHY_BASE,) if key == "curverBootStartPhyAddr" else
                   (STOCK_A_PHY_BASE, STOCK_A_PHY_BASE + LEN_PREFIX))
        b_allowed = ((STOCK_B_PHY_BASE,) if key == "curverBootStartPhyAddr" else
                     (STOCK_B_PHY_BASE, STOCK_B_PHY_BASE + LEN_PREFIX))
        indicated = "A" if addr in allowed else ("B" if addr in b_allowed else "unknown")
        if indicated != active_slot:
            raise ValueError(f"{key} 与当前 Header 槽位冲突: 0x{addr:x}")
    back_phy = vs.get("backverphyaddr")
    if back_phy is not None:
        backup_base = STOCK_B_PHY_BASE if active_slot == "A" else STOCK_A_PHY_BASE
        if back_phy not in (backup_base, backup_base + LEN_PREFIX):
            raise ValueError(f"backverphyaddr 与备用 Header 槽位冲突: 0x{back_phy:x}")
    return offsets["A"], offsets["B"], active_slot


def build_report_markdown(profile: dict) -> str:
    """Render a clean, shareable Markdown summary report from collected profile data."""
    sys_i = profile.get("system", {})
    vs_i = profile.get("versionstates_parsed", {})
    pfx = profile.get("prefix", {})
    hdr_a = profile.get("header_a")
    hdr_b = profile.get("header_b")
    kh = profile.get("kernel_head", {})
    compat = profile.get("compatibility_vs_6b3", {})
    layout = profile.get("stock_layout") or {}
    total = sys_i.get("tmp_total_mib")
    free = sys_i.get("tmp_free_mib")
    space_text = f"{free} MiB" if free is not None else "未知（非 0 MiB）"
    total_text = f"{total} MiB" if total is not None else "未知"


    lines = [
        "# ZTE SR7410 (BE7200 Pro+) 原厂系统版本采集报告",
        "",
        f"- 采集时间：`{profile.get('collected_at', '')}`",
        f"- 工具版本：`{profile.get('collector_version', '1.0')}`",
        f"- 原厂软件版本：`{sys_i.get('soft_version') or '(未知)'}`",
        f"- 原厂硬件版本：`{sys_i.get('hard_version') or '(未知)'}`",
        f"- Boot 版本号：`{sys_i.get('boot_version') or '(未知)'}`",
        f"- 当前运行槽位：`{profile.get('active_slot', 'unknown')}`",
        f"- 内核信息：`{sys_i.get('uname', '')}`",
        f"- `/tmp` 可用空间：`{space_text}`（总计 `{total_text}`；来源 `{sys_i.get('tmp_space_source', 'legacy')}`）",
        f"- 原厂布局识别：`{profile.get('recognized_profile_id') or '未验证'}`（采集识别不等于可刷写）",
        f"- Header：`{hex(layout['off_header']) if layout else '未绑定'}`；Overlay：`{hex(layout['off_overlay']) if layout else '未绑定'}`",
        "- 上传容量门禁：按实际文件字节 + 4 MiB 余量检查；仅使用 /tmp、/var、/DPITMP 的实测可用空间。",
    ]
    if profile.get("note"):
        lines.append(f"- 测试者备注：{profile['note']}")

    lines.extend([
        "",
        "## 与当前 V1.0.0.6B3.8000 刷机方案的差异对比",
        "",
        f"- Header 偏移是否一致：`{'一致 (0x03be0000)' if compat.get('header_offset_matches_6b3') else '不一致！当前为 ' + compat.get('a_header_offset', '?')}`",
        f"- U-Boot 前缀 CRC32 是否一致：`{'一致 (c605f32e)' if compat.get('prefix_crc_matches_6b3') else '不一致！当前为 ' + str(pfx.get('a_crc32', '?'))}`",
        f"- `/tmp` 是否满足 80MiB 整包上传：`{'满足' if compat.get('tmp_ge_80mib') else '不足或未知；按分件实际字节选择已验证 RAM 暂存区，禁止直接流式刷 NAND'}`",
        f"- 内核加密魔数是否一致：`{'一致 (33333333...dddddddd)' if kh.get('magic_matches_zte') else '不一致！实测前16字节=' + kh.get('first_16_hex', '?')}`",
        "",
        "## 双系统状态（versionstates）",
        "",
        "```text",
        (profile.get("raw_texts", {}).get("versionstates") or "(无)").strip(),
        "```",
        "",
        "## A / B 槽 U-Boot 前缀校验（前 0x180000 / 1.5 MiB）",
        "",
        f"- A 槽 CRC32：`{pfx.get('a_crc32', '—')}` | SHA256：`{pfx.get('a_sha256', '—')}`",
        f"- B 槽 CRC32：`{pfx.get('b_crc32', '—')}` | SHA256：`{pfx.get('b_sha256', '—')}`",
        f"- A / B 逐字节对比：`{'完全一致' if pfx.get('ab_identical') else '存在差异'}`",
        "",
        "| 偏移 | 128KiB 块 CRC32 (A 槽) | 128KiB 块 CRC32 (B 槽) | 备注 |",
        "| :--- | :--- | :--- | :--- |",
    ])
    a_chunks = pfx.get("a_chunks", [])
    b_chunks = pfx.get("b_chunks", [])
    for idx, ac in enumerate(a_chunks):
        bc_crc = b_chunks[idx]["crc32"] if idx < len(b_chunks) else "—"
        note = "全 0xFF 空块" if ac.get("all_ff") else ("A/B 差异" if ac["crc32"] != bc_crc else "代码/数据")
        lines.append(f"| `{ac['offset']}` | `{ac['crc32']}` | `{bc_crc}` | {note} |")

    lines.extend(["", "## A / B 槽校验头（Header）解析", ""])
    for label, h in (("A 槽 (mtd6)", hdr_a), ("B 槽 (mtd7)", hdr_b)):
        if not h:
            lines.append(f"- **{label}**：未采集到有效校验头")
            continue
        lines.extend([
            f"### {label} @ `mtd+0x{h['mtd_offset']:07x}`（物理 `0x{h['phy_addr']:08x}`，块 `{h['block_index']}`）",
            f"- `board_magic`：`{h['board_magic']}` | `soft_version`：`{h['soft_version']}` | `build_date`：`{h['build_date']}`",
            f"- `kernel`：offset=`0x{h['kernel_offset']:08x}`, len=`0x{h['kernel_len']:x}` ({h['kernel_len']:,} B), crc32=`{h['kernel_crc32']}`",
            f"- `rootfs`：offset=`0x{h['rootfs_offset']:08x}`, len=`0x{h['rootfs_len']:x}` ({h['rootfs_len']:,} B), crc32=`{h['rootfs_crc32']}`",
            f"- `uboot_prefix_crc32 (@0x98)`：`{h['uboot_prefix_crc32']}`",
            f"- `inner_crc32 (@0xa4)`：stored=`{h['inner_crc32_stored']}` calc=`{h['inner_crc32_calc']}` ({'PASS' if h['inner_crc_ok'] else 'FAIL'})",
            f"- `outer_crc32 (@0x1fc)`：stored=`{h['outer_crc32_stored']}` calc=`{h['outer_crc32_calc']}` ({'PASS' if h['outer_crc_ok'] else 'FAIL'})",
            f"- `version_serial (@0x1f4)`：`{h['version_serial']}` | Header SHA256：`{h['sha256']}`",
            "",
        ])

    lines.extend([
        "## MTD 分区表（/proc/mtd）",
        "",
        "```text",
        (profile.get("raw_texts", {}).get("proc_mtd") or "(无)").strip(),
        "```",
        "",
        "## 内存与挂载点",
        "",
        "```text",
        (profile.get("raw_texts", {}).get("mem_and_df") or "(无)").strip(),
        "```",
        "",
        "## 内核启动参数（/proc/cmdline）",
        "",
        "```text",
        (profile.get("raw_texts", {}).get("cmdline") or "(无)").strip(),
        "```",
        "",
        "## 隐私声明",
        "",
        "本采集包为 100% 只读采集，不包含 `tags`、`wifi`、`usercfg`、`defcfg` 等包含 SN/MAC/射频校准/宽带或 Wi-Fi 密码的分区。",
        "",
    ])
    return "\n".join(lines)


def _sanitize_filename(s: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "_", s.strip())
    return cleaned.strip("_") or "unknown"


def collect_stock_profile(
    ssh_client,
    out_dir: Path,
    opts: Optional[CollectOptions] = None,
    progress_cb: Optional[CollectProgressCb] = None,
) -> CollectResult:
    """
    Execute read-only collection over an active SR7410SSHClient connection and
    export a self-contained .zip archive into out_dir.
    """
    opts = opts or CollectOptions()
    if not ssh_client or not ssh_client.is_connected:
        return CollectResult(success=False, error="SSH 未连接")

    def _prog(frac: float, msg: str) -> None:
        if progress_cb:
            progress_cb(frac, msg)

    try:
        _prog(0.05, "正在读取系统版本、/proc/mtd、versionstates 与内存/挂载信息...")
        ssh_client.log("INFO", "开始只读采集原厂系统版本信息（不写 NAND / 原生 dump 辅助程序仅暂存 RAM）...")

        rc, out, _ = ssh_client.exec_cmd(
            "PATH=/sbin:/usr/sbin:/bin:/usr/bin:$PATH; "
            "echo '===UNAME==='; uname -a 2>/dev/null; "
            "echo '===ARCH==='; uname -m 2>/dev/null; "
            "echo '===UID==='; id -u 2>/dev/null; "
            "echo '===CMDLINE==='; cat /proc/cmdline 2>/dev/null; "
            "echo '===MTD==='; cat /proc/mtd 2>/dev/null; "
            "echo '===SOFTVER==='; cat /proc/zte/verinfo/softVersion 2>/dev/null; "
            "echo '===HARDVER==='; cat /proc/zte/verinfo/hardVersion 2>/dev/null; "
            "echo '===BOOTVER==='; cat /proc/zte/verinfo/bootVersion /proc/zte/verinfo/ubootVersion 2>/dev/null | head -n 1; "
            "echo '===VERSTATES==='; cat /proc/zte/verinfo/versionstates 2>/dev/null; "
            "echo '===ETCVER==='; cat /etc/ver_num_des /etc/version /etc/openwrt_release 2>/dev/null; "
            "echo '===MEMDF==='; free -m 2>/dev/null; echo '---df---'; df -h 2>/dev/null; echo '---mount---'; mount 2>/dev/null; "
            "echo '===DFTMPK==='; df -k /tmp 2>/dev/null | tail -n 1; "
            "echo '===TOOLS==='; for t in dd sha256sum md5sum hexdump gzip mtd flash_erase nandwrite fw_flashing boot_flashing upgradetest; do "
            "p=$(command -v $t 2>/dev/null); [ -n \"$p\" ] && echo \"$t=$p\" || echo \"$t=MISSING\"; done; "
            "echo '===FDTCHK==='; [ -r /sys/firmware/fdt ] && wc -c < /sys/firmware/fdt || echo 0",
            timeout=25,
        )

        sections: dict[str, str] = {}
        cur = ""
        for line in out.splitlines():
            m = re.match(r"^===([A-Z0-9_]+)===$", line.strip())
            if m:
                cur = m.group(1)
                sections[cur] = ""
            elif cur:
                sections[cur] += line + "\n"

        proc_mtd_txt = sections.get("MTD", "").strip()
        mtd_parts = parse_proc_mtd(proc_mtd_txt)
        vs_txt = sections.get("VERSTATES", "").strip()
        vs_parsed = parse_versionstates(vs_txt)
        soft_ver = sections.get("SOFTVER", "").strip()
        hard_ver = sections.get("HARDVER", "").strip()
        boot_ver = sections.get("BOOTVER", "").strip()
        uname_txt = sections.get("UNAME", "").strip()
        arch_txt = sections.get("ARCH", "").strip()
        cmdline_txt = sections.get("CMDLINE", "").strip()
        memdf_txt = sections.get("MEMDF", "").strip()
        etcver_txt = sections.get("ETCVER", "").strip()

        mount_sizes = tmpfs_mount_sizes(memdf_txt)
        tmp_total_bytes, tmp_free_bytes = parse_df_k(sections.get("DFTMPK", ""), "/tmp")
        tmp_space_source = "df-k" if tmp_total_bytes is not None else "mount-size/free-unknown"
        if tmp_total_bytes is None:
            tmp_total_bytes = mount_sizes.get("/tmp")
        tmp_total_mib = tmp_total_bytes // (1024**2) if tmp_total_bytes is not None else None
        tmp_free_mib = tmp_free_bytes // (1024**2) if tmp_free_bytes is not None else None

        tools_map: dict[str, str] = {}
        for line in sections.get("TOOLS", "").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                tools_map[k.strip()] = v.strip()

        fdt_size = 0
        try:
            fdt_size = int(sections.get("FDTCHK", "0").strip().splitlines()[0])
        except Exception:
            fdt_size = 0

        # Locate kernel1 / kernel2 / bootloader devices from /proc/mtd
        mtd_by_name = {p["name"]: p for p in mtd_parts}
        for name, dev in (("kernel1", "/dev/mtd6"), ("kernel2", "/dev/mtd7")):
            if sum(p["name"] == name for p in mtd_parts) != 1 or sum(p["dev"] == dev for p in mtd_parts) != 1:
                raise ValueError(f"{name} 分区名或设备重复/缺失；停止 MTD 采集")
            part = mtd_by_name.get(name, {})
            if (part.get("dev"), part.get("size"), part.get("erasesize")) != (dev, STOCK_SLOT_SIZE, EB_SIZE):
                raise ValueError(f"{name} 分区名/设备/容量/擦除块异常；停止 MTD 采集")
        dev_a = mtd_by_name["kernel1"]["dev"]
        dev_b = mtd_by_name["kernel2"]["dev"]
        bootloader = mtd_by_name.get("bootloader", {})
        dev_bl = bootloader.get("dev", "") if bootloader.get("size") == 0x100000 and bootloader.get("erasesize") == EB_SIZE else ""

        a_hdr_off, b_hdr_off, active_slot = resolve_header_offsets(vs_parsed)
        ssh_client.log(
            "INFO",
            f"识别版本={soft_ver or '(未知)'} | 运行槽位={active_slot} | "
            f"A头偏移=0x{a_hdr_off:07x} (块{a_hdr_off // EB_SIZE}) | "
            f"B头偏移=0x{b_hdr_off:07x} (块{b_hdr_off // EB_SIZE})",
        )

        with tempfile.TemporaryDirectory(prefix="sr7410_collect_") as td:
            work = Path(td)
            files_in_zip: list[tuple[Path, str]] = []

            # 1. Read A & B prefixes (1.5 MiB each)
            _prog(0.18, f"正在流式只读拉取 A 槽前缀 ({dev_a}, 1.5 MiB)...")
            a_pfx_path = work / "mtd_a_prefix.bin"
            _, a_pfx_sha, a_pfx_crc = ssh_client.download_dd_stream(
                dev_a, a_pfx_path, bs=EB_SIZE, count=LEN_PREFIX // EB_SIZE, skip=0
            )
            a_pfx_bytes = a_pfx_path.read_bytes()
            if len(a_pfx_bytes) != LEN_PREFIX:
                raise ValueError("A 槽前缀读取长度不完整")
            a_pfx_sha = hashlib.sha256(a_pfx_bytes).hexdigest()
            a_pfx_crc = zlib.crc32(a_pfx_bytes) & 0xFFFFFFFF
            a_chunks = compute_chunk_crc32s(a_pfx_bytes, EB_SIZE)
            ssh_client.log("PASS", f"A 槽前缀读取完成: CRC32={a_pfx_crc:08x}, SHA256={a_pfx_sha[:16]}...")

            _prog(0.42, f"正在流式只读拉取 B 槽前缀 ({dev_b}, 1.5 MiB)...")
            b_pfx_path = work / "mtd_b_prefix.bin"
            _, b_pfx_sha, b_pfx_crc = ssh_client.download_dd_stream(
                dev_b, b_pfx_path, bs=EB_SIZE, count=LEN_PREFIX // EB_SIZE, skip=0
            )
            b_pfx_bytes = b_pfx_path.read_bytes()
            if len(b_pfx_bytes) != LEN_PREFIX:
                raise ValueError("B 槽前缀读取长度不完整")
            b_pfx_sha = hashlib.sha256(b_pfx_bytes).hexdigest()
            b_pfx_crc = zlib.crc32(b_pfx_bytes) & 0xFFFFFFFF
            b_chunks = compute_chunk_crc32s(b_pfx_bytes, EB_SIZE)
            ab_identical = (a_pfx_bytes == b_pfx_bytes)
            ssh_client.log(
                "PASS",
                f"B 槽前缀读取完成: CRC32={b_pfx_crc:08x}, A/B 一致={'是' if ab_identical else '否'}",
            )

            if opts.include_prefixes:
                files_in_zip.append((a_pfx_path, f"prefixes/slotA_prefix_0x180000_{a_pfx_crc:08x}.bin"))
                if not ab_identical:
                    files_in_zip.append((b_pfx_path, f"prefixes/slotB_prefix_0x180000_{b_pfx_crc:08x}.bin"))

            # 2. Read A & B slot headers (128 KiB each)
            _prog(0.60, f"正在提取 A 槽校验头 ({dev_a} +0x{a_hdr_off:07x})...")
            a_hdr_path = work / "slotA_header.bin"
            ssh_client.download_dd_stream(dev_a, a_hdr_path, bs=EB_SIZE, count=1, skip=a_hdr_off // EB_SIZE)
            a_hdr_analysis = analyze_header_bytes(
                a_hdr_path.read_bytes(), "A", dev_a, a_hdr_off, STOCK_A_PHY_BASE
            )
            files_in_zip.append((a_hdr_path, f"headers/slotA_header_off_0x{a_hdr_off:08x}.bin"))
            ssh_client.log(
                "PASS",
                f"A 槽校验头解析: board={a_hdr_analysis.board_magic!r}, k_off=0x{a_hdr_analysis.kernel_offset:x}, "
                f"r_off=0x{a_hdr_analysis.rootfs_offset:x}, r_len=0x{a_hdr_analysis.rootfs_len:x}, "
                f"inner={'OK' if a_hdr_analysis.inner_crc_ok else 'FAIL'}, outer={'OK' if a_hdr_analysis.outer_crc_ok else 'FAIL'}",
            )

            _prog(0.70, f"正在提取 B 槽校验头 ({dev_b} +0x{b_hdr_off:07x})...")
            b_hdr_path = work / "slotB_header.bin"
            ssh_client.download_dd_stream(dev_b, b_hdr_path, bs=EB_SIZE, count=1, skip=b_hdr_off // EB_SIZE)
            b_hdr_analysis = analyze_header_bytes(
                b_hdr_path.read_bytes(), "B", dev_b, b_hdr_off, STOCK_B_PHY_BASE
            )
            files_in_zip.append((b_hdr_path, f"headers/slotB_header_off_0x{b_hdr_off:08x}.bin"))

            # 3. Kernel head sample (128 KiB from mtd6 +0x180000)
            kernel_head_info: dict = {"collected": False}
            if opts.include_kernel_head:
                _prog(0.78, f"正在提取原厂内核头部样本 ({dev_a} +0x{LEN_PREFIX:07x}, 128 KiB)...")
                kh_path = work / "slotA_kernel_head_128k.bin"
                _, kh_sha, kh_crc = ssh_client.download_dd_stream(
                    dev_a, kh_path, bs=EB_SIZE, count=1, skip=LEN_PREFIX // EB_SIZE
                )
                kh_bytes = kh_path.read_bytes()
                if len(kh_bytes) != EB_SIZE:
                    raise ValueError("Kernel 头部样本读取不完整")
                magic_ok = (kh_bytes[:16] == KERNEL_MAGIC)
                kernel_head_info = {
                    "collected": True,
                    "mtd_dev": dev_a,
                    "mtd_offset": f"0x{LEN_PREFIX:07x}",
                    "sha256": kh_sha,
                    "crc32": f"{kh_crc:08x}",
                    "first_16_hex": kh_bytes[:16].hex(),
                    "first_64_hex": kh_bytes[:64].hex(),
                    "magic_matches_zte": magic_ok,
                }
                files_in_zip.append((kh_path, "samples/slotA_kernel_head_128k.bin"))
                ssh_client.log(
                    "PASS" if magic_ok else "WARN",
                    f"内核头样本读取完成: 前16字节={kh_bytes[:16].hex()} ({'匹配 ZTE 加密头' if magic_ok else '非已知魔数'})",
                )

            # 4. Optional live FDT (/sys/firmware/fdt)
            fdt_info: dict = {"collected": False, "available_bytes": fdt_size}
            if opts.include_fdt and fdt_size > 0:
                _prog(0.84, "正在提取原厂设备树 /sys/firmware/fdt ...")
                try:
                    fdt_path = work / "live_fdt.dtb"
                    fsz, fsha, fcrc = ssh_client.download_dd_stream(
                        "/sys/firmware/fdt", fdt_path, bs=4096, count=None, skip=0
                    )
                    fdt_info = {"collected": True, "bytes": fsz, "sha256": fsha, "crc32": f"{fcrc:08x}"}
                    files_in_zip.append((fdt_path, "dtb/live_fdt.dtb"))
                    ssh_client.log("PASS", f"设备树 FDT 提取完成 ({fsz:,} B)")
                except Exception as e:
                    fdt_info["error"] = str(e)
                    ssh_client.log("WARN", f"提取 /sys/firmware/fdt 跳过: {e}")

            # 5. Optional bootloader (mtd0/mtd1, 1 MiB, read-only, no personal data)
            bl_info: dict = {"collected": False, "device": dev_bl}
            if opts.include_bootloader and dev_bl:
                _prog(0.90, f"正在提取 Bootloader 镜像 ({dev_bl})...")
                try:
                    bl_path = work / "bootloader.bin"
                    bsz, bsha, bcrc = ssh_client.download_dd_stream(dev_bl, bl_path, bs=EB_SIZE, count=None, skip=0)
                    bl_info = {
                        "collected": True,
                        "device": dev_bl,
                        "bytes": bsz,
                        "sha256": bsha,
                        "crc32": f"{bcrc:08x}",
                    }
                    files_in_zip.append((bl_path, "bootloader/bootloader.bin"))
                    ssh_client.log("PASS", f"Bootloader 提取完成 ({bsz:,} B, CRC32={bcrc:08x})")
                except Exception as e:
                    bl_info["error"] = str(e)
                    ssh_client.log("WARN", f"提取 Bootloader 跳过: {e}")

            layout_a = identify_stock_layout(a_pfx_crc, a_hdr_off, a_hdr_analysis.soft_version)
            layout_b = identify_stock_layout(b_pfx_crc, b_hdr_off, b_hdr_analysis.soft_version)
            layout_ok = bool(layout_a and layout_b and layout_a.id == layout_b.id
                             and soft_ver == layout_a.label
                             and header_matches_layout(a_hdr_analysis, layout_a)
                             and header_matches_layout(b_hdr_analysis, layout_b))
            layout = layout_a if layout_ok else None
            # Assemble structured profile.json and REPORT.md
            _prog(0.95, "正在生成结构化分析报告并打包 ZIP...")
            ts_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            ts_file = datetime.now().strftime("%Y%m%d_%H%M%S")

            profile = {
                "collector_version": "1.1",
                "recognized_profile_id": layout.id if layout else "",
                "stock_layout": dataclasses.asdict(layout) if layout else None,
                "stock_layout_verified": layout_ok,
                "write_support": "NOT RUN: collection is not write authorization",
                "collected_at": ts_iso,
                "note": opts.note.strip(),
                "active_slot": active_slot,
                "system": {
                    "soft_version": soft_ver,
                    "hard_version": hard_ver,
                    "boot_version": boot_ver,
                    "uname": uname_txt,
                    "arch": arch_txt,
                    "tmp_total_mib": tmp_total_mib,
                    "tmp_free_mib": tmp_free_mib,
                    "tmp_free_bytes": tmp_free_bytes,
                    "tmp_space_source": tmp_space_source,
                    "tmpfs_mount_sizes": mount_sizes,
                    "tools": tools_map,
                },
                "mtd_partitions": mtd_parts,
                "versionstates_parsed": {k: f"0x{v:08x}" for k, v in vs_parsed.items()},
                "prefix": {
                    "length": LEN_PREFIX,
                    "a_dev": dev_a,
                    "b_dev": dev_b,
                    "a_crc32": f"{a_pfx_crc:08x}",
                    "a_sha256": a_pfx_sha,
                    "b_crc32": f"{b_pfx_crc:08x}",
                    "b_sha256": b_pfx_sha,
                    "ab_identical": ab_identical,
                    "a_chunks": a_chunks,
                    "b_chunks": b_chunks,
                },
                "header_a": dataclasses.asdict(a_hdr_analysis),
                "header_b": dataclasses.asdict(b_hdr_analysis),
                "kernel_head": kernel_head_info,
                "fdt": fdt_info,
                "bootloader": bl_info,
                "compatibility_vs_6b3": {
                    "header_offset_matches_6b3": (a_hdr_off == OFF_HEADER and b_hdr_off == OFF_HEADER),
                    "a_header_offset": f"0x{a_hdr_off:07x}",
                    "b_header_offset": f"0x{b_hdr_off:07x}",
                    "prefix_crc_matches_6b3": (a_pfx_crc == EXPECTED_PREFIX_CRC32),
                    "tmp_ge_80mib": (tmp_free_mib is not None and tmp_free_mib >= 80),
                },
                "raw_texts": {
                    "proc_mtd": proc_mtd_txt,
                    "versionstates": vs_txt,
                    "cmdline": cmdline_txt,
                    "mem_and_df": memdf_txt,
                    "etc_version": etcver_txt,
                },
            }

            report_md = build_report_markdown(profile)
            profile_path = work / "profile.json"
            report_path = work / "REPORT.md"
            profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
            report_path.write_text(report_md, encoding="utf-8")
            files_in_zip.insert(0, (report_path, "REPORT.md"))
            files_in_zip.insert(1, (profile_path, "profile.json"))

            out_dir.mkdir(parents=True, exist_ok=True)
            ver_tag = _sanitize_filename(soft_ver or a_hdr_analysis.soft_version or "stock")
            zip_name = f"SR7410_StockCollect_{ver_tag}_{ts_file}.zip"
            zip_path = out_dir / zip_name

            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for src, arcname in files_in_zip:
                    zf.write(src, arcname=arcname)

        _prog(1.0, f"采集完成！已导出：{zip_path.name}")
        ssh_client.log("PASS", f"原厂版本采集包已生成: {zip_path} ({zip_path.stat().st_size:,} B)")
        return CollectResult(success=True, zip_path=zip_path, profile=profile, report_md=report_md)
    except Exception as e:
        ssh_client.log("ERROR", f"原厂信息采集失败: {e}")
        return CollectResult(success=False, error=str(e))
