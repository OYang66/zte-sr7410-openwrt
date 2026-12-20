import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import zlib

REPO = Path(__file__).resolve().parents[1]
VERSION = 'V5R29'
spec = importlib.util.spec_from_file_location('engine', REPO / 'tools/sr7410-ssh-flasher/firmware_engine.py')
engine = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = engine
spec.loader.exec_module(engine)

oc_spec = importlib.util.spec_from_file_location('oc_build', REPO / 'scripts/build_overclock_fits.py')
oc_build = importlib.util.module_from_spec(oc_spec)
sys.modules[oc_spec.name] = oc_build
oc_spec.loader.exec_module(oc_build)


def digest(path):
    return {'size': path.stat().st_size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def verify_kernel_image_matches_foresee(kernel_bytes, klen, base_kernel_bytes, base_klen):
    import lzma
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    def decrypt_fit(buf, length):
        dec = Cipher(algorithms.AES(engine.ZTE_KERNEL_AES_KEY), modes.ECB()).decryptor()
        return dec.update(buf[0x20:0x20 + length]) + dec.finalize()
    props_new, _ = oc_build.fitlib.parse_fit(decrypt_fit(kernel_bytes, klen))
    props_base, _ = oc_build.fitlib.parse_fit(decrypt_fit(base_kernel_bytes, base_klen))
    comp_new = props_new['/images/kernel-1:data']
    comp_base = props_base['/images/kernel-1:data']
    assert comp_new == comp_base, 'Compressed kernel-1 data differs from Foresee baseline'
    img_new = hashlib.sha256(lzma.decompress(comp_new)).hexdigest()
    assert img_new == oc_build.STABLE_IMAGE_SHA256, f'Image SHA256 mismatch: {img_new}'
    return img_new


def check_web(path, profile, segment_paths):
    data = path.read_bytes()
    fields = struct.unpack_from('<12I', data)
    assert fields[:3] == (0x34375253, 0x31424557, profile.expected_prefix_crc32)
    assert fields[3] == len(data) and fields[10:12] == (1, 0)
    assert hashlib.sha256(data[80:]).digest() == data[48:80]
    offset = 80
    for index, segment in zip([4, 6, 8], segment_paths):
        start, size = fields[index:index + 2]
        assert start == offset and size == segment.stat().st_size
        assert data[start:start + size] == segment.read_bytes()
        offset = start + size
    assert offset == len(data)


if __name__ == '__main__':
    if len(sys.argv) not in (4, 5):
        raise SystemExit('Usage: package_stable_firmware.py <built-root.bin> <foresee-baseline-dir> <new-output-dir> [overclock-kernel-dir]')
    built_root = Path(sys.argv[1]).resolve()
    BASELINE = Path(sys.argv[2]).resolve()
    destination = Path(sys.argv[3]).resolve()
    overclock_dir = Path(sys.argv[4]).resolve() if len(sys.argv) == 5 else None
    assert built_root.is_file() and BASELINE.is_dir()
    if overclock_dir is not None:
        assert overclock_dir.is_dir()
    destination.mkdir(exist_ok=False)
    root_data = built_root.read_bytes()
    assert len(root_data) <= 0x3540000 and len(root_data) % 0x20000 == 0
    root_path = destination / f'B-root-{VERSION}.bin'
    root_path.write_bytes(root_data)
    checks = []
    paths = [root_path]
    for name in ['6B3', '7B4']:
        base_kernel_data = (BASELINE / f'B-kernel-V5R17-{name}.bin').read_bytes()
        header = bytearray((BASELINE / f'B-header-V5R17-{name}.bin').read_bytes())
        before = engine.parse_header_bytes(header)
        assert before.is_valid and before.profile_id == name
        profile = before.profile
        assert len(base_kernel_data) == profile.len_kernel
        if overclock_dir is not None:
            kernel_data = (overclock_dir / f'B-kernel-Overclock-{name}.bin').read_bytes()
            assert len(kernel_data) == profile.len_kernel and kernel_data[:16] == engine.KERNEL_MAGIC
            # Determine encrypted FIT payload length (trailing padding after 0x20 is 0xff)
            fit_end = len(kernel_data)
            while fit_end > 0x20 and kernel_data[fit_end - 1] == 0xFF:
                fit_end -= 1
            klen = ((fit_end - 0x20) + 15) & ~15
            kcrc = zlib.crc32(kernel_data[0x20:0x20 + klen]) & 0xFFFFFFFF
            image_sha = verify_kernel_image_matches_foresee(kernel_data, klen, base_kernel_data, before.kernel_len)
            struct.pack_into('<I', header, 0x34, klen)
            struct.pack_into('<I', header, 0x3C, kcrc)
            expected_klen, expected_kcrc = klen, kcrc
        else:
            kernel_data = base_kernel_data
            expected_klen, expected_kcrc = before.kernel_len, before.kernel_crc32
            image_sha = verify_kernel_image_matches_foresee(kernel_data, before.kernel_len, base_kernel_data, before.kernel_len)
        crc = zlib.crc32(root_data)
        for offset in range(len(root_data), profile.len_rootfs_max, 0x20000):
            crc = zlib.crc32(b'\xff' * min(0x20000, profile.len_rootfs_max - offset), crc)
        struct.pack_into('<I', header, 0x48, crc & 0xffffffff)
        struct.pack_into('<I', header, 0xA4, zlib.crc32(header[:0xA4]) & 0xffffffff)
        struct.pack_into('<I', header, 0x1F4, max(before.version_serial + 1, 19))
        struct.pack_into('<I', header, 0x1FC, zlib.crc32(header[:0x1FC]) & 0xffffffff)
        after = engine.parse_header_bytes(header)
        assert after.is_valid and after.kernel_len == expected_klen and after.kernel_crc32 == expected_kcrc
        kernel_path = destination / f'B-kernel-{VERSION}-{name}.bin'
        header_path = destination / f'B-header-{VERSION}-{name}.bin'
        kernel_path.write_bytes(kernel_data)
        header_path.write_bytes(header)
        payload = kernel_data + root_data + header
        web_header = struct.pack('<12I', 0x34375253, 0x31424557, profile.expected_prefix_crc32,
                                 80 + len(payload), 80, len(kernel_data), 80 + len(kernel_data), len(root_data),
                                 80 + len(kernel_data) + len(root_data), len(header), 1, 0)
        web_header += hashlib.sha256(payload).digest()
        web_path = destination / f'SR7410-WEB-{name}-{VERSION}.bin'
        web_path.write_bytes(web_header + payload)
        check_web(web_path, profile, [kernel_path, root_path, header_path])
        bundle = engine.FirmwareBundle('stable', 'manual', VERSION, name, kernel_path=kernel_path, root_path=root_path, header_path=header_path)
        result = engine.validate_bundle(bundle)
        assert result.ok and result.kernel_match and result.rootfs_match, result.errors
        assert result.header_info.profile_id == name
        checks.append({'ok': True, 'profile': name, 'header_serial': after.version_serial,
                       'geometry_and_crc32_verified': True, 'encrypted_fit_verified': True,
                       'web_sha256_and_segments_verified': True, 'foresee_kernel_image_unchanged': True,
                       'overclock_dtb_included': overclock_dir is not None,
                       'kernel_image_sha256': image_sha,
                       'kernel_sha256': result.kernel_sha256, 'rootfs_sha256': result.rootfs_sha256,
                       'header_sha256': result.header_sha256, 'rootfs_size': result.rootfs_size})
        paths += [kernel_path, header_path, web_path]
    manifest = {'version': VERSION, 'profiles': ['6B3', '7B4'], 'kernel_build_label': 2258,
                'kernel_baseline': 'final-release/v5r17-foresee-fix (2026-12-13)' + (' + sr7410-overclock dtb (1.0GHz safe default / 1.1-1.4GHz opt-in / watchdog0 30s)' if overclock_dir is not None else ''),
                'firmware_flashing_performed': False, 'git_commit_created': False, 'git_pushed': False,
                'web_keep_overlay': True, 'wireless_mac_policy': 'per-device permanent Ethernet MAC + radio; persistent random fallback',
                'dns_policy': 'WAN peer DNS; dnsmasq resolver auto file; sr7410.lan follows LAN interface',
                'dhcp_policy': 'no fixed IPv4 router/DNS options; default router and DNS are local LAN address',
                'files': {path.name: digest(path) for path in paths}, 'validation': checks}
    (destination / 'MANIFEST.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    (destination / 'validation.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
