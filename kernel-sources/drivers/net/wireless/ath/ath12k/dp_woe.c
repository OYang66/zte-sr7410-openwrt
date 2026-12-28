// SPDX-License-Identifier: BSD-3-Clause-Clear
#include <linux/dma-mapping.h>
#include <linux/pci.h>
#include <net/mac80211.h>
#include "core.h"
#include "debug.h"
#include "dp.h"
#include "dp_rx.h"
#include "dp_tx.h"
#include "dp_woe.h"
#include "hal.h"
#include "hal_desc.h"
#include "hif.h"

bool ath12k_sr7410_woe_enable;
module_param_named(sr7410_woe_enable, ath12k_sr7410_woe_enable, bool, 0644);
MODULE_PARM_DESC(sr7410_woe_enable,
		 "Enable ZX279133 WOE direct offload for QCN9274 (default: false; follows zx279133 woe_mode)");

bool ath12k_dp_woe_enabled(struct ath12k_base *ab)
{
	if (!ath12k_sr7410_woe_enable || !zx279133_woe_is_enabled())
		return false;
	if (!ab || ab->hw_rev != ATH12K_HW_QCN9274_HW20)
		return false;
	return ab->mem_pa != 0;
}

static u8 ath12k_dp_woe_band_from_pci(struct ath12k_base *ab)
{
	struct pci_dev *pdev = to_pci_dev(ab->dev);

	return pci_domain_nr(pdev->bus) == 0 ? 0 : 1;
}

static u32 ath12k_dp_woe_rx_rls_cb(void *ctx, const u32 *paddrs, u32 count)
{
	struct ath12k_base *ab = ctx;

	if (unlikely(!ab || !ab->dp.woe_band.active || !ab->dp.woe_band.rx_hw_enabled ||
		     test_bit(ATH12K_FLAG_CRASH_FLUSH, &ab->dev_flags) ||
		     test_bit(ATH12K_FLAG_RECOVERY, &ab->dev_flags)))
		return 0;

	return ath12k_dp_rx_woe_recycle_paddrs(ab, paddrs, count);
}

static int ath12k_dp_woe_rx_np1_cb(void *ctx, const void *reo_desc_le,
				   struct napi_struct *napi)
{
	struct ath12k_base *ab = ctx;

	if (unlikely(!ab || !ab->dp.woe_band.active || !ab->dp.woe_band.rx_hw_enabled))
		return -ENODEV;

	return ath12k_dp_rx_process_woe_desc(ab,
					     (const struct hal_reo_dest_ring *)reo_desc_le,
					     napi);
}

int ath12k_dp_woe_attach(struct ath12k_base *ab)
{
	struct ath12k_dp *dp = &ab->dp;
	struct hal_srng *tcl_srng, *reo_srng;
	struct zx279133_woe_wifi_info info = {};
	unsigned long tcl_hp_off, reo_tp_off;
	int ret;

	if (!ath12k_dp_woe_enabled(ab))
		return 0;

	tcl_srng = &ab->hal.srng_list[dp->tx_ring[0].tcl_data_ring.ring_id];
	reo_srng = &ab->hal.srng_list[dp->reo_dst_ring[0].ring_id];

	tcl_hp_off = (unsigned long)tcl_srng->u.src_ring.hp_addr -
		     (unsigned long)ab->mem;
	reo_tp_off = (unsigned long)reo_srng->u.dst_ring.tp_addr -
		     (unsigned long)ab->mem;

	info.band_id = ath12k_dp_woe_band_from_pci(ab);
	info.wifi_dev = ab->dev;
	info.tcl_ring_paddr = dp->tx_ring[0].tcl_data_ring.paddr;
	info.tcl_ring_entries = tcl_srng->num_entries;
	info.tcl_hp_mmio_phys = ab->mem_pa +
		(tcl_hp_off < ab->mem_len ? tcl_hp_off : ATH12K_SR7410_WOE_TCL0_HP_BAR_OFF);
	info.reo_ring_paddr = dp->reo_dst_ring[0].paddr;
	info.reo_ring_entries = reo_srng->num_entries;
	info.reo_tp_mmio_phys = ab->mem_pa +
		(reo_tp_off < ab->mem_len ? reo_tp_off : ATH12K_SR7410_WOE_REO0_TP_BAR_OFF);
	info.rbm_id = ab->hw_params->hal_ops->tcl_to_wbm_rbm_map[0].rbm_id;

	ath12k_info(ab,
		    "SR7410 WOE attach band%u: tcl=%pad(%u) hp_off=0x%lx reo=%pad(%u) tp_off=0x%lx rbm=%u desc_sz=0x%x\n",
		    info.band_id, &info.tcl_ring_paddr, info.tcl_ring_entries,
		    tcl_hp_off, &info.reo_ring_paddr, info.reo_ring_entries,
		    reo_tp_off, info.rbm_id, ab->hal.hal_desc_sz);

	ret = zx279133_woe_attach_band(&info, &dp->woe_band);
	if (ret) {
		ath12k_warn(ab, "SR7410 WOE attach band%u failed (%d), falling back to SW datapath\n",
			    info.band_id, ret);
		return 0;
	}

	spin_lock_init(&dp->woe_np1_lock);
	__skb_queue_head_init(&dp->woe_np1_msdu_list);

	/* Staged bring-up: only redirect QCN9274 hardware pointers in mode >= 2 / 3 */
	if (dp->woe_band.tx_hw_enabled) {
		u32 cc_before, cc_after;

		cc_before = ath12k_hif_read32(ab, HAL_SEQ_WCSS_UMAC_WBM_REG +
					      HAL_WBM_SW_COOKIE_CONVERT_CFG);
		cc_after = cc_before & ~HAL_WBM_SW_COOKIE_CONV_CFG_WBM2SW0_EN;
		ath12k_hif_write32(ab, HAL_SEQ_WCSS_UMAC_WBM_REG +
				   HAL_WBM_SW_COOKIE_CONVERT_CFG, cc_after);
		ath12k_info(ab,
			    "SR7410 WOE band%u WBM2SW0 HW-CC disabled: 0x%08x -> 0x%08x\n",
			    dp->woe_band.band_id, cc_before, cc_after);
		ath12k_hal_srng_set_ext_ptr(ab,
					    &ab->hal.srng_list[dp->tx_ring[0].tcl_data_ring.ring_id],
					    (u64)dp->woe_band.tx_rd_ptr_phys);
	}
	if (dp->woe_band.rx_hw_enabled) {
		zx279133_woe_register_rx_np1_cb(dp->woe_band.band_id,
						ath12k_dp_woe_rx_np1_cb, ab);
		zx279133_woe_register_rx_rls_cb(dp->woe_band.band_id,
						ath12k_dp_woe_rx_rls_cb, ab);
		ath12k_hal_srng_set_ext_ptr(ab,
					    &ab->hal.srng_list[dp->reo_dst_ring[0].ring_id],
					    (u64)dp->woe_band.rx_wr_ptr_phys);
	}

	ath12k_info(ab,
		    "SR7410 WOE band%u attached (mode=%u tx_hw=%u rx_hw=%u): ppu=0x%02x tx_pool=%pad+%uK tcl0_tp=%pa reo0_hp=%pa\n",
		    dp->woe_band.band_id, dp->woe_band.mode,
		    dp->woe_band.tx_hw_enabled, dp->woe_band.rx_hw_enabled,
		    dp->woe_band.ppu_port, &dp->woe_band.tx_pool_paddr,
		    dp->woe_band.tx_pool_size >> 10,
		    &dp->woe_band.tx_rd_ptr_phys, &dp->woe_band.rx_wr_ptr_phys);
	return 0;
}

void ath12k_dp_woe_detach(struct ath12k_base *ab)
{
	struct ath12k_dp *dp;
	bool hw_alive;

	if (!ab || !ab->dp.woe_band.active)
		return;

	dp = &ab->dp;
	hw_alive = !ab->is_reset &&
		   !test_bit(ATH12K_FLAG_CRASH_FLUSH, &ab->dev_flags) &&
		   !test_bit(ATH12K_FLAG_RECOVERY, &ab->dev_flags);
	if (dp->woe_band.rx_hw_enabled) {
		zx279133_woe_register_rx_rls_cb(dp->woe_band.band_id, NULL, NULL);
		zx279133_woe_register_rx_np1_cb(dp->woe_band.band_id, NULL, NULL);
		if (hw_alive)
			ath12k_hal_srng_set_ext_ptr(ab,
						    &ab->hal.srng_list[dp->reo_dst_ring[0].ring_id],
						    0);
		spin_lock_bh(&dp->woe_np1_lock);
		__skb_queue_purge(&dp->woe_np1_msdu_list);
		spin_unlock_bh(&dp->woe_np1_lock);
		{
			struct ath12k_rx_desc_info *d;
			struct hlist_node *tmp;
			int bkt;

			spin_lock_bh(&dp->woe_rx_paddr_lock);
			hash_for_each_safe(dp->woe_rx_paddr_ht, bkt, tmp, d,
					   woe_paddr_node) {
				hlist_del_init(&d->woe_paddr_node);
				d->woe_paddr = 0;
				d->woe_in_hw = 0;
			}
			spin_unlock_bh(&dp->woe_rx_paddr_lock);
		}
	}
	if (dp->woe_band.tx_hw_enabled && hw_alive) {
		u32 cc_cfg;

		ath12k_hal_srng_set_ext_ptr(ab,
					    &ab->hal.srng_list[dp->tx_ring[0].tcl_data_ring.ring_id],
					    0);
		cc_cfg = ath12k_hif_read32(ab, HAL_SEQ_WCSS_UMAC_WBM_REG +
					   HAL_WBM_SW_COOKIE_CONVERT_CFG);
		cc_cfg |= HAL_WBM_SW_COOKIE_CONV_CFG_WBM2SW0_EN;
		ath12k_hif_write32(ab, HAL_SEQ_WCSS_UMAC_WBM_REG +
				   HAL_WBM_SW_COOKIE_CONVERT_CFG, cc_cfg);
	}
	zx279133_woe_detach_band(&dp->woe_band);
}

void ath12k_dp_woe_sync_vif(struct ath12k *ar, struct ath12k_link_vif *arvif)
{
	struct ath12k_base *ab = ar ? ar->ab : NULL;
	struct wireless_dev *wdev;
	struct net_device *ndev;
	int ret;

	if (!ab || !ab->dp.woe_band.active || !arvif || !arvif->ahvif)
		return;
	if (arvif->ahvif->vdev_type != WMI_VDEV_TYPE_AP)
		return;
	if (arvif->bank_id == DP_INVALID_BANK_ID)
		return;

	/*
	 * Do NOT acquire rtnl_lock() here: callers hold wiphy_lock, and
	 * global lock order is rtnl_lock -> wiphy_lock -> woe->lock.
	 * For an AP vif in ath12k_mac_vdev_create(), wiphy_lock +
	 * SDATA_STATE_RUNNING => IFF_UP already serializes against
	 * unregister_netdevice() -> dev_close() -> ndo_stop() ->
	 * NETDEV_UNREGISTER.
	 */
	wdev = ieee80211_vif_to_wdev(ath12k_ahvif_to_vif(arvif->ahvif));
	ndev = wdev ? wdev->netdev : NULL;
	if (!ndev || READ_ONCE(ndev->reg_state) != NETREG_REGISTERED)
		return;

	ret = zx279133_woe_bind_netdev(ab->dp.woe_band.band_id, ndev, NULL);
	if (ret) {
		if (ret == -EBUSY)
			ath12k_info(ab,
				    "SR7410 WOE band%u already bound; skipping %s (vdev=%u)\n",
				    ab->dp.woe_band.band_id, ndev->name,
				    arvif->vdev_id);
		else
			ath12k_warn(ab,
				    "SR7410 WOE band%u auto-bind %s failed: %d\n",
				    ab->dp.woe_band.band_id, ndev->name, ret);
		return;
	}

	ath12k_info(ab,
		    "SR7410 WOE sync_vif band%u: vdev=%u bank=%u encap=%u search=0x%x meta=0x%x ast=%u/%u lmac=%u pdev=%u\n",
		    ab->dp.woe_band.band_id, arvif->vdev_id, arvif->bank_id,
		    arvif->ahvif->tx_encap_type, arvif->hal_addr_search_flags,
		    arvif->tcl_metadata, arvif->ast_idx, arvif->ast_hash,
		    ar->lmac_id, ar->pdev ? ar->pdev->pdev_id : 1);
	zx279133_woe_sync_vif(ab->dp.woe_band.band_id, (u8)arvif->vdev_id,
			      (u8)arvif->bank_id, arvif->ast_idx,
			      (u8)arvif->ast_hash, ar->lmac_id,
			      ar->pdev ? (u8)ar->pdev->pdev_id : 1);
}

void ath12k_dp_woe_peer_create(struct ath12k *ar, struct ath12k_link_vif *arvif,
			       struct ieee80211_sta *sta, u32 vdev_id,
			       const u8 *addr, u16 peer_id,
			       u16 hw_peer_id, u16 ast_hash)
{
	struct ath12k_base *ab = ar ? ar->ab : NULL;

	if (!ab || !ab->dp.woe_band.active || !arvif || !arvif->ahvif)
		return;
	if (arvif->ahvif->vdev_type != WMI_VDEV_TYPE_AP)
		return;
	if (!sta)
		return;

	zx279133_woe_add_sta(ab->dp.woe_band.band_id, (u8)vdev_id,
			     addr, peer_id);
}

void ath12k_dp_woe_peer_authorize(struct ath12k *ar,
				  struct ath12k_link_vif *arvif,
				  const u8 *addr, bool authorized)
{
	struct ath12k_base *ab = ar ? ar->ab : NULL;

	if (!ab || !ab->dp.woe_band.active || !arvif || !arvif->ahvif || !addr)
		return;
	if (arvif->ahvif->vdev_type != WMI_VDEV_TYPE_AP)
		return;

	zx279133_woe_sta_authorize(ab->dp.woe_band.band_id,
				   (u8)arvif->vdev_id, addr, authorized);
}

void ath12k_dp_woe_peer_delete(struct ath12k *ar, u32 vdev_id, const u8 *addr)
{
	struct ath12k_base *ab = ar ? ar->ab : NULL;

	if (!ab || !ab->dp.woe_band.active || !addr)
		return;

	zx279133_woe_del_sta(ab->dp.woe_band.band_id, (u8)vdev_id, addr);
}

bool ath12k_dp_woe_try_reclaim_tx_paddr(struct ath12k_base *ab,
					dma_addr_t paddr)
{
	struct zx279133_woe_band_handle *h = &ab->dp.woe_band;

	if (likely(!h->tx_hw_enabled))
		return false;

	if (paddr < h->tx_pool_paddr ||
	    paddr >= h->tx_pool_paddr + h->tx_pool_size)
		return false;

	zx279133_woe_tx_reclaim_buf(h, paddr);
	return true;
}
