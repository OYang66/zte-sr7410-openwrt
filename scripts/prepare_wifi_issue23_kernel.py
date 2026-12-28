# SPDX-License-Identifier: GPL-2.0-only
"""Prepare an isolated SR7410 tree with the Issue 23 Wi-Fi source fixes.

Does NOT build, flash, install modules, or overwrite the local base checkout.
The original Issue 17 reconstruction remains unchanged for reproducibility.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'kernel-build/issue23-wifi/SOURCE.json'
SPEC = importlib.util.spec_from_file_location('prepare_ipv6_kernel', Path(__file__).with_name('prepare_ipv6_kernel.py'))
base_prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(base_prepare)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_sources(root=ROOT, manifest_path=MANIFEST):
    root = Path(root)
    manifest = json.loads(Path(manifest_path).read_text())
    expected = {'drivers/net/wireless/ath/ath12k/mac.c',
                'drivers/net/ethernet/zte/zx279133-offload.c',
                'drivers/net/ethernet/zte/zx279133-woe.c'}
    if set(manifest['baseline_sources']) != expected or set(manifest['modified_sources']) != expected:
        raise ValueError('Unexpected Issue 23 source set')
    for name, digest in manifest['modified_sources'].items():
        path = root / 'kernel-sources' / name
        if path.is_symlink() or sha(path) != digest:
            raise ValueError('Issue 23 source checksum mismatch: ' + name)
    return manifest


def prepare(base, destination):
    manifest = verify_sources()
    destination = Path(destination).resolve()
    # Checksums for config, NPU firmware, patch/archive and fresh clone are
    # enforced by the original preparation step. No changes to the base tree.
    result = base_prepare.prepare(base, destination)
    for name, digest in manifest['baseline_sources'].items():
        if sha(destination / name) != digest:
            raise ValueError('Unexpected reconstructed Wi-Fi baseline: ' + name)
    for name in sorted(manifest['modified_sources']):
        shutil.copyfile(ROOT / 'kernel-sources' / name, destination / name)
    result.update(issue23_sources_applied=True, hardware_qualified=False,
                  flashable_firmware_created=False)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.base, args.destination), indent=2))
