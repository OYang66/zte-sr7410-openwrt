# SPDX-License-Identifier: GPL-2.0-only
"""Build an IPv6-capable SR7410 Image and ALL in-tree modules as one ABI set.

Requires a dedicated, fully patched kernel tree. Does not flash any device.
Third-party modules must be rebuilt against the exported Module.symvers before
packaging; no existing RootFS modules are copied by this script.
"""
import argparse
import gzip
import hashlib
import importlib.util
import json
import lzma
import os
from pathlib import Path
import shutil
import subprocess

SPEC = importlib.util.spec_from_file_location('ipv6_abi', Path(__file__).with_name('ipv6_abi.py'))
abi = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(abi)

REQUIRED = {'IPV6': 'y', 'IPV6_MULTIPLE_TABLES': 'y', 'IPV6_SUBTREES': 'y',
            'NF_DEFRAG_IPV6': 'm', 'IKCONFIG': 'y', 'IKCONFIG_PROC': 'y',
            'ZTE_ZX279133_ETH': 'y', 'PCIE_ZX279133': 'y',
            'RESET_SR7410_PCIE': 'y', 'ZX279133_WATCHDOG': 'y',
            'MTD_SPI_NAND': 'y', 'KALLSYMS': 'y', 'ATH12K': 'm',
            'NETFILTER_INGRESS': 'y', 'NF_FLOW_TABLE': 'm',
            'EXTRA_FIRMWARE': '"zte/zx279133/mcode_intel.bin"',
            'EXTRA_FIRMWARE_DIR': '"firmware"'}
MICROCODE_SHA = '7ec46f2ac2666aac9b2c8ed43778c95cdde59e3d774b7c020abda82f92c08ffa'


def config_values(text):
    return dict(line.split('=', 1) for line in text.splitlines()
                if line.startswith('CONFIG_') and '=' in line)


def validate_config(text):
    values = config_values(text)
    for name, wanted in REQUIRED.items():
        if values.get('CONFIG_' + name) != wanted:
            raise ValueError(f'Required CONFIG_{name}={wanted} missing')
    return values


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def core_symbols(text):
    lines = [line for line in text.splitlines()
             if len(line.split()) >= 4 and line.split()[2] == 'vmlinux']
    if not lines:
        raise ValueError('No core symbols in final full-tree Module.symvers')
    return '\n'.join(lines) + '\n'


def build(kernel, output, jobs=4, cross='aarch64-linux-gnu-', build_version='2262'):
    kernel, output = Path(kernel).resolve(), Path(output).resolve()
    if output == kernel or kernel in output.parents or output in kernel.parents:
        raise ValueError('Output must be outside the kernel tree')
    before = (kernel / '.config').read_bytes()
    validate_config(before.decode())
    microcode = kernel / 'firmware/zte/zx279133/mcode_intel.bin'
    if not microcode.is_file() or sha(microcode) != MICROCODE_SHA:
        raise ValueError('Required verified NPU microcode missing from kernel source')
    output.mkdir(parents=True, exist_ok=False)
    env = os.environ.copy()
    env.update(KBUILD_BUILD_USER='builder', KBUILD_BUILD_HOST='sr7410-builder',
               KBUILD_BUILD_TIMESTAMP='2026-12-26 00:00:00 UTC',
               KBUILD_BUILD_VERSION=str(build_version))
    # Full-tree modpost must resolve every symbol. Never KBUILD_MODPOST_WARN=1.
    env.pop('KBUILD_MODPOST_WARN', None)
    env.pop('KBUILD_EXTRA_SYMBOLS', None)
    command = ['make', 'ARCH=arm64', 'CROSS_COMPILE=' + cross, '-j' + str(jobs)]
    with (output / 'build.log').open('wb') as log:
        subprocess.run(command + ['Image', 'modules'], cwd=kernel, env=env,
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    after = (kernel / '.config').read_bytes()
    if before != after:
        raise ValueError('Configuration changed during build; inspect and rebuild')
    validate_config(after.decode())
    image = kernel / 'arch/arm64/boot/Image'
    # Missing embedded config or unexpectedly changed kernel release is fatal.
    raw = image.read_bytes()
    begin = raw.find(b'IKCFG_ST')
    end = raw.find(b'IKCFG_ED', begin + 8)
    if begin < 0 or end < 0 or gzip.decompress(raw[begin + 8:end]) != after:
        raise ValueError('Image does not contain its exact final config')
    compressed = lzma.compress(raw, format=lzma.FORMAT_ALONE, filters=[{
        'id': lzma.FILTER_LZMA1, 'preset': 9 | lzma.PRESET_EXTREME,
        'lc': 4, 'lp': 0, 'pb': 2, 'dict_size': 16 * 1024 * 1024}])
    # Conservative 6B3 preflight only. The final FIT/DTB/encrypted package must
    # also undergo the exact geometry checks before any flashing qualification.
    if len(compressed) > 0x520000 - 0x20 - 21000:
        raise ValueError('Compressed Image exceeds conservative 6B3 kernel capacity')
    (output / 'Image.lzma').write_bytes(compressed)
    release = (kernel / 'include/config/kernel.release').read_text().strip()
    if release != '6.18.38+':
        raise ValueError('Unexpected kernel release: ' + release)
    layout = abi.probe_layout(kernel, output / 'abi', cross)
    module = kernel / 'net/ipv6/netfilter/nf_defrag_ipv6.ko'
    disasm = abi.verify_expire_access(module, layout, cross)
    (output / 'abi/nf_ct_frag6_expire.txt').write_text(disasm)
    # Compare the built-in reassembly path against the same module layout.
    core = subprocess.run([cross + 'objdump', '-d', '--disassemble=ip6_frag_expire',
                           str(kernel / 'vmlinux')], check=True,
                          capture_output=True, text=True).stdout
    (output / 'abi/ip6_frag_expire.txt').write_text(core)
    for offset in [layout['net_device_ip6_ptr'], layout['inet6_dev_stats_ipv6']]:
        if f'#{offset}]' not in core:
            raise ValueError('Built-in IPv6 path does not match module layout')
    symbols = subprocess.run([cross + 'nm', str(kernel / 'vmlinux')],
                             check=True, capture_output=True, text=True).stdout
    if ' fib6_rules_init' not in symbols:
        raise ValueError('IPv6 policy routing not linked into Image')
    installed = output / 'installed'
    with (output / 'install.log').open('wb') as log:
        subprocess.run(command + ['INSTALL_MOD_PATH=' + str(installed),
                                  'INSTALL_MOD_STRIP=1', 'modules_install'],
                       cwd=kernel, env=env, stdout=log,
                       stderr=subprocess.STDOUT, check=True)
    for name, source in {'Image': image, 'kernel.config': kernel / '.config',
                         'Module.symvers': kernel / 'Module.symvers'}.items():
        shutil.copy2(source, output / name)
    # A combined Image/modules build emits Module.symvers; vmlinux.symvers may
    # be absent or stale from an earlier Image-only build. Derive it, never reuse.
    (output / 'vmlinux.symvers').write_text(core_symbols((kernel / 'Module.symvers').read_text()))
    modules = sorted(installed.rglob('*.ko'))
    if not modules:
        raise ValueError('No installed modules')
    manifest = {'kernel_build': int(build_version), 'kernel_release': release,
                'config_sha256': sha(output / 'kernel.config'),
                'image_sha256': sha(output / 'Image'),
                'image_lzma_sha256': sha(output / 'Image.lzma'),
                'image_lzma_size': len(compressed), 'layout': layout,
                'module_count': len(modules),
                'modules': {str(p.relative_to(installed)): sha(p) for p in modules},
                'external_modules_rebuilt': False, 'firmware_packaged': False,
                'hardware_qualified': False, 'router_writes': 0}
    (output / 'BUILD.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kernel', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--cross', default='aarch64-linux-gnu-')
    parser.add_argument('--build-version', default='2262')
    args = parser.parse_args()
    if args.jobs < 1 or args.jobs > 64:
        parser.error('jobs must be 1..64')
    print(json.dumps(build(args.kernel, args.output, args.jobs, args.cross, args.build_version), indent=2))
