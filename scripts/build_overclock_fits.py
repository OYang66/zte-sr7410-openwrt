"""Build RAM-test FITs with guarded overclock DTBs and an unchanged stable Image."""
import argparse
import hashlib
import importlib.util
import json
import lzma
from pathlib import Path
import re
import struct
import sys

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('sr7410_fit', REPO / 'scripts/mkfit_lzma.py')
fitlib = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fitlib)
HIGH_OPPS = {1100000000: 865000, 1200000000: 873000, 1300000000: 873000, 1400000000: 881000}
STABLE_IMAGE_SHA256 = 'f3c782e420c901e637898af5ec15309c3156b6635a47deb2e04f261433121e08'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_kernel_program(image):
    digest = hashlib.sha256(image).hexdigest()
    require(digest == STABLE_IMAGE_SHA256, 'Unknown stable kernel Image; refusing to assume its governor or clock support')
    return digest


def u32(value):
    require(len(value) == 4, 'Expected a single 32-bit cell')
    return struct.unpack('>I', value)[0]


def validate_dtb(baseline, candidate):
    before, _ = fitlib.parse_fit(baseline)
    after, _ = fitlib.parse_fit(candidate)
    high_prefixes = tuple(f'/opp-table-cpu/opp-{hz}:' for hz in HIGH_OPPS)
    changes = {
        '/opp-table-cpu/opp-1000000000:opp-suspend',
        '/cpus/cpu@0:assigned-clocks',
        '/cpus/cpu@0:assigned-clock-rates',
        '/soc/watchdog@14f09000:status',
        '/soc/watchdog@14f09000:timeout-sec',
    }
    for name in before.keys() | after.keys():
        if name in changes or name.startswith(high_prefixes):
            continue
        require(before.get(name) == after.get(name), f'Unrelated DT property changed: {name}')
    frequencies = []
    for name, value in after.items():
        if re.fullmatch(r'/opp-table-cpu/opp-\d+:opp-hz', name):
            require(len(value) == 8, 'OPP frequency must have two cells')
            frequencies.append(struct.unpack('>Q', value)[0])
    require(sorted(frequencies) == [500000000, 688128000, 900000000, 1000000000, *HIGH_OPPS], 'Unexpected CPU OPP list')
    for hz, voltage in HIGH_OPPS.items():
        prefix = f'/opp-table-cpu/opp-{hz}:'
        require(after.get(prefix + 'opp-hz') == struct.pack('>Q', hz), f'Wrong OPP frequency: {hz}')
        require(u32(after.get(prefix + 'opp-microvolt', b'')) == voltage, f'Wrong OPP voltage: {hz}')
        require(prefix + 'turbo-mode' not in after, 'High OPP must be visible to the guarded controller')
    require(after.get('/opp-table-cpu/opp-1000000000:opp-suspend') == b'', 'Suspend must use the safe 1 GHz OPP')
    require(after.get('/cpus/cpu@0:assigned-clocks') == before['/cpus/cpu@0:clocks'], 'Wrong assigned CPU clock')
    require(u32(after.get('/cpus/cpu@0:assigned-clock-rates', b'')) == 1000000000, 'Boot clock must remain 1 GHz')
    require(after.get('/soc/watchdog@14f09000:status') == b'okay\0', 'Hardware watchdog0 must be enabled')
    require(u32(after.get('/soc/watchdog@14f09000:timeout-sec', b'')) == 30, 'Watchdog timeout must be 30 seconds')
    require(after.get('/soc/watchdog@14f0a000:status') == b'disabled\0', 'Watchdog1 must stay disabled')
    voltages = struct.unpack('>' + 'I' * (len(after['/soc/regulator-cpu:voltage-table']) // 4), after['/soc/regulator-cpu:voltage-table'])[::2]
    require(set(HIGH_OPPS.values()) <= set(voltages), 'OPP voltage is not in the existing regulator table')
    return len(frequencies)


def rebuild_fit(original, dtb):
    properties, _ = fitlib.parse_fit(original)
    properties['/images/fdt-1:data'] = dtb
    properties['/images/fdt-1/hash-1:value'] = hashlib.sha256(dtb).digest()
    require(properties.get('/images/fdt-1/hash-1:algo') == b'sha256\0', 'Expected baseline FDT SHA256 hash')
    tree = {'props': {}, 'children': {}}
    for key, value in properties.items():
        path, name = key.rsplit(':', 1)
        node = tree
        for part in path.split('/'):
            if part:
                node = node['children'].setdefault(part, {'props': {}, 'children': {}})
        node['props'][name] = value
    builder = fitlib.FdtBuilder()

    def emit(name, node):
        builder.begin(name)
        for key, value in node['props'].items():
            builder.prop(key, value)
        for child_name, child in node['children'].items():
            emit(child_name, child)
        builder.end()

    emit('', tree)
    result = builder.finish(0, '')
    checked, _ = fitlib.parse_fit(result)
    require(checked == properties, 'FIT property roundtrip failed')
    require(checked['/images/kernel-1:data'] == fitlib.parse_fit(original)[0]['/images/kernel-1:data'], 'Stable kernel program changed')
    for node in ['kernel-1', 'fdt-1']:
        prefix = f'/images/{node}'
        require(checked[prefix + '/hash-1:algo'] == b'sha256\0', 'Expected SHA256 hash')
        require(hashlib.sha256(checked[prefix + ':data']).digest() == checked[prefix + '/hash-1:value'], f'{node} hash failed')
    return result


def extract(baseline, destination):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    spec = importlib.util.spec_from_file_location('sr7410_engine', REPO / 'tools/sr7410-ssh-flasher/firmware_engine.py')
    engine = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = engine
    spec.loader.exec_module(engine)
    destination.mkdir(exist_ok=False, parents=True)
    image_hashes = []
    for profile in ['6B3', '7B4']:
        header = engine.parse_header_bytes((baseline / f'B-header-V5R17-{profile}.bin').read_bytes())
        require(header.is_valid and header.profile_id == profile, 'Invalid baseline header')
        kernel = (baseline / f'B-kernel-V5R17-{profile}.bin').read_bytes()
        require(engine._validate_kernel_bytes(kernel, header)[0], 'Baseline encrypted kernel failed validation')
        payload = kernel[32:32 + header.kernel_len]
        decryptor = Cipher(algorithms.AES(engine.ZTE_KERNEL_AES_KEY), modes.ECB()).decryptor()
        decoded = decryptor.update(payload) + decryptor.finalize()
        total = struct.unpack_from('>I', decoded, 4)[0]
        original = decoded[:total]
        properties, _ = fitlib.parse_fit(original)
        require(properties['/images/kernel-1:compression'] == b'lzma\0', 'Expected LZMA kernel')
        image = lzma.decompress(properties['/images/kernel-1:data'])
        (destination / f'baseline-{profile}.fit').write_bytes(original)
        (destination / f'baseline-{profile}.dtb').write_bytes(properties['/images/fdt-1:data'])
        (destination / f'baseline-{profile}.Image').write_bytes(image)
        image_hashes.append(validate_kernel_program(image))
    require(len(set(image_hashes)) == 1, 'Profiles do not share the same stable kernel program')
    print('Both encrypted baseline kernels validated; stable Image SHA256:', image_hashes[0])


def assemble(inputs, destination):
    destination.mkdir(exist_ok=False, parents=True)
    files = {}
    image_hashes = []
    for profile in ['6B3', '7B4']:
        original = (inputs / f'baseline-{profile}.fit').read_bytes()
        original_properties, _ = fitlib.parse_fit(original)
        image = lzma.decompress(original_properties['/images/kernel-1:data'])
        require(image == (inputs / f'baseline-{profile}.Image').read_bytes(), 'Baseline Image does not match its FIT')
        image_hashes.append(validate_kernel_program(image))
        baseline_dtb = (inputs / f'baseline-{profile}.dtb').read_bytes()
        dtb = (inputs / f'overclock-{profile}.dtb').read_bytes()
        validate_dtb(baseline_dtb, dtb)
        result = rebuild_fit(original, dtb)
        require(len(result) < 0x520000, 'FIT exceeds the smallest kernel slot')
        for name, data in [(f'SR7410-Overclock-RAM-{profile}.fit', result), (f'SR7410-Overclock-{profile}.dtb', dtb)]:
            (destination / name).write_bytes(data)
            files[name] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    require(len(set(image_hashes)) == 1, 'Profile kernel programs differ')
    manifest = {
        'purpose': 'experimental RAM-test FITs; not encrypted B-slot or Web upgrade images',
        'kernel_program_unchanged': True,
        'kernel_image_sha256': image_hashes[0],
        'cpu_overclock_khz': [1100000, 1200000, 1300000, 1400000],
        'boot_frequency_khz': 1000000,
        'watchdog0_enabled': True, 'watchdog_timeout_seconds': 30,
        'unrelated_dtb_properties_unchanged': True,
        'fit_sha256_verified': True,
        'hardware_tested': False, 'flashed': False,
        'requires_guarded_cpu_controller': True,
        'files': files,
    }
    (destination / 'MANIFEST.json').write_bytes((json.dumps(manifest, indent=2) + '\n').encode())
    print(json.dumps(manifest, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('extract')
    p.add_argument('baseline', type=Path)
    p.add_argument('destination', type=Path)
    p = sub.add_parser('assemble')
    p.add_argument('inputs', type=Path)
    p.add_argument('destination', type=Path)
    args = parser.parse_args()
    if args.command == 'extract':
        extract(args.baseline, args.destination)
    else:
        assemble(args.inputs, args.destination)


if __name__ == '__main__':
    main()
