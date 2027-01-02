#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests of the COMPLETE current C translation unit, not a Python port.

python -B tests/test_webflash_8b4.py
Requires local ziglang (Windows) or cc (POSIX). All MTD/proc/sys paths are
redirected to temporary files. Linux ABI stubs on Windows are fixture-only;
the production ARM64 build uses the real musl/Linux headers without any stub.
SR7410_WEBFLASH_SOURCE can point to a baseline for a negative-control run.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib

REPO = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get("SR7410_WEBFLASH_SOURCE", REPO / "src/webflash/sr7410_webflash.c"))
EB = 0x20000
PREFIX_LEN = 0x180000
STOCK_SHA = "78a726c652d244f720059a6ce1957c80a0b61c17ea57e743e0bfe9e1a3496ff6"
# Independent constants supplied by collected geometry; never parse the C table.
PROFILES = {
    "6B3": (0xc605f32e, 0x520000, 0x6a0000, 0x3540000, 0x3be0000, 0x1400000),
    "7B4": (0xa8c44231, 0x560000, 0x6e0000, 0x3840000, 0x3f20000, 0x10c0000),
    "8B4": (0x955e3c9c, 0x560000, 0x6e0000, 0x3940000, 0x4020000, 0xfc0000),
}

# These headers exist only in the temporary HOST test compilation directory.
WINDOWS_HEADERS = {
    "ioctl.h": "#define _IOR(t,n,s) (0x10000u+(n))\n#define _IOW(t,n,s) (0x20000u+(n))\n",
    "mount.h": "#define MS_RDONLY 1\n#define MS_REMOUNT 32\n#define MNT_DETACH 2\n",
    "statfs.h": "struct statfs { long f_type; };\n",
    "statvfs.h": "struct statvfs { unsigned long f_bavail, f_frsize; };\n",
    "sysmacros.h": "#define makedev(a,b) (((a)<<8)|(b))\n",
}

HARNESS = r'''#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/statvfs.h>
#include <sys/sysmacros.h>
#include <unistd.h>
#ifdef _WIN32
#include <io.h>
#ifndef S_IFBLK
#define S_IFBLK 0060000
#endif
#define fsync _commit
#else
#ifndef O_BINARY
#define O_BINARY 0
#endif
#endif
static unsigned int writable_opens, erases, writes, protected_writes;
static int device_fd[4096];
static const char *root;
static const char *mapped(const char *path, char *buf, size_t cap) {
    if (strcmp(path, "/proc/mtd") == 0) snprintf(buf, cap, "%s/proc_mtd", root);
    else if (strncmp(path, "/sys/class/mtd/", 15) == 0) {
        const char *id = path + 15;
        const char *slash = strchr(id, '/');
        if (!slash || strcmp(slash, "/flags") != 0) { errno=EPERM; return NULL; }
        snprintf(buf, cap, "%s/%.*s.flags", root, (int)(slash-id), id);
    } else if (strncmp(path, "/dev/", 5) == 0) {
        if (strchr(path+5, '/') || strncmp(path+5, "mtd", 3) != 0) { errno=EPERM; return NULL; }
        snprintf(buf, cap, "%s/%s", root, path+5);
    } else if (strncmp(path, "/proc/", 6) == 0 || strncmp(path, "/sys/", 5) == 0) {
        errno=EPERM; return NULL;
    } else return path;
    return buf;
}
static int fixture_open(const char *path, int flags, ...) {
    char buf[4096];
    mode_t mode = 0600;
    if (flags & O_CREAT) { va_list ap; va_start(ap, flags); mode=va_arg(ap, int); va_end(ap); }
    int device = strncmp(path, "/dev/", 5) == 0;
    if (device && (flags & O_ACCMODE) != O_RDONLY) {
        writable_opens++;
        if (strcmp(path,"/dev/mtd0")==0 || strcmp(path,"/dev/mtd4")==0 || strcmp(path,"/dev/mtd5")==0) {
            protected_writes++; errno=EPERM; return -1;
        }
    }
    const char *p = mapped(path,buf,sizeof(buf));
    if (!p) return -1;
    int fd=open(p,flags|O_BINARY,mode);
    if (fd >= 0 && fd < 4096) device_fd[fd]=device;
    return fd;
}
static FILE *fixture_fopen(const char *path, const char *mode) {
    char buf[4096]; const char *p=mapped(path,buf,sizeof(buf));
    return p ? fopen(p,mode) : NULL;
}
static int fixture_access(const char *path, int mode) {
    if (strncmp(path,"/lib/modules/",13)==0) return 0;
    char buf[4096]; const char *p=mapped(path,buf,sizeof(buf));
    return p ? access(p,mode) : -1;
}
static ssize_t fixture_pread(int fd, void *buf, size_t len, off_t off) {
    if (lseek(fd,off,SEEK_SET)<0) return -1;
    return read(fd,buf,(unsigned int)len);
}
static ssize_t fixture_pwrite(int fd, const void *buf, size_t len, off_t off) {
    if (fd>=0 && fd<4096 && device_fd[fd]) writes++;
    if (lseek(fd,off,SEEK_SET)<0) return -1;
    return write(fd,buf,(unsigned int)len);
}
static int fixture_ioctl(int fd, unsigned long req, void *arg);
static int fixture_statfs(const char *p, struct statfs *s) {
    (void)p; s->f_type=getenv("WF_NOT_RAMFS") ? 0x73717368 : 0x858458f6; return 0;
}
static int fixture_statvfs(const char *p, struct statvfs *s) {
    (void)p; memset(s,0,sizeof(*s)); s->f_bavail=65536; s->f_frsize=4096; return 0;
}
static int fixture_mount(const char *a,const char *b,const char *c,unsigned long d,const void *e) {
    (void)a;(void)b;(void)c;(void)d;(void)e; errno=EPERM; return -1;
}
static int fixture_umount(const char *a) { (void)a;errno=EPERM;return -1; }
static int fixture_umount2(const char *a,int b) { (void)a;(void)b;errno=EPERM;return -1; }
#ifdef _WIN32
static int fixture_mkdir(const char *p, mode_t m) { (void)m;return mkdir(p); }
static int fixture_lstat(const char *p, struct stat *s) {
    int rc=stat(p,s);
    if (rc==0 && getenv("WF_NONREG")) s->st_mode=S_IFDIR;
    return rc;
}
static void *fixture_memmem(const void *h,size_t hn,const void *n,size_t nn) {
    const unsigned char *b=h;
    if (nn>hn) return NULL;
    for(size_t i=0;i+nn<=hn;i++) if(memcmp(b+i,n,nn)==0) return (void *)(b+i);
    return NULL;
}
static int fixture_symlink(const char *a,const char *b) { (void)a;(void)b;errno=EPERM;return -1; }
static int fixture_mknod(const char *a,mode_t b,dev_t c) { (void)a;(void)b;(void)c;errno=EPERM;return -1; }
static void fixture_sync(void) {}
#define mkdir fixture_mkdir
#define lstat fixture_lstat
#define memmem fixture_memmem
#define symlink fixture_symlink
#define mknod fixture_mknod
#define sync fixture_sync
#endif
#define open fixture_open
#define fopen fixture_fopen
#define access fixture_access
#define pread fixture_pread
#define pwrite fixture_pwrite
#define ioctl fixture_ioctl
#define statfs(a,b) fixture_statfs(a,b)
#define statvfs(a,b) fixture_statvfs(a,b)
#define mount fixture_mount
#define umount fixture_umount
#define umount2 fixture_umount2
#define main webflash_main
#include "@SOURCE@"
#undef main
#undef statfs
#undef statvfs
static int fixture_ioctl(int fd,unsigned long req,void *arg) {
    if (req==MEMGETBADBLOCK) {
        if(getenv("WF_BADBLOCK_ERROR")) { errno=EIO;return -1; }
        return getenv("WF_BADBLOCK") ? 1 : 0;
    }
    if(req==MEMERASE) {
        erases++;
        struct erase_info_user *e=arg;
        unsigned char buf[4096]; memset(buf,0xff,sizeof(buf));
        if(lseek(fd,e->start,SEEK_SET)<0) return -1;
        for(uint32_t pos=0;pos<e->length;pos+=sizeof(buf))
            if(write(fd,buf,sizeof(buf))!=(ssize_t)sizeof(buf)) return -1;
        return 0;
    }
    errno=ENOTTY;return -1;
}
int main(int argc,char **argv) {
    root=getenv("WF_FIXTURE");
    if(!root || !root[0]) { fprintf(stderr,"fixture root required\n");return 99; }
    int rc=webflash_main(argc,argv);
    fprintf(stderr,"TEST_IO writable_opens=%u erases=%u writes=%u protected_writes=%u\n",
            writable_opens,erases,writes,protected_writes);
    return rc;
}
'''


def crc_suffix(data, target):
    """Solve the affine 32-bit CRC map; fixture bytes are not a claimed Web artifact."""
    base = zlib.crc32(data + bytes(4))
    columns = [zlib.crc32(data + (1 << i).to_bytes(4, "little")) ^ base for i in range(32)]
    basis = {}
    for i, v in enumerate(columns):
        mask = 1 << i
        while v:
            bit = v.bit_length() - 1
            if bit in basis:
                v ^= basis[bit][0]
                mask ^= basis[bit][1]
            else:
                basis[bit] = (v, mask)
                break
    v, result = target ^ base, 0
    while v:
        bit = v.bit_length() - 1
        vector, mask = basis[bit]
        v ^= vector
        result ^= mask
    suffix = result.to_bytes(4, "little")
    assert zlib.crc32(data + suffix) == target
    return data + suffix


def fix_header(hdr):
    struct.pack_into("<I", hdr, 0xa4, zlib.crc32(hdr[:0xa4]))
    struct.pack_into("<I", hdr, 0x1fc, zlib.crc32(hdr[:0x1fc]))


def make_package(profile):
    crc, klen, roff, rmax, hoff, _ = PROFILES[profile]
    kernel = bytearray(b"\xff" * klen)
    kernel[:16] = bytes.fromhex("33333333cccccccc88888888dddddddd")
    payload = b"SR7410-C-fixture" * 2
    assert len(payload) == 32
    kernel[32:32+len(payload)] = payload
    root = bytearray(b"\xff" * EB)
    root[:96] = b"hsqs" + bytes(range(4, 96))
    rcrc = zlib.crc32(root)
    for _ in range((rmax - EB) // EB):
        rcrc = zlib.crc32(b"\xff" * EB, rcrc)
    hdr = bytearray(b"\xff" * EB)
    hdr[0x10:0x30] = ("V1.0.0." + profile + ".8000").encode().ljust(32, b"\0")
    hdr[0x6c:0x6c+12] = b"ZXSLC SR7410"
    hdr[0xa8:0xa8+20] = b"2026-12-26".ljust(20, b"\0")
    for offset, val in ((0x30, hoff), (0x34, len(payload)), (0x38, PREFIX_LEN+0x334),
                        (0x3c, zlib.crc32(payload)), (0x40, rmax), (0x44, roff+0x314),
                        (0x48, rcrc), (0x98, crc), (0x1f4, 10)):
        struct.pack_into("<I", hdr, offset, val)
    fix_header(hdr)
    wh = bytearray(80)
    wh[:8] = b"SR74WEB1"
    total = 80 + len(kernel) + len(root) + len(hdr)
    struct.pack_into("<9I", wh, 8, crc, total, 80, len(kernel), 80+len(kernel),
                     len(root), 80+len(kernel)+len(root), len(hdr), 1)
    blob = wh + kernel + root + hdr
    blob[48:80] = hashlib.sha256(blob[80:]).digest()
    return blob


class Webflash8B4(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Isolate Zig's caches from concurrent agents and Unicode home-cache paths.
        base = REPO.parent / "adaptation-8b4-20261226/webflash-analysis" if os.name == "nt" else None
        if base:
            base.mkdir(parents=True, exist_ok=True)
        cls.tmp = tempfile.TemporaryDirectory(prefix="sr7410-webflash-offline-", dir=base)
        cls.work = Path(cls.tmp.name)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.binary = cls.work / ("webflash-fixture.exe" if os.name == "nt" else "webflash-fixture")
        cls.source_sha = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
        (cls.work / "harness.c").write_text(HARNESS.replace("@SOURCE@", SOURCE.resolve().as_posix()), encoding="utf-8")
        if os.name == "nt":
            inc = cls.work / "sys"
            inc.mkdir()
            for name, text in WINDOWS_HEADERS.items():
                (inc / name).write_text("#pragma once\n" + text, encoding="ascii")
            compiler = [sys.executable, "-m", "ziglang", "cc", "-target", "x86_64-windows-gnu"]
        else:
            compiler = [os.environ.get("CC", "cc")]
        cmd = compiler + ["-O2", "-Wall", "-Wextra", "-Werror", "-I", str(cls.work), str(cls.work / "harness.c"), "-o", str(cls.binary)]
        build_env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(base / ".zig-host-cache" if base else cls.work / "zig-global"),
                         ZIG_LOCAL_CACHE_DIR=str(cls.work / "zig-local"))
        r = subprocess.run(cmd, capture_output=True, timeout=180, env=build_env)
        if r.returncode:
            raise RuntimeError(r.stderr.decode("utf-8", "replace"))
        print("Compiled complete source SHA256=" + cls.source_sha, file=sys.stderr)
        cls.packages = {p: make_package(p) for p in PROFILES}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.case_tmp = tempfile.TemporaryDirectory(dir=self.work)
        self.addCleanup(self.case_tmp.cleanup)
        self.case = Path(self.case_tmp.name)
        self.pkg = self.case / "firmware.bin"

    def run_c(self, *args, env=None):
        e = dict(os.environ, WF_FIXTURE=str(self.case))
        if env:
            e.update(env)
        r = subprocess.run([str(self.binary), *map(str, args)], capture_output=True, timeout=40, env=e)
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        match = re.search(r"TEST_IO writable_opens=(\d+) erases=(\d+) writes=(\d+) protected_writes=(\d+)", err)
        self.assertIsNotNone(match, err)
        counters = tuple(map(int, match.groups()))
        self.assertEqual(counters[3], 0, err)
        return r.returncode, out, err, counters

    def verify(self, blob, profile="8B4", accepted=False):
        self.pkg.write_bytes(blob)
        rc, out, err, counters = self.run_c("verify", self.pkg, "--profile", profile)
        status = json.loads(out)
        self.assertEqual(status["ok"], accepted, (status, err))
        self.assertEqual(rc, 0 if accepted else 1)
        self.assertEqual(counters, (0, 0, 0, 0))
        return status

    def mutated(self, header=None, wire=None, rehash=True, profile="8B4"):
        blob = bytearray(self.packages[profile])
        if header:
            off = struct.unpack_from("<I", blob, 32)[0]
            h = bytearray(blob[off:])
            for pos, val in header.items():
                struct.pack_into("<I", h, pos, val)
            fix_header(h)
            blob[off:] = h
        if wire:
            for pos, val in wire.items():
                struct.pack_into("<I", blob, pos, val)
        if rehash:
            blob[48:80] = hashlib.sha256(blob[80:]).digest()
        return blob

    def device(self, profile="8B4", a_serial=5, b_serial=8, markers=True):
        crc, klen, _, rmax, hoff, overlay = PROFILES[profile]
        self.case.joinpath("proc_mtd").write_text(
            'dev: size erasesize name\n'
            'mtd0: 00100000 00020000 "bootloader"\n'
            'mtd4: 05000000 00020000 "kernel1"\n'
            f'mtd5: {hoff:08x} 00020000 "kernel2"\n'
            'mtd6: 00020000 00020000 "b_header"\n'
            f'mtd7: {overlay:08x} 00020000 "rootfs_data"\n'
            f'mtd8: {klen+rmax:08x} 00020000 "b_firmware"\n', encoding="ascii")
        for name, value in (("mtd5.flags", "0"), ("mtd6.flags", "0x400")):
            self.case.joinpath(name).write_text(value, encoding="ascii")
        prefix = bytearray(b"\xff" * (PREFIX_LEN - 4))
        if markers:
            prefix[0xe0000:0xe0000+11] = b"sr7410_boot"
            prefix[0xe0100:0xe0100+26] = b"SR7410 U-Boot Web Recovery"
        prefix = crc_suffix(prefix, crc)
        self.case.joinpath("mtd5").write_bytes(prefix)
        hoff_pkg = struct.unpack_from("<I", self.packages[profile], 32)[0]
        for name, serial, off in (("mtd4", a_serial, hoff), ("mtd6", b_serial, 0)):
            hdr = bytearray(self.packages[profile][hoff_pkg:])
            struct.pack_into("<I", hdr, 0x1f4, serial)
            fix_header(hdr)
            with self.case.joinpath(name).open("wb") as f:
                f.seek(off)
                f.write(hdr)
        with self.case.joinpath("mtd8").open("wb") as f:
            f.truncate(klen + rmax)
        self.case.joinpath("mtd0").write_bytes(bytes(0x100000))
        return prefix

    def test_valid_packages_all_profiles(self):
        for p in PROFILES:
            with self.subTest(profile=p):
                st = self.verify(self.packages[p], p, True)
                self.assertEqual(st["profile_id"], p)
                self.assertEqual(st["kernel_len"], PROFILES[p][1])
                self.assertEqual(st["header_len"], EB)
                self.assertEqual(st["header_serial"], 10)
                self.assertEqual(st["payload_sha256"], hashlib.sha256(self.packages[p][80:]).hexdigest())

    def test_cross_profile_rejected(self):
        for package in PROFILES:
            for expected in PROFILES:
                if package != expected:
                    with self.subTest(package=package, expected=expected):
                        self.verify(self.packages[package], expected)

    def test_unknown_profile_rejected(self):
        self.verify(self.packages["8B4"], "9B9")

    def test_unknown_crc_rejected(self):
        self.verify(self.mutated(wire={8: 0x12345678}))

    def test_truncated_file_rejected(self):
        self.verify(self.packages["8B4"][:-1])

    def test_wrong_magic_rejected(self):
        self.verify(self.mutated(wire={0: 0}))

    def test_digest_rejected(self):
        blob = bytearray(self.packages["8B4"])
        blob[100] ^= 1
        self.verify(blob)

    def test_invalid_partition_lengths_rejected(self):
        for field, value in ((20, 0x520000), (28, 0), (28, EB+1), (28, 0x3940000+EB), (36, 512)):
            with self.subTest(field=field, value=value):
                self.verify(self.mutated(wire={field: value}))

    def test_offsets_outside_file_rejected(self):
        for field, value in ((16, 79), (24, 79), (32, 79), (16, 0xfffffff0), (24, 0xfffffff0), (32, 0xfffffff0)):
            with self.subTest(field=field, value=value):
                self.verify(self.mutated(wire={field: value}))

    def test_overlapping_segments_rejected(self):
        for field, value in ((24, 80), (32, 80), (32, 80+PROFILES["8B4"][1])):
            with self.subTest(field=field):
                st = self.verify(self.mutated(wire={field: value}))
                self.assertIn("重叠", st["error"])

    def test_kernel_payload_boundary_rejected(self):
        for value in (0, 31, PROFILES["8B4"][1], 0xfffffff0, 0xffffffff):
            with self.subTest(value=value):
                self.verify(self.mutated(header={0x34: value}))

    def test_header_geometry_rejected(self):
        for field, value in ((0x30, 0x3f20000), (0x38, 0x180334+16),
                             (0x40, 0x3840000), (0x44, 0x6a0314), (0x98, 0xa8c44231)):
            with self.subTest(field=field):
                self.verify(self.mutated(header={field: value}))

    def test_header_crcs_rejected(self):
        for pos in (0x6c, 0xa4, 0x1fc):
            blob = bytearray(self.packages["8B4"])
            off = struct.unpack_from("<I", blob, 32)[0]
            blob[off+pos] ^= 1
            blob[48:80] = hashlib.sha256(blob[80:]).digest()
            self.verify(blob)

    def test_kernel_crc_rejected(self):
        self.verify(self.mutated(header={0x3c: 0}))

    def test_root_padded_crc_rejected(self):
        self.verify(self.mutated(header={0x48: 0}))

    def test_kernel_and_root_magic_rejected(self):
        for field in (16, 24):
            blob = bytearray(self.packages["8B4"])
            off = struct.unpack_from("<I", blob, field)[0]
            blob[off] ^= 1
            blob[48:80] = hashlib.sha256(blob[80:]).digest()
            self.verify(blob)

    def test_nonregular_file_rejected(self):
        rc, out, _, counters = self.run_c("verify", self.case, "--profile", "8B4")
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(out)["ok"])
        self.assertEqual(counters, (0, 0, 0, 0))

    def test_exact_geometry_probe_all_profiles(self):
        for p in PROFILES:
            with self.subTest(profile=p):
                self.device(p)
                rc, out, _, counters = self.run_c("probe")
                st = json.loads(out)
                self.assertEqual(rc, 0, st)
                self.assertEqual(st["profile_id"], p)
                self.assertTrue(st["uboot_prefix_ok"])
                self.assertTrue(st["b_header_valid"])
                self.assertEqual(st["a_serial"], 5)
                self.assertEqual(st["b_serial"], 8)
                self.assertTrue(st["web_uboot_installed"])
                self.assertEqual(counters, (0, 0, 0, 0))

    def test_mixed_or_unknown_geometry_no_fallback(self):
        for ksize, ovsize in ((0x4020000, 0x10c0000), (0x3f20000, 0xfc0000),
                              (0x5000000, 0xfc0000), (0x4020000, 0xfc0001)):
            with self.subTest(ksize=ksize, ovsize=ovsize):
                self.device()
                p = self.case / "proc_mtd"
                text = p.read_text()
                text = text.replace('mtd5: 04020000', f'mtd5: {ksize:08x}')
                text = text.replace('mtd7: 00fc0000', f'mtd7: {ovsize:08x}')
                p.write_text(text)
                rc, out, _, counters = self.run_c("probe")
                self.assertEqual(rc, 1)
                self.assertEqual(json.loads(out)["profile_id"], "")
                self.assertEqual(counters, (0, 0, 0, 0))

    def test_a_header_outside_partition_rejected(self):
        self.device()
        p = self.case / "proc_mtd"
        p.write_text(p.read_text().replace('mtd4: 05000000', 'mtd4: 040201ff'))
        rc, out, _, counters = self.run_c("probe")
        self.assertEqual(rc, 1)
        self.assertIn("边界", json.loads(out)["error"])
        self.assertEqual(counters, (0, 0, 0, 0))

    def test_a_header_crc_or_read_failure_rejected(self):
        for mode in ("crc", "short", "absent"):
            with self.subTest(mode=mode):
                self.device()
                p = self.case / "mtd4"
                if mode == "crc":
                    with p.open("r+b") as f:
                        f.seek(0x4020000+0x1fc)
                        f.write(bytes(4))
                elif mode == "short":
                    with p.open("r+b") as f:
                        f.truncate(0x4020000+511)
                else:
                    p.unlink()
                rc, out, _, counters = self.run_c("probe")
                self.assertEqual(rc, 1)
                self.assertEqual(counters, (0, 0, 0, 0))

    def test_b_header_invalid_serial_ignored(self):
        self.device(b_serial=0xffffffff)
        p = self.case / "mtd6"
        data = bytearray(p.read_bytes())
        data[0x1fc] ^= 1
        p.write_bytes(data)
        rc, out, _, _ = self.run_c("probe")
        st = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertFalse(st["b_header_valid"])
        self.assertEqual(st["b_serial"], 0)

    def test_prefix_crc_mismatch_never_web(self):
        self.device()
        p = self.case / "mtd5"
        data = bytearray(p.read_bytes())
        data[0] ^= 1
        p.write_bytes(data)
        _, out, _, counters = self.run_c("probe")
        st = json.loads(out)
        self.assertFalse(st["uboot_prefix_ok"])
        self.assertFalse(st["web_uboot_installed"])
        self.assertEqual(counters, (0, 0, 0, 0))

    def test_marker_absence_preserves_legacy_gate(self):
        self.device("7B4", markers=False)
        _, out, _, _ = self.run_c("probe")
        self.assertFalse(json.loads(out)["web_uboot_installed"])

    def test_8b4_flash_unqualified_prefix_zero_writes(self):
        self.device("8B4", markers=False)
        self.pkg.write_bytes(self.packages["8B4"])
        for dry in (True, False):
            with self.subTest(dry=dry):
                args = ["flash", self.pkg] + (["--dry-run"] if dry else [])
                rc, _, _, counters = self.run_c(*args)
                self.assertEqual(rc, 3)
                self.assertEqual(counters, (0, 0, 0, 0))

    def test_serial_overflow_preflight_zero_writes(self):
        for a, b in ((0xffffffff, 8), (5, 0xffffffff), (0xffffffff, 0xffffffff)):
            with self.subTest(a=a, b=b):
                self.device("7B4", a_serial=a, b_serial=b)
                self.pkg.write_bytes(self.packages["7B4"])
                rc, _, err, counters = self.run_c("flash", self.pkg)
                self.assertEqual(rc, 4, err)
                self.assertIn("serial", err)
                self.assertEqual(counters, (0, 0, 0, 0))

    def test_legacy_dry_run_zero_writes(self):
        for p in ("6B3", "7B4", "8B4"):
            with self.subTest(profile=p):
                self.device(p)
                self.pkg.write_bytes(self.packages[p])
                rc, out, _, counters = self.run_c("flash", self.pkg, "--dry-run")
                self.assertEqual(rc, 0)
                self.assertIn("DRY_RUN_OK profile=" + p, out)
                self.assertEqual(counters, (0, 0, 0, 0))

    def test_flash_mtd_flags_fail_closed(self):
        for name, value in (("mtd5.flags", "0x400"), ("mtd5.flags", "bad"), ("mtd5.flags", "0junk"), ("mtd5.flags", "0x100000000"), ("mtd5.flags", None), ("mtd6.flags", "0"), ("mtd6.flags", None)):
            with self.subTest(name=name, value=value):
                self.device("7B4")
                f = self.case / name
                if value is None:
                    f.unlink()
                else:
                    f.write_text(value)
                self.pkg.write_bytes(self.packages["7B4"])
                rc, _, _, counters = self.run_c("flash", self.pkg)
                self.assertEqual(rc, 3)
                self.assertEqual(counters, (0, 0, 0, 0))

    def test_wrong_fenced_firmware_size_zero_erases(self):
        self.device("7B4")
        p = self.case / "proc_mtd"
        p.write_text(p.read_text().replace('mtd8: 03da0000', 'mtd8: 03da0001'))
        self.pkg.write_bytes(self.packages["7B4"])
        rc, _, _, counters = self.run_c("flash", self.pkg)
        self.assertEqual(rc, 6)
        self.assertEqual(counters, (0, 0, 0, 0))

    def test_badblock_and_ioctl_error_zero_erases(self):
        self.device("7B4")
        self.pkg.write_bytes(self.packages["7B4"])
        for error in ("WF_BADBLOCK", "WF_BADBLOCK_ERROR"):
            with self.subTest(error=error):
                rc, _, _, counters = self.run_c("flash", self.pkg, env={error: "1"})
                self.assertEqual(rc, 8)
                self.assertEqual(counters[1:], (0, 0, 0))

    def test_non_ramfs_zero_writes(self):
        self.device("7B4")
        self.pkg.write_bytes(self.packages["7B4"])
        rc, _, _, counters = self.run_c("flash", self.pkg, env={"WF_NOT_RAMFS": "1"})
        self.assertEqual(rc, 2)
        self.assertEqual(counters, (0, 0, 0, 0))

    def test_legacy_full_transaction_preserves_a_and_prefix(self):
        for profile in ("6B3", "7B4", "8B4"):
            with self.subTest(profile=profile):
                prefix = self.device(profile, a_serial=12, b_serial=14)
                a_path = self.case / "mtd4"
                a_before = hashlib.sha256(a_path.read_bytes()).digest()
                self.pkg.write_bytes(self.packages[profile])
                rc, out, err, counters = self.run_c("flash", self.pkg)
                self.assertEqual(rc, 0, (out, err))
                self.assertIn("serial=15", out)
                self.assertGreater(counters[1], 0)
                self.assertGreater(counters[2], 0)
                self.assertEqual(hashlib.sha256(a_path.read_bytes()).digest(), a_before)
                self.assertEqual(self.case.joinpath("mtd5").read_bytes(), prefix)
                hdr = self.case.joinpath("mtd6").read_bytes()
                self.assertEqual(struct.unpack_from("<I", hdr, 0x1f4)[0], 15)
                self.assertEqual(struct.unpack_from("<I", hdr, 0x1fc)[0], zlib.crc32(hdr[:0x1fc]))
                # Read-back proves ff padding and separates kernel from rootfs writes.
                klen, rmax = PROFILES[profile][1], PROFILES[profile][3]
                fw = self.case.joinpath("mtd8").read_bytes()
                blob = self.packages[profile]
                self.assertEqual(fw[:klen], blob[80:80+klen])
                self.assertEqual(zlib.crc32(fw[klen:klen+rmax]), struct.unpack_from("<I", hdr, 0x48)[0])

    def test_exact_kernel_payload_capacity_accepted(self):
        blob = self.packages["8B4"]
        klen = PROFILES["8B4"][1]
        self.verify(self.mutated(header={0x34: klen-32, 0x3c: zlib.crc32(blob[112:80+klen])}), accepted=True)

    def test_reordered_nonoverlapping_ranges_accepted(self):
        blob = self.packages["8B4"]
        klen = PROFILES["8B4"][1]
        wh = bytearray(blob[:80])
        kernel, root, hdr = blob[80:80+klen], blob[80+klen:80+klen+EB], blob[80+klen+EB:]
        struct.pack_into("<I", wh, 16, 80+2*EB)
        struct.pack_into("<I", wh, 24, 80+EB)
        struct.pack_into("<I", wh, 32, 80)
        new = wh + hdr + root + kernel
        new[48:80] = hashlib.sha256(new[80:]).digest()
        self.verify(new, accepted=True)

    def test_full_root_capacity_accepted(self):
        blob = self.packages["8B4"]
        klen, rmax = PROFILES["8B4"][1], PROFILES["8B4"][3]
        wh = bytearray(blob[:80])
        struct.pack_into("<I", wh, 12, 80+klen+rmax+EB)
        struct.pack_into("<I", wh, 28, rmax)
        struct.pack_into("<I", wh, 32, 80+klen+rmax)
        new = wh + blob[80:80+klen+EB] + b"\xff"*(rmax-EB) + blob[80+klen+EB:]
        new[48:80] = hashlib.sha256(new[80:]).digest()
        self.verify(new, accepted=True)

    def test_env_roundtrip_and_dry_run(self):
        self.device()
        envfile = self.case / "environment.bin"
        body = b"bootcmd=zx_boot\x00ipaddr=192.168.5.1\x00\x00".ljust(EB-4, b"\0")
        original = struct.pack("<I", zlib.crc32(body)) + body
        envfile.write_bytes(original)
        for dry in (True, False):
            args = ["boot-target", "set", "stock", "--env-file", envfile] + (["--dry-run"] if dry else [])
            rc, out, _, counters = self.run_c(*args)
            self.assertEqual(rc, 0, out)
            self.assertEqual(counters, (0,0,0,0))
            if dry:
                self.assertEqual(envfile.read_bytes(), original)
        rc, out, _, _ = self.run_c("boot-target", "get", "--env-file", envfile)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["boot_target"], "stock")
        rc, out, _, _ = self.run_c("boot-target", "set", "openwrt", "--env-file", envfile)
        self.assertEqual(rc, 0, out)
        self.assertEqual(envfile.read_bytes(), original)

    def test_env_bad_crc_unchanged(self):
        envfile = self.case / "bad-env.bin"
        data = b"\xff" * EB
        envfile.write_bytes(data)
        rc, out, _, counters = self.run_c("boot-target", "set", "stock", "--env-file", envfile)
        self.assertEqual(rc, 1, out)
        self.assertEqual(envfile.read_bytes(), data)
        self.assertEqual(counters, (0,0,0,0))

    def test_factory_6b3_a_slot_accepted_and_mixed_rejected(self):
        self.device("6B3", a_serial=4, b_serial=10)
        mtd4 = self.case / "mtd4"
        hoff = PROFILES["6B3"][4]
        with mtd4.open("rb") as f:
            f.seek(hoff)
            a_hdr = bytearray(f.read(EB))
        struct.pack_into("<I", a_hdr, 0x34, 0x55b710)
        struct.pack_into("<I", a_hdr, 0x40, 0x3500000)
        struct.pack_into("<I", a_hdr, 0x44, 0x6e0314)
        fix_header(a_hdr)
        with mtd4.open("r+b") as f:
            f.seek(hoff)
            f.write(a_hdr)

        rc, out, err, counters = self.run_c("probe")
        self.assertEqual(rc, 0, (out, err))
        st = json.loads(out)
        self.assertTrue(st["ok"])
        self.assertEqual(st["profile_id"], "6B3")
        self.assertEqual(st["a_serial"], 4)
        self.assertEqual(counters, (0, 0, 0, 0))

        self.pkg.write_bytes(self.packages["6B3"])
        rc, out, err, counters = self.run_c("flash", self.pkg, "--dry-run")
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(counters, (0, 0, 0, 0))

        # Mixed / cross-variant A-slot geometries must fail closed
        for klen, rlen, roff in (
            (0x55b710, 0x3540000, 0x6a0314),
            (0x510000, 0x3500000, 0x6a0314),
            (0x560000, 0x3500000, 0x6e0314),
        ):
            with self.subTest(klen=hex(klen), rlen=hex(rlen), roff=hex(roff)):
                bad = bytearray(a_hdr)
                struct.pack_into("<I", bad, 0x34, klen)
                struct.pack_into("<I", bad, 0x40, rlen)
                struct.pack_into("<I", bad, 0x44, roff)
                fix_header(bad)
                with mtd4.open("r+b") as f:
                    f.seek(hoff)
                    f.write(bad)
                rc, out, err, _ = self.run_c("probe")
                self.assertEqual(rc, 1, (out, err))
                self.assertFalse(json.loads(out)["ok"])

        # B-slot target package itself must still match OpenWrt 6B3 profile strictly
        self.device("6B3")
        bad_pkg = self.mutated(profile="6B3", header={0x34: 0x55b710, 0x40: 0x3500000, 0x44: 0x6e0314})
        self.verify(bad_pkg, accepted=False, profile="6B3")

    def test_unqualified_8b4_stock_switch_zero_writes(self):
        self.device("8B4", markers=False)
        rc, out, _, counters = self.run_c("boot-target", "set", "stock")
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(out)["ok"])
        self.assertEqual(counters, (0,0,0,0))

    @unittest.skipUnless(os.environ.get("SR7410_STOCK_ZIP"), "private collected ZIP optional")
    def test_real_collected_stock_prefix_never_web_installed(self):
        self.device()
        with zipfile.ZipFile(os.environ["SR7410_STOCK_ZIP"]) as z:
            candidates = [n for n in z.namelist() if n.startswith("prefixes/")]
            prefix = next((z.read(n) for n in candidates if hashlib.sha256(z.read(n)).hexdigest()==STOCK_SHA), None)
        self.assertIsNotNone(prefix)
        self.assertEqual(len(prefix), PREFIX_LEN)
        self.assertEqual(zlib.crc32(prefix), PROFILES["8B4"][0])
        self.case.joinpath("mtd5").write_bytes(prefix)
        rc, out, _, counters = self.run_c("probe")
        st = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertEqual(st["uboot_prefix_sha256"], STOCK_SHA)
        self.assertEqual(st["profile_id"], "8B4")
        self.assertTrue(st["uboot_prefix_ok"])
        self.assertFalse(st["web_uboot_installed"])
        self.assertIn("原厂 8B4", st["uboot_kind"])
        self.assertEqual(counters, (0, 0, 0, 0))

    def test_real_web_8b4_prefix_recognized_and_flashes(self):
        web_pfx = REPO / "uboot" / "UBOOT-B-PREFIX-WEB-8B4.bin"
        if not web_pfx.is_file():
            self.skipTest("UBOOT-B-PREFIX-WEB-8B4.bin not present")
        self.device("8B4")
        prefix = web_pfx.read_bytes()
        self.assertEqual(len(prefix), PREFIX_LEN)
        self.assertEqual(zlib.crc32(prefix), PROFILES["8B4"][0])
        self.case.joinpath("mtd5").write_bytes(prefix)
        rc, out, _, counters = self.run_c("probe")
        st = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertEqual(st["profile_id"], "8B4")
        self.assertTrue(st["uboot_prefix_ok"])
        self.assertTrue(st["web_uboot_installed"])
        self.assertIn("8B4 不死 Web U-Boot", st["uboot_kind"])
        self.assertEqual(counters, (0, 0, 0, 0))
        self.pkg.write_bytes(self.packages["8B4"])
        rc, out, err, counters = self.run_c("flash", self.pkg, "--dry-run")
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(counters, (0, 0, 0, 0))
        rc, out, err, counters = self.run_c("flash", self.pkg)
        self.assertEqual(rc, 0, (out, err))
        self.assertGreater(counters[1], 0)
        self.assertEqual(self.case.joinpath("mtd5").read_bytes(), prefix)


if __name__ == "__main__":
    unittest.main(verbosity=2)
