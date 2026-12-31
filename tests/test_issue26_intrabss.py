#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Regression tests for Issue 26: intra-BSS connectivity with z6b=1 uplink offload."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
WOE_C = REPO / "kernel-sources/drivers/net/ethernet/zte/zx279133-woe.c"


def extract_c_function(path: Path, name: str) -> str:
    text = path.read_text(encoding="utf-8")
    hit = re.search(rf"^(?:static )?(?:int|void|bool) {re.escape(name)}\(", text, re.M)
    if not hit:
        raise AssertionError(f"Production function missing: {name}")
    start = text.index("{", hit.start())
    depth = 1
    end = start + 1
    while depth:
        depth += (text[end] == "{") - (text[end] == "}")
        end += 1
    return text[hit.start():end] + "\n"


C_HARNESS_HEAD = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;

struct device { int dummy; };
struct zx279133_eth { struct device *dev; };
struct zx279133_woe_sta {
	bool used;
	bool authorized;
	bool z6b_valid;
	u8 band_id;
	u8 vdev_id;
	u8 ppu_port;
	u16 peer_id;
	u16 tid_addr;
	u8 mac[6];
	u8 z6b_blk;
	u16 z6b_cell;
	u16 z6b_addr;
};
struct zx279133_woe {
	struct zx279133_eth *eth;
	bool rx_z6b_enable;
	bool z6b_be;
	u8 sta_rsp6b_flags;
};

static inline void put_unaligned_be32(u32 val, void *p) {
	u8 *b = (u8 *)p;
	b[0] = (val >> 24) & 0xffU;
	b[1] = (val >> 16) & 0xffU;
	b[2] = (val >> 8) & 0xffU;
	b[3] = val & 0xffU;
}
static inline void put_unaligned_le32(u32 val, void *p) {
	u8 *b = (u8 *)p;
	b[0] = val & 0xffU;
	b[1] = (val >> 8) & 0xffU;
	b[2] = (val >> 16) & 0xffU;
	b[3] = (val >> 24) & 0xffU;
}
static inline u32 get_unaligned_le32(const void *p) {
	const u8 *b = (const u8 *)p;
	return (u32)b[0] | ((u32)b[1] << 8) | ((u32)b[2] << 16) | ((u32)b[3] << 24);
}
#define dev_info(dev, fmt, ...) ((void)(dev))

static int del_calls;
static int add_calls;
static u8 last_tbl;
static u8 last_key[4];
static u32 last_words[4];

static void zx279133_offload_zcam_hash_del(struct zx279133_eth *eth,
					   u8 blk, u16 cell, u16 addr, int kwords) {
	(void)eth; (void)blk; (void)cell; (void)addr;
	assert(kwords == 4);
	del_calls++;
}

static int zx279133_offload_zcam_hash_add(struct zx279133_eth *eth, u8 tbl,
					  const u8 *key, int klen,
					  const u32 *words, int nwords,
					  u8 *blk, u16 *cell, u16 *addr) {
	(void)eth;
	assert(klen == 4 && nwords == 4);
	add_calls++;
	last_tbl = tbl;
	memcpy(last_key, key, 4);
	memcpy(last_words, words, sizeof(last_words));
	*blk = 1;
	*cell = 2;
	*addr = 3;
	return 0;
}
"""

C_HARNESS_MAIN = r"""
static u8 extract_rsp6b_byte(const u32 *w6b, size_t idx) {
	/* rsp6b[0..7] sits at e6b[3..10] */
	u8 e6b[16];
	for (int i = 0; i < 4; i++)
		put_unaligned_le32(w6b[i], &e6b[4 * i]);
	assert(e6b[15] == 0xa6);
	return e6b[3 + idx];
}

int main(void) {
	struct device dev = {0};
	struct zx279133_eth eth = {.dev = &dev};
	struct zx279133_woe woe = {
		.eth = &eth,
		.rx_z6b_enable = true,
		.z6b_be = false,
		.sta_rsp6b_flags = 0x00,
	};
	struct zx279133_woe_sta sta_5g = {
		.used = true,
		.authorized = true,
		.band_id = 0,
		.vdev_id = 1,
		.ppu_port = 0x10,
		.peer_id = 0x02a,
		.tid_addr = 0x1234,
		.mac = {0x42, 0x01, 0x17, 0x57, 0x5c, 0xf2},
	};
	struct zx279133_woe_sta sta_2g = {
		.used = true,
		.authorized = true,
		.band_id = 1,
		.vdev_id = 2,
		.ppu_port = 0x11,
		.peer_id = 0x03b,
		.tid_addr = 0x0567,
		.mac = {0x6c, 0x60, 0xeb, 0xed, 0xec, 0x5e},
	};

	/* Default authorized STA on 5G keeps BIT(6) isolation cleared with z6b=1 */
	assert(zx279133_woe_sta_sync_z6b_locked(&woe, &sta_5g) == 0);
	assert(add_calls == 1 && del_calls == 0);
	assert(last_tbl == 0x06);
	assert(sta_5g.z6b_valid);
	assert(extract_rsp6b_byte(last_words, 4) == 0x34);
	assert(extract_rsp6b_byte(last_words, 5) == 0x12);
	assert(extract_rsp6b_byte(last_words, 6) == 0x10);
	assert((extract_rsp6b_byte(last_words, 7) & 0x40) == 0x00);

	/* Authorized STA on 2.4G keeps BIT(6) isolation cleared as well */
	assert(zx279133_woe_sta_sync_z6b_locked(&woe, &sta_2g) == 0);
	assert(add_calls == 2 && del_calls == 0);
	assert(extract_rsp6b_byte(last_words, 6) == 0x11);
	assert((extract_rsp6b_byte(last_words, 7) & 0x40) == 0x00);

	/* Diagnostic woe_ctl override (0x40) rewrites without leaking old entry */
	woe.sta_rsp6b_flags = 0x40;
	assert(zx279133_woe_sta_sync_z6b_locked(&woe, &sta_5g) == 0);
	assert(del_calls == 1 && add_calls == 3);
	assert(extract_rsp6b_byte(last_words, 7) == 0x40);

	/* Disabling rx_z6b_enable cleanly removes existing ZCAM 0x6b entry */
	woe.rx_z6b_enable = false;
	assert(zx279133_woe_sta_sync_z6b_locked(&woe, &sta_5g) == 0);
	assert(del_calls == 2 && add_calls == 3);
	assert(!sta_5g.z6b_valid);

	puts("issue26_intrabss: z6b=1 rsp6b[7]=0x00 isolation-clear verified");
	return 0;
}
"""


class TestIssue26IntraBss(unittest.TestCase):
    def test_woe_init_defaults_keep_z6b_and_clear_isolation(self):
        init_src = extract_c_function(WOE_C, "zx279133_woe_init")
        self.assertIn("woe->sta_rsp6b_flags = 0x00;", init_src)
        self.assertNotIn("woe->sta_rsp6b_flags = 0x40;", init_src)
        self.assertIn("woe->rx_z6b_enable = woe_ul_offload;", init_src)
        self.assertIn("woe->np1_trap = !woe_ul_offload;", init_src)

    def test_userspace_woe_init_does_not_disable_ul_offload(self):
        woe_init = (REPO / "files/etc/init.d/sr7410-woe").read_text(encoding="utf-8")
        self.assertNotIn("woe_ul_offload=0", woe_init)
        self.assertNotIn("rsp6b 0x40", woe_init)

    def test_extracted_z6b_entry_clears_sta_isolation_bit(self):
        compiler = shutil.which("cc") or shutil.which("gcc")
        if not compiler:
            self.skipTest("A host C compiler is required")
        prod_fn = extract_c_function(WOE_C, "zx279133_woe_sta_sync_z6b_locked")
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / "issue26_z6b.c"
            exe = td / "issue26_z6b"
            src.write_text(C_HARNESS_HEAD + prod_fn + C_HARNESS_MAIN, encoding="utf-8")
            flags = ["-std=gnu11", "-O1", "-g", "-Wall", "-Wextra", "-Werror"]
            if os.environ.get("SR7410_TEST_SANITIZE") == "1":
                flags += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
            res = subprocess.run([compiler, *flags, str(src), "-o", str(exe)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("verified", run.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
