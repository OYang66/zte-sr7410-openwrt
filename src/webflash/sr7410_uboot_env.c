// SPDX-License-Identifier: GPL-2.0-only
/*
 * sr7410_uboot_env.c - Kernel-enforced fenced MTD partition for SR7410 U-Boot env.
 *
 * Exposes ONLY the single 128 KiB U-Boot environment eraseblock
 * [0x00080000, 0x000a0000) as "u-boot-env" on the SPI-NAND master, leaving:
 *   - [0x00000000, 0x00040000) (first-stage SPL / bootloader)
 *   - [0x00040000, 0x00080000) (reserved guard blocks)
 *   - [0x000a0000, 0x05800000) (tags, wifi ART, oem_cfg, stock A-slot kernel1)
 *   - [0x05800000, 0x05980000) (1.5 MiB Immortal Web U-Boot B-prefix)
 * 100% outside the partition window and strictly read-only.
 *
 * Intended to be loaded ONLY transiently by sr7410-switch-stock while updating
 * sr7410_boot=stock (lossless switch to stock A-slot preserving Web U-Boot).
 */

#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/mtd/mtd.h>
#include <linux/mtd/partitions.h>

#define SR7410_EB_SIZE         0x00020000ULL
#define SR7410_BOOTLOADER_SIZE 0x00100000ULL
#define SR7410_UBOOT_ENV_OFF   0x00080000ULL
#define SR7410_UBOOT_ENV_LEN   0x00020000ULL
#define SR7410_HDR_OFF_6B3     0x093e0000ULL
#define SR7410_HDR_OFF_7B4     0x09720000ULL
#define SR7410_HDR_OFF_8B4      0x09820000ULL
#define SR7410_HDR_LEN         0x00020000ULL

static struct mtd_info *env_master;
static int env_partno = -1;

static int __init sr7410_uboot_env_init(void)
{
	struct mtd_info *bl = NULL, *hdr = NULL, *existing = NULL;
	struct mtd_info *master_bl, *master_hdr;
	u64 bl_off, hdr_off;
	int ret;

	existing = get_mtd_device_nm("u-boot-env");
	if (!IS_ERR(existing)) {
		put_mtd_device(existing);
		pr_info("sr7410_uboot_env: u-boot-env partition already present\n");
		return 0;
	}

	bl = get_mtd_device_nm("bootloader");
	if (IS_ERR(bl)) {
		pr_err("sr7410_uboot_env: bootloader partition not found (%ld)\n", PTR_ERR(bl));
		return PTR_ERR(bl);
	}

	hdr = get_mtd_device_nm("b_header");
	if (IS_ERR(hdr)) {
		pr_err("sr7410_uboot_env: b_header partition not found (%ld)\n", PTR_ERR(hdr));
		put_mtd_device(bl);
		return PTR_ERR(hdr);
	}

	if (!mtd_is_partition(bl) || !mtd_is_partition(hdr)) {
		pr_err("sr7410_uboot_env: bootloader or b_header is not an MTD partition\n");
		ret = -EINVAL;
		goto out_put;
	}

	master_bl = mtd_get_master(bl);
	master_hdr = mtd_get_master(hdr);
	if (!master_bl || master_bl != master_hdr) {
		pr_err("sr7410_uboot_env: master mismatch between bootloader and b_header\n");
		ret = -EINVAL;
		goto out_put;
	}

	bl_off = mtd_get_master_ofs(bl, 0);
	hdr_off = mtd_get_master_ofs(hdr, 0);

	if (bl->erasesize != SR7410_EB_SIZE || hdr->erasesize != SR7410_EB_SIZE) {
		pr_err("sr7410_uboot_env: unexpected eraseblock size (bl=0x%x hdr=0x%x)\n",
		       bl->erasesize, hdr->erasesize);
		ret = -EINVAL;
		goto out_put;
	}

	if (bl_off != 0 || bl->size != SR7410_BOOTLOADER_SIZE ||
	    hdr->size != SR7410_HDR_LEN ||
	    (hdr_off != SR7410_HDR_OFF_6B3 && hdr_off != SR7410_HDR_OFF_7B4 &&
	     hdr_off != SR7410_HDR_OFF_8B4)) {
		pr_err("sr7410_uboot_env: unsupported geometry (bl_off=0x%llx bl_sz=0x%llx hdr_off=0x%llx)\n",
		       bl_off, bl->size, hdr_off);
		ret = -EINVAL;
		goto out_put;
	}

	if (!(master_hdr->flags & MTD_WRITEABLE)) {
		pr_err("sr7410_uboot_env: SPI-NAND master is not writable\n");
		ret = -EROFS;
		goto out_put;
	}

	/* HARD FENCE: strictly expose ONLY the 128 KiB U-Boot env block [0x80000..0xa0000) */
	ret = mtd_add_partition(master_hdr, "u-boot-env", SR7410_UBOOT_ENV_OFF, SR7410_UBOOT_ENV_LEN);
	if (ret < 0) {
		pr_err("sr7410_uboot_env: mtd_add_partition failed (%d)\n", ret);
		goto out_put;
	}

	env_master = master_hdr;
	existing = get_mtd_device_nm("u-boot-env");
	if (!IS_ERR(existing)) {
		env_partno = existing->index;
		put_mtd_device(existing);
	}

	pr_info("sr7410_uboot_env: registered fenced u-boot-env mtd%d [0x%llx..0x%llx) len=0x%llx (SPL protected)\n",
		env_partno, SR7410_UBOOT_ENV_OFF,
		SR7410_UBOOT_ENV_OFF + SR7410_UBOOT_ENV_LEN, SR7410_UBOOT_ENV_LEN);
	ret = 0;

out_put:
	put_mtd_device(hdr);
	put_mtd_device(bl);
	return ret;
}

static void __exit sr7410_uboot_env_exit(void)
{
	if (env_master && env_partno >= 0) {
		int rc = mtd_del_partition(env_master, env_partno);
		pr_info("sr7410_uboot_env: unregistered u-boot-env mtd%d (rc=%d)\n", env_partno, rc);
		env_master = NULL;
		env_partno = -1;
	}
}

module_init(sr7410_uboot_env_init);
module_exit(sr7410_uboot_env_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("SR7410 Project");
MODULE_DESCRIPTION("SR7410 Fenced U-Boot Env MTD Partition [0x80000..0xa0000) (Protects SPL)");
