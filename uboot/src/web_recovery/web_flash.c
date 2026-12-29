#include "web_recovery.h"
#include "../module/sha256.h"

static int w_eq(const uint8_t *a, const uint8_t *b, uint32_t n) { while (n--) if (*a++ != *b++) return 0; return 1; }

static uint32_t le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void w_strcpy(char *dst, uint32_t cap, const char *src) {
    uint32_t i = 0;
    if (!cap) return;
    while (src[i] && i + 1 < cap) { dst[i] = src[i]; i++; }
    dst[i] = 0;
}

static void u32_to_hex(uint32_t v, char *out) {
    static const char hx[] = "0123456789abcdef";
    out[0] = '0'; out[1] = 'x';
    for (int i = 0; i < 8; i++) out[2 + i] = hx[(v >> (28 - i * 4)) & 15u];
    out[10] = 0;
}

/* Standard IEEE 802.3 CRC32 (256-entry lookup table for fast RAM/flash verification) */
static uint32_t crc_tab[256];
static int crc_tab_ready = 0;

static void crc_tab_init(void) {
    if (crc_tab_ready) return;
    for (uint32_t i = 0; i < 256u; i++) {
        uint32_t c = i;
        for (int b = 0; b < 8; b++)
            c = (c >> 1) ^ (0xedb88320u & (0u - (c & 1u)));
        crc_tab[i] = c;
    }
    crc_tab_ready = 1;
}

uint32_t web_crc32_update(uint32_t crc, const uint8_t *data, uint32_t len) {
    crc_tab_init();
    uint32_t c = ~crc;
    while (len--) {
        c = (c >> 8) ^ crc_tab[(c ^ *data++) & 0xffu];
    }
    return ~c;
}

uint32_t web_crc32(const uint8_t *data, uint32_t len) {
    return web_crc32_update(0u, data, len);
}

#ifdef TARGET_7B4
static const struct sr74_slot_geom GEOM_ACTIVE = {
    .name             = "V1.0.0.7B4.8000",
    .prefix_crc32     = 0xa8c44231u,
    .nand_kernel_off  = 0x05980000u,
    .nand_kernel_len  = 0x00560000u,
    .nand_root_off    = 0x05ee0000u,
    .nand_root_max    = 0x03840000u,
    .nand_header_off  = 0x09720000u,
    .nand_header_len  = 0x00020000u,
    .nand_overlay_off = 0x09740000u,
    .nand_overlay_len = 0x010c0000u,
};
#elif defined(TARGET_8B4)
static const struct sr74_slot_geom GEOM_ACTIVE = {
    .name             = "V1.0.0.8B4.8000",
    .prefix_crc32     = 0x955e3c9cu,
    .nand_kernel_off  = 0x05980000u,
    .nand_kernel_len  = 0x00560000u,
    .nand_root_off    = 0x05ee0000u,
    .nand_root_max    = 0x03940000u,
    .nand_header_off  = 0x09820000u,
    .nand_header_len  = 0x00020000u,
    .nand_overlay_off = 0x09840000u,
    .nand_overlay_len = 0x00fc0000u,
};
#else
static const struct sr74_slot_geom GEOM_ACTIVE = {
    .name             = "V1.0.0.6B3.8000",
    .prefix_crc32     = 0xc605f32eu,
    .nand_kernel_off  = 0x05980000u,
    .nand_kernel_len  = 0x00520000u,
    .nand_root_off    = 0x05ea0000u,
    .nand_root_max    = 0x03540000u,
    .nand_header_off  = 0x093e0000u,
    .nand_header_len  = 0x00020000u,
    .nand_overlay_off = 0x09400000u,
    .nand_overlay_len = 0x01400000u,
};
#endif

const struct sr74_slot_geom *web_geom_6b3(void) { return &GEOM_ACTIVE; }

int web_validate_pkg(const uint8_t *buf, uint32_t len, const struct sr74_slot_geom *g, char *msg, uint32_t msg_cap) {
    if (len < sizeof(struct sr74_web_pkg_hdr) + 0x20000u) {
        w_strcpy(msg, msg_cap, "ERR: 固件文件过小，非 SR7410 Web 固件包");
        return -1;
    }
    const struct sr74_web_pkg_hdr *h = (const struct sr74_web_pkg_hdr *)buf;
    if (h->magic0 != SR74_WEB_MAGIC_0 || h->magic1 != SR74_WEB_MAGIC_1) {
        w_strcpy(msg, msg_cap, "ERR: 固件魔数不匹配 (需要 SR74WEB1 单文件固件包)");
        return -2;
    }
    if (h->profile_crc32 != g->prefix_crc32) {
        w_strcpy(msg, msg_cap, "ERR: 固件版本不匹配本机原厂基线 (防误刷拦截)");
        return -3;
    }
    if (h->total_size != len) {
        w_strcpy(msg, msg_cap, "ERR: 上传字节数与固件头声明不一致");
        return -4;
    }
    if (h->kernel_len != g->nand_kernel_len ||
        h->header_len != g->nand_header_len ||
        h->root_len == 0 || h->root_len > g->nand_root_max || (h->root_len & 0x1ffffu)) {
        w_strcpy(msg, msg_cap, "ERR: 固件内各分区长度非法或未 128KiB 对齐");
        return -5;
    }
    if (h->kernel_off < 80u || h->kernel_off + h->kernel_len > len ||
        h->root_off < 80u   || h->root_off + h->root_len > len ||
        h->header_off < 80u || h->header_off + h->header_len > len) {
        w_strcpy(msg, msg_cap, "ERR: 固件内部分区偏移越界");
        return -6;
    }

    /* 1. Full payload SHA256 */
    web_puts("[WEB-VAL] 1/3 sha256...\n");
    SHA256_CTX ctx;
    uint8_t digest[32];
    sha256_init(&ctx);
    sha256_update(&ctx, buf + 80u, len - 80u);
    sha256_final(&ctx, digest);
    if (!w_eq(digest, h->payload_sha256, 32)) {
        web_puts("[WEB-VAL] FAIL sha256\n");
        w_strcpy(msg, msg_cap, "ERR: 固件整体 SHA256 校验失败，请重新上传");
        return -7;
    }

    /* 2. Verify B-header inner/outer CRC32 & board magic & kernel/rootfs CRC32 */
    web_puts("[WEB-VAL] 2/3 hdr & kernel crc32...\n");
    const uint8_t *hdr = buf + h->header_off;
    const uint8_t *krn = buf + h->kernel_off;
    const uint8_t *rt  = buf + h->root_off;

    static const uint8_t board_magic[12] = "ZXSLC SR7410";
    if (!w_eq(hdr + 0x6cu, board_magic, 12)) {
        w_strcpy(msg, msg_cap, "ERR: B 槽校验头板型魔数不是 ZXSLC SR7410");
        return -8;
    }
    if (le32(hdr + 0x98u) != g->prefix_crc32) {
        w_strcpy(msg, msg_cap, "ERR: B 槽校验头 U-Boot 前缀 CRC32 不匹配");
        return -9;
    }
    if (web_crc32(hdr, 0xa4u) != le32(hdr + 0xa4u) ||
        web_crc32(hdr, 0x1fcu) != le32(hdr + 0x1fcu)) {
        w_strcpy(msg, msg_cap, "ERR: B 槽校验头内部/外部 CRC32 损坏");
        return -10;
    }
    uint32_t klen = le32(hdr + 0x34u);
    uint32_t kcrc = le32(hdr + 0x3cu);
    if (0x20u + klen > h->kernel_len || web_crc32(krn + 0x20u, klen) != kcrc) {
        w_strcpy(msg, msg_cap, "ERR: 内核载荷 CRC32 校验失败");
        return -11;
    }
    if (rt[0] != 'h' || rt[1] != 's' || rt[2] != 'q' || rt[3] != 's') {
        w_strcpy(msg, msg_cap, "ERR: RootFS 非 SquashFS 镜像");
        return -12;
    }
    /* RootFS padded CRC32 over full nand_root_max */
    web_puts("[WEB-VAL] 3/3 rootfs crc32...\n");
    uint32_t rcrc = web_crc32(rt, h->root_len);
    uint32_t rem = g->nand_root_max - h->root_len;
    static uint8_t ff_chunk[1024];
    for (uint32_t i = 0; i < sizeof(ff_chunk); i++) ff_chunk[i] = 0xffu;
    while (rem > 0) {
        uint32_t n = rem > sizeof(ff_chunk) ? (uint32_t)sizeof(ff_chunk) : rem;
        rcrc = web_crc32_update(rcrc, ff_chunk, n);
        rem -= n;
    }
    if (rcrc != le32(hdr + 0x48u)) {
        web_puts("[WEB-VAL] FAIL rootfs crc32\n");
        w_strcpy(msg, msg_cap, "ERR: RootFS 全区填充 CRC32 与校验头不匹配");
        return -13;
    }

    web_puts("[WEB-VAL] OK all checks passed\n");
    w_strcpy(msg, msg_cap, "OK: 固件 SHA256 与 CRC32 全量交叉校验通过");
    return 0;
}

static int run_nand_erase(uint32_t off, uint32_t len) {
    /* HARD FENCE: NEVER allow touching anything below B-slot kernel (0x05980000) */
    if (off < 0x05980000u || len == 0 || off + len > 0x0a800000u) return -99;
    char s_off[16], s_len[16];
    u32_to_hex(off, s_off);
    u32_to_hex(len, s_len);
    char *argv[4] = { "nand", "erase", s_off, s_len };
    return web_nand_cmd(4, argv);
}

static int run_nand_write(uint64_t ram_addr, uint32_t off, uint32_t len) {
    if (off < 0x05980000u || len == 0 || off + len > 0x0a800000u) return -99;
    char s_ram[16], s_off[16], s_len[16];
    u32_to_hex((uint32_t)ram_addr, s_ram);
    u32_to_hex(off, s_off);
    u32_to_hex(len, s_len);
    char *argv[5] = { "nand", "write", s_ram, s_off, s_len };
    return web_nand_cmd(5, argv);
}

int web_flash_b_slot(const uint8_t *buf, uint32_t len, const struct sr74_slot_geom *g, int dry_run, char *msg, uint32_t msg_cap) {
    int rc = web_validate_pkg(buf, len, g, msg, msg_cap);
    if (rc != 0) return rc;
    if (dry_run) {
        w_strcpy(msg, msg_cap, "DRY-RUN OK: 固件校验 100% 通过 (未写入闪存)");
        return 0;
    }
    const struct sr74_web_pkg_hdr *h = (const struct sr74_web_pkg_hdr *)buf;
    uint64_t base = (uint64_t)(uintptr_t)buf;

    web_puts("[WEB-FLASH] 1/5 Invalidate old B-header...\n");
    if (run_nand_erase(g->nand_header_off, g->nand_header_len) != 0) {
        w_strcpy(msg, msg_cap, "ERR: 擦除旧 B 校验头失败");
        return -20;
    }
    web_puts("[WEB-FLASH] 2/5 Erase & write B-kernel...\n");
    if (run_nand_erase(g->nand_kernel_off, g->nand_kernel_len) != 0 ||
        run_nand_write(base + h->kernel_off, g->nand_kernel_off, g->nand_kernel_len) != 0) {
        w_strcpy(msg, msg_cap, "ERR: 刷写 B 槽内核失败 (A 槽完好)");
        return -21;
    }
    web_puts("[WEB-FLASH] 3/5 Erase & write B-rootfs...\n");
    if (run_nand_erase(g->nand_root_off, g->nand_root_max) != 0 ||
        run_nand_write(base + h->root_off, g->nand_root_off, h->root_len) != 0) {
        w_strcpy(msg, msg_cap, "ERR: 刷写 B 槽 RootFS 失败 (A 槽完好)");
        return -22;
    }
    if (!(h->flags & 1u)) {
        web_puts("[WEB-FLASH] 4/5 Erase B-overlay...\n");
        if (run_nand_erase(g->nand_overlay_off, g->nand_overlay_len) != 0) {
            w_strcpy(msg, msg_cap, "ERR: 清空 Overlay 失败");
            return -23;
        }
    }
    web_puts("[WEB-FLASH] 5/5 Commit B-header (Header-Last)...\n");
    if (run_nand_write(base + h->header_off, g->nand_header_off, g->nand_header_len) != 0) {
        w_strcpy(msg, msg_cap, "ERR: 提交 B 槽校验头失败 (A 槽完好)");
        return -24;
    }
    w_strcpy(msg, msg_cap, "OK: B 槽固件刷写完成，正在重启...");
    return 0;
}

int web_restore_stock_a(const struct sr74_slot_geom *g, int dry_run, char *msg, uint32_t msg_cap) {
    if (dry_run) {
        w_strcpy(msg, msg_cap, "DRY-RUN OK: 模拟擦除 B 槽校验头回退原厂 A 槽");
        return 0;
    }
    web_puts("[WEB-RESTORE] Erasing B-header to boot stock A-slot...\n");
    if (run_nand_erase(g->nand_header_off, g->nand_header_len) != 0) {
        w_strcpy(msg, msg_cap, "ERR: 擦除 B 校验头失败");
        return -30;
    }
    w_strcpy(msg, msg_cap, "OK: 已恢复原厂 A 槽启动，正在重启...");
    return 0;
}
