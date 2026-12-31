# SPDX-License-Identifier: GPL-2.0-only
"""Prepare an isolated SR7410 #2263 tree with all unified V5R35 source fixes.

Applies the V5R34 #2262 unified tree plus Issue 26 intra-BSS fix
(sta_rsp6b_flags = 0x00 while keeping z6b=1 uplink hardware offload active)
over the reconstructed base tree without modifying the local checkout.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'kernel-build/v5r35-2263/SOURCE.json'
SPEC = importlib.util.spec_from_file_location('prepare_ipv6_kernel', Path(__file__).with_name('prepare_ipv6_kernel.py'))
base_prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(base_prepare)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_sources(root=ROOT, manifest_path=MANIFEST):
    root = Path(root)
    manifest = json.loads(Path(manifest_path).read_text())
    expected = set(manifest['baseline_sources'])
    if not expected or expected != set(manifest['modified_sources']):
        raise ValueError('Unexpected V5R35 unified source set')
    for name, digest in manifest['modified_sources'].items():
        path = root / 'kernel-sources' / name
        if path.is_symlink() or sha(path) != digest:
            raise ValueError('V5R35 unified source checksum mismatch: ' + name)
    return manifest


def prepare(base, destination):
    manifest = verify_sources()
    destination = Path(destination).resolve()
    result = base_prepare.prepare(base, destination)
    for name, digest in manifest['baseline_sources'].items():
        if sha(destination / name) != digest:
            raise ValueError('Unexpected reconstructed baseline source: ' + name)
    for name in sorted(manifest['modified_sources']):
        shutil.copyfile(ROOT / 'kernel-sources' / name, destination / name)
    result.update(v5r35_sources_applied=True,
                  kernel_build_label=manifest['kernel_build_label'],
                  hardware_qualified=False,
                  flashable_firmware_created=False)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.base, args.destination), indent=2))
