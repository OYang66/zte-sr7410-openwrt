// SPDX-License-Identifier: GPL-2.0-only
/*
 * sr7410_bfw.c - Kernel-enforced fenced MTD partition for SR7410 B-slot upgrades.
 *
 * Exposes ONLY the writable B-slot firmware window [0x05980000, b_header_off)
 * as "b_firmware" on the SPI-NAND master, leaving:
 *   - mtd0..mtd4 (bootloader, tags, wifi ART, oem_cfg, stock A-slot kernel1)
 *   - [0x05800000, 0x05980000) (1.5 MiB Immortal Web U-Boot B-prefix)
 * 100% outside the partition range and strictly read-only.
 *
 * Intended to be loaded ONLY transiently inside RAMFS stage2 during sysupgrade.
 */

#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/mtd/mtd.h>
#include <linux/mtd/partitions.h>

#define SR7410_EB_SIZE          0x00020000ULL
#define SR7410_B_SLOT_BASE      0x05800000ULL
#define SR7410_UBOOT_PREFIX_LEN 0x00180000ULL
#define SR7410_FW_FENCE_START   (SR7410_B_SLOT_BASE + SR7410_UBOOT_PREFIX_LEN) /* 0x05980000 */
#define SR7410_HDR_OFF_6B3      0x093e0000ULL
#define SR7410_HDR_OFF_7B4      0x09720000ULL
#define SR7410_HDR_OFF_8B4      0x09820000ULL
#define SR7410_HDR_LEN          0x00020000ULL

static struct mtd_info *bfw_master;
static int bfw_partno = -1;

static int __init sr7410_bfw_init(void)
{
	struct mtd_info *k2 = NULL, *hdr = NULL, *existing = NULL;
	struct mtd_info *master_k2, *master_hdr;
	u64 k2_off, hdr_off, fw_len;
	int ret;

	existing = get_mtd_device_nm("b_firmware");
	if (!IS_ERR(existing)) {
		put_mtd_device(existing);
		pr_info("sr7410_bfw: b_firmware partition already present\n");
		return 0;
	}

	k2 = get_mtd_device_nm("kernel2");
	if (IS_ERR(k2)) {
		pr_err("sr7410_bfw: kernel2 partition not found (%ld)\n", PTR_ERR(k2));
		return PTR_ERR(k2);
	}

	hdr = get_mtd_device_nm("b_header");
	if (IS_ERR(hdr)) {
		pr_err("sr7410_bfw: b_header partition not found (%ld)\n", PTR_ERR(hdr));
		put_mtd_device(k2);
		return PTR_ERR(hdr);
	}

	if (!mtd_is_partition(k2) || !mtd_is_partition(hdr)) {
		pr_err("sr7410_bfw: kernel2 or b_header is not an MTD partition\n");
		ret = -EINVAL;
		goto out_put;
	}

	master_k2 = mtd_get_master(k2);
	master_hdr = mtd_get_master(hdr);
	if (!master_k2 || master_k2 != master_hdr) {
		pr_err("sr7410_bfw: master mismatch between kernel2 and b_header\n");
		ret = -EINVAL;
		goto out_put;
	}

	k2_off = mtd_get_master_ofs(k2, 0);
	hdr_off = mtd_get_master_ofs(hdr, 0);

	if (k2->erasesize != SR7410_EB_SIZE || hdr->erasesize != SR7410_EB_SIZE) {
		pr_err("sr7410_bfw: unexpected eraseblock size (k2=0x%x hdr=0x%x)\n",
		       k2->erasesize, hdr->erasesize);
		ret = -EINVAL;
		goto out_put;
	}

	if (k2_off != SR7410_B_SLOT_BASE ||
	    hdr->size != SR7410_HDR_LEN ||
	    (hdr_off != SR7410_HDR_OFF_6B3 && hdr_off != SR7410_HDR_OFF_7B4 &&
	     hdr_off != SR7410_HDR_OFF_8B4)) {
		pr_err("sr7410_bfw: unsupported geometry (k2_off=0x%llx hdr_off=0x%llx hdr_sz=0x%llx)\n",
		       k2_off, hdr_off, hdr->size);
		ret = -EINVAL;
		goto out_put;
	}

	if (k2->size != (hdr_off - SR7410_B_SLOT_BASE)) {
		pr_err("sr7410_bfw: kernel2 size mismatch (0x%llx vs expected 0x%llx)\n",
		       k2->size, hdr_off - SR7410_B_SLOT_BASE);
		ret = -EINVAL;
		goto out_put;
	}

	if (!(master_hdr->flags & MTD_WRITEABLE)) {
		pr_err("sr7410_bfw: SPI-NAND master is not writable\n");
		ret = -EROFS;
		goto out_put;
	}

	/* HARD FENCE: strictly starts at 0x05980000, skipping 1.5 MiB U-Boot prefix */
	fw_len = hdr_off - SR7410_FW_FENCE_START;
	ret = mtd_add_partition(master_hdr, "b_firmware", SR7410_FW_FENCE_START, fw_len);
	if (ret < 0) {
		pr_err("sr7410_bfw: mtd_add_partition failed (%d)\n", ret);
		goto out_put;
	}

	bfw_master = master_hdr;
	existing = get_mtd_device_nm("b_firmware");
	if (!IS_ERR(existing)) {
		bfw_partno = existing->index;
		put_mtd_device(existing);
	}

	pr_info("sr7410_bfw: registered fenced b_firmware mtd%d [0x%llx..0x%llx) len=0x%llx (1.5MiB U-Boot protected)\n",
		bfw_partno, SR7410_FW_FENCE_START, hdr_off, fw_len);
	ret = 0;

out_put:
	put_mtd_device(hdr);
	put_mtd_device(k2);
	return ret;
}

static void __exit sr7410_bfw_exit(void)
{
	if (bfw_master && bfw_partno >= 0) {
		int rc = mtd_del_partition(bfw_master, bfw_partno);
		pr_info("sr7410_bfw: unregistered b_firmware mtd%d (rc=%d)\n", bfw_partno, rc);
		bfw_master = NULL;
		bfw_partno = -1;
	}
}

module_init(sr7410_bfw_init);
module_exit(sr7410_bfw_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("SR7410 Project");
MODULE_DESCRIPTION("SR7410 Fenced B-Slot Firmware MTD Partition (Protects 1.5MiB Immortal U-Boot)");
