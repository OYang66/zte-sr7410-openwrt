# SPDX-License-Identifier: GPL-2.0-only
"""Prepare the exact issue-17 kernel sources from a LOCAL matching base repo.

Makes a fresh local clone; leaves the input checkout unchanged. Applies only
checksummed source archives and the exact tested configuration. Does not build,
connect to a router, or access MTD. The local base must remain available because
its Git objects are shared by the new clone.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / 'kernel-build/issue17-2261'
CONFIG = ROOT / 'configs/sr7410-kernel-2261.config'
FIRMWARE = ROOT / 'kernel-sources/firmware/zte/zx279133/mcode_intel.bin'
FIRMWARE_DESTINATION = Path('firmware/zte/zx279133/mcode_intel.bin')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_inputs(bundle=BUNDLE, config=CONFIG, firmware=FIRMWARE):
    bundle, config = Path(bundle), Path(config)
    manifest = json.loads((bundle / 'SOURCE.json').read_text())
    for file, key in [('kernel-source.patch', 'source_patch_sha256'),
                      ('additional-source.tar.gz', 'source_archive_sha256')]:
        if sha(bundle / file) != manifest[key]:
            raise ValueError('Source bundle checksum mismatch: ' + file)
    if sha(config) != manifest['configuration_sha256']:
        raise ValueError('Kernel configuration checksum mismatch')
    if sha(firmware) != manifest['firmware_sha256']:
        raise ValueError('NPU microcode checksum mismatch')
    with tarfile.open(bundle / 'additional-source.tar.gz') as archive:
        names = []
        for member in archive.getmembers():
            path = Path(member.name)
            if (not member.isfile() or path.is_absolute() or '..' in path.parts
                    or path.suffix not in ('.c', '.h')):
                raise ValueError('Unsafe extra source archive member')
            names.append(member.name)
        if sorted(names) != sorted(manifest['untracked_sources']) or len(set(names)) != len(names):
            raise ValueError('Unexpected extra source archive contents')
    return manifest


def prepare(base, destination):
    manifest = verify_inputs()
    base, destination = Path(base).resolve(), Path(destination).resolve()
    if not base.is_dir() or destination.exists():
        raise ValueError('Need a local base repository and a new destination')
    commit = manifest['base_commit']
    found = subprocess.check_output(['git', '-C', str(base), 'rev-parse', commit + '^{commit}'], text=True).strip()
    if found != commit:
        raise ValueError('Base commit is not present')
    subprocess.run(['git', 'clone', '--shared', '--no-checkout', str(base), str(destination)], check=True)
    subprocess.run(['git', '-C', str(destination), 'checkout', '--detach', commit], check=True)
    patch = str(BUNDLE / 'kernel-source.patch')
    subprocess.run(['git', '-C', str(destination), 'apply', '--check', patch], check=True)
    subprocess.run(['git', '-C', str(destination), 'apply', patch], check=True)
    with tarfile.open(BUNDLE / 'additional-source.tar.gz') as archive:
        for member in archive.getmembers():
            if (destination / member.name).exists():
                raise ValueError('Extra source would overwrite a base file')
        archive.extractall(destination, filter='data')
    if (destination / '.config').exists():
        raise ValueError('Unexpected existing configuration in fresh source clone')
    microcode = destination / FIRMWARE_DESTINATION
    if microcode.exists() or microcode.is_symlink():
        raise ValueError('Unexpected existing microcode in source clone')
    microcode.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIRMWARE, microcode)
    shutil.copyfile(CONFIG, destination / '.config')
    return {'base_commit': commit, 'source_prepared': True, 'router_operations': 0}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.base, args.destination), indent=2))
