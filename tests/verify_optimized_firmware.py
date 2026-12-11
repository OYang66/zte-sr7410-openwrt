import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import unittest

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('engine',REPO/'tools/sr7410-ssh-flasher/firmware_engine.py')
engine = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = engine
spec.loader.exec_module(engine)


def check(folder):
    root = Path(folder)
    paths = [root/'B-kernel-V5R17-Opt-7B4.bin',root/'B-root-V5R17-Opt.bin',root/'B-header-V5R17-Opt-7B4.bin']
    bundle = engine.FirmwareBundle('optimized','manual','V5R17-Opt','7B4',kernel_path=paths[0],root_path=paths[1],header_path=paths[2])
    result = engine.validate_bundle(bundle)
    assert result.ok and result.kernel_match and result.rootfs_match, result.errors
    assert result.header_info.profile_id == '7B4'
    original = root.parent.parent.parent/'final-release/test-v5r16-full/B-kernel-V5R16-7B4.bin'
    if original.exists(): assert paths[0].read_bytes() == original.read_bytes()
    web = (root/'SR7410-WEB-7B4-V5R17-Opt-KeepConfig.bin').read_bytes()
    values = struct.unpack_from('<12I',web)
    assert values[:3] == (0x34375253,0x31424557,0xa8c44231)
    assert values[3] == len(web) and values[10] == 1 and values[11] == 0
    assert hashlib.sha256(web[80:]).digest() == web[48:80]
    end = 80
    for i,p in zip([4,6,8],paths):
        offset,length = values[i:i+2]
        assert offset == end and length == p.stat().st_size
        assert web[offset:offset+length] == p.read_bytes()
        end = offset+length
    assert end == len(web)
    return {'ok':True,'profile':'7B4','kernel_sha256':result.kernel_sha256,'rootfs_sha256':result.rootfs_sha256,
            'header_sha256':result.header_sha256,'rootfs_size':result.rootfs_size,
            'header_serial':result.header_info.version_serial,'encrypted_fit_verified':True,'web_sha256_verified':True}


if __name__ == '__main__':
    report = check(sys.argv[1])
    print(json.dumps(report,indent=2))
    if len(sys.argv) > 2: Path(sys.argv[2]).write_text(json.dumps(report,indent=2))
