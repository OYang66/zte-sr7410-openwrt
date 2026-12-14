// SPDX-License-Identifier: GPL-2.0-only
/*
 * sr7410_webflash.c - Self-contained ARM64 SR74WEB1 Verifier & Atomic Header-Last Flasher.
 *
 * SAFETY INVARIANTS:
 *   1. NEVER opens bootloader/tags/wifi/oem_cfg/kernel1/kernel2 for writing.
 *   2. Writes ONLY to the kernel-fenced "b_firmware" MTD partition [0x05980000, off_hdr)
 *      and "b_header" (128 KiB), plus optional "rootfs_data" (overlay).
 *      The 1.5 MiB Immortal Web U-Boot prefix [0x05800000, 0x05980000) is NEVER writable.
 *   3. Refuses to flash unless running from tmpfs/ramfs (stage2) unless --dry-run is passed.
 *   4. Performs full SHA-256 + IEEE CRC32 + 6B3/7B4 profile + live U-Boot prefix CRC32
 *      cross-verification and zero-bad-block scan BEFORE erasing a single byte.
 *   5. Strict Header-Last transaction:
 *      erase b_header -> flash & read-back verify kernel -> flash & read-back verify rootfs ->
 *      handle overlay/backup -> re-verify U-Boot prefix zero drift -> adapt serial & commit
 *      b_header with byte-for-byte read-back verification (erase b_header on failure).
 */

#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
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

#ifndef TMPFS_MAGIC
#define TMPFS_MAGIC 0x01021994
#endif
#ifndef RAMFS_MAGIC
#define RAMFS_MAGIC 0x858458f6
#endif

struct erase_info_user {
	uint32_t start;
	uint32_t length;
};

struct mtd_info_user {
	uint8_t  type;
	uint32_t flags;
	uint32_t size;
	uint32_t erasesize;
	uint32_t writesize;
	uint32_t oobsize;
	uint64_t padding;
};

#define MEMGETINFO      _IOR('M', 1, struct mtd_info_user)
#define MEMERASE        _IOW('M', 2, struct erase_info_user)
#define MEMGETBADBLOCK  _IOW('M', 11, int64_t)
#define MTD_WRITEABLE_F 0x400u

#define EB_SIZE         0x00020000u
#define LEN_PREFIX      0x00180000u
#define LEN_HEADER      0x00020000u
#define SR74_MAGIC_0    0x34375253u /* "SR74" */
#define SR74_MAGIC_1    0x31424557u /* "WEB1" */
#define WEB_HDR_SIZE    80u

typedef struct {
	const char *id;
	const char *label;
	uint32_t prefix_crc32;
	uint32_t len_kernel;
	uint32_t off_rootfs_in_slot; /* relative to 0x05800000 */
	uint32_t len_rootfs_max;
	uint32_t hdr_rootfs_off;
	uint32_t off_header_in_slot; /* relative to 0x05800000 */
	uint32_t len_overlay;
	uint32_t a_hdr_off_in_k1;    /* relative to kernel1 (0x00800000) */
} SlotProfile;

static const SlotProfile PROFILES[] = {
	{
		.id = "6B3",
		.label = "V1.0.0.6B3.8000",
		.prefix_crc32 = 0xc605f32eu,
		.len_kernel = 0x00520000u,
		.off_rootfs_in_slot = 0x006a0000u,
		.len_rootfs_max = 0x03540000u,
		.hdr_rootfs_off = 0x006a0314u,
		.off_header_in_slot = 0x03be0000u,
		.len_overlay = 0x01400000u,
		.a_hdr_off_in_k1 = 0x03be0000u,
	},
	{
		.id = "7B4",
		.label = "V1.0.0.7B4.8000",
		.prefix_crc32 = 0xa8c44231u,
		.len_kernel = 0x00560000u,
		.off_rootfs_in_slot = 0x006e0000u,
		.len_rootfs_max = 0x03840000u,
		.hdr_rootfs_off = 0x006e0314u,
		.off_header_in_slot = 0x03f20000u,
		.len_overlay = 0x010c0000u,
		.a_hdr_off_in_k1 = 0x03f20000u,
	},
};

static const uint8_t KERNEL_MAGIC[16] = {
	0x33, 0x33, 0x33, 0x33, 0xcc, 0xcc, 0xcc, 0xcc,
	0x88, 0x88, 0x88, 0x88, 0xdd, 0xdd, 0xdd, 0xdd
};

/* ---------------- IEEE 802.3 CRC32 ---------------- */
static uint32_t crc32_tbl[256];
static int crc32_ready = 0;

static void crc32_init(void) {
	if (crc32_ready) return;
	for (uint32_t i = 0; i < 256; i++) {
		uint32_t c = i;
		for (int j = 0; j < 8; j++)
			c = (c & 1u) ? (0xedb88320u ^ (c >> 1)) : (c >> 1);
		crc32_tbl[i] = c;
	}
	crc32_ready = 1;
}

static uint32_t crc32_update(uint32_t crc, const uint8_t *buf, size_t len) {
	crc32_init();
	uint32_t c = ~crc;
	for (size_t i = 0; i < len; i++)
		c = crc32_tbl[(c ^ buf[i]) & 0xffu] ^ (c >> 8);
	return ~c;
}

/* ---------------- FIPS 180-4 SHA-256 ---------------- */
typedef struct {
	uint32_t s[8];
	uint64_t bits;
	uint8_t  buf[64];
	size_t   len;
} Sha256Ctx;

static const uint32_t SHA256_K[64] = {
	0x428a2f98u,0x71374491u,0xb5c0fbcfu,0xe9b5dba5u,0x3956c25bu,0x59f111f1u,0x923f82a4u,0xab1c5ed5u,
	0xd807aa98u,0x12835b01u,0x243185beu,0x550c7dc3u,0x72be5d74u,0x80deb1feu,0x9bdc06a7u,0xc19bf174u,
	0xe49b69c1u,0xefbe4786u,0x0fc19dc6u,0x240ca1ccu,0x2de92c6fu,0x4a7484aau,0x5cb0a9dcu,0x76f988dau,
	0x983e5152u,0xa831c66du,0xb00327c8u,0xbf597fc7u,0xc6e00bf3u,0xd5a79147u,0x06ca6351u,0x14292967u,
	0x27b70a85u,0x2e1b2138u,0x4d2c6dfcu,0x53380d13u,0x650a7354u,0x766a0abbu,0x81c2c92eu,0x92722c85u,
	0xa2bfe8a1u,0xa81a664bu,0xc24b8b70u,0xc76c51a3u,0xd192e819u,0xd6990624u,0xf40e3585u,0x106aa070u,
	0x19a4c116u,0x1e376c08u,0x2748774cu,0x34b0bcb5u,0x391c0cb3u,0x4ed8aa4au,0x5b9cca4fu,0x682e6ff3u,
	0x748f82eeu,0x78a5636fu,0x84c87814u,0x8cc70208u,0x90befffau,0xa4506cebu,0xbef9a3f7u,0xc67178f2u
};

static inline uint32_t ror32(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }

static void sha256_compress(Sha256Ctx *ctx, const uint8_t b[64]) {
	uint32_t w[64];
	for (int i = 0; i < 16; i++)
		w[i] = ((uint32_t)b[i*4] << 24) | ((uint32_t)b[i*4+1] << 16) |
		       ((uint32_t)b[i*4+2] << 8) | (uint32_t)b[i*4+3];
	for (int i = 16; i < 64; i++) {
		uint32_t s0 = ror32(w[i-15], 7) ^ ror32(w[i-15], 18) ^ (w[i-15] >> 3);
		uint32_t s1 = ror32(w[i-2], 17) ^ ror32(w[i-2], 19) ^ (w[i-2] >> 10);
		w[i] = w[i-16] + s0 + w[i-7] + s1;
	}
	uint32_t a=ctx->s[0], bb=ctx->s[1], c=ctx->s[2], d=ctx->s[3];
	uint32_t e=ctx->s[4], f=ctx->s[5], g=ctx->s[6], h=ctx->s[7];
	for (int i = 0; i < 64; i++) {
		uint32_t S1 = ror32(e, 6) ^ ror32(e, 11) ^ ror32(e, 25);
		uint32_t ch = (e & f) ^ ((~e) & g);
		uint32_t t1 = h + S1 + ch + SHA256_K[i] + w[i];
		uint32_t S0 = ror32(a, 2) ^ ror32(a, 13) ^ ror32(a, 22);
		uint32_t maj = (a & bb) ^ (a & c) ^ (bb & c);
		uint32_t t2 = S0 + maj;
		h = g; g = f; f = e; e = d + t1;
		d = c; c = bb; bb = a; a = t1 + t2;
	}
	ctx->s[0]+=a; ctx->s[1]+=bb; ctx->s[2]+=c; ctx->s[3]+=d;
	ctx->s[4]+=e; ctx->s[5]+=f; ctx->s[6]+=g; ctx->s[7]+=h;
}

static void sha256_init(Sha256Ctx *ctx) {
	ctx->s[0]=0x6a09e667u; ctx->s[1]=0xbb67ae85u; ctx->s[2]=0x3c6ef372u; ctx->s[3]=0xa54ff53au;
	ctx->s[4]=0x510e527fu; ctx->s[5]=0x9b05688cu; ctx->s[6]=0x1f83d9abu; ctx->s[7]=0x5be0cd19u;
	ctx->bits = 0;
	ctx->len = 0;
}

static void sha256_update(Sha256Ctx *ctx, const uint8_t *data, size_t len) {
	ctx->bits += (uint64_t)len * 8ULL;
	while (len > 0) {
		size_t take = 64 - ctx->len;
		if (take > len) take = len;
		memcpy(ctx->buf + ctx->len, data, take);
		ctx->len += take;
		data += take;
		len -= take;
		if (ctx->len == 64) {
			sha256_compress(ctx, ctx->buf);
			ctx->len = 0;
		}
	}
}

static void sha256_final(Sha256Ctx *ctx, uint8_t out[32]) {
	ctx->buf[ctx->len++] = 0x80;
	if (ctx->len > 56) {
		memset(ctx->buf + ctx->len, 0, 64 - ctx->len);
		sha256_compress(ctx, ctx->buf);
		ctx->len = 0;
	}
	memset(ctx->buf + ctx->len, 0, 56 - ctx->len);
	for (int i = 0; i < 8; i++)
		ctx->buf[56 + i] = (uint8_t)(ctx->bits >> (56 - i * 8));
	sha256_compress(ctx, ctx->buf);
	for (int i = 0; i < 8; i++) {
		out[i*4]   = (uint8_t)(ctx->s[i] >> 24);
		out[i*4+1] = (uint8_t)(ctx->s[i] >> 16);
		out[i*4+2] = (uint8_t)(ctx->s[i] >> 8);
		out[i*4+3] = (uint8_t)(ctx->s[i]);
	}
}

static void hex_encode(const uint8_t *in, size_t len, char *out) {
	static const char hx[] = "0123456789abcdef";
	for (size_t i = 0; i < len; i++) {
		out[i*2] = hx[(in[i] >> 4) & 0xf];
		out[i*2+1] = hx[in[i] & 0xf];
	}
	out[len*2] = '\0';
}

static inline uint32_t rd_le32(const uint8_t *p) {
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static inline void wr_le32(uint8_t *p, uint32_t v) {
	p[0] = (uint8_t)(v & 0xffu); p[1] = (uint8_t)((v >> 8) & 0xffu);
	p[2] = (uint8_t)((v >> 16) & 0xffu); p[3] = (uint8_t)((v >> 24) & 0xffu);
}

static void json_escape(const char *s, char *out, size_t cap) {
	size_t o = 0;
	if (!s) s = "";
	for (; *s && o + 6 < cap; s++) {
		unsigned char ch = (unsigned char)*s;
		if (ch == '"' || ch == '\\') { out[o++] = '\\'; out[o++] = (char)ch; }
		else if (ch == '\n') { out[o++] = '\\'; out[o++] = 'n'; }
		else if (ch == '\r') { out[o++] = '\\'; out[o++] = 'r'; }
		else if (ch < 0x20) { o += (size_t)snprintf(out + o, cap - o, "\\u%04x", ch); }
		else { out[o++] = (char)ch; }
	}
	out[o] = '\0';
}

static int pread_full(int fd, uint8_t *buf, size_t len, off_t off) {
	size_t done = 0;
	while (done < len) {
		ssize_t n = pread(fd, buf + done, len - done, off + (off_t)done);
		if (n < 0) { if (errno == EINTR) continue; return -1; }
		if (n == 0) return -1;
		done += (size_t)n;
	}
	return 0;
}

static int pwrite_full(int fd, const uint8_t *buf, size_t len, off_t off) {
	size_t done = 0;
	while (done < len) {
		ssize_t n = pwrite(fd, buf + done, len - done, off + (off_t)done);
		if (n < 0) { if (errno == EINTR) continue; return -1; }
		if (n == 0) return -1;
		done += (size_t)n;
	}
	return 0;
}

static const SlotProfile *find_profile_by_id(const char *id) {
	if (!id) return NULL;
	for (size_t i = 0; i < sizeof(PROFILES)/sizeof(PROFILES[0]); i++)
		if (strcmp(PROFILES[i].id, id) == 0) return &PROFILES[i];
	return NULL;
}

static const SlotProfile *find_profile_by_crc(uint32_t crc) {
	for (size_t i = 0; i < sizeof(PROFILES)/sizeof(PROFILES[0]); i++)
		if (PROFILES[i].prefix_crc32 == crc) return &PROFILES[i];
	return NULL;
}

static int find_mtd_by_name(const char *name, char *dev_out, size_t cap, uint32_t *size_out, uint32_t *erase_out) {
	FILE *fp = fopen("/proc/mtd", "r");
	if (!fp) return -1;
	char line[256];
	int found = -1;
	while (fgets(line, sizeof(line), fp)) {
		char mdev[16], mname[64];
		unsigned int msz = 0, mer = 0;
		if (sscanf(line, "%15[^:]: %x %x \"%63[^\"]\"", mdev, &msz, &mer, mname) == 4) {
			if (strcmp(mname, name) == 0) {
				snprintf(dev_out, cap, "/dev/%s", mdev);
				if (size_out) *size_out = msz;
				if (erase_out) *erase_out = mer;
				found = 0;
				break;
			}
		}
	}
	fclose(fp);
	return found;
}

static int read_mtd_flags(const char *mtd_dev, uint32_t *flags_out) {
	const char *base = strrchr(mtd_dev, '/');
	base = base ? base + 1 : mtd_dev;
	char path[128], buf[64];
	snprintf(path, sizeof(path), "/sys/class/mtd/%s/flags", base);
	int fd = open(path, O_RDONLY);
	if (fd < 0) return -1;
	ssize_t n = read(fd, buf, sizeof(buf) - 1);
	close(fd);
	if (n <= 0) return -1;
	buf[n] = '\0';
	*flags_out = (uint32_t)strtoul(buf, NULL, 0);
	return 0;
}

static const char *identify_uboot_sha256(const char *sha) {
	if (strcmp(sha, "a6292edd018c8fb21cd70b13c6376caa2870ccb82257ce9e1e7e42c847c5c133") == 0)
		return "原厂 6B3 U-Boot 前缀";
	if (strcmp(sha, "103359735caa8fb63e5c3bf74d6de402116c9baf70685fdb836a7467d47d6e69") == 0)
		return "6B3 增强版 U-Boot 前缀";
	if (strcmp(sha, "078d622e4e24391e6358bf85e2957cbe74842b16e13a029b0e2f6df317f8fd9e") == 0)
		return "原厂 7B4 U-Boot 前缀";
	return "不死 Web U-Boot / 自定义 B 槽前缀 (CRC32 已校验)";
}

typedef struct {
	int ok;
	const SlotProfile *profile;
	char k1_dev[32];
	char k2_dev[32];
	char hdr_dev[32];
	char ov_dev[32];
	uint32_t k2_size;
	uint32_t ov_size;
	int k2_readonly;
	int hdr_writable;
	int bfw_ko_present;
	int b_prefix_ok;
	uint32_t b_prefix_crc32;
	char b_prefix_sha256[65];
	uint32_t a_serial;
	uint32_t b_serial;
	char b_soft_ver[48];
	char b_build_date[32];
	int tmp_free_mib;
	char err[256];
} DeviceInfo;

static void sanitize_ascii(const uint8_t *src, size_t max_len, char *dst, size_t cap) {
	size_t o = 0;
	for (size_t i = 0; i < max_len && o + 1 < cap; i++) {
		if (src[i] == 0 || src[i] == 0xff) break;
		if (src[i] >= 0x20 && src[i] <= 0x7e) dst[o++] = (char)src[i];
	}
	dst[o] = '\0';
}

static int probe_device(DeviceInfo *di) {
	memset(di, 0, sizeof(*di));
	struct statvfs stv;
	if (statvfs("/tmp", &stv) == 0)
		di->tmp_free_mib = (int)(((uint64_t)stv.f_bavail * stv.f_frsize) / (1024ULL * 1024ULL));

	di->bfw_ko_present = (access("/lib/modules/6.18.38+/sr7410_bfw.ko", R_OK) == 0) ? 1 : 0;

	uint32_t k1_sz=0, k1_er=0, k2_er=0, hdr_sz=0, hdr_er=0, ov_er=0;
	if (find_mtd_by_name("kernel1", di->k1_dev, sizeof(di->k1_dev), &k1_sz, &k1_er) != 0 ||
	    find_mtd_by_name("kernel2", di->k2_dev, sizeof(di->k2_dev), &di->k2_size, &k2_er) != 0 ||
	    find_mtd_by_name("b_header", di->hdr_dev, sizeof(di->hdr_dev), &hdr_sz, &hdr_er) != 0 ||
	    find_mtd_by_name("rootfs_data", di->ov_dev, sizeof(di->ov_dev), &di->ov_size, &ov_er) != 0) {
		snprintf(di->err, sizeof(di->err), "未检测到完整的 SR7410 MTD 分区表 (需要 kernel1/kernel2/b_header/rootfs_data)");
		return -1;
	}
	if (hdr_sz != LEN_HEADER || hdr_er != EB_SIZE || k2_er != EB_SIZE) {
		snprintf(di->err, sizeof(di->err), "MTD 擦除块或 b_header 尺寸异常");
		return -1;
	}

	uint32_t k2_flags = 0, hdr_flags = 0;
	if (read_mtd_flags(di->k2_dev, &k2_flags) == 0)
		di->k2_readonly = ((k2_flags & MTD_WRITEABLE_F) == 0) ? 1 : 0;
	if (read_mtd_flags(di->hdr_dev, &hdr_flags) == 0)
		di->hdr_writable = ((hdr_flags & MTD_WRITEABLE_F) != 0) ? 1 : 0;

	if (di->k2_size == PROFILES[0].off_header_in_slot && di->ov_size == PROFILES[0].len_overlay)
		di->profile = &PROFILES[0];
	else if (di->k2_size == PROFILES[1].off_header_in_slot && di->ov_size == PROFILES[1].len_overlay)
		di->profile = &PROFILES[1];
	else {
		snprintf(di->err, sizeof(di->err), "无法识别的 SR7410 基线分区尺寸 (kernel2=0x%x overlay=0x%x)", di->k2_size, di->ov_size);
		return -1;
	}

	/* Read & hash 1.5 MiB U-Boot B-prefix from kernel2 [0..0x180000) */
	int fd_k2 = open(di->k2_dev, O_RDONLY);
	if (fd_k2 < 0) {
		snprintf(di->err, sizeof(di->err), "无法读取 %s: %s", di->k2_dev, strerror(errno));
		return -1;
	}
	uint8_t *buf = (uint8_t *)malloc(EB_SIZE);
	if (!buf) { close(fd_k2); return -1; }
	Sha256Ctx sctx;
	sha256_init(&sctx);
	uint32_t pcrc = 0;
	for (uint32_t off = 0; off < LEN_PREFIX; off += EB_SIZE) {
		if (pread_full(fd_k2, buf, EB_SIZE, (off_t)off) != 0) {
			free(buf); close(fd_k2);
			snprintf(di->err, sizeof(di->err), "读取 B 槽 U-Boot 前缀失败 @0x%x", off);
			return -1;
		}
		pcrc = crc32_update(pcrc, buf, EB_SIZE);
		sha256_update(&sctx, buf, EB_SIZE);
	}
	close(fd_k2);
	uint8_t dig[32];
	sha256_final(&sctx, dig);
	hex_encode(dig, 32, di->b_prefix_sha256);
	di->b_prefix_crc32 = pcrc;
	di->b_prefix_ok = (pcrc == di->profile->prefix_crc32) ? 1 : 0;

	/* Read b_header */
	int fd_hdr = open(di->hdr_dev, O_RDONLY);
	if (fd_hdr >= 0) {
		uint8_t hdr[512];
		if (pread_full(fd_hdr, hdr, sizeof(hdr), 0) == 0 &&
		    memcmp(hdr + 0x6c, "ZXSLC SR7410", 12) == 0) {
			di->b_serial = rd_le32(hdr + 0x1f4);
			sanitize_ascii(hdr + 0x10, 32, di->b_soft_ver, sizeof(di->b_soft_ver));
			sanitize_ascii(hdr + 0xa8, 20, di->b_build_date, sizeof(di->b_build_date));
		}
		close(fd_hdr);
	}

	/* Read A-slot serial (read-only) */
	int fd_k1 = open(di->k1_dev, O_RDONLY);
	if (fd_k1 >= 0) {
		uint8_t ahdr[512];
		if (pread_full(fd_k1, ahdr, sizeof(ahdr), (off_t)di->profile->a_hdr_off_in_k1) == 0 &&
		    memcmp(ahdr + 0x6c, "ZXSLC SR7410", 12) == 0) {
			di->a_serial = rd_le32(ahdr + 0x1f4);
		}
		close(fd_k1);
	}

	free(buf);
	di->ok = 1;
	return 0;
}

typedef struct {
	int ok;
	const SlotProfile *profile;
	uint32_t total_size;
	uint32_t kernel_off, kernel_len;
	uint32_t root_off, root_len;
	uint32_t header_off, header_len;
	uint32_t flags;
	uint32_t hdr_serial;
	uint32_t hdr_klen, hdr_kcrc, hdr_rcrc;
	char payload_sha256[65];
	char soft_ver[48];
	char build_date[32];
	char err[256];
} PkgInfo;

static int verify_package(const char *path, const SlotProfile *expected_prof, PkgInfo *pi) {
	memset(pi, 0, sizeof(*pi));
	struct stat st;
	if (lstat(path, &st) != 0) {
		snprintf(pi->err, sizeof(pi->err), "无法访问固件文件: %s", strerror(errno));
		return -1;
	}
	if (!S_ISREG(st.st_mode)) {
		snprintf(pi->err, sizeof(pi->err), "拒绝非普通文件或符号链接");
		return -1;
	}
	if (st.st_size < (off_t)(WEB_HDR_SIZE + LEN_HEADER) || st.st_size > 128LL * 1024 * 1024) {
		snprintf(pi->err, sizeof(pi->err), "固件文件大小异常 (%lld 字节)", (long long)st.st_size);
		return -1;
	}

	int fd = open(path, O_RDONLY);
	if (fd < 0) {
		snprintf(pi->err, sizeof(pi->err), "无法打开固件文件: %s", strerror(errno));
		return -1;
	}

	uint8_t wh[WEB_HDR_SIZE];
	if (pread_full(fd, wh, WEB_HDR_SIZE, 0) != 0) {
		close(fd);
		snprintf(pi->err, sizeof(pi->err), "读取固件头失败");
		return -1;
	}

	uint32_t m0 = rd_le32(wh + 0);
	uint32_t m1 = rd_le32(wh + 4);
	uint32_t pcrc = rd_le32(wh + 8);
	pi->total_size = rd_le32(wh + 12);
	pi->kernel_off = rd_le32(wh + 16);
	pi->kernel_len = rd_le32(wh + 20);
	pi->root_off   = rd_le32(wh + 24);
	pi->root_len   = rd_le32(wh + 28);
	pi->header_off = rd_le32(wh + 32);
	pi->header_len = rd_le32(wh + 36);
	pi->flags      = rd_le32(wh + 40);

	if (m0 != SR74_MAGIC_0 || m1 != SR74_MAGIC_1) {
		close(fd);
		snprintf(pi->err, sizeof(pi->err), "固件魔数不匹配 (仅支持 SR74WEB1 单文件固件包，防止误刷损坏系统)");
		return -1;
	}

	const SlotProfile *prof = find_profile_by_crc(pcrc);
	if (!prof) {
		close(fd);
		snprintf(pi->err, sizeof(pi->err), "未知的 SR7410 基线 CRC32 (0x%08x)", pcrc);
		return -1;
	}
	pi->profile = prof;

	if (expected_prof && prof != expected_prof) {
		close(fd);
		snprintf(pi->err, sizeof(pi->err), "固件基线不匹配！本机为 %s，固件包为 %s (已防误刷拦截)",
		         expected_prof->id, prof->id);
		return -1;
	}

	if ((uint64_t)pi->total_size != (uint64_t)st.st_size) {
		close(fd);
		snprintf(pi->err, sizeof(pi->err), "固件字节数不完整 (实际 %lld != 头部声明 %u)",
		         (long long)st.st_size, pi->total_size);
		return -1;
	}

	if (pi->kernel_len != prof->len_kernel ||
	    pi->header_len != LEN_HEADER ||
	    pi->root_len == 0 || pi->root_len > prof->len_rootfs_max || (pi->root_len % EB_SIZE) != 0) {
		close(fd);
		snprintf(pi->err, sizeof(pi->err), "固件内部分区长度非法或未 128KiB 对齐");
		return -1;
	}

	if (pi->kernel_off < WEB_HDR_SIZE || (uint64_t)pi->kernel_off + pi->kernel_len > pi->total_size ||
	    pi->root_off < WEB_HDR_SIZE   || (uint64_t)pi->root_off + pi->root_len > pi->total_size ||
	    pi->header_off < WEB_HDR_SIZE || (uint64_t)pi->header_off + pi->header_len > pi->total_size) {
		close(fd);
		snprintf(pi->err, sizeof(pi->err), "固件内部分区偏移越界");
		return -1;
	}

	/* 1. Full payload SHA-256 [80..total_size) */
	uint8_t *buf = (uint8_t *)malloc(EB_SIZE);
	if (!buf) { close(fd); return -1; }
	Sha256Ctx sctx;
	sha256_init(&sctx);
	uint32_t rem = pi->total_size - WEB_HDR_SIZE;
	off_t cur = WEB_HDR_SIZE;
	while (rem > 0) {
		size_t chunk = rem > EB_SIZE ? EB_SIZE : rem;
		if (pread_full(fd, buf, chunk, cur) != 0) {
			free(buf); close(fd);
			snprintf(pi->err, sizeof(pi->err), "读取固件载荷失败");
			return -1;
		}
		sha256_update(&sctx, buf, chunk);
		cur += (off_t)chunk;
		rem -= (uint32_t)chunk;
	}
	uint8_t dig[32];
	sha256_final(&sctx, dig);
	hex_encode(dig, 32, pi->payload_sha256);
	if (memcmp(dig, wh + 48, 32) != 0) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "固件整体 SHA-256 校验失败，文件可能已损坏或不完整");
		return -1;
	}

	/* 2. Validate embedded B-header */
	uint8_t hdr[512];
	if (pread_full(fd, hdr, sizeof(hdr), (off_t)pi->header_off) != 0) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "读取内嵌 B 槽校验头失败");
		return -1;
	}
	if (memcmp(hdr + 0x6c, "ZXSLC SR7410", 12) != 0) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "B 槽校验头板型魔数不是 ZXSLC SR7410");
		return -1;
	}
	if (rd_le32(hdr + 0x98) != prof->prefix_crc32) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "B 槽校验头 U-Boot 前缀 CRC32 不匹配");
		return -1;
	}
	if (crc32_update(0, hdr, 0xa4) != rd_le32(hdr + 0xa4) ||
	    crc32_update(0, hdr, 0x1fc) != rd_le32(hdr + 0x1fc)) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "B 槽校验头内部/外部 CRC32 校验失败");
		return -1;
	}
	if (rd_le32(hdr + 0x40) != prof->len_rootfs_max || rd_le32(hdr + 0x44) != prof->hdr_rootfs_off) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "B 槽校验头 RootFS 几何参数不匹配");
		return -1;
	}
	pi->hdr_klen   = rd_le32(hdr + 0x34);
	pi->hdr_kcrc   = rd_le32(hdr + 0x3c);
	pi->hdr_rcrc   = rd_le32(hdr + 0x48);
	pi->hdr_serial = rd_le32(hdr + 0x1f4);
	sanitize_ascii(hdr + 0x10, 32, pi->soft_ver, sizeof(pi->soft_ver));
	sanitize_ascii(hdr + 0xa8, 20, pi->build_date, sizeof(pi->build_date));

	/* 3. Verify kernel magic + payload CRC32 */
	uint8_t km[32];
	if (pread_full(fd, km, 32, (off_t)pi->kernel_off) != 0 || memcmp(km, KERNEL_MAGIC, 16) != 0) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "内核段魔数不合法");
		return -1;
	}
	if (pi->hdr_klen == 0 || 0x20u + pi->hdr_klen > pi->kernel_len) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "内核有效载荷长度非法 (%u)", pi->hdr_klen);
		return -1;
	}
	uint32_t kcrc = 0;
	rem = pi->hdr_klen;
	cur = (off_t)(pi->kernel_off + 0x20u);
	while (rem > 0) {
		size_t chunk = rem > EB_SIZE ? EB_SIZE : rem;
		if (pread_full(fd, buf, chunk, cur) != 0) { free(buf); close(fd); return -1; }
		kcrc = crc32_update(kcrc, buf, chunk);
		cur += (off_t)chunk;
		rem -= (uint32_t)chunk;
	}
	if (kcrc != pi->hdr_kcrc) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "内核 CRC32 校验失败 (calc=0x%08x expected=0x%08x)", kcrc, pi->hdr_kcrc);
		return -1;
	}

	/* 4. Verify RootFS SquashFS magic + full padded CRC32 */
	uint8_t rmagic[4];
	if (pread_full(fd, rmagic, 4, (off_t)pi->root_off) != 0 || memcmp(rmagic, "hsqs", 4) != 0) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "RootFS 段不是有效的 SquashFS (hsqs) 镜像");
		return -1;
	}
	uint32_t rcrc = 0;
	rem = pi->root_len;
	cur = (off_t)pi->root_off;
	while (rem > 0) {
		size_t chunk = rem > EB_SIZE ? EB_SIZE : rem;
		if (pread_full(fd, buf, chunk, cur) != 0) { free(buf); close(fd); return -1; }
		rcrc = crc32_update(rcrc, buf, chunk);
		cur += (off_t)chunk;
		rem -= (uint32_t)chunk;
	}
	memset(buf, 0xff, EB_SIZE);
	rem = prof->len_rootfs_max - pi->root_len;
	while (rem > 0) {
		size_t chunk = rem > EB_SIZE ? EB_SIZE : rem;
		rcrc = crc32_update(rcrc, buf, chunk);
		rem -= (uint32_t)chunk;
	}
	if (rcrc != pi->hdr_rcrc) {
		free(buf); close(fd);
		snprintf(pi->err, sizeof(pi->err), "RootFS 全区填充 CRC32 校验失败 (calc=0x%08x expected=0x%08x)", rcrc, pi->hdr_rcrc);
		return -1;
	}

	free(buf);
	close(fd);
	pi->ok = 1;
	return 0;
}

static int scan_bad_blocks(int fd, uint32_t start, uint32_t len) {
	int bad = 0;
	for (uint32_t off = start; off < start + len; off += EB_SIZE) {
		int64_t pos = (int64_t)off;
		int rc = ioctl(fd, MEMGETBADBLOCK, &pos);
		if (rc < 0) return -1;
		if (rc > 0) bad++;
	}
	return bad;
}

static int erase_mtd_region(int fd, uint32_t start, uint32_t len) {
	if ((start % EB_SIZE) != 0 || (len % EB_SIZE) != 0) return -1;
	for (uint32_t off = start; off < start + len; off += EB_SIZE) {
		struct erase_info_user ei = { .start = off, .length = EB_SIZE };
		if (ioctl(fd, MEMERASE, &ei) < 0) return -1;
	}
	return 0;
}

/* Erase JFFS2 overlay partition while skipping factory bad blocks so a single
 * bad block never prevents wiping the remaining configuration blocks. */
static int erase_mtd_skip_bad(int fd, uint32_t start, uint32_t len) {
	if ((start % EB_SIZE) != 0 || (len % EB_SIZE) != 0) return -1;
	int failed = 0;
	for (uint32_t off = start; off < start + len; off += EB_SIZE) {
		int64_t pos = (int64_t)off;
		int bb = ioctl(fd, MEMGETBADBLOCK, &pos);
		if (bb > 0) continue;
		struct erase_info_user ei = { .start = off, .length = EB_SIZE };
		if (ioctl(fd, MEMERASE, &ei) < 0) failed++;
	}
	return failed == 0 ? 0 : -1;
}

static int copy_file_simple(const char *src, const char *dst) {
	int in = open(src, O_RDONLY);
	if (in < 0) return -1;
	int out = open(dst, O_WRONLY | O_CREAT | O_TRUNC, 0600);
	if (out < 0) { close(in); return -1; }
	uint8_t buf[32768];
	ssize_t n;
	off_t pos = 0;
	int rc = 0;
	while ((n = read(in, buf, sizeof(buf))) > 0) {
		if (pwrite_full(out, buf, (size_t)n, pos) != 0) { rc = -1; break; }
		pos += n;
	}
	if (n < 0) rc = -1;
	fsync(out);
	close(out);
	close(in);
	return rc;
}

static int rm_rf_cmd(const char *path) {
	char cmd[256];
	snprintf(cmd, sizeof(cmd), "/bin/rm -rf '%s'", path);
	return system(cmd);
}

static int cmd_probe(void) {
	DeviceInfo di;
	probe_device(&di);
	char e_err[512], e_ver[96], e_date[64], e_uboot[128];
	json_escape(di.err, e_err, sizeof(e_err));
	json_escape(di.b_soft_ver, e_ver, sizeof(e_ver));
	json_escape(di.b_build_date, e_date, sizeof(e_date));
	json_escape(di.ok ? identify_uboot_sha256(di.b_prefix_sha256) : "", e_uboot, sizeof(e_uboot));
	printf("{"
		"\"ok\":%s,"
		"\"profile_id\":\"%s\","
		"\"profile_label\":\"%s\","
		"\"uboot_prefix_ok\":%s,"
		"\"uboot_prefix_crc32\":\"0x%08x\","
		"\"uboot_prefix_sha256\":\"%s\","
		"\"uboot_kind\":\"%s\","
		"\"kernel2_readonly\":%s,"
		"\"b_header_writable\":%s,"
		"\"bfw_module_ready\":%s,"
		"\"a_serial\":%u,"
		"\"b_serial\":%u,"
		"\"b_soft_version\":\"%s\","
		"\"b_build_date\":\"%s\","
		"\"tmp_free_mib\":%d,"
		"\"error\":\"%s\""
		"}\n",
		di.ok ? "true" : "false",
		di.profile ? di.profile->id : "",
		di.profile ? di.profile->label : "",
		di.b_prefix_ok ? "true" : "false",
		di.b_prefix_crc32,
		di.b_prefix_sha256,
		e_uboot,
		di.k2_readonly ? "true" : "false",
		di.hdr_writable ? "true" : "false",
		di.bfw_ko_present ? "true" : "false",
		di.a_serial,
		di.b_serial,
		e_ver,
		e_date,
		di.tmp_free_mib,
		e_err);
	return di.ok ? 0 : 1;
}

static int cmd_verify(const char *pkg_path, const char *forced_profile) {
	const SlotProfile *exp = NULL;
	DeviceInfo di;
	int have_dev = 0;
	if (forced_profile && forced_profile[0]) {
		exp = find_profile_by_id(forced_profile);
		if (!exp) {
			printf("{\"ok\":false,\"error\":\"非法 --profile 参数 (仅支持 6B3 或 7B4)\"}\n");
			return 1;
		}
	} else {
		if (probe_device(&di) != 0) {
			char e_err[512];
			json_escape(di.err, e_err, sizeof(e_err));
			printf("{\"ok\":false,\"error\":\"本机硬件探测失败: %s\"}\n", e_err);
			return 1;
		}
		if (!di.b_prefix_ok) {
			printf("{\"ok\":false,\"error\":\"本机 B 槽 1.5MiB U-Boot 前缀 CRC32 (0x%08x) 与基线 %s 不符，拒绝刷写\"}\n",
			       di.b_prefix_crc32, di.profile->id);
			return 1;
		}
		exp = di.profile;
		have_dev = 1;
	}

	PkgInfo pi;
	verify_package(pkg_path, exp, &pi);
	char e_err[512], e_ver[96], e_date[64];
	json_escape(pi.err, e_err, sizeof(e_err));
	json_escape(pi.soft_ver, e_ver, sizeof(e_ver));
	json_escape(pi.build_date, e_date, sizeof(e_date));
	printf("{"
		"\"ok\":%s,"
		"\"profile_id\":\"%s\","
		"\"profile_label\":\"%s\","
		"\"total_size\":%u,"
		"\"kernel_len\":%u,"
		"\"root_len\":%u,"
		"\"header_len\":%u,"
		"\"pkg_keep_overlay\":%s,"
		"\"payload_sha256\":\"%s\","
		"\"header_serial\":%u,"
		"\"soft_version\":\"%s\","
		"\"build_date\":\"%s\","
		"\"device_checked\":%s,"
		"\"uboot_protected\":true,"
		"\"error\":\"%s\""
		"}\n",
		pi.ok ? "true" : "false",
		pi.profile ? pi.profile->id : "",
		pi.profile ? pi.profile->label : "",
		pi.total_size,
		pi.kernel_len,
		pi.root_len,
		pi.header_len,
		(pi.flags & 1u) ? "true" : "false",
		pi.payload_sha256,
		pi.hdr_serial,
		e_ver,
		e_date,
		have_dev ? "true" : "false",
		e_err);
	return pi.ok ? 0 : 1;
}

static int cmd_flash(const char *pkg_path, int keep_config, const char *backup_tgz, int dry_run) {
	if (!dry_run) {
		struct statfs sfs;
		if (statfs("/", &sfs) != 0 || ((unsigned long)sfs.f_type != TMPFS_MAGIC && (unsigned long)sfs.f_type != RAMFS_MAGIC)) {
			fprintf(stderr, "ERROR: 禁止在运行的 SquashFS 上直接刷写！必须通过 OpenWrt stage2 RAMFS 执行。\n");
			return 2;
		}
	}

	DeviceInfo di;
	if (probe_device(&di) != 0 || !di.b_prefix_ok) {
		fprintf(stderr, "ERROR: 本机硬件/不死 U-Boot 前缀校验未通过: %s\n", di.err);
		return 3;
	}

	PkgInfo pi;
	if (verify_package(pkg_path, di.profile, &pi) != 0) {
		fprintf(stderr, "ERROR: 固件包校验失败: %s\n", pi.err);
		return 4;
	}

	const SlotProfile *prof = di.profile;
	uint32_t expected_bfw_size = prof->len_kernel + prof->len_rootfs_max;

	if (dry_run) {
		fprintf(stdout, "DRY_RUN_OK profile=%s sha256=%s root_len=%u keep_config=%d (zero flash writes)\n",
		        prof->id, pi.payload_sha256, pi.root_len, keep_config);
		return 0;
	}

	char bfw_dev[32];
	uint32_t bfw_sz = 0, bfw_er = 0;
	if (find_mtd_by_name("b_firmware", bfw_dev, sizeof(bfw_dev), &bfw_sz, &bfw_er) != 0) {
		fprintf(stderr, "ERROR: 未找到内核围栏分区 b_firmware (请先加载 sr7410_bfw.ko)\n");
		return 5;
	}
	if (bfw_sz != expected_bfw_size || bfw_er != EB_SIZE) {
		fprintf(stderr, "ERROR: b_firmware 分区尺寸异常 (got 0x%x expected 0x%x)\n", bfw_sz, expected_bfw_size);
		return 6;
	}

	int fd_pkg = open(pkg_path, O_RDONLY);
	int fd_bfw = open(bfw_dev, O_RDWR);
	int fd_hdr = open(di.hdr_dev, O_RDWR);
	if (fd_pkg < 0 || fd_bfw < 0 || fd_hdr < 0) {
		fprintf(stderr, "ERROR: 打开设备/固件失败: %s\n", strerror(errno));
		if (fd_pkg >= 0) close(fd_pkg);
		if (fd_bfw >= 0) close(fd_bfw);
		if (fd_hdr >= 0) close(fd_hdr);
		return 7;
	}

	/* Verify zero bad blocks BEFORE erasing anything */
	int bad_fw = scan_bad_blocks(fd_bfw, 0, expected_bfw_size);
	int bad_hdr = scan_bad_blocks(fd_hdr, 0, LEN_HEADER);
	if (bad_fw != 0 || bad_hdr != 0) {
		fprintf(stderr, "ERROR: NAND 存在坏块 (b_firmware=%d b_header=%d)，已中止以保护设备\n", bad_fw, bad_hdr);
		close(fd_pkg); close(fd_bfw); close(fd_hdr);
		return 8;
	}

	uint8_t *buf = (uint8_t *)malloc(EB_SIZE);
	uint8_t *rbuf = (uint8_t *)malloc(EB_SIZE);
	if (!buf || !rbuf) {
		free(buf); free(rbuf); close(fd_pkg); close(fd_bfw); close(fd_hdr);
		return 9;
	}

	/* STEP 1: Invalidate old B-header first (Header-Last safety) */
	fprintf(stdout, "[SR7410-WEBFLASH] 1/6 Invalidate old b_header...\n");
	if (erase_mtd_region(fd_hdr, 0, LEN_HEADER) != 0) {
		fprintf(stderr, "ERROR: 擦除旧 b_header 失败\n");
		goto fail;
	}

	/* STEP 2: Erase, write & read-back verify B-kernel at b_firmware [0..len_kernel) */
	fprintf(stdout, "[SR7410-WEBFLASH] 2/6 Flash & verify B-kernel (%u bytes)...\n", prof->len_kernel);
	if (erase_mtd_region(fd_bfw, 0, prof->len_kernel) != 0) {
		fprintf(stderr, "ERROR: 擦除 B-kernel 失败\n");
		goto fail;
	}
	for (uint32_t off = 0; off < prof->len_kernel; off += EB_SIZE) {
		if (pread_full(fd_pkg, buf, EB_SIZE, (off_t)(pi.kernel_off + off)) != 0 ||
		    pwrite_full(fd_bfw, buf, EB_SIZE, (off_t)off) != 0) {
			fprintf(stderr, "ERROR: 写入 B-kernel 失败 @0x%x\n", off);
			goto fail;
		}
	}
	/* Read-back CRC32 verify kernel payload */
	uint32_t kcrc = 0;
	uint32_t rem = pi.hdr_klen;
	off_t cur = 0x20;
	while (rem > 0) {
		size_t chunk = rem > EB_SIZE ? EB_SIZE : rem;
		if (pread_full(fd_bfw, rbuf, chunk, cur) != 0) { fprintf(stderr, "ERROR: 回读 B-kernel 失败\n"); goto fail; }
		kcrc = crc32_update(kcrc, rbuf, chunk);
		cur += (off_t)chunk;
		rem -= (uint32_t)chunk;
	}
	if (kcrc != pi.hdr_kcrc) {
		fprintf(stderr, "ERROR: B-kernel 回读 CRC32 不匹配 (0x%08x != 0x%08x)\n", kcrc, pi.hdr_kcrc);
		goto fail;
	}

	/* STEP 3: Erase full RootFS region, write B-root & read-back padded CRC32 verify */
	fprintf(stdout, "[SR7410-WEBFLASH] 3/6 Flash & verify B-rootfs (%u / %u bytes)...\n", pi.root_len, prof->len_rootfs_max);
	if (erase_mtd_region(fd_bfw, prof->len_kernel, prof->len_rootfs_max) != 0) {
		fprintf(stderr, "ERROR: 擦除 B-rootfs 失败\n");
		goto fail;
	}
	for (uint32_t off = 0; off < pi.root_len; off += EB_SIZE) {
		if (pread_full(fd_pkg, buf, EB_SIZE, (off_t)(pi.root_off + off)) != 0 ||
		    pwrite_full(fd_bfw, buf, EB_SIZE, (off_t)(prof->len_kernel + off)) != 0) {
			fprintf(stderr, "ERROR: 写入 B-rootfs 失败 @0x%x\n", off);
			goto fail;
		}
	}
	uint32_t rcrc = 0;
	for (uint32_t off = 0; off < prof->len_rootfs_max; off += EB_SIZE) {
		if (pread_full(fd_bfw, rbuf, EB_SIZE, (off_t)(prof->len_kernel + off)) != 0) {
			fprintf(stderr, "ERROR: 回读 B-rootfs 失败 @0x%x\n", off);
			goto fail;
		}
		rcrc = crc32_update(rcrc, rbuf, EB_SIZE);
	}
	if (rcrc != pi.hdr_rcrc) {
		fprintf(stderr, "ERROR: B-rootfs 回读全区 CRC32 不匹配 (0x%08x != 0x%08x)\n", rcrc, pi.hdr_rcrc);
		goto fail;
	}

	/* STEP 4: Handle overlay (rootfs_data) */
	fprintf(stdout, "[SR7410-WEBFLASH] 4/6 Process overlay (keep_config=%d)...\n", keep_config);
	if (!keep_config) {
		int fd_ov = open(di.ov_dev, O_RDWR);
		if (fd_ov >= 0) {
			if (erase_mtd_skip_bad(fd_ov, 0, di.ov_size) != 0)
				fprintf(stderr, "WARN: 清空 rootfs_data 存在部分块擦除失败 (不影响固件启动)\n");
			close(fd_ov);
		}
	} else if (backup_tgz && backup_tgz[0] && access(backup_tgz, R_OK) == 0) {
		/* Clean stale upper binaries/kmods and stage sysupgrade.tgz for 80_mount_root */
		char mtdblk[32];
		const char *ov_idx = strstr(di.ov_dev, "mtd");
		if (ov_idx) {
			snprintf(mtdblk, sizeof(mtdblk), "/dev/mtdblock%s", ov_idx + 3);
			mkdir("/tmp/ov_stage", 0700);
			if (mount(mtdblk, "/tmp/ov_stage", "jffs2", 0, NULL) == 0) {
				rm_rf_cmd("/tmp/ov_stage/.owrt/upper");
				rm_rf_cmd("/tmp/ov_stage/.owrt/work");
				mkdir("/tmp/ov_stage/.owrt", 0755);
				mkdir("/tmp/ov_stage/.owrt/upper", 0755);
				mkdir("/tmp/ov_stage/.owrt/work", 0755);
				/* Create overlayfs whiteouts (char 0:0) so legacy first-boot scripts in ROM
				 * cannot overwrite restored user network/wifi/mesh/password settings. */
				mkdir("/tmp/ov_stage/.owrt/upper/etc", 0755);
				mkdir("/tmp/ov_stage/.owrt/upper/etc/uci-defaults", 0755);
				mknod("/tmp/ov_stage/.owrt/upper/etc/uci-defaults/99zz-sr7410-optimized-defaults", S_IFCHR | 0, makedev(0, 0));
				mknod("/tmp/ov_stage/.owrt/upper/etc/uci-defaults/50-root-passwd", S_IFCHR | 0, makedev(0, 0));
				mknod("/tmp/ov_stage/.owrt/upper/etc/uci-defaults/98-sr1010-defaults", S_IFCHR | 0, makedev(0, 0));
				if (copy_file_simple(backup_tgz, "/tmp/ov_stage/.owrt/upper/sysupgrade.tgz") != 0) {
					fprintf(stderr, "WARN: 写入 sysupgrade.tgz 失败\n");
				}
				sync();
				umount("/tmp/ov_stage");
			} else {
				fprintf(stderr, "WARN: 挂载 JFFS2 overlay 失败，保持原 overlay 不动\n");
			}
		}
	}

	/* STEP 5: Re-verify 1.5 MiB Immortal U-Boot B-prefix ZERO DRIFT */
	fprintf(stdout, "[SR7410-WEBFLASH] 5/6 Re-verify 1.5MiB Immortal U-Boot prefix zero-drift...\n");
	int fd_k2_chk = open(di.k2_dev, O_RDONLY);
	if (fd_k2_chk < 0) { fprintf(stderr, "ERROR: 无法复核 kernel2 前缀\n"); goto fail; }
	uint32_t post_pcrc = 0;
	for (uint32_t off = 0; off < LEN_PREFIX; off += EB_SIZE) {
		if (pread_full(fd_k2_chk, rbuf, EB_SIZE, (off_t)off) != 0) {
			close(fd_k2_chk);
			fprintf(stderr, "ERROR: 复核 U-Boot 前缀读取失败\n");
			goto fail;
		}
		post_pcrc = crc32_update(post_pcrc, rbuf, EB_SIZE);
	}
	close(fd_k2_chk);
	if (post_pcrc != prof->prefix_crc32) {
		fprintf(stderr, "FATAL: U-Boot 前缀 CRC32 异常 (0x%08x != 0x%08x)，中止提交 b_header！\n",
		        post_pcrc, prof->prefix_crc32);
		goto fail;
	}

	/* STEP 6: Adapt version serial (> A-slot & old B-slot), recompute outer CRC32, commit b_header LAST */
	fprintf(stdout, "[SR7410-WEBFLASH] 6/6 Commit b_header (Header-Last)...\n");
	if (pread_full(fd_pkg, buf, EB_SIZE, (off_t)pi.header_off) != 0) {
		fprintf(stderr, "ERROR: 读取包内 b_header 失败\n");
		goto fail;
	}
	uint32_t new_serial = pi.hdr_serial;
	if (di.a_serial + 1 > new_serial) new_serial = di.a_serial + 1;
	if (di.b_serial + 1 > new_serial) new_serial = di.b_serial + 1;
	if (new_serial != pi.hdr_serial) {
		wr_le32(buf + 0x1f4, new_serial);
		uint32_t ocrc = crc32_update(0, buf, 0x1fc);
		wr_le32(buf + 0x1fc, ocrc);
	}
	if (pwrite_full(fd_hdr, buf, EB_SIZE, 0) != 0 ||
	    pread_full(fd_hdr, rbuf, EB_SIZE, 0) != 0 ||
	    memcmp(buf, rbuf, EB_SIZE) != 0) {
		fprintf(stderr, "ERROR: b_header 写入或回读校验失败，擦除 b_header 保底回退 A 槽\n");
		erase_mtd_region(fd_hdr, 0, LEN_HEADER);
		goto fail;
	}

	sync();
	free(buf); free(rbuf);
	close(fd_pkg); close(fd_bfw); close(fd_hdr);
	fprintf(stdout, "[SR7410-WEBFLASH] SUCCESS! B-slot flashed cleanly (serial=%u, U-Boot 100%% intact).\n", new_serial);
	return 0;

fail:
	free(buf); free(rbuf);
	close(fd_pkg); close(fd_bfw); close(fd_hdr);
	return 10;
}

int main(int argc, char **argv) {
	if (argc < 2) {
		fprintf(stderr, "Usage: %s <probe | verify <pkg.bin> [--profile 6B3|7B4] | flash <pkg.bin> [--keep-config|--wipe-config] [--backup <tgz>] [--dry-run]>\n", argv[0]);
		return 2;
	}
	if (strcmp(argv[1], "probe") == 0) {
		return cmd_probe();
	}
	if (strcmp(argv[1], "verify") == 0 && argc >= 3) {
		const char *prof = NULL;
		for (int i = 3; i < argc; i++) {
			if (strcmp(argv[i], "--profile") == 0 && i + 1 < argc) prof = argv[++i];
		}
		return cmd_verify(argv[2], prof);
	}
	if (strcmp(argv[1], "flash") == 0 && argc >= 3) {
		int keep = 1, dry = 0;
		const char *backup = NULL;
		for (int i = 3; i < argc; i++) {
			if (strcmp(argv[i], "--keep-config") == 0) keep = 1;
			else if (strcmp(argv[i], "--wipe-config") == 0) keep = 0;
			else if (strcmp(argv[i], "--dry-run") == 0) dry = 1;
			else if (strcmp(argv[i], "--backup") == 0 && i + 1 < argc) backup = argv[++i];
		}
		return cmd_flash(argv[2], keep, backup, dry);
	}
	fprintf(stderr, "Invalid arguments\n");
	return 2;
}
