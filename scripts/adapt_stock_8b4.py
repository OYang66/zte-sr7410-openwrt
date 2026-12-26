import argparse
import hashlib
import importlib.util
import json
import struct
import sys
import zipfile
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STOCK_ZIP_SHA256 = 'd41a5c95e3945cbdb2bea9a69f743e41df329e3ed3a50ecc151982715354f0a1'
STOCK_PREFIX_SHA256 = '78a726c652d244f720059a6ce1957c80a0b61c17ea57e743e0bfe9e1a3496ff6'

def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod

engine = load_module('stock8_engine', REPO / 'tools/sr7410-ssh-flasher/firmware_engine.py')
fitlib = load_module('stock8_fit', REPO / 'scripts/mkfit_lzma.py')

def require(ok, message):
    if not ok:
        raise ValueError(message)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def build_tree(props, original):
    tree = {'props': {}, 'nodes': {}}
    for key, val in props.items():
        path, name = key.rsplit(':', 1)
        node = tree
        for part in path.split('/'):
            if part:
                node = node['nodes'].setdefault(part, {'props': {}, 'nodes': {}})
        node['props'][name] = val
    builder = fitlib.FdtBuilder()
    def emit(name, node):
        builder.begin(name)
        for key, val in node['props'].items():
            builder.prop(key, val)
        for key, child in node['nodes'].items():
            emit(key, child)
        builder.end()
    emit('', tree)
    data = builder.finish(0, '')
    # Preserve the reservation map instead of silently dropping boot-time reservations.
    rsv_off = struct.unpack_from('>I', original, 16)[0]
    end = rsv_off
    while end + 16 <= len(original):
        entry = original[end:end + 16]
        end += 16
        if entry == bytes(16):
            break
    else:
        raise ValueError('Unterminated FDT reservation map')
    rsv = original[rsv_off:end]
    require(rsv_off >= 40, 'Invalid reservation map offset')
    header = list(struct.unpack_from('>10I', data))
    delta = len(rsv) - 16
    header[1] += delta
    header[2] += delta
    header[3] += delta
    header[7] = struct.unpack_from('>I', original, 28)[0]
    result = struct.pack('>10I', *header) + rsv + data[56:]
    checked, total = fitlib.parse_fit(result)
    require(checked == props and total == len(result), 'FDT roundtrip failed')
    return result

def adapt_dtb(source):
    props, _ = fitlib.parse_fit(source)
    before = dict(props)
    base = '/soc/spi@10d0f000/flash@0/partitions'
    old_h = base + '/partition@9720000'
    old_o = base + '/partition@9740000'
    kernel = base + '/partition@5800000:reg'
    require(props.get(kernel) == struct.pack('>II', 0x5800000, 0x3f20000), 'Unexpected baseline B partition')
    require(props.get(old_h + ':reg') == struct.pack('>II', 0x9720000, 0x20000), 'Unexpected baseline header partition')
    require(props.get(old_o + ':reg') == struct.pack('>II', 0x9740000, 0x10c0000), 'Unexpected baseline overlay partition')
    props[kernel] = struct.pack('>II', 0x5800000, 0x4020000)
    for old, new, reg in [(old_h, base + '/partition@9820000', (0x9820000, 0x20000)),
                          (old_o, base + '/partition@9840000', (0x9840000, 0xfc0000))]:
        for key in list(props):
            if key.startswith(old + ':'):
                val = props.pop(key)
                props[new + key[len(old):]] = struct.pack('>II', *reg) if key.endswith(':reg') else val
    allowed = {kernel} | {k for k in before if k.startswith((old_h + ':', old_o + ':'))}
    allowed |= {k for k in props if k.startswith((base + '/partition@9820000:', base + '/partition@9840000:'))}
    require(all(before.get(k) == props.get(k) for k in before.keys() | props.keys() if k not in allowed),
            'Unrelated DT property changed')
    ranges = []
    for key, val in props.items():
        if key.startswith(base + '/partition@') and key.endswith(':reg'):
            start, size = struct.unpack('>II', val)
            require(size > 0 and start + size <= 0x10000000, 'Invalid NAND partition range')
            if start < 0x5800000:
                require(key[:-3] + 'read-only' in props, 'Factory partition is not read-only')
            ranges.append((start, start + size, key))
    ranges.sort()
    require(all(a[1] <= b[0] for a, b in zip(ranges, ranges[1:])), 'Overlapping NAND partitions')
    dtb = build_tree(props, source)
    return dtb, {k: {'before': before.get(k, b'').hex(), 'after': props.get(k, b'').hex()}
                 for k in sorted(before.keys() | props.keys()) if before.get(k) != props.get(k)}

def build(stock_zip, baseline, destination, rootfs_update=None):
    require(sha(stock_zip.read_bytes()) == STOCK_ZIP_SHA256, 'Stock collection ZIP not the pinned reviewed evidence')
    prof = engine.STOCK_PROFILES['8B4']
    with zipfile.ZipFile(stock_zip) as archive:
        prefix = archive.read('prefixes/slotA_prefix_0x180000_955e3c9c.bin')
        header_a = archive.read('headers/slotA_header_off_0x04020000.bin')
        header_b = archive.read('headers/slotB_header_off_0x04020000.bin')
    require(len(prefix) == engine.LEN_PREFIX and sha(prefix) == STOCK_PREFIX_SHA256, 'Stock prefix identity mismatch')
    require(zlib.crc32(prefix) == prof.expected_prefix_crc32, 'Stock prefix CRC32 mismatch')
    require(engine.parse_header_bytes(header_a).is_valid and engine.parse_header_bytes(header_b).is_valid,
            'Stock 8B4 header CRC/layout invalid')
    src = baseline / 'SR7410-V5R31-RAM-7B4.fit'
    require(src.is_file(), 'Need the reviewed V5R31 7B4 baseline FIT')
    manifest = json.loads((baseline / 'MANIFEST.json').read_text(encoding='utf-8'))
    original_fit = src.read_bytes()
    root = (baseline / 'B-root-V5R31.bin').read_bytes()
    require(sha(original_fit) == manifest['files'][src.name]['sha256'], 'Baseline FIT hash mismatch')
    require(sha(root) == manifest['files']['B-root-V5R31.bin']['sha256'], 'Baseline rootfs hash mismatch')
    root_update = None
    if rootfs_update is not None:
        root_update = json.loads((rootfs_update.parent / 'ROOTFS-UPDATE.json').read_text(encoding='utf-8'))
        require(root_update.get('base_root_sha256') == sha(root), 'Root update baseline mismatch')
        require(all(root_update.get(k) is True for k in (
            'permitted_files_only', 'filesystem_roundtrip_verified', 'module_vermagic_preserved')),
            'Root update has not passed the surgery/roundtrip/ABI gates')
        require(set(root_update.get('changes', {})) == {
            'usr/sbin/sr7410-webflash', 'usr/sbin/sr7410-ota',
            'lib/modules/6.18.38+/sr7410_bfw.ko', 'lib/modules/6.18.38+/sr7410_uboot_env.ko'},
            'Root update contains unrelated changes')
        root = rootfs_update.read_bytes()
        require(sha(root) == root_update['updated_root_sha256'], 'Rebuilt rootfs digest mismatch')

    props, _ = fitlib.parse_fit(original_fit)
    for node in ['kernel-1', 'fdt-1']:
        require(sha(props[f'/images/{node}:data']) == props[f'/images/{node}/hash-1:value'].hex(), 'Baseline FIT inner hash mismatch')
    dtb, changes = adapt_dtb(props['/images/fdt-1:data'])
    kernel_program = props['/images/kernel-1:data']
    props['/images/fdt-1:data'] = dtb
    props['/images/fdt-1/hash-1:value'] = hashlib.sha256(dtb).digest()
    fit = build_tree(props, original_fit)
    encrypted_len = (len(fit) + 15) & ~15
    require(encrypted_len <= prof.len_kernel - 32, 'Encrypted FIT does not fit the kernel extent')
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    enc = Cipher(algorithms.AES(engine.ZTE_KERNEL_AES_KEY), modes.ECB()).encryptor()
    encrypted = enc.update(fit + bytes(encrypted_len - len(fit))) + enc.finalize()
    require(not engine._verify_encrypted_fit_hashes(encrypted), 'New encrypted FIT validation failed')
    kernel = engine.KERNEL_MAGIC + bytes([255]) * 16 + encrypted
    kernel += bytes([255]) * (prof.len_kernel - len(kernel))
    require(root[:4] == b'hsqs' and len(root) % engine.EB_SIZE == 0 and len(root) <= prof.len_rootfs_max,
            'Rootfs geometry invalid')
    root_pad = root + bytes([255]) * (prof.len_rootfs_max - len(root))
    hdr = bytearray(header_b)
    struct.pack_into('<I', hdr, 0x34, encrypted_len)
    struct.pack_into('<I', hdr, 0x3c, zlib.crc32(encrypted))
    struct.pack_into('<I', hdr, 0x48, zlib.crc32(root_pad))
    struct.pack_into('<I', hdr, 0xa4, zlib.crc32(hdr[:0xa4]))
    struct.pack_into('<I', hdr, 0x1f4, 37)
    struct.pack_into('<I', hdr, 0x1fc, zlib.crc32(hdr[:0x1fc]))
    require(engine.parse_header_bytes(hdr).is_valid, 'New header invalid')
    destination.mkdir(parents=True, exist_ok=False)
    blobs = {'SR7410-V5R31-RAM-8B4.fit': fit, 'SR7410-V5R31-8B4.dtb': dtb,
             'B-kernel-V5R31-8B4.bin': kernel, 'B-root-V5R31.bin': root,
             'B-header-LAST-V5R31-8B4.bin': bytes(hdr)}
    raw = prefix + kernel + root_pad + hdr + bytes([255]) * prof.len_overlay
    require(len(raw) == engine.MTD_SLOT_SIZE, 'Raw slot length incorrect')
    blobs['B-FINAL-V5R31-8B4.raw'] = raw
    for name, data in blobs.items():
        (destination / name).write_bytes(data)
    bundle = engine.FirmwareBundle('8B4 candidate', 'manual', 'V5R31', '8B4',
        kernel_path=destination / 'B-kernel-V5R31-8B4.bin', root_path=destination / 'B-root-V5R31.bin',
        header_path=destination / 'B-header-LAST-V5R31-8B4.bin')
    report = engine.validate_bundle(bundle)
    require(report.ok and report.kernel_match and report.rootfs_match, str(report.errors))
    raw_report = engine.validate_bundle(engine.FirmwareBundle('raw', 'raw80', 'V5R31', '8B4', raw_path=destination / 'B-FINAL-V5R31-8B4.raw'))
    require(raw_report.ok, str(raw_report.errors))
    checked_props, _ = fitlib.parse_fit(fit)
    require(checked_props['/images/kernel-1:data'] == kernel_program, 'Kernel program was changed')
    import lzma
    checks = {'profile': '8B4', 'baseline': 'V5R31 / Kernel #2260', 'offline_validated': True,
              'hardware_boot_tested': False, 'flashed': False, 'published': False,
              'stock_zip_sha256': STOCK_ZIP_SHA256, 'stock_prefix_sha256': STOCK_PREFIX_SHA256,
              'kernel_program_unchanged': True, 'rootfs_unchanged': root_update is None,
              'rootfs_update': root_update,
              'kernel_image_sha256': sha(lzma.decompress(kernel_program)),
              'dtb_changes': changes, 'encrypted_fit_bytes': encrypted_len,
              'kernel_extent_headroom': prof.len_kernel - 32 - encrypted_len,
              'a_slot_read_only': True, 'overlay_physical': '0x09840000+0x00fc0000',
              'web_uboot_available': False,
              'files': {n: {'bytes': len(b), 'sha256': sha(b), 'crc32': f'{zlib.crc32(b):08x}'} for n, b in blobs.items()}}
    (destination / 'MANIFEST-8B4.json').write_text(json.dumps(checks, indent=2) + '\n', encoding='utf-8')
    return checks

def main():
    p = argparse.ArgumentParser(description='Offline 8B4 adaptation of pinned V5R31 artifacts; no device I/O')
    p.add_argument('stock_zip', type=Path)
    p.add_argument('baseline', type=Path)
    p.add_argument('destination', type=Path)
    p.add_argument('--rootfs-update', type=Path, help='Roundtrip-verified root8.bin with sibling ROOTFS-UPDATE.json')
    args = p.parse_args()
    print(json.dumps(build(args.stock_zip, args.baseline, args.destination, args.rootfs_update), indent=2))

if __name__ == '__main__':
    main()
