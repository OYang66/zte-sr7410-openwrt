"""Check compiled C and native shell UTF-8 validators against the same byte vectors.

Run: python -I tests/test_mesh_utf8.py <compiled-codec-exe>
The hexdump stub only emits input bytes; the real project awk performs validation.
"""
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]


def vectors():
    good = [b'', b'plain ASCII', '中兴家庭网络'.encode(), '家庭-5G'.encode(), 'é'.encode(),
            '😀'.encode(), b'quoted"\\=text', b'\xc2\xa0', b'\xe0\xa0\x80',
            b'\xed\x9f\xbf', b'\xee\x80\x80', b'\xf0\x90\x80\x80', b'\xf4\x8f\xbf\xbf']
    bad = [b'\x00', b'\n', b'\r', b'\t', b'\x1f', b'\x7f', b'\xc2\x80', b'\xc2\x9f',
           b'\x80', b'\xbf', b'\xc0\xaf', b'\xc1\xbf', b'\xc2', b'\xe0\x80\x80',
           b'\xe1\x80', b'\xed\xa0\x80', b'\xed\xbf\xbf', b'\xf0\x80\x80\x80',
           b'\xf4\x90\x80\x80', b'\xf5\x80\x80\x80', b'\xff', b'\xe1A\x80',
           ' '.encode(), ' '.encode(), b'valid\nradio1.ssid=injected']
    result = [(value, True) for value in good] + [(value, False) for value in bad]
    rng = random.Random(7410)
    for _ in range(300):
        value = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 16)))
        try:
            text = value.decode('utf-8', 'strict')
            expected = all(not (ord(c) < 32 or 127 <= ord(c) <= 159 or ord(c) in (0x2028, 0x2029)) for c in text)
        except UnicodeError:
            expected = False
        result.append((value, expected))
    return result


def main(codec):
    codec = Path(codec).resolve()
    shell = shutil.which('dash') or shutil.which('sh')
    if not shell:
        raise RuntimeError('Native dash/sh required')
    cases = vectors()
    with tempfile.TemporaryDirectory(prefix='mesh-utf8-codec-') as folder:
        root = Path(folder)
        helper = (REPO / 'files/usr/libexec/zte-mesh/utf8-text').read_text(encoding='utf-8')
        script = root / 'validate.sh'
        script.write_text('hexdump() { "$UTF8_PYTHON" -I "$UTF8_HARNESS" --hexdump; }\n' + helper + '\nvalue=$("$UTF8_PYTHON" -I "$UTF8_HARNESS" --bytes "$1"; printf .); value=${value%.}; utf8_text "$value"\n', encoding='utf-8', newline='\n')
        python = sys.executable
        if os.name == 'nt':
            python = subprocess.check_output(['cygpath', '-u', python], text=True).strip()
        env = dict(os.environ, UTF8_PYTHON=python, UTF8_HARNESS=str(Path(__file__).resolve()), LC_ALL='C', BASH_ENV='', ENV='')
        shell_count = 0
        for i, (value, expected) in enumerate(cases):
            result = subprocess.run([str(codec)], input=value, capture_output=True, timeout=10)
            if result.returncode != (0 if expected else 1):
                raise AssertionError(('C', i, value.hex(), expected, result.returncode, result.stderr))
            # POSIX arguments cannot carry NUL; the C validator still exercises these vectors.
            if b'\x00' not in value:
                result = subprocess.run([shell, str(script), value.hex()], env=env, cwd=root, capture_output=True, timeout=10)
                if result.returncode != (0 if expected else 1):
                    raise AssertionError(('shell', i, value.hex(), expected, result.returncode, result.stderr))
                shell_count += 1
        print(json.dumps({'c_vectors_passed': len(cases), 'shell_vectors_passed': shell_count, 'seed': 7410}))


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1] == '--hexdump':
        sys.stdout.buffer.write(b''.join(str(byte).encode() + b'\n' for byte in sys.stdin.buffer.read()))
    elif len(sys.argv) == 3 and sys.argv[1] == '--bytes':
        sys.stdout.buffer.write(bytes.fromhex(sys.argv[2]))
    elif len(sys.argv) == 2:
        main(sys.argv[1])
    else:
        raise SystemExit(__doc__)
