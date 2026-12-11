import builtins
import hashlib
import importlib.util
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('fit_engine', REPO/'tools/sr7410-ssh-flasher/firmware_engine.py')
engine = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = engine
spec.loader.exec_module(engine)


def fixture(missing=None, corrupt=None, algorithm=b'sha256\0', digest_size=32):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    names = [b'data\0',b'algo\0',b'value\0']
    strings = b''.join(names)
    offsets = {name.rstrip(b'\0').decode():sum(map(len,names[:i])) for i,name in enumerate(names)}
    def pad(data): return data+b'\0'*(-len(data)%4)
    def node(name): return struct.pack('>I',1)+pad(name.encode()+b'\0')
    def prop(name,data): return struct.pack('>III',3,len(data),offsets[name])+pad(data)
    end = struct.pack('>I',2)
    tree = node('')+node('images')
    for name in ['kernel-1','fdt-1']:
        data = ('fixture-'+name).encode()
        digest = hashlib.sha256(data).digest()[:digest_size]
        if corrupt == name: digest = bytes([digest[0]^1])+digest[1:]
        tree += node(name)+prop('data',data)
        if missing != name:
            tree += node('hash-1')+prop('algo',algorithm)+prop('value',digest)+end
        tree += end
    tree += end+end+struct.pack('>I',9)
    off = 56
    total = off+len(tree)+len(strings)
    header = struct.pack('>10I',0xd00dfeed,total,off,off+len(tree),40,17,16,0,len(strings),len(tree))
    fit = header+b'\0'*16+tree+strings
    fit += b'\0'*(-len(fit)%16)
    enc = Cipher(algorithms.AES(engine.ZTE_KERNEL_AES_KEY),modes.ECB()).encryptor()
    return enc.update(fit)+enc.finalize()


class FitValidation(unittest.TestCase):
    def test_valid_kernel_and_fdt_hashes(self):
        self.assertEqual(engine._verify_encrypted_fit_hashes(fixture()),[])
    def test_kernel_hash_corruption_is_rejected(self):
        self.assertTrue(engine._verify_encrypted_fit_hashes(fixture(corrupt='kernel-1')))
    def test_fdt_hash_corruption_is_rejected(self):
        self.assertTrue(engine._verify_encrypted_fit_hashes(fixture(corrupt='fdt-1')))
    def test_missing_kernel_hash_is_rejected(self):
        self.assertTrue(engine._verify_encrypted_fit_hashes(fixture(missing='kernel-1')))
    def test_missing_fdt_hash_is_rejected(self):
        self.assertTrue(engine._verify_encrypted_fit_hashes(fixture(missing='fdt-1')))
    def test_wrong_hash_algorithm_is_rejected(self):
        self.assertTrue(engine._verify_encrypted_fit_hashes(fixture(algorithm=b'md5\0')))
    def test_truncated_digest_is_rejected(self):
        self.assertTrue(engine._verify_encrypted_fit_hashes(fixture(digest_size=31)))
    def test_short_and_unaligned_ciphertexts_are_rejected(self):
        for data in [b'',b'a'*16,b'a'*65]:
            with self.subTest(length=len(data)):
                self.assertTrue(engine._verify_encrypted_fit_hashes(data))
    def test_missing_crypto_dependency_fails_closed(self):
        data = fixture()
        original = builtins.__import__
        def missing(name,*args,**kwargs):
            if name.startswith('cryptography'): raise ImportError('fixture dependency unavailable')
            return original(name,*args,**kwargs)
        with patch('builtins.__import__',side_effect=missing):
            self.assertTrue(engine._verify_encrypted_fit_hashes(data))


if __name__ == '__main__':
    unittest.main(verbosity=2)
