"""
SR7410 Multi-Profile Firmware Discovery, Slicing & Mathematical Integrity Engine.

Supports:
  - Stock Profile 6B3 (V1.0.0.6B3.8000): prefix=c605f32e, kernel=0x520000, rootfs=+0x6a0000(0x3540000), hdr=+0x3be0000
  - Stock Profile 7B4 (V1.0.0.7B4.8000): prefix=a8c44231, kernel=0x560000, rootfs=+0x6e0000(0x3840000), hdr=+0x3f20000
  - Stock Profile 8B4 (V1.0.0.8B4.8000): prefix=955e3c9c, kernel=0x560000, rootfs=+0x6e0000(0x3940000), hdr=+0x4020000

Performs full cryptographic & CRC32 cross-verification before a single byte is uploaded.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import struct
import zlib
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

EB_SIZE = 0x20000               # 128 KiB SPI-NAND erase block
MTD_SLOT_SIZE = 0x05000000      # 80 MiB (mtd7 kernel2)
OFF_PREFIX = 0x00000000
LEN_PREFIX = 0x00180000         # 1.5 MiB U-Boot B prefix
OFF_KERNEL = 0x00180000
LEN_HEADER = 0x00020000         # 128 KiB (1 block)

# Backward-compatible 6B3 default constants
LEN_KERNEL = 0x00520000
OFF_ROOTFS = 0x006A0000
LEN_ROOTFS_MAX = 0x03540000
OFF_HEADER = 0x03BE0000
OFF_OVERLAY = 0x03C00000
LEN_OVERLAY = 0x01400000
EXPECTED_PREFIX_CRC32 = 0xC605F32E


@dataclasses.dataclass(frozen=True)
class SlotProfile:
    id: str
    label: str
    expected_prefix_crc32: int
    off_kernel: int
    len_kernel: int
    off_rootfs: int
    len_rootfs_max: int
    hdr_rootfs_off: int
    off_header: int
    off_overlay: int
    len_overlay: int
    a_hdr_phy: int
    b_hdr_phy: int


STOCK_PROFILES: dict[str, SlotProfile] = {
    "6B3": SlotProfile(
        id="6B3",
        label="V1.0.0.6B3.8000",
        expected_prefix_crc32=0xC605F32E,
        off_kernel=0x00180000,
        len_kernel=0x00520000,
        off_rootfs=0x006A0000,
        len_rootfs_max=0x03540000,
        hdr_rootfs_off=0x006A0314,
        off_header=0x03BE0000,
        off_overlay=0x03C00000,
        len_overlay=0x01400000,
        a_hdr_phy=0x043E0000,
        b_hdr_phy=0x093E0000,
    ),
    "7B4": SlotProfile(
        id="7B4",
        label="V1.0.0.7B4.8000",
        expected_prefix_crc32=0xA8C44231,
        off_kernel=0x00180000,
        len_kernel=0x00560000,
        off_rootfs=0x006E0000,
        len_rootfs_max=0x03840000,
        hdr_rootfs_off=0x006E0314,
        off_header=0x03F20000,
        off_overlay=0x03F40000,
        len_overlay=0x010C0000,
        a_hdr_phy=0x04720000,
        b_hdr_phy=0x09720000,
    ),
    "8B4": SlotProfile(
        id="8B4", label="V1.0.0.8B4.8000",
        expected_prefix_crc32=0x955E3C9C,
        off_kernel=0x00180000, len_kernel=0x00560000,
        off_rootfs=0x006E0000, len_rootfs_max=0x03940000,
        hdr_rootfs_off=0x006E0314,
        off_header=0x04020000, off_overlay=0x04040000,
        len_overlay=0x00FC0000,
        a_hdr_phy=0x04820000, b_hdr_phy=0x09820000,
    ),
}

# A profile must partition the entire slot without holes, overlap or partial erases.
for _p in STOCK_PROFILES.values():
    if not (
        _p.off_kernel == LEN_PREFIX
        and _p.off_kernel + _p.len_kernel == _p.off_rootfs
        and _p.off_rootfs + _p.len_rootfs_max == _p.off_header
        and _p.off_header + LEN_HEADER == _p.off_overlay
        and _p.off_overlay + _p.len_overlay == MTD_SLOT_SIZE
        and _p.a_hdr_phy == 0x00800000 + _p.off_header
        and _p.b_hdr_phy == 0x05800000 + _p.off_header
        and all(v % EB_SIZE == 0 for v in (
            _p.off_kernel, _p.len_kernel, _p.off_rootfs, _p.len_rootfs_max,
            _p.off_header, _p.off_overlay, _p.len_overlay))
    ):
        raise ValueError(f"Invalid slot geometry: {_p.id}")

KNOWN_PREFIX_SHA256 = {
    "78a726c652d244f720059a6ce1957c80a0b61c17ea57e743e0bfe9e1a3496ff6": "原厂 V1.0.0.8B4.8000 U-Boot 前缀",
    "27a2d02a2881b422a8873899c0afe1ae9e57190ef85cf02567a6e9e762d4d272": "8B4 不死 Web U-Boot 前缀",
    "159fcc3e7392df4b85e19d006270fc1020613187a9484db163b023e5efc55583": "8B4 早期候选 Web U-Boot 前缀",
    "a6292edd018c8fb21cd70b13c6376caa2870ccb82257ce9e1e7e42c847c5c133": "原厂 V1.0.0.6B3.8000 U-Boot 前缀",
    "103359735caa8fb63e5c3bf74d6de402116c9baf70685fdb836a7467d47d6e69": "6B3 增强版 U-Boot 前缀 (支持 DHCP/TFTP 救援)",
    "6bafecb0c7750dc2f2a6f37c9019ce8a91bcbb305fb37addae000b67c1fb0bf4": "6B3 不死 Web U-Boot 前缀",
    "078d622e4e24391e6358bf85e2957cbe74842b16e13a029b0e2f6df317f8fd9e": "原厂 V1.0.0.7B4.8000 U-Boot 前缀",
    "eea45ee4542bedc5f65d127bcf0783d9cbdd607b55f2bc8480228df15422abf5": "7B4 不死 Web U-Boot 前缀",
}

KERNEL_MAGIC = bytes.fromhex("33333333cccccccc88888888dddddddd")
ZTE_KERNEL_AES_KEY = b"SR741082bcba1b49"
SQUASHFS_MAGIC = b"hsqs"
BOARD_MAGIC = b"ZXSLC SR7410"


def _verify_encrypted_fit_hashes(enc_payload: bytes) -> list[str]:
    """Decrypt ZTE AES-128-ECB FIT payload and verify internal kernel-1/fdt-1 SHA256 hashes."""
    errs: list[str] = []
    if len(enc_payload) < 64 or (len(enc_payload) % 16) != 0:
        return [f"加密 FIT 载荷长度非法 ({len(enc_payload)} 字节，非 16 字节对齐)"]
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        return ["缺少 cryptography 依赖，无法完成加密 FIT 校验"]
    dec = Cipher(algorithms.AES(ZTE_KERNEL_AES_KEY), modes.ECB()).decryptor()
    fit = dec.update(enc_payload) + dec.finalize()
    magic, tot, off_struct, off_str, _, _, _, _, size_str, size_struct = struct.unpack_from(">10I", fit, 0)
    end = off_struct + size_struct
    if (magic != 0xD00DFEED or not 40 <= tot <= len(fit)
            or off_struct < 40 or off_str < 40 or end > tot
            or off_str + size_str > tot or off_struct % 4):
        return ["内核载荷 AES 解密后不是合法 FIT 镜像"]
    strs = fit[off_str:off_str + size_str]
    o = off_struct
    stack: list[str] = []
    props: dict[str, bytes] = {}
    ended = False
    while o + 4 <= end:
        tok = struct.unpack_from(">I", fit, o)[0]
        o += 4
        if tok == 1:
            e = fit.find(b"\x00", o, end)
            if e < 0:
                return ["FIT 节点名未终止"]
            stack.append(fit[o:e].decode("ascii", errors="replace"))
            o = (e + 4) & ~3
        elif tok == 2:
            if not stack:
                return ["FIT 节点栈下溢"]
            stack.pop()
        elif tok == 3:
            if not stack or o + 8 > end:
                return ["FIT 属性头越界"]
            ln, no = struct.unpack_from(">II", fit, o)
            o += 8
            ne = strs.find(b"\x00", no) if no < len(strs) else -1
            if ne < 0 or o + ln > end:
                return ["FIT 属性名或数据越界"]
            pname = strs[no:ne].decode("ascii", errors="replace")
            key = "/".join(stack) + ":" + pname
            if key in props:
                return ["FIT 存在重复属性"]
            props[key] = fit[o:o + ln]
            o = (o + ln + 3) & ~3
        elif tok == 4:
            continue
        elif tok == 9:
            if stack:
                return ["FIT 节点未闭合"]
            ended = True
            break
        else:
            return ["FIT token 非法"]
        if o > end:
            return ["FIT 结构对齐越界"]
    if not ended:
        return ["FIT 缺少结束标记"]
    for img_node in ("/images/kernel-1", "/images/fdt-1"):
        data = props.get(f"{img_node}:data")
        algo = props.get(f"{img_node}/hash-1:algo", b"").rstrip(b"\x00")
        stored = props.get(f"{img_node}/hash-1:value")
        if data is None or algo != b"sha256" or stored is None or len(stored) != 32:
            errs.append(f"FIT 内部 {img_node} 缺少有效的 SHA256 数据/校验节点")
            continue
        calc = hashlib.sha256(data).digest()
        if calc != stored:
            errs.append(f"FIT 内部 {img_node}/hash-1 SHA256 不匹配 (calc={calc.hex()[:12]} stored={stored.hex()[:12]})")
    return errs


def find_profile_by_prefix_crc(crc: int) -> Optional[SlotProfile]:
    for prof in STOCK_PROFILES.values():
        if prof.expected_prefix_crc32 == (crc & 0xFFFFFFFF):
            return prof
    return None


@dataclasses.dataclass
class HeaderInfo:
    soft_version: str
    board_magic: str
    build_date: str
    uboot_prefix_crc32: int
    kernel_len: int
    kernel_offset: int
    kernel_crc32: int
    rootfs_len: int
    rootfs_offset: int
    rootfs_crc32: int
    inner_crc32_stored: int
    inner_crc32_calc: int
    outer_crc32_stored: int
    outer_crc32_calc: int
    version_serial: int
    file_crc32: int
    file_sha256: str
    profile_id: str = ""
    profile_label: str = ""

    @property
    def profile(self) -> Optional[SlotProfile]:
        return STOCK_PROFILES.get(self.profile_id)

    @property
    def is_valid(self) -> bool:
        prof = self.profile
        if not prof:
            return False
        return (
            self.board_magic == "ZXSLC SR7410"
            and self.inner_crc32_stored == self.inner_crc32_calc
            and self.outer_crc32_stored == self.outer_crc32_calc
            and self.uboot_prefix_crc32 == prof.expected_prefix_crc32
            and self.soft_version == prof.label
            and self.kernel_offset == prof.off_kernel + 0x334
            and 0 < self.kernel_len <= prof.len_kernel - 0x20
            and self.kernel_len % 16 == 0
            and self.rootfs_len == prof.len_rootfs_max
            and self.rootfs_offset == prof.hdr_rootfs_off
        )


@dataclasses.dataclass
class ValidationReport:
    ok: bool
    errors: list[str]
    warnings: list[str]
    header_info: Optional[HeaderInfo] = None
    kernel_size: int = 0
    kernel_crc32: int = 0
    kernel_payload_crc32: int = 0
    kernel_sha256: str = ""
    kernel_match: bool = False
    rootfs_size: int = 0
    rootfs_crc32: int = 0
    rootfs_padded_crc32: int = 0
    rootfs_sha256: str = ""
    rootfs_match: bool = False
    header_sha256: str = ""
    header_crc32: int = 0
    raw_prefix_crc32: Optional[int] = None
    raw_prefix_sha256: Optional[str] = None


@dataclasses.dataclass
class FirmwareBundle:
    name: str
    source_kind: str  # "directory" | "raw80" | "manual"
    version_tag: str
    profile_id: str = ""
    kernel_path: Optional[Path] = None
    root_path: Optional[Path] = None
    header_path: Optional[Path] = None
    raw_path: Optional[Path] = None
    manifest_path: Optional[Path] = None
    manifest_data: Optional[dict] = None
    mtime_str: str = ""

    def display_label(self) -> str:
        pfx = f"[{self.profile_id}] " if self.profile_id else ""
        if self.source_kind == "raw80" and self.raw_path:
            return f"{pfx}{self.version_tag} [80MiB 整槽镜像 · {self.raw_path.name}]"
        return f"{pfx}{self.version_tag} ({self.name})"


def parse_header_bytes(hdr: bytes) -> HeaderInfo:
    if len(hdr) != LEN_HEADER:
        raise ValueError(f"Header 大小必须为 {LEN_HEADER} 字节 (实际 {len(hdr)})")
    soft_ver = hdr[0x10:0x2C].split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
    board = hdr[0x6C:0x78].decode("ascii", errors="replace")
    bdate = hdr[0xA8:0xC0].split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
    klen = struct.unpack_from("<I", hdr, 0x34)[0]
    koff = struct.unpack_from("<I", hdr, 0x38)[0]
    kcrc = struct.unpack_from("<I", hdr, 0x3C)[0]
    rlen = struct.unpack_from("<I", hdr, 0x40)[0]
    roff = struct.unpack_from("<I", hdr, 0x44)[0]
    rcrc = struct.unpack_from("<I", hdr, 0x48)[0]
    ub_crc = struct.unpack_from("<I", hdr, 0x98)[0]
    c_a4 = struct.unpack_from("<I", hdr, 0xA4)[0]
    calc_a4 = zlib.crc32(hdr[:0xA4]) & 0xFFFFFFFF
    ver_ser = struct.unpack_from("<I", hdr, 0x1F4)[0]
    c_1fc = struct.unpack_from("<I", hdr, 0x1FC)[0]
    calc_1fc = zlib.crc32(hdr[:0x1FC]) & 0xFFFFFFFF
    prof = find_profile_by_prefix_crc(ub_crc)
    return HeaderInfo(
        soft_version=soft_ver,
        board_magic=board,
        build_date=bdate,
        uboot_prefix_crc32=ub_crc,
        kernel_len=klen,
        kernel_offset=koff,
        kernel_crc32=kcrc,
        rootfs_len=rlen,
        rootfs_offset=roff,
        rootfs_crc32=rcrc,
        inner_crc32_stored=c_a4,
        inner_crc32_calc=calc_a4,
        outer_crc32_stored=c_1fc,
        outer_crc32_calc=calc_1fc,
        version_serial=ver_ser,
        file_crc32=zlib.crc32(hdr) & 0xFFFFFFFF,
        file_sha256=hashlib.sha256(hdr).hexdigest(),
        profile_id=prof.id if prof else "",
        profile_label=prof.label if prof else "",
    )


def adapt_header_serial(hdr: bytes, a_serial: int) -> tuple[bytes, int, bool]:
    """Ensure B-slot dwVersionSerialNumber > A-slot serial and recalculate CRC32 @0x1fc."""
    if len(hdr) != LEN_HEADER:
        raise ValueError("Invalid header length")
    if not 0 <= a_serial < 0xFFFFFFFF:
        raise ValueError("A-slot serial invalid or exhausted; refuse wraparound")
    buf = bytearray(hdr)
    b_serial = struct.unpack_from("<I", buf, 0x1F4)[0]
    if a_serial >= b_serial:
        new_serial = a_serial + 1
        struct.pack_into("<I", buf, 0x1F4, new_serial)
        new_crc = zlib.crc32(buf[:0x1FC]) & 0xFFFFFFFF
        struct.pack_into("<I", buf, 0x1FC, new_crc)
        return bytes(buf), new_serial, True
    return bytes(buf), b_serial, False


def _validate_kernel_bytes(kdata: bytes, hinfo: HeaderInfo) -> tuple[bool, int, int, str, list[str]]:
    errs: list[str] = []
    prof = hinfo.profile
    if prof is None:
        return False, 0, 0, "", ["Unknown header profile; refuse kernel validation"]
    if len(kdata) != prof.len_kernel:
        errs.append(f"Kernel 长度错误: {len(kdata)} (Profile {prof.id} 期望 {prof.len_kernel} / 0x{prof.len_kernel:x})")
        return False, 0, 0, "", errs
    if kdata[:16] != KERNEL_MAGIC:
        errs.append("Kernel 头部魔数不匹配 (非 ZTE SR7410 加密内核格式)")
    full_crc = zlib.crc32(kdata) & 0xFFFFFFFF
    full_sha = hashlib.sha256(kdata).hexdigest()
    if 0x20 + hinfo.kernel_len > prof.len_kernel:
        errs.append(f"Header 记录的 Kernel 载荷长度越界: 0x{hinfo.kernel_len:x}")
        return False, full_crc, 0, full_sha, errs
    payload_crc = zlib.crc32(kdata[0x20 : 0x20 + hinfo.kernel_len]) & 0xFFFFFFFF
    if payload_crc != hinfo.kernel_crc32:
        errs.append(
            f"Kernel 载荷 CRC32 与校验头不匹配: 文件={payload_crc:08x}, 校验头={hinfo.kernel_crc32:08x}"
        )
    else:
        errs.extend(_verify_encrypted_fit_hashes(kdata[0x20 : 0x20 + hinfo.kernel_len]))
    return len(errs) == 0, full_crc, payload_crc, full_sha, errs


def _compute_rootfs_padded_crc(rpath: Path, target_len: int) -> tuple[int, int, int, str, bool]:
    sz = rpath.stat().st_size
    h = hashlib.sha256()
    file_crc = 0
    first_magic_ok = True
    with rpath.open("rb") as f:
        first = f.read(EB_SIZE)
        if first[:4] != SQUASHFS_MAGIC:
            first_magic_ok = False
        file_crc = zlib.crc32(first, file_crc)
        h.update(first)
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            file_crc = zlib.crc32(chunk, file_crc)
            h.update(chunk)
    padded_crc = file_crc
    rem = target_len - sz
    ff_block = b"\xff" * EB_SIZE
    while rem > 0:
        step = min(rem, EB_SIZE)
        padded_crc = zlib.crc32(ff_block[:step], padded_crc)
        rem -= step
    return sz, file_crc & 0xFFFFFFFF, padded_crc & 0xFFFFFFFF, h.hexdigest(), first_magic_ok


def _validate_rootfs_file(rpath: Path, hinfo: HeaderInfo) -> tuple[bool, int, int, int, str, list[str]]:
    errs: list[str] = []
    prof = hinfo.profile
    if prof is None:
        return False, 0, 0, 0, "", ["Unknown header profile; refuse rootfs validation"]
    sz = rpath.stat().st_size
    if sz == 0 or sz > prof.len_rootfs_max or (sz % EB_SIZE) != 0:
        errs.append(f"RootFS 大小非法: {sz} 字节 (Profile {prof.id} 需 128KiB 对齐且 <= 0x{prof.len_rootfs_max:x})")
        return False, sz, 0, 0, "", errs
    sz, file_crc, padded_crc, sha, magic_ok = _compute_rootfs_padded_crc(rpath, prof.len_rootfs_max)
    if not magic_ok:
        errs.append("RootFS 起始魔数不是 SquashFS ('hsqs')")
    if padded_crc != hinfo.rootfs_crc32:
        errs.append(
            f"RootFS 全区补 0xFF 后 CRC32 与校验头不匹配: 计算={padded_crc:08x}, 校验头={hinfo.rootfs_crc32:08x}"
        )
    return len(errs) == 0, sz, file_crc, padded_crc, sha, errs


def validate_bundle(
    bundle: FirmwareBundle,
    require_kernel: bool = True,
    require_rootfs: bool = True,
) -> ValidationReport:
    """Validate a firmware bundle (either 80MiB raw or 3-piece triplet) against its stock profile."""
    errors: list[str] = []
    warnings: list[str] = []

    if bundle.source_kind == "raw80":
        if not bundle.raw_path or not bundle.raw_path.is_file():
            return ValidationReport(False, ["未找到 80MiB 整槽镜像文件"], [])
        sz = bundle.raw_path.stat().st_size
        if sz != MTD_SLOT_SIZE:
            return ValidationReport(False, [f"整槽镜像大小错误: {sz} 字节 (应为 83,886,080 字节 / 80MiB)"], [])
        with bundle.raw_path.open("rb") as f:
            prefix = f.read(LEN_PREFIX)
            prefix_crc = zlib.crc32(prefix) & 0xFFFFFFFF
            prefix_sha = hashlib.sha256(prefix).hexdigest()
            prof = find_profile_by_prefix_crc(prefix_crc)
            if not prof:
                return ValidationReport(
                    False,
                    [f"整槽镜像 U-Boot 前缀 CRC32={prefix_crc:08x} 不属于已支持的原厂版本 (6B3/7B4/8B4)"],
                    [],
                    raw_prefix_crc32=prefix_crc,
                    raw_prefix_sha256=prefix_sha,
                )
            kdata = f.read(prof.len_kernel)
            ff_eb = b"\xff" * EB_SIZE
            last_non_ff = -1
            padded_crc = 0
            root_blocks = prof.len_rootfs_max // EB_SIZE
            first_magic_ok = True
            for i in range(root_blocks):
                blk = f.read(EB_SIZE)
                if i == 0 and blk[:4] != SQUASHFS_MAGIC:
                    first_magic_ok = False
                padded_crc = zlib.crc32(blk, padded_crc)
                if blk != ff_eb:
                    last_non_ff = i
            hdr = f.read(LEN_HEADER)
        try:
            hinfo = parse_header_bytes(hdr)
        except Exception as e:
            return ValidationReport(False, [str(e)], [])
        if not hinfo.is_valid or hinfo.profile_id != prof.id:
            errors.append(f"B 槽校验头结构或 CRC32 与 Profile {prof.id} 不匹配")
        k_ok, k_crc, k_pcrc, k_sha, k_errs = _validate_kernel_bytes(kdata, hinfo)
        errors.extend(k_errs)
        if not first_magic_ok:
            errors.append("整槽镜像 RootFS 区起始魔数不是 SquashFS ('hsqs')")
        padded_crc &= 0xFFFFFFFF
        r_trim_len = (last_non_ff + 1) * EB_SIZE if last_non_ff >= 0 else 0
        r_file_crc = 0
        r_sha = hashlib.sha256()
        with bundle.raw_path.open("rb") as f:
            f.seek(prof.off_rootfs)
            rem = r_trim_len
            while rem > 0:
                chunk = f.read(min(rem, 1024 * 1024))
                r_file_crc = zlib.crc32(chunk, r_file_crc)
                r_sha.update(chunk)
                rem -= len(chunk)
        r_file_crc &= 0xFFFFFFFF
        r_ok = first_magic_ok and r_trim_len > 0 and (padded_crc == hinfo.rootfs_crc32)
        if padded_crc != hinfo.rootfs_crc32:
            errors.append(f"整槽镜像 RootFS CRC32 不匹配: {padded_crc:08x} != {hinfo.rootfs_crc32:08x}")
        return ValidationReport(
            ok=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            header_info=hinfo,
            kernel_size=prof.len_kernel,
            kernel_crc32=k_crc,
            kernel_payload_crc32=k_pcrc,
            kernel_sha256=k_sha,
            kernel_match=k_ok,
            rootfs_size=r_trim_len,
            rootfs_crc32=r_file_crc,
            rootfs_padded_crc32=padded_crc,
            rootfs_sha256=r_sha.hexdigest(),
            rootfs_match=r_ok,
            header_sha256=hinfo.file_sha256,
            header_crc32=hinfo.file_crc32,
            raw_prefix_crc32=prefix_crc,
            raw_prefix_sha256=prefix_sha,
        )

    # 3-piece / directory / manual mode
    if not bundle.header_path or not bundle.header_path.is_file():
        return ValidationReport(False, ["缺少 B 槽校验头文件 (B-header-LAST-*.bin)"], [])
    try:
        hdr = bundle.header_path.read_bytes()
        hinfo = parse_header_bytes(hdr)
    except Exception as e:
        return ValidationReport(False, [f"解析校验头失败: {e}"], [])

    if bundle.profile_id and bundle.profile_id != hinfo.profile_id:
        errors.append("Bundle profile does not match header profile")
    if not hinfo.is_valid:
        errors.append(
            f"校验头异常: board={hinfo.board_magic!r}, profile={hinfo.profile_id or 'unknown'}, "
            f"inner_crc={hinfo.inner_crc32_stored:08x}/{hinfo.inner_crc32_calc:08x}, "
            f"outer_crc={hinfo.outer_crc32_stored:08x}/{hinfo.outer_crc32_calc:08x}"
        )

    k_ok = False
    k_crc = k_pcrc = 0
    k_sha = ""
    k_sz = 0
    if bundle.kernel_path and bundle.kernel_path.is_file():
        kdata = bundle.kernel_path.read_bytes()
        k_sz = len(kdata)
        k_ok, k_crc, k_pcrc, k_sha, k_errs = _validate_kernel_bytes(kdata, hinfo)
        if require_kernel:
            errors.extend(k_errs)
        elif k_errs:
            warnings.extend(k_errs)
    elif require_kernel:
        errors.append("缺少 Kernel 镜像文件 (B-kernel-*.bin)")

    r_ok = False
    r_sz = r_crc = r_pcrc = 0
    r_sha = ""
    if bundle.root_path and bundle.root_path.is_file():
        r_ok, r_sz, r_crc, r_pcrc, r_sha, r_errs = _validate_rootfs_file(bundle.root_path, hinfo)
        if require_rootfs:
            errors.extend(r_errs)
        elif r_errs:
            warnings.extend(r_errs)
    elif require_rootfs:
        errors.append("缺少 RootFS 镜像文件 (B-root-*.bin)")

    if bundle.manifest_data:
        ext = bundle.manifest_data.get("flash_extents", {})
        if require_rootfs and "root" in ext and ext["root"].get("sha256"):
            if r_sha and r_sha != ext["root"]["sha256"]:
                warnings.append("RootFS SHA256 与同目录 Manifest 记录不一致，请确认文件是否匹配")
        if "header_commit" in ext and ext["header_commit"].get("sha256"):
            if hinfo.file_sha256 != ext["header_commit"]["sha256"]:
                warnings.append("Header SHA256 与同目录 Manifest 记录不一致")

    return ValidationReport(
        ok=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        header_info=hinfo,
        kernel_size=k_sz,
        kernel_crc32=k_crc,
        kernel_payload_crc32=k_pcrc,
        kernel_sha256=k_sha,
        kernel_match=k_ok,
        rootfs_size=r_sz,
        rootfs_crc32=r_crc,
        rootfs_padded_crc32=r_pcrc,
        rootfs_sha256=r_sha,
        rootfs_match=r_ok,
        header_sha256=hinfo.file_sha256,
        header_crc32=hinfo.file_crc32,
    )


def materialize_bundle_parts(
    bundle: FirmwareBundle,
    work_dir: Path,
    need_kernel: bool = True,
    need_rootfs: bool = True,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> tuple[Optional[Path], Optional[Path], Path]:
    """Return (kernel_path, root_path, header_path) ready for SSH upload."""
    if bundle.source_kind != "raw80":
        assert bundle.header_path is not None
        return bundle.kernel_path if need_kernel else None, bundle.root_path if need_rootfs else None, bundle.header_path

    if bundle.raw_path is None:
        raise ValueError("Raw image path is missing")
    # Slicing is not a trust boundary escape: validate again before creating outputs.
    report = validate_bundle(bundle, require_kernel=need_kernel, require_rootfs=need_rootfs)
    if not report.ok:
        raise ValueError("Raw image rejected: " + "; ".join(report.errors))
    work_dir.mkdir(parents=True, exist_ok=True)
    k_out = work_dir / "B-kernel.bin"
    r_out = work_dir / "B-root.bin"
    h_out = work_dir / "B-header-LAST.bin"

    if progress_cb:
        progress_cb("正在从 80MiB 整槽镜像切片提取 Kernel / RootFS / Header...")
    with bundle.raw_path.open("rb") as f:
        prefix = f.read(LEN_PREFIX)
        prof = find_profile_by_prefix_crc(zlib.crc32(prefix) & 0xFFFFFFFF)
        if prof is None:
            raise ValueError("Unknown raw image profile; no fallback geometry")
        if need_kernel:
            f.seek(prof.off_kernel)
            k_out.write_bytes(f.read(prof.len_kernel))
        if need_rootfs:
            f.seek(prof.off_rootfs)
            ff_eb = b"\xff" * EB_SIZE
            blocks = prof.len_rootfs_max // EB_SIZE
            raw_root = bytearray()
            last_non_ff = -1
            for i in range(blocks):
                blk = f.read(EB_SIZE)
                raw_root.extend(blk)
                if blk != ff_eb:
                    last_non_ff = i
            trim_len = (last_non_ff + 1) * EB_SIZE
            r_out.write_bytes(memoryview(raw_root)[:trim_len])
        f.seek(prof.off_header)
        h_out.write_bytes(f.read(LEN_HEADER))

    return (k_out if need_kernel else None), (r_out if need_rootfs else None), h_out


def discover_firmware_bundles(folder: Path) -> list[FirmwareBundle]:
    """
    Auto-discover compiled SR7410 firmware releases (6B3, 7B4 & 8B4) inside a directory.
    Smartly pairs shared Kernel or RootFS builds (e.g. V5R15-7B4 reusing B-root-2258-V5R15.bin)
    using exact Header CRC32 matching!
    """
    if not folder.is_dir():
        return []

    headers = sorted(folder.glob("B-header-LAST-*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
    kernels = sorted(folder.glob("B-kernel-*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
    roots = sorted(folder.glob("B-root-*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
    raws = sorted(folder.glob("B-FINAL-*.raw"), key=lambda p: p.stat().st_mtime, reverse=True)
    manifests = list(folder.glob("*MANIFEST*.json"))

    valid_k_sizes = {p.len_kernel for p in STOCK_PROFILES.values()}
    kernel_cache: list[tuple[Path, bytes]] = []
    for kp in kernels:
        try:
            if kp.stat().st_size in valid_k_sizes:
                kernel_cache.append((kp, kp.read_bytes()))
        except OSError:
            pass

    # Cache rootfs padded CRCs per profile target length for fast exact matching
    root_crc_cache: dict[tuple[Path, int], int] = {}

    def _get_root_padded_crc(rp: Path, target_len: int) -> int:
        key = (rp, target_len)
        if key not in root_crc_cache:
            _, _, pcrc, _, _ = _compute_rootfs_padded_crc(rp, target_len)
            root_crc_cache[key] = pcrc
        return root_crc_cache[key]

    bundles: list[FirmwareBundle] = []

    for hp in headers:
        m = re.match(r"B-header-LAST-(.+).bin$", hp.name, re.I)
        tag = m.group(1) if m else hp.stem
        try:
            hinfo = parse_header_bytes(hp.read_bytes())
        except Exception:
            continue
        prof = hinfo.profile
        target_rlen = prof.len_rootfs_max if prof else LEN_ROOTFS_MAX
        target_klen = prof.len_kernel if prof else LEN_KERNEL

        # Match rootfs by exact tag first, then by exact padded CRC32 match!
        rp: Optional[Path] = None
        rp_exact = folder / f"B-root-{tag}.bin"
        if rp_exact.is_file():
            rp = rp_exact
        else:
            for cand in roots:
                try:
                    if cand.stat().st_size <= target_rlen and _get_root_padded_crc(cand, target_rlen) == hinfo.rootfs_crc32:
                        rp = cand
                        break
                except OSError:
                    pass
            if rp is None:
                base_tag = re.sub(r"-(6B3|7B4|8B4)$", "", tag, flags=re.I)
                cand_base = folder / f"B-root-{base_tag}.bin"
                if cand_base.is_file():
                    rp = cand_base

        # Match kernel by exact tag first, else by exact payload CRC32 + profile kernel size!
        kp: Optional[Path] = None
        kp_exact = folder / f"B-kernel-{tag}.bin"
        if kp_exact.is_file():
            kp = kp_exact
        else:
            for cand_path, kdata in kernel_cache:
                if len(kdata) == target_klen and 0x20 + hinfo.kernel_len <= len(kdata):
                    pcrc = zlib.crc32(kdata[0x20 : 0x20 + hinfo.kernel_len]) & 0xFFFFFFFF
                    if pcrc == hinfo.kernel_crc32:
                        kp = cand_path
                        break

        mp: Optional[Path] = None
        mdata: Optional[dict] = None
        for cand_m in manifests:
            if hinfo.profile_id and hinfo.profile_id.lower() in cand_m.name.lower():
                if any(p.lower() in cand_m.name.lower() for p in tag.split("-") if p.upper().startswith("V")):
                    mp = cand_m
                    break
        if mp is None:
            ver_part = next((p for p in tag.split("-") if p.upper().startswith("V")), tag)
            for cand_m in manifests:
                if ver_part.lower() in cand_m.name.lower() and (
                    not hinfo.profile_id or hinfo.profile_id == "6B3"
                ) and not any(p in cand_m.name.lower() for p in ("7b4", "8b4")):
                    mp = cand_m
                    break
        if mp is not None:
            try:
                mdata = json.loads(mp.read_text(encoding="utf-8"))
            except Exception:
                mdata = None

        mtime_str = datetime.fromtimestamp(hp.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        bundles.append(
            FirmwareBundle(
                name=f"三件套 · {mtime_str}",
                source_kind="directory",
                version_tag=tag,
                profile_id=hinfo.profile_id,
                kernel_path=kp,
                root_path=rp,
                header_path=hp,
                manifest_path=mp,
                manifest_data=mdata,
                mtime_str=mtime_str,
            )
        )

    for rawp in raws:
        if rawp.stat().st_size == MTD_SLOT_SIZE:
            m = re.match(r"B-FINAL-(.+).raw$", rawp.name, re.I)
            tag = m.group(1) if m else rawp.stem
            pid = ""
            try:
                with rawp.open("rb") as f:
                    pfx = f.read(LEN_PREFIX)
                prof = find_profile_by_prefix_crc(zlib.crc32(pfx) & 0xFFFFFFFF)
                if prof:
                    pid = prof.id
            except OSError:
                pass
            mtime_str = datetime.fromtimestamp(rawp.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            bundles.append(
                FirmwareBundle(
                    name=f"80MiB 整槽镜像 · {mtime_str}",
                    source_kind="raw80",
                    version_tag=tag,
                    profile_id=pid,
                    raw_path=rawp,
                    mtime_str=mtime_str,
                )
            )

    return bundles


def find_default_release_dir(app_dir: Path) -> Optional[Path]:
    """Locate project's final-release directory relative to exe/script or cwd."""
    candidates = [
        app_dir / "final-release",
        app_dir.parent / "final-release",
        app_dir.parent.parent / "final-release",
        Path.cwd() / "final-release",
        Path(r"C:\db\zhongxingluyou\final-release"),
    ]
    for c in candidates:
        if c.is_dir() and (any(c.glob("B-header-LAST-*.bin")) or any(c.glob("B-FINAL-*.raw"))):
            return c
    return None
