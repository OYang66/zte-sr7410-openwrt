# SPDX-License-Identifier: GPL-2.0-only
"""Apply the #2260-only IPv6 ABI repair to an OFFLINE RootFS directory.

No SSH, MTD access, module unloading or live-router modification. The supplied
Image must be the exact V5R31 Image; the old module must be the published module
(or the same repaired module). Do not apply to a new policy-routing kernel.
"""
import argparse
import hashlib
import os
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
IMAGE_SHA = 'dca46f4b8100916c7d4f62060a02f77c39d9e6540cfde5b64fb7a5bed06781d3'
OLD_SHA = '538a359edb559986cf8e26004735729c46bafb21921ffa04436561976b19012f'
NEW_SHA = '5064155bff2ad8a3f5975fab6441fd2486f35a6846da6aae3318f898235c172e'
RELATIVE = Path('lib/modules/6.18.38+/nf_defrag_ipv6.ko')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate(image, old, repaired):
    if digest(image) != IMAGE_SHA:
        raise ValueError('Not the exact V5R31/#2260 Image; refusing module-only patch')
    if digest(old) not in (OLD_SHA, NEW_SHA):
        raise ValueError('Unknown existing nf_defrag_ipv6 module')
    if digest(repaired) != NEW_SHA:
        raise ValueError('Repaired module checksum mismatch')


def apply(image, root):
    image, root = Path(image).resolve(), Path(root).resolve()
    if root == Path('/') or root == Path(root.anchor):
        raise ValueError('Refusing to modify the running system root')
    target = root / RELATIVE
    # Reject escaping/symlinked destinations in offline filesystems.
    if target.is_symlink() or target.resolve() != target or not target.is_file():
        raise ValueError('Module destination missing or symlinked')
    repaired = (ROOT / 'hotfixes/ipv6-2260/nf_defrag_ipv6.ko').read_bytes()
    validate(image.read_bytes(), target.read_bytes(), repaired)
    if digest(target.read_bytes()) == NEW_SHA:
        return 'already repaired'
    # Write a complete file, then atomically replace it. Never half-write a module.
    fd, temporary = tempfile.mkstemp(prefix='.nf_defrag_ipv6.', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(repaired)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return 'offline RootFS repaired'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('root', type=Path)
    args = parser.parse_args()
    print(apply(args.image, args.root))
