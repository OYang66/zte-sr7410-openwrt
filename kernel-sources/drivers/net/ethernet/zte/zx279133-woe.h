/* SPDX-License-Identifier: GPL-2.0 */
#ifndef __ZX279133_WOE_H__
#define __ZX279133_WOE_H__

#include <linux/zte_zx279133_woe.h>

struct zx279133_eth;
struct zx279133_woe;

#define ZX279133_NPPT_PHYS_BASE			0x19000000ULL

#define ZX279133_NPPT_REG_GLB_EXT_MODE		0x00018c
#define  ZX279133_NPPT_GLB_EXT_MODE_EN		BIT(0)
#define ZX279133_NPPT_REG_GLB_WOE_DESC_MODE	0x000190
#define ZX279133_NPPT_REG_GLB_TX_RING_MAP	0x000194
#define ZX279133_SPA_REG_WOE_RING2BAND		0x008dec
#define ZX279133_IDM_REG_WOE_SPECIAL_CFG	0x2805c0

#define ZX279133_WOE_REG_CTRL			0x204000
#define  ZX279133_WOE_CTRL_TX_EN		BIT(0)
#define  ZX279133_WOE_CTRL_RX_EN		BIT(1)
#define  ZX279133_WOE_CTRL_EN			BIT(2)

#define ZX279133_WOE_REG_TRIG_WR_ADDR(r)	(0x204040 + (r) * 4)
#define ZX279133_WOE_REG_TX_DMAD_CFG		0x204070
#define  ZX279133_WOE_TX_DMAD_INCR_BY_WOE	BIT(6)
#define ZX279133_WOE_REG_TX_MODE		0x204074
#define  ZX279133_WOE_TX_MODE_DMAD_EN		BIT(0)
#define  ZX279133_WOE_TX_MODE_TOKEN_EN		BIT(1)
#define  ZX279133_WOE_TX_MODE_QUEUE_MODE_EN	BIT(2)
#define ZX279133_WOE_REG_TX_DESC_LEN		0x2040c0
#define ZX279133_WOE_REG_TX_TXD_LEN		0x2040c4
#define ZX279133_WOE_REG_TX_CPUDMAD_PRI_EN	0x2040cc
#define ZX279133_WOE_REG_TX_STOP_IN_THD_MIN	0x2040d0
#define ZX279133_WOE_REG_TX_AGAIN_IN_THD_MIN	0x2040d4

#define ZX279133_WOE_REG_DEFAULT_TXD(i)		(0x204100 + (i) * 4)
#define ZX279133_WOE_REG_TXD_NP_SEC(i)		(0x2041c0 + (i) * 4)
#define ZX279133_WOE_REG_TXD_FIELD_LOC(i)	(0x2042c0 + (i) * 4)

#define ZX279133_WOE_REG_TX_RING_BASE(r)	(0x2044ac + (r) * 0x1c)
#define ZX279133_WOE_REG_TX_RING_WR_PTR(r)	(0x2044b0 + (r) * 0x1c)
#define ZX279133_WOE_REG_TX_RING_RD_PTR(r)	(0x2044b4 + (r) * 0x1c)
#define ZX279133_WOE_REG_TX_RING_DEPTH(r)	(0x2044b8 + (r) * 0x1c)
#define ZX279133_WOE_REG_TX_TRIG_PKTCNT(r)	(0x204644 + (r) * 4)
#define ZX279133_WOE_REG_TX_TRIG_TIMER(r)	(0x204680 + (r) * 4)
#define ZX279133_WOE_REG_TXQM_DMAD_RING_EN	0x204754
#define ZX279133_WOE_REG_TX_EXT_QUE_MAP0	0x2048dc
#define ZX279133_WOE_REG_TX_EXT_QUE_MAP1	0x2048e0
#define ZX279133_WOE_REG_TX_EXT_THD_BASE	0x2048e4
#define ZX279133_WOE_REG_TXQM_FC_CTRL		0x204a0c
#define ZX279133_WOE_REG_TXQM_STOP_THD(r)	(0x204a1c + (r) * 4)
#define ZX279133_WOE_REG_TXQM_AGAIN_THD(r)	(0x204a34 + (r) * 4)
#define ZX279133_WOE_REG_TXBM_BAND_SEL		0x204c20
#define ZX279133_WOE_REG_TXBM_AGAIN_THD(b)	(0x204c40 + (b) * 4)
#define ZX279133_WOE_REG_TX_RX_TIMEOUT_CFG	0x204d80
#define  ZX279133_WOE_TX_TRIG_TIMEOUT_EN(r)	BIT(1 + (r))
#define  ZX279133_WOE_RX_RDP_TIMEOUT_EN(r)	BIT(16 + (r))
#define ZX279133_WOE_REG_RING_STEP_CFG		0x204d8c
#define  ZX279133_WOE_RX_STEP_SHIFT		23
#define  ZX279133_WOE_TX_STEP_SHIFT		14
#define ZX279133_WOE_REG_RX_RING_WRP_MODE	0x204ff8

#define ZX279133_WOE_REG_RX_RING_EN		0x205000
#define ZX279133_WOE_REG_RX_DESC_SIZE_CFG	0x205008
#define ZX279133_WOE_REG_RX_INTERCEPT_CFG	0x20500c
#define ZX279133_WOE_REG_RX_BM_CFG		0x205010
#define ZX279133_WOE_REG_RXD_BITMAP0		0x20501c
#define ZX279133_WOE_REG_RXD_BITMAP1		0x205020
#define ZX279133_WOE_REG_RXD_BITMAP2		0x205024
#define ZX279133_WOE_REG_RXD_SDP0_OFF		0x20502c
#define ZX279133_WOE_REG_RX_PCIE_RDP_UPD_EN	0x205030
#define ZX279133_WOE_REG_RX_WRP_TIMER		0x205040
#define ZX279133_WOE_REG_RX_SDP0_CFG		0x205048
#define ZX279133_WOE_REG_RX_RING_PCIE_BASE(r)	(0x205154 + (r) * 4)
#define ZX279133_WOE_REG_RX_RD_PTR_ADDR(r)	(0x20516c + (r) * 4)
#define ZX279133_WOE_REG_RX_RING_DEPTH(r)	(0x205194 + (r) * 4)
#define ZX279133_WOE_REG_RX_RING_WR_PTR(r)	(0x2051e8 + (r) * 8)
#define ZX279133_WOE_REG_RX_RING_RD_PTR(r)	(0x2051ec + (r) * 8)
#define ZX279133_WOE_REG_RX_TRIG_PKTCNT(r)	(0x205280 + (r) * 4)
#define ZX279133_WOE_REG_RX_RING_BASE(r)	(0x2052a8 + (r) * 4)
#define ZX279133_WOE_REG_RX_TRIG_TIMER(r)	(0x2052d4 + (r) * 4)
#define ZX279133_WOE_REG_RX_DBG(i)		(0x205800 + (i) * 4)
#define ZX279133_WOE_REG_RXQM_DESC_THROW	0x205908
#define ZX279133_WOE_REG_RXQM_RING_ENTER(r)	(0x205914 + (r) * 8)
#define ZX279133_WOE_REG_RXQM_RING_EXIT(r)	(0x205918 + (r) * 8)
#define ZX279133_WOE_REG_RXQM2SIPC_SOP(r)	(0x2059c0 + (r) * 4)
#define ZX279133_WOE_REG_RXQM2SIPC_EOP(r)	(0x2059d8 + (r) * 4)
#define ZX279133_SIPC_REG_WOE2SIPC_CNT		0x004048
#define ZX279133_RED_REG_WOE_DESC_WM		0x020088
#define ZX279133_RED_REG_WOE_WRONG_QID		0x0200b8
#define ZX279133_RED_REG_WOE_R0_ENQ		0x0201c4
#define ZX279133_RED_REG_WOE_R0_DROP		0x0201d0
#define ZX279133_RED_REG_WOE_R0_OUT_FWD		0x0201dc
#define ZX279133_RED_REG_WOE_R0_OUT_DROP	0x0201e8
#define ZX279133_RED_REG_WOE_R2_ENQ		0x020380
#define ZX279133_RED_REG_WOE_R2_DROP		0x020390
#define ZX279133_RED_REG_WOE_R2_OUT_FWD		0x0203a0
#define ZX279133_RED_REG_WOE_R2_OUT_DROP	0x0203b0
#define ZX279133_QMG_REG_WOE_ENQ_PKT		0x024088
#define ZX279133_QMG_REG_WOE_DDR_RAM		0x02408c
#define ZX279133_QMG_REG_WOE_ENQ_SCH		0x024090
#define ZX279133_QMG_REG_WOE_SCH_RES		0x024094
#define ZX279133_QMG_REG_WOE_BP_REQ		0x024098
#define ZX279133_QMG_REG_WOE_IDM_WR		0x02409c
#define ZX279133_QMG_REG_WOE_IDM_RD		0x0240a0
#define ZX279133_QMG_REG_WOE_QMG2SE		0x0240a4
#define ZX279133_QMG_REG_WOE_RED_WM		0x0240a8
#define ZX279133_QMG_REG_WOE_RED_HS		0x0240ac
#define ZX279133_QMG_REG_WOE_SCH_HS		0x0240b0
#define ZX279133_WSCH_REG_WOE_SPEND_BYTE	0x02c440
#define ZX279133_WSCH_REG_DBG_ENQ_REQ		0x02c60c
#define ZX279133_WSCH_REG_DBG_FAIL		0x02c610
#define ZX279133_WSCH_REG_DBG_EXT_Q01		0x02c624
#define ZX279133_WSCH_REG_DBG_RDY		0x02c640
#define ZX279133_WOE_SCH_REG_DBG_RDY		0x02ca00
#define ZX279133_WOE_SCH_REG_DBG_AFUL		0x02ca04
#define ZX279133_WOE_SCH_REG_DBG_ENQ		0x02ca08
#define ZX279133_WOE_SCH_REG_DBG_HS		0x02ca0c
#define ZX279133_WOE_SCH_REG_DBG_VLD		0x02ca10
#define ZX279133_WOE_REG_TX_FIFO_STAT		0x205c2c
#define ZX279133_WOE_REG_TX_INT_ERR2		0x205c30
#define ZX279133_WOE_REG_TX_FC_STAT		0x205c34
#define ZX279133_WOE_REG_TX_INT_ERR		0x205e80
#define ZX279133_WOE_REG_TX_ENT_R01		0x206000
#define ZX279133_WOE_REG_TX_ENT_R23		0x206004
#define ZX279133_NP1_REG_IN_FWD			0x0201f0
#define ZX279133_NP1_REG_OUT_FWD		0x0201f8
#define ZX279133_WOE_REG_QUE_DESC_FIFO_SOP	0x206018
#define ZX279133_WOE_REG_QUE_DESC_FIFO_EOP	0x20601c
#define ZX279133_WOE_REG_WSCH_DESC_FIFO_SOP	0x206020
#define ZX279133_WOE_REG_WSCH_DESC_FIFO_EOP	0x206024
#define ZX279133_IDM_REG_Q16_CNT		0x2800e4
#define ZX279133_IDM_REG_PROTO_TRAP_CNT		0x280180
#define ZX279133_IDM_REG_WIFI_TRAP_CNT		0x280184

/* Stock plat_132.ko IDM RLS (WOE RX buffer release) rings 0..2 */
#define ZX279133_IDM_RLS_IRQ_MASK		0x07000000U
#define ZX279133_IDM_RLS_RING_ENTRIES		65536U
#define ZX279133_IDM_RLS_RING_MASK		(ZX279133_IDM_RLS_RING_ENTRIES - 1)
#define ZX279133_IDM_REG_RLS_INT_ROUTE		0x28004c
#define ZX279133_IDM_REG_RLS_ACK01		0x28007c
#define ZX279133_IDM_REG_RLS_CNT0		0x28008c
#define ZX279133_IDM_REG_RLS_CNT1		0x2800f8
#define ZX279133_IDM_REG_RLS_ACK2		0x280418
#define ZX279133_IDM_REG_RLS_CNT2		0x28041c

/* SE ERAM Wi-Fi SDT base blocks (computed by zx279133_se_sdt_create) */
#define ZX279133_SE_WIFI_GLOBAL_BLK		27378
#define ZX279133_SE_WIFI_BSSID_BLK		27379
#define ZX279133_SE_WIFI_TID_BLK		27428
#define ZX279133_SE_WIFI_SSID_BLK		28028
#define ZX279133_SE_WIFI_BSSID_EXT_BLK		28044

#define ZX279133_WOE_MAX_STAS			64
#define ZX279133_WOE_TID_SLOTS			150

#define ZX279133_IDM_REG_WOE_BP_DEPTH(b)	(0x280440 + (b) * 4)
#define ZX279133_IDM_REG_WOE_BP_BASE(b)		(0x28044c + (b) * 4)
#define ZX279133_IDM_REG_WOE_BP_WR_PTR(b)	(0x280464 + (b) * 4)
#define ZX279133_IDM_REG_WOE_BP_RD_PTR(b)	(0x280470 + (b) * 4)
#define ZX279133_IDM_REG_WOE_BP_SER		0x28047c
#define ZX279133_IDM_REG_WOE_BP_RPTR_CFG(b)	(0x2804cc + (b) * 4)
#define ZX279133_IDM_REG_WOE_BP_FIFO_LEFT(b)	(0x2804d8 + (b) * 4)
#define ZX279133_CRM_REG_IDM_RST		0x2c0010
#define ZX279133_WOE_IDM_BP_RING_OFFSET		0x300000U
#define ZX279133_WOE_IDM_BP_RING_STRIDE		0x10000U

struct napi_struct;
struct sk_buff;
int zx279133_woe_init(struct zx279133_eth *eth);
void zx279133_woe_exit(struct zx279133_eth *eth);
void zx279133_woe_pre_tm_init(struct zx279133_eth *eth);
void zx279133_woe_enable_spa_ports(struct zx279133_eth *eth);
int zx279133_woe_se_write_global(struct zx279133_eth *eth, u8 qid, u8 flags);
int zx279133_woe_se_write_bssid(struct zx279133_eth *eth, u8 band_id,
				u16 ppu_port, u8 vdev_id, u8 qid,
				u16 tid_addr, u8 bank_id, u8 lmac_id,
				u8 pdev_id, const u8 *mac, bool valid);
int zx279133_woe_se_write_bssid_ext(struct zx279133_eth *eth, u16 ppu_port,
				    u16 search_idx, u8 cache_set, bool valid);
int zx279133_woe_se_write_tid(struct zx279133_eth *eth, u16 tid_addr,
			      u16 tx_que_id, u8 ring_id, u8 idm_qid,
			      u8 rx_offset, bool ba_flag, bool valid);
int zx279133_woe_se_write_ssid(struct zx279133_eth *eth, u8 band_id,
			       u8 vdev_id, u16 ppu_port,
			       bool np1_trap, bool valid);
int zx279133_woe_se_read_eram(struct zx279133_eth *eth, u32 blk, u32 out[4]);
int zx279133_offload_zcam_hash_add(struct zx279133_eth *eth, u8 selector,
				   const u8 *key, u8 key_len,
				   const u32 *entry_words, unsigned int words,
				   u8 *zblock, u8 *zcell, u8 *zaddr);
int zx279133_offload_zcam_hash_del(struct zx279133_eth *eth, u8 zblock,
				   u8 zcell, u8 zaddr, unsigned int words);
unsigned int zx279133_offload_flush_ppu(struct zx279133_eth *eth, u16 ppu_port);
bool zx279133_woe_rx_handle_np1(struct zx279133_eth *eth, unsigned int queue,
				u32 word1, const __le32 metadata[4],
				const void *data, u16 len,
				struct napi_struct *napi);
void zx279133_woe_rx_inspect_trap(struct zx279133_eth *eth, unsigned int queue,
				  u32 word1, const __le32 metadata[4], u16 len);
bool zx279133_woe_rx_handle_np2_tx(struct zx279133_eth *eth, unsigned int queue,
				   u32 word1, const __le32 metadata[4],
				   struct sk_buff *skb);
struct net_device *zx279133_woe_rx_ndev_get(struct zx279133_eth *eth,
					    u16 src_ppu, unsigned int queue,
					    u32 word1, const __le32 metadata[4],
					    struct sk_buff *skb);
void zx279133_woe_rx_debug_drop(struct zx279133_eth *eth, u16 src_ppu,
				unsigned int queue, u32 word1,
				const __le32 metadata[4],
				struct sk_buff *skb);
bool zx279133_woe_lookup_dev(struct zx279133_eth *eth,
			     const struct net_device *dev,
			     u16 *ppu_port);
bool zx279133_woe_is_wifi_dev(struct zx279133_eth *eth,
			      const struct net_device *dev);

#endif /* __ZX279133_WOE_H__ */
