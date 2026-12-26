"""Offline 8B4 geometry, fail-closed validation and reproducible DTB tests."""
import importlib.util
import random
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tools/sr7410-ssh-flasher'))
import firmware_engine as e
spec = importlib.util.spec_from_file_location('adapt8_test', REPO / 'scripts/adapt_stock_8b4.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)

def header(profile='8B4'):
    p = e.STOCK_PROFILES[profile]
    h = bytearray(e.LEN_HEADER)
    h[0x10:0x10+len(p.label)] = p.label.encode()
    h[0x6c:0x78] = e.BOARD_MAGIC
    struct.pack_into('<II', h, 0x34, 64, p.off_kernel + 0x334)
    struct.pack_into('<II', h, 0x40, p.len_rootfs_max, p.hdr_rootfs_off)
    struct.pack_into('<I', h, 0x98, p.expected_prefix_crc32)
    struct.pack_into('<I', h, 0xa4, zlib.crc32(h[:0xa4]))
    struct.pack_into('<I', h, 0x1f4, 37)
    struct.pack_into('<I', h, 0x1fc, zlib.crc32(h[:0x1fc]))
    return bytes(h)

def fix_crc(h):
    h = bytearray(h)
    struct.pack_into('<I', h, 0xa4, zlib.crc32(h[:0xa4]))
    struct.pack_into('<I', h, 0x1fc, zlib.crc32(h[:0x1fc]))
    return bytes(h)

class Profile8B4(unittest.TestCase):
    def test_all_profiles_cover_80mib_without_overlap(self):
        for p in e.STOCK_PROFILES.values():
            with self.subTest(profile=p.id):
                self.assertEqual(p.off_kernel, e.LEN_PREFIX)
                self.assertEqual(p.off_kernel + p.len_kernel, p.off_rootfs)
                self.assertEqual(p.off_rootfs + p.len_rootfs_max, p.off_header)
                self.assertEqual(p.off_header + e.LEN_HEADER, p.off_overlay)
                self.assertEqual(p.off_overlay + p.len_overlay, e.MTD_SLOT_SIZE)
                self.assertEqual(0x5800000 + p.off_header, p.b_hdr_phy)

    def test_8b4_exact_geometry(self):
        p = e.STOCK_PROFILES['8B4']
        self.assertEqual((p.expected_prefix_crc32, p.off_header, p.off_overlay, p.len_overlay),
                         (0x955e3c9c, 0x4020000, 0x4040000, 0xfc0000))
        self.assertEqual(p.len_rootfs_max, 0x3940000)
        self.assertIs(e.find_profile_by_prefix_crc(0x955e3c9c), p)

    def test_legacy_headers_remain_valid(self):
        for p in e.STOCK_PROFILES:
            self.assertTrue(e.parse_header_bytes(header(p)).is_valid)

    def test_old_layout_with_8b4_crc_is_rejected(self):
        h = bytearray(header('7B4'))
        struct.pack_into('<I', h, 0x98, 0x955e3c9c)
        self.assertFalse(e.parse_header_bytes(fix_crc(h)).is_valid)

    def test_mismatched_label_rejected_even_with_correct_crcs(self):
        h = bytearray(header())
        h[0x10:0x20] = b'V1.0.0.7B4.8000\0'
        self.assertFalse(e.parse_header_bytes(fix_crc(h)).is_valid)

    def test_kernel_offsets_bounds_and_alignment(self):
        for off, length in [(0, 64), (0x180334, 0), (0x180334, 0xffffffff),
                            (0x180334, 63), (0x180334, 0x560000)]:
            with self.subTest(off=off, length=length):
                h = bytearray(header()); struct.pack_into('<II', h, 0x34, length, off)
                self.assertFalse(e.parse_header_bytes(fix_crc(h)).is_valid)

    def test_unknown_profile_never_uses_6b3(self):
        h = bytearray(header()); struct.pack_into('<I', h, 0x98, 0x12345678)
        hi = e.parse_header_bytes(fix_crc(h))
        self.assertFalse(hi.is_valid)
        self.assertFalse(e._validate_kernel_bytes(b'', hi)[0])
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'root'; p.write_bytes(b'hsqs')
            self.assertFalse(e._validate_rootfs_file(p, hi)[0])

    def test_serial_does_not_wrap(self):
        for serial in [-1, 0xffffffff, 0x100000000]:
            with self.assertRaises(ValueError):
                e.adapt_header_serial(header(), serial)
        h, serial, changed = e.adapt_header_serial(header(), 0xfffffffe)
        self.assertEqual(serial, 0xffffffff)
        self.assertTrue(changed and e.parse_header_bytes(h).is_valid)

    def test_mislabeled_bundle_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'h.bin'; p.write_bytes(header())
            result = e.validate_bundle(e.FirmwareBundle('test', 'manual', 'test', '7B4', header_path=p), False, False)
            self.assertFalse(result.ok)

    def test_truncated_raw_is_rejected_before_output_creation(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'bad.raw'; p.write_bytes(b'x')
            dest = Path(td) / 'parts'
            with self.assertRaises(ValueError):
                e.materialize_bundle_parts(e.FirmwareBundle('raw', 'raw80', 'bad', raw_path=p), dest)
            self.assertFalse(dest.exists())

    def test_random_headers_never_accepted_or_crash(self):
        rnd = random.Random(74108)
        for _ in range(200):
            h = bytearray(header()); offset = rnd.choice([0x10,0x34,0x38,0x40,0x44,0x98,0xa4,0x1fc])
            h[offset] ^= rnd.randrange(1,256)
            self.assertFalse(e.parse_header_bytes(h).is_valid)

    def test_reserved_memory_map_preserved(self):
        builder = a.fitlib.FdtBuilder(); builder.begin(''); builder.prop('model', b'test\0'); builder.end()
        original = builder.finish(0, '')
        fields = list(struct.unpack_from('>10I', original)); fields[1]+=16;fields[2]+=16;fields[3]+=16
        original = struct.pack('>10I',*fields) + struct.pack('>QQ',0x90000000,0x100000) + original[40:]
        props,_ = a.fitlib.parse_fit(original)
        rebuilt = a.build_tree(props, original)
        self.assertEqual(rebuilt[40:72], original[40:72])

if __name__ == '__main__':
    unittest.main(verbosity=2)
