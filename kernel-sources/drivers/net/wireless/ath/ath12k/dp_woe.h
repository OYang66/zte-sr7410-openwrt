/* SPDX-License-Identifier: BSD-3-Clause-Clear */
#ifndef ATH12K_DP_WOE_H
#define ATH12K_DP_WOE_H

#include <linux/zte_zx279133_woe.h>

struct ath12k;
struct ath12k_base;
struct ath12k_link_vif;
struct hal_reo_dest_ring;
struct ieee80211_sta;
struct napi_struct;

#define ATH12K_SR7410_WOE_TCL0_HP_BAR_OFF	0x1c6000U
#define ATH12K_SR7410_WOE_REO0_TP_BAR_OFF	0x1bb04cU

extern bool ath12k_sr7410_woe_enable;

bool ath12k_dp_woe_enabled(struct ath12k_base *ab);
int ath12k_dp_woe_attach(struct ath12k_base *ab);
void ath12k_dp_woe_detach(struct ath12k_base *ab);
void ath12k_dp_woe_sync_vif(struct ath12k *ar, struct ath12k_link_vif *arvif);
void ath12k_dp_woe_peer_create(struct ath12k *ar, struct ath12k_link_vif *arvif,
			       struct ieee80211_sta *sta, u32 vdev_id,
			       const u8 *addr, u16 peer_id,
			       u16 hw_peer_id, u16 ast_hash);
void ath12k_dp_woe_peer_authorize(struct ath12k *ar,
				  struct ath12k_link_vif *arvif,
				  const u8 *addr, bool authorized);
void ath12k_dp_woe_peer_delete(struct ath12k *ar, u32 vdev_id, const u8 *addr);
int ath12k_dp_rx_process_woe_desc(struct ath12k_base *ab,
				  const struct hal_reo_dest_ring *desc,
				  struct napi_struct *napi);
u32 ath12k_dp_rx_woe_recycle_paddrs(struct ath12k_base *ab,
				    const u32 *paddrs, u32 count);
bool ath12k_dp_woe_try_reclaim_tx_paddr(struct ath12k_base *ab,
					dma_addr_t paddr);

#endif /* ATH12K_DP_WOE_H */
