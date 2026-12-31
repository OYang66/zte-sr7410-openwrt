// SPDX-License-Identifier: GPL-2.0
/*
 * ZTE ZX279133 Wi-Fi Offload Engine (WOE) UART bring-up driver
 *
 * Defaults to OFF (woe_enable=0, woe_mode=0) so normal boots stay 100%
 * identical to V5R29 + Track 1 fastpath.
 *
 * Interactive UART bring-up via /sys/devices/platform/soc/19000000.ethernet/woe_ctl:
 *   echo "mode 0"             > woe_ctl   # disable WOE (safe default)
 *   echo "mode 1"             > woe_ctl   # PROBE only (alloc CMA/BP, log addrs, no HW enable)
 *   echo "mode 2"             > woe_ctl   # TX-ONLY WOE (CP1/CP2 test, RX stays on CPU)
 *   echo "mode 3"             > woe_ctl   # FULL TX+RX WOE (CP1..CP4)
 *   echo "bind 0 phy0-ap0"    > woe_ctl   # bind 5GHz AP netdev to PPU port 0x10
 *   echo "unbind phy0-ap0"    > woe_ctl   # unbind Wi-Fi netdev
 *   echo "dump"               > woe_ctl   # print live WOE/IDM MMIO registers to UART/dmesg
 *   cat /sys/kernel/debug/zx279133-woe    # full live state & counters
 */

#include <linux/bitmap.h>
#include <linux/debugfs.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/dma-mapping.h>
#include <linux/etherdevice.h>
#include <linux/interrupt.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/netdevice.h>
#include <linux/reboot.h>
#include <linux/rtnetlink.h>
#include <linux/seq_file.h>
#include <linux/skbuff.h>
#include <linux/spinlock.h>
#include <linux/unaligned.h>
#include <net/net_namespace.h>
#include <net/cfg80211.h>

#include "zx279133.h"
#include "zx279133-woe.h"

static bool woe_enable;
module_param(woe_enable, bool, 0644);
MODULE_PARM_DESC(woe_enable,
		 "Enable ZX279133 WOE bridge (default: false; can also be toggled via woe_ctl)");

static unsigned int woe_mode;
module_param(woe_mode, uint, 0644);
MODULE_PARM_DESC(woe_mode,
		 "ZX279133 WOE bring-up stage: 0=off, 1=probe-only, 2=tx-only, 3=full-tx-rx");

static unsigned int woe_tx_bufs = 4096;
module_param(woe_tx_bufs, uint, 0644);
MODULE_PARM_DESC(woe_tx_bufs,
		 "WOE TX buffer pool count per band (power of 2, default: 4096 = 8 MiB)");

static unsigned int woe_tx_budget = 4096;
module_param(woe_tx_budget, uint, 0644);
MODULE_PARM_DESC(woe_tx_budget,
		 "Initial BP ring TX buffer budget per band (default: 4096 = full 8 MiB pool)");

static bool woe_ul_offload = true;
module_param(woe_ul_offload, bool, 0644);
MODULE_PARM_DESC(woe_ul_offload,
		 "Enable Wi-Fi hardware uplink offload (NP1 bypass + SDT 0x6b + IDM RLS recycle) in mode 3");

struct zx279133_woe_sta {
	bool used;
	bool authorized;
	u8 band_id;
	u8 vdev_id;
	u16 ppu_port;
	u16 peer_id;
	u16 tid_addr;
	u8 mac[ETH_ALEN];
	bool z6e_valid;
	u8 z6e_blk;
	u8 z6e_cell;
	u8 z6e_addr;
	bool z6b_valid;
	u8 z6b_blk;
	u8 z6b_cell;
	u8 z6b_addr;
};

struct zx279133_woe_band {
	bool attached;
	u8 band_id;
	u8 ring_id;
	u8 active_mode;
	u16 ppu_port;
	u8 vdev_id;
	u8 bank_id;
	u8 ast_hash;
	u8 lmac_id;
	u8 pdev_id;
	u16 ast_idx;
	u16 bssid_tid_addr;
	struct net_device __rcu *ndev;
	/* Remember only the explicitly selected AP across netdev recreation. */
	char netdev_name[IFNAMSIZ];

	void *tx_pool_vaddr;
	dma_addr_t tx_pool_paddr;
	u32 tx_pool_size;
	u32 tx_buf_count;

	__be32 *bp_ring_vaddr;
	dma_addr_t bp_ring_paddr;
	u32 bp_ring_entries;
	u32 bp_wr_ptr;
	bool bp_ring_from_idm;
	spinlock_t bp_lock;

	struct zx279133_woe_wifi_info wifi;

	zx279133_woe_rx_np1_cb_t rx_np1_cb;
	void *rx_np1_ctx;
	zx279133_woe_rx_rls_cb_t rx_rls_cb;
	void *rx_rls_ctx;

	atomic64_t tx_reclaim_ok;
	atomic64_t tx_reclaim_oob;
	atomic64_t rx_trap_ok;
	atomic64_t rx_trap_drop;
	atomic64_t rx_np1_ok;
	atomic64_t rx_np1_drop;
	atomic64_t rx_offload_reclaim;
	atomic64_t rx_rls_recycled;
};

struct zx279133_woe {
	struct zx279133_eth *eth;
	struct mutex lock;
	bool hw_initialized;
	bool spa_ports_enabled;
	bool reboot_nb_registered;
	bool netdev_nb_registered;
	bool rls_irq_requested;
	bool rls_irq_enabled;
	u32 rls_deferred_mask;
	struct napi_struct rls_napi;
	u32 rls_rd[3];
	u8 trap_qid;
	u8 bssid_qid;
	u8 desc_mode;
	u8 tx_ring_field;
	u16 tx_que_base;
	u8 global_flags;
	u8 sta_rsp6b_flags;
	u8 rx_pkt_offset;
	bool np1_trap;
	bool rx_z6b_enable;
	bool sta_ba_flag;
	bool rxd_swap;
	bool z6b_be;
	u32 rx_bm_cfg_reset;
	atomic_t rx_trap_log_cnt;
	atomic_t rx_np2_trap_log_cnt;
	atomic_t rx_drop_log_cnt;
	atomic_t tx_trap_log_cnt;
	atomic_t rls_log_cnt;
	atomic64_t rx_drop_dbg;
	atomic64_t tx_trap_cnt;
	atomic64_t tx_trap_fwd;
	atomic64_t rls_irq_cnt;
	atomic64_t rls_poll_cnt;
	atomic64_t rls_ring_cnt[3];
	u32 last_tx_trap_m0;
	u32 last_tx_trap_m1;
	u32 last_tx_trap_w1;
	DECLARE_BITMAP(tid_slot_used, ZX279133_WOE_TID_SLOTS);
	struct zx279133_woe_sta stas[ZX279133_WOE_MAX_STAS];
	struct notifier_block reboot_nb;
	struct notifier_block netdev_nb;
	struct zx279133_woe_band bands[ZX279133_WOE_MAX_BANDS];
	struct dentry *debugfs_entry;
};

static struct zx279133_woe *g_zx279133_woe;

static inline void woe_wr32(struct zx279133_eth *eth, u32 off, u32 val)
{
	writel(val, eth->base + off);
}

static inline u32 woe_rd32(struct zx279133_eth *eth, u32 off)
{
	return readl(eth->base + off);
}

static inline void woe_rmw32(struct zx279133_eth *eth, u32 off, u32 mask, u32 val)
{
	u32 v = readl(eth->base + off);

	v = (v & ~mask) | (val & mask);
	writel(v, eth->base + off);
}

u8 zx279133_woe_get_mode(void)
{
	u32 m = READ_ONCE(woe_mode);

	if (m > ZX279133_WOE_MODE_FULL)
		m = ZX279133_WOE_MODE_FULL;
	if (!READ_ONCE(woe_enable) && m == 0)
		return ZX279133_WOE_MODE_OFF;
	if (READ_ONCE(woe_enable) && m == 0)
		return ZX279133_WOE_MODE_PROBE;
	return (u8)m;
}
EXPORT_SYMBOL_GPL(zx279133_woe_get_mode);

bool zx279133_woe_is_enabled(void)
{
	return READ_ONCE(g_zx279133_woe) != NULL &&
	       zx279133_woe_get_mode() != ZX279133_WOE_MODE_OFF;
}
EXPORT_SYMBOL_GPL(zx279133_woe_is_enabled);

static void zx279133_woe_dump_regs_locked(struct zx279133_woe *woe, const char *tag)
{
	struct zx279133_eth *eth = woe->eth;
	int i;

	dev_info(eth->dev,
		 "WOE[%s]: mode=%u hw_init=%u GLB_EXT=0x%08x CTRL=0x%08x TX_LEN=%u TX_MODE=0x%08x RX_DSZ=0x%08x STEP=0x%08x RX_EN=0x%08x TXQM_EN=0x%08x\n",
		 tag, zx279133_woe_get_mode(), woe->hw_initialized,
		 woe_rd32(eth, ZX279133_NPPT_REG_GLB_EXT_MODE),
		 woe_rd32(eth, ZX279133_WOE_REG_CTRL),
		 woe_rd32(eth, ZX279133_WOE_REG_TX_DESC_LEN),
		 woe_rd32(eth, ZX279133_WOE_REG_TX_MODE),
		 woe_rd32(eth, ZX279133_WOE_REG_RX_DESC_SIZE_CFG),
		 woe_rd32(eth, ZX279133_WOE_REG_RING_STEP_CFG),
		 woe_rd32(eth, ZX279133_WOE_REG_RX_RING_EN),
		 woe_rd32(eth, ZX279133_WOE_REG_TXQM_DMAD_RING_EN));

	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		u32 r = i == 0 ? ZX279133_WOE_BAND0_RING : ZX279133_WOE_BAND1_RING;

		dev_info(eth->dev,
			 "WOE[%s] band%d(ring%u): TX_BASE=0x%08x DEPTH=0x%08x RD=0x%08x TRIG_ADDR=0x%08x | RX_BASE=0x%08x WR=0x%08x PCIE_BASE=0x%08x | BP_BASE=0x%08x BP_WR=0x%08x\n",
			 tag, i, r,
			 woe_rd32(eth, ZX279133_WOE_REG_TX_RING_BASE(r)),
			 woe_rd32(eth, ZX279133_WOE_REG_TX_RING_DEPTH(r)),
			 woe_rd32(eth, ZX279133_WOE_REG_TX_RING_RD_PTR(r)),
			 woe_rd32(eth, ZX279133_WOE_REG_TRIG_WR_ADDR(r)),
			 woe_rd32(eth, ZX279133_WOE_REG_RX_RING_BASE(r)),
			 woe_rd32(eth, ZX279133_WOE_REG_RX_RING_WR_PTR(r)),
			 woe_rd32(eth, ZX279133_WOE_REG_RX_RING_PCIE_BASE(r)),
			 woe_rd32(eth, ZX279133_IDM_REG_WOE_BP_BASE(i)),
			 woe_rd32(eth, ZX279133_IDM_REG_WOE_BP_WR_PTR(i)));
	}
}

void zx279133_woe_pre_tm_init(struct zx279133_eth *eth)
{
	u32 base_thd, stop_thd, again_thd;
	int i;

	if (!eth || !eth->base)
		return;

	/*
	 * Match stock np.ko tm_initial() order: woe_pre_init() MUST program
	 * GLB_EXT_MODE, GLB_WOE_DESC_MODE, EXT queue map, WSCH/IDM WOE config,
	 * and TXQM/TXBM thresholds BEFORE np_tm_init() runs QMG_RAM_INIT and
	 * RED/WSCH setup. Leave WOE_REG_CTRL=0 until Wi-Fi bands attach.
	 */
	woe_wr32(eth, ZX279133_WOE_REG_CTRL, 0);
	woe_rmw32(eth, ZX279133_NPPT_REG_GLB_EXT_MODE,
		  ZX279133_NPPT_GLB_EXT_MODE_EN, ZX279133_NPPT_GLB_EXT_MODE_EN);
	woe_rmw32(eth, ZX279133_NPPT_REG_GLB_WOE_DESC_MODE,
		  0x7U, 1U);
	woe_rmw32(eth, ZX279133_WSCH_REG_WOE_SPEND_BYTE, 0xff00U, 0);
	woe_wr32(eth, ZX279133_IDM_REG_WOE_SPECIAL_CFG, 7);
	woe_wr32(eth, ZX279133_WOE_REG_TX_EXT_QUE_MAP0,
		 0x187U | (0x188U << 9) | (0x189U << 18));
	woe_wr32(eth, ZX279133_WOE_REG_TX_EXT_QUE_MAP1,
		 0x18aU | (0x18bU << 9) | (0x18cU << 18));

	base_thd = woe_rd32(eth, ZX279133_WOE_REG_TX_EXT_THD_BASE) & 0xfU;
	stop_thd = 325U - base_thd;
	again_thd = 225U - base_thd;
	woe_wr32(eth, ZX279133_WOE_REG_TX_CPUDMAD_PRI_EN, 1);
	woe_wr32(eth, ZX279133_WOE_REG_TX_STOP_IN_THD_MIN, 100);
	woe_wr32(eth, ZX279133_WOE_REG_TX_AGAIN_IN_THD_MIN, 200);
	for (i = 0; i < 6; i++) {
		woe_wr32(eth, ZX279133_WOE_REG_TXQM_STOP_THD(i), stop_thd);
		woe_wr32(eth, ZX279133_WOE_REG_TXQM_AGAIN_THD(i), again_thd);
	}
	for (i = 0; i < 3; i++)
		woe_wr32(eth, ZX279133_WOE_REG_TXBM_AGAIN_THD(i), again_thd);
	woe_rmw32(eth, ZX279133_RED_REG_WOE_DESC_WM, 0xffff0000U, 0xffff0000U);
	woe_rmw32(eth, ZX279133_WOE_REG_TXQM_FC_CTRL, 0x1dU, 0);

	dev_info(eth->dev,
		 "zx279133-woe: pre_tm_init applied before QMG_RAM_INIT (GLB_EXT=0x%08x DESC_MODE=0x%08x base_thd=%u)\n",
		 woe_rd32(eth, ZX279133_NPPT_REG_GLB_EXT_MODE),
		 woe_rd32(eth, ZX279133_NPPT_REG_GLB_WOE_DESC_MODE),
		 base_thd);
}

static u32 zx279133_woe_rls_ring_cnt_reg(unsigned int ring)
{
	if (ring == 0)
		return ZX279133_IDM_REG_RLS_CNT0;
	if (ring == 1)
		return ZX279133_IDM_REG_RLS_CNT1;
	return ZX279133_IDM_REG_RLS_CNT2;
}

static u32 zx279133_woe_rls_ring_offset(unsigned int ring)
{
	if (ring == 0)
		return ZX279133_IDM_FREE_RING2;
	if (ring == 1)
		return ZX279133_IDM_FREE_RING3;
	return ZX279133_IDM_FREE_RING4;
}

static int zx279133_woe_rls_poll(struct napi_struct *napi, int budget)
{
	struct zx279133_woe *woe = container_of(napi, struct zx279133_woe, rls_napi);
	struct zx279133_eth *eth = woe->eth;
	u32 paddrs[256];
	u32 ack[3] = {};
	u32 total = 0;
	u32 deferred_mask = 0;
	bool more = false;
	unsigned int r;
	int work_done;

	if (unlikely(budget <= 0))
		return 0;

	atomic64_inc(&woe->rls_poll_cnt);

	for (r = 0; r < 3; r++) {
		u32 cnt = woe_rd32(eth, zx279133_woe_rls_ring_cnt_reg(r)) & 0xffffU;
		u32 n, i, rd;
		void __iomem *ring_mem;
		struct zx279133_woe_band *b;
		zx279133_woe_rx_rls_cb_t cb;
		void *ctx;
		u8 target_band;

		if (!cnt)
			continue;

		/*
		 * Stock plat_132.ko: ring 0 -> card0 (band0 5G), ring 1 -> card1 (band1 2.4G).
		 * On dual-band SR7410, route ring 2 to band 1 as well in case WOE ring 2
		 * emits its releases on IDM RLS ring 2.
		 */
		target_band = (r == 0) ? 0 : 1;
		b = &woe->bands[target_band];
		rcu_read_lock();
		cb = READ_ONCE(b->rx_rls_cb);
		smp_rmb();
		ctx = READ_ONCE(b->rx_rls_ctx);
		if (unlikely(!cb || !ctx || !READ_ONCE(b->attached))) {
			/* Do not advance rls_rd or ACK hardware until a callback is
			 * attached, or those DMA buffers are permanently leaked.
			 * Defer this ring's IRQ bit to avoid a level-triggered storm.
			 */
			rcu_read_unlock();
			deferred_mask |= BIT(24 + r);
			continue;
		}
		if (unlikely(r == 2))
			dev_warn_ratelimited(eth->dev,
					     "WOE[rls] ring 2 active (cnt=%u); routing to band1\n",
					     cnt);

		if (cnt > ARRAY_SIZE(paddrs)) {
			n = ARRAY_SIZE(paddrs);
			more = true;
		} else {
			n = cnt;
		}

		dma_rmb();
		ring_mem = eth->idm_mem + zx279133_woe_rls_ring_offset(r);
		rd = woe->rls_rd[r];
		for (i = 0; i < n; i++) {
			u32 raw = readl(ring_mem + (((rd + i) & ZX279133_IDM_RLS_RING_MASK) << 2));

			paddrs[i] = be32_to_cpu((__force __be32)raw);
		}
		woe->rls_rd[r] = (rd + n) & ZX279133_IDM_RLS_RING_MASK;
		ack[r] = n;
		total += n;
		atomic64_add(n, &woe->rls_ring_cnt[r]);

		if (atomic_inc_return(&woe->rls_log_cnt) <= 12) {
			dev_info(eth->dev,
				 "WOE[rls] ring=%u cnt=%u n=%u rd=%u->%u p0=0x%08x p1=0x%08x\n",
				 r, cnt, n, rd, woe->rls_rd[r],
				 paddrs[0], n > 1 ? paddrs[1] : 0);
		}

		{
			u32 rec = cb(ctx, paddrs, n);

			if (rec)
				atomic64_add(rec, &b->rx_rls_recycled);
		}
		rcu_read_unlock();
	}

	if (ack[0] || ack[1])
		woe_wr32(eth, ZX279133_IDM_REG_RLS_ACK01,
			 (ack[0] & 0xffffU) | ((ack[1] & 0xffffU) << 16));
	if (ack[2])
		woe_wr32(eth, ZX279133_IDM_REG_RLS_ACK2, ack[2] & 0xffffU);

	if (more)
		return budget;

	work_done = min_t(int, total, budget > 0 ? budget - 1 : 0);
	if (napi_complete_done(napi, work_done)) {
		unsigned long flags;

		spin_lock_irqsave(&eth->irq_lock, flags);
		if (READ_ONCE(woe->rls_irq_enabled)) {
			u32 mask;

			if (deferred_mask) {
				unsigned int dr;

				for (dr = 0; dr < 3; dr++) {
					struct zx279133_woe_band *db;
					zx279133_woe_rx_rls_cb_t dcb;
					void *dctx;

					if (!(deferred_mask & BIT(24 + dr)))
						continue;
					db = &woe->bands[dr == 0 ? 0 : 1];
					dcb = READ_ONCE(db->rx_rls_cb);
					smp_rmb();
					dctx = READ_ONCE(db->rx_rls_ctx);
					if (dcb && dctx && READ_ONCE(db->attached))
						deferred_mask &= ~BIT(24 + dr);
				}
			}
			woe->rls_deferred_mask = deferred_mask;
			mask = ZX279133_IDM_RLS_IRQ_MASK & ~deferred_mask;
			if (mask)
				zx279133_idm_set_masked(eth, mask, false);
			if (deferred_mask)
				zx279133_idm_set_masked(eth, deferred_mask, true);
		}
		spin_unlock_irqrestore(&eth->irq_lock, flags);
	}
	return work_done;
}

static irqreturn_t zx279133_woe_rls_irq(int irq, void *data)
{
	struct zx279133_eth *eth = data;
	struct zx279133_woe *woe = eth ? eth->woe : NULL;
	unsigned long flags;
	bool enabled;

	if (unlikely(!woe))
		return IRQ_NONE;

	atomic64_inc(&woe->rls_irq_cnt);
	spin_lock_irqsave(&eth->irq_lock, flags);
	enabled = READ_ONCE(woe->rls_irq_enabled);
	zx279133_idm_set_masked(eth, ZX279133_IDM_RLS_IRQ_MASK, true);
	spin_unlock_irqrestore(&eth->irq_lock, flags);

	if (enabled)
		napi_schedule_irqoff(&woe->rls_napi);
	return IRQ_HANDLED;
}

static void zx279133_woe_rls_enable_locked(struct zx279133_woe *woe)
{
	struct zx279133_eth *eth = woe->eth;
	unsigned long flags;
	u32 c0, c1, c2;

	if (!woe->rls_irq_requested || woe->rls_irq_enabled || !eth->idm_mem)
		return;

	/* Drain any stale hardware RLS counts before arming IRQ */
	c0 = woe_rd32(eth, ZX279133_IDM_REG_RLS_CNT0) & 0xffffU;
	c1 = woe_rd32(eth, ZX279133_IDM_REG_RLS_CNT1) & 0xffffU;
	c2 = woe_rd32(eth, ZX279133_IDM_REG_RLS_CNT2) & 0xffffU;
	if (c0 || c1)
		woe_wr32(eth, ZX279133_IDM_REG_RLS_ACK01, c0 | (c1 << 16));
	if (c2)
		woe_wr32(eth, ZX279133_IDM_REG_RLS_ACK2, c2);
	woe->rls_rd[0] = (woe->rls_rd[0] + c0) & ZX279133_IDM_RLS_RING_MASK;
	woe->rls_rd[1] = (woe->rls_rd[1] + c1) & ZX279133_IDM_RLS_RING_MASK;
	woe->rls_rd[2] = (woe->rls_rd[2] + c2) & ZX279133_IDM_RLS_RING_MASK;

	woe_wr32(eth, ZX279133_IDM_REG_RLS_INT_ROUTE, ZX279133_IDM_RLS_IRQ_MASK);
	napi_enable(&woe->rls_napi);
	WRITE_ONCE(woe->rls_irq_enabled, true);
	enable_irq(eth->irqs[3]);

	spin_lock_irqsave(&eth->irq_lock, flags);
	woe->rls_deferred_mask = 0;
	zx279133_idm_set_masked(eth, ZX279133_IDM_RLS_IRQ_MASK, false);
	spin_unlock_irqrestore(&eth->irq_lock, flags);

	dev_info(eth->dev,
		 "zx279133-woe: IDM RLS IRQ %d armed (r4c=0x%08x stale=%u/%u/%u)\n",
		 eth->irqs[3], ZX279133_IDM_RLS_IRQ_MASK, c0, c1, c2);
}

static void zx279133_woe_rls_disable_locked(struct zx279133_woe *woe)
{
	struct zx279133_eth *eth = woe->eth;
	unsigned long flags;

	if (!woe->rls_irq_enabled)
		return;

	spin_lock_irqsave(&eth->irq_lock, flags);
	WRITE_ONCE(woe->rls_irq_enabled, false);
	woe->rls_deferred_mask = 0;
	zx279133_idm_set_masked(eth, ZX279133_IDM_RLS_IRQ_MASK, true);
	spin_unlock_irqrestore(&eth->irq_lock, flags);

	disable_irq(eth->irqs[3]);
	napi_disable(&woe->rls_napi);
}

static void zx279133_woe_hw_init_qcn9224(struct zx279133_woe *woe)
{
	/* Exact np.ko woeTxSetupQCN9224 TXD_NP_SECTION table (bits [31:25]) */
	static const u32 qcn9224_txd_np_sec[11] = {
		0x48U << 25, /* 0: en=1 dw=4 sel=0 */
		0x42U << 25, /* 1: en=1 dw=1 sel=0 */
		0,           /* 2: en=0 */
		0,           /* 3: en=0 */
		0x44U << 25, /* 4: en=1 dw=2 sel=0 */
		0x47U << 25, /* 5: en=1 dw=3 sel=1 */
		0,           /* 6: en=0 */
		0x4dU << 25, /* 7: en=1 dw=6 sel=1 */
		0x4cU << 25, /* 8: en=1 dw=6 sel=0 */
		0,           /* 9: disabled (avoid NP metadata garbage in dw5[23:16] -> QCN9274 FW crash) */
		0,           /* 10: disabled (use DEFAULT_TXD[5]=0x1 matching ath12k SW TCL1 dw5) */
	};
	struct zx279133_eth *eth = woe->eth;
	int i;

	if (woe->hw_initialized)
		return;

	woe_wr32(eth, ZX279133_WOE_REG_CTRL, 0);

	/* Stock woeExtModeQueueInit + specialGlobalConfiguration (chip_id=6, EXT mode) */
	woe_rmw32(eth, ZX279133_NPPT_REG_GLB_EXT_MODE,
		  ZX279133_NPPT_GLB_EXT_MODE_EN, ZX279133_NPPT_GLB_EXT_MODE_EN);
	woe_rmw32(eth, ZX279133_NPPT_REG_GLB_WOE_DESC_MODE,
		  0x7U, woe->desc_mode & 0x7U);
	woe_rmw32(eth, ZX279133_WSCH_REG_WOE_SPEND_BYTE, 0xff00U, 0);
	woe_wr32(eth, ZX279133_IDM_REG_WOE_SPECIAL_CFG, 7);
	woe_wr32(eth, ZX279133_WOE_REG_TX_EXT_QUE_MAP0,
		 0x187U | (0x188U << 9) | (0x189U << 18));
	woe_wr32(eth, ZX279133_WOE_REG_TX_EXT_QUE_MAP1,
		 0x18aU | (0x18bU << 9) | (0x18cU << 18));

	/* Stock woeTxSetupQCN9224 + woeQueueInit: both TX_DESC_LEN & TX_TXD_LEN = 32 (size_of_txdmad) */
	woe_wr32(eth, ZX279133_WOE_REG_TX_DMAD_CFG, 0);
	woe_wr32(eth, ZX279133_WOE_REG_TX_MODE, 0);
	woe_wr32(eth, ZX279133_WOE_REG_TX_DESC_LEN, ZX279133_WOE_TX_DMAD_SIZE);
	woe_wr32(eth, ZX279133_WOE_REG_TX_TXD_LEN, ZX279133_WOE_TX_DMAD_SIZE);

	for (i = 0; i < 8; i++)
		woe_wr32(eth, ZX279133_WOE_REG_DEFAULT_TXD(i),
			 i == 5 ? 0x1U : 0U);
	for (i = 0; i < ARRAY_SIZE(qcn9224_txd_np_sec); i++)
		woe_wr32(eth, ZX279133_WOE_REG_TXD_NP_SEC(i), qcn9224_txd_np_sec[i]);

	woe_wr32(eth, ZX279133_WOE_REG_TXD_FIELD_LOC(0), 0x801U);
	woe_wr32(eth, ZX279133_WOE_REG_TXD_FIELD_LOC(1), 0);
	woe_wr32(eth, ZX279133_WOE_REG_TXD_FIELD_LOC(2), 0);
	woe_wr32(eth, ZX279133_WOE_REG_TXD_FIELD_LOC(3), 0);

	woe_wr32(eth, ZX279133_WOE_REG_RING_STEP_CFG,
		 (3U << ZX279133_WOE_RX_STEP_SHIFT) |
		 (3U << ZX279133_WOE_TX_STEP_SHIFT));

	/* Stock woeOtherSetting (EXT mode): TXQM/TXBM FC thresholds + RED WOE WM */
	{
		u32 base_thd = woe_rd32(eth, ZX279133_WOE_REG_TX_EXT_THD_BASE) & 0xfU;
		u32 stop_thd = 325U - base_thd;
		u32 again_thd = 225U - base_thd;

		woe_wr32(eth, ZX279133_WOE_REG_TX_CPUDMAD_PRI_EN, 1);
		woe_wr32(eth, ZX279133_WOE_REG_TX_STOP_IN_THD_MIN, 100);
		woe_wr32(eth, ZX279133_WOE_REG_TX_AGAIN_IN_THD_MIN, 200);
		for (i = 0; i < 6; i++) {
			woe_wr32(eth, ZX279133_WOE_REG_TXQM_STOP_THD(i), stop_thd);
			woe_wr32(eth, ZX279133_WOE_REG_TXQM_AGAIN_THD(i), again_thd);
		}
		for (i = 0; i < 3; i++)
			woe_wr32(eth, ZX279133_WOE_REG_TXBM_AGAIN_THD(i), again_thd);
		/* Keep QMG_WOE_RED_WATERMARK (0x3e00) programmed by zx279133_qmg_prepare(),
		 * matching stock tm_initial() where tm_qmg_init() runs after woeOtherSetting().
		 */
		woe_rmw32(eth, ZX279133_WOE_REG_TXQM_FC_CTRL, 0x1dU, 0);
	}

	/* Stock woeRxSetupQCN9XXX (chip_id=3/6): rxdmad_mode=0, 32-byte REO descriptor.
	 * Stock woeRxSetupQCN9XXX does NOT clear 0x205010 bit 1 (rxd_swap_en);
	 * only woeRxSetupWAV600 clears it. NP1 mcode reads w3/w4 fields at LE bit
	 * offsets (reg[0x28].0=peer_id, reg[0x2c].3=msdu_len), so rxd_swap_en=1
	 * is required for QCN9274 REO descriptors!
	 */
	woe->rx_bm_cfg_reset = woe_rd32(eth, ZX279133_WOE_REG_RX_BM_CFG);
	woe->rxd_swap = true;
	woe_wr32(eth, ZX279133_WOE_REG_RX_SDP0_CFG, BIT(31));
	woe_wr32(eth, ZX279133_WOE_REG_RX_DESC_SIZE_CFG,
		 (ZX279133_WOE_RX_DMAD_SIZE << 1));
	woe_wr32(eth, ZX279133_WOE_REG_RX_INTERCEPT_CFG,
		 (ZX279133_WOE_RX_DMAD_SIZE << 8));
	woe_rmw32(eth, ZX279133_WOE_REG_RX_BM_CFG, 0x0fU, BIT(1));
	woe_wr32(eth, ZX279133_WOE_REG_RXD_BITMAP0, ZX279133_WOE_RXD_BITMAP0);
	woe_wr32(eth, ZX279133_WOE_REG_RXD_BITMAP1, ZX279133_WOE_RXD_BITMAP1);
	woe_wr32(eth, ZX279133_WOE_REG_RXD_BITMAP2, 0);
	woe_wr32(eth, ZX279133_WOE_REG_RXD_SDP0_OFF, 0);
	woe_wr32(eth, ZX279133_WOE_REG_RX_WRP_TIMER, BIT(31) | 0x80U);
	if (!woe->spa_ports_enabled) {
		zx279133_woe_enable_spa_ports(eth);
		woe->spa_ports_enabled = true;
	}
	zx279133_woe_se_write_global(eth, woe->trap_qid, woe->global_flags);
	zx279133_woe_rls_enable_locked(woe);
	woe->hw_initialized = true;
}

static void zx279133_woe_se_program_band_locked(struct zx279133_woe *woe,
						struct zx279133_woe_band *b,
						bool valid)
{
	struct net_device *ndev = rcu_access_pointer(b->ndev);
	const u8 *mac = ndev ? ndev->dev_addr : NULL;
	u16 tx_que_id = woe->tx_que_base + b->band_id * 2;
	u8 v;

	b->bssid_tid_addr = b->band_id * 8;
	zx279133_woe_se_write_tid(woe->eth, b->bssid_tid_addr, tx_que_id,
				  woe->tx_ring_field, 16,
				  woe->rx_pkt_offset, true, valid);
	zx279133_woe_se_write_bssid(woe->eth, b->band_id, b->ppu_port,
				    b->vdev_id, woe->bssid_qid,
				    b->bssid_tid_addr, b->bank_id, b->lmac_id,
				    b->pdev_id ? b->pdev_id : 1, mac, valid);
	zx279133_woe_se_write_bssid_ext(woe->eth, b->ppu_port, b->ast_idx,
					b->ast_hash, valid);
	for (v = 0; v < 16; v++)
		zx279133_woe_se_write_ssid(woe->eth, b->band_id, v, b->ppu_port,
					   woe->np1_trap, valid);
}

static void zx279133_woe_sta_clear_locked(struct zx279133_woe *woe,
					  struct zx279133_woe_sta *s)
{
	if (!s->used)
		return;
	if (s->z6e_valid) {
		zx279133_offload_zcam_hash_del(woe->eth, s->z6e_blk,
					       s->z6e_cell, s->z6e_addr, 8);
		s->z6e_valid = false;
	}
	if (s->z6b_valid) {
		zx279133_offload_zcam_hash_del(woe->eth, s->z6b_blk,
					       s->z6b_cell, s->z6b_addr, 4);
		s->z6b_valid = false;
	}
	/* Wait for in-flight PPU microthreads that already fetched tid_addr to drain. */
	usleep_range(100, 200);
	zx279133_woe_se_write_tid(woe->eth, s->tid_addr, 0, 0, 0, 0, false, false);
	if (s->tid_addr >= 16 && (s->tid_addr / 8) < ZX279133_WOE_TID_SLOTS)
		clear_bit(s->tid_addr / 8, woe->tid_slot_used);
	s->used = false;
}

static void zx279133_woe_reprogram_all_tids_locked(struct zx279133_woe *woe)
{
	int i;

	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		struct zx279133_woe_band *b = &woe->bands[i];

		if (b->attached && b->active_mode >= ZX279133_WOE_MODE_TX_ONLY)
			zx279133_woe_se_program_band_locked(woe, b, true);
	}
	for (i = 0; i < ZX279133_WOE_MAX_STAS; i++) {
		struct zx279133_woe_sta *s = &woe->stas[i];

		if (s->used) {
			u16 tx_que_id = woe->tx_que_base + s->band_id * 2;

			zx279133_woe_se_write_tid(woe->eth, s->tid_addr,
						  tx_que_id, woe->tx_ring_field,
						  16, woe->rx_pkt_offset,
						  woe->sta_ba_flag, true);
		}
	}
}

static void zx279133_woe_hw_quiesce(struct zx279133_eth *eth)
{
	zx279133_idm_set_masked(eth, ZX279133_IDM_RLS_IRQ_MASK, true);
	woe_wr32(eth, ZX279133_WOE_REG_RX_RING_EN, 0);
	woe_wr32(eth, ZX279133_WOE_REG_CTRL, 0);
	woe_wr32(eth, ZX279133_WOE_REG_TXQM_DMAD_RING_EN, 0);
	woe_wr32(eth, ZX279133_WOE_REG_TX_DMAD_CFG, 0);
	woe_wr32(eth, ZX279133_WOE_REG_RX_PCIE_RDP_UPD_EN, 0);
	woe_wr32(eth, ZX279133_WOE_REG_RX_RING_WRP_MODE, 0);
	woe_wr32(eth, ZX279133_WOE_REG_RX_WRP_TIMER, 0);
	woe_wr32(eth, ZX279133_IDM_REG_WOE_SPECIAL_CFG, 0);
}

static void zx279133_woe_update_enable_regs(struct zx279133_woe *woe)
{
	struct zx279133_eth *eth = woe->eth;
	u32 rx_mask = 0;
	u32 ctrl = 0;
	int i;

	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		struct zx279133_woe_band *b = &woe->bands[i];

		if (!b->attached || b->active_mode <= ZX279133_WOE_MODE_PROBE)
			continue;
		ctrl |= ZX279133_WOE_CTRL_TX_EN | ZX279133_WOE_CTRL_EN;
		if (b->active_mode >= ZX279133_WOE_MODE_FULL) {
			ctrl |= ZX279133_WOE_CTRL_RX_EN;
			rx_mask |= BIT(b->ring_id);
		}
	}

	if (!ctrl) {
		zx279133_woe_rls_disable_locked(woe);
		zx279133_woe_hw_quiesce(eth);
		woe->hw_initialized = false;
	} else {
		woe_wr32(eth, ZX279133_WOE_REG_RX_RING_EN, rx_mask);
		woe_wr32(eth, ZX279133_WOE_REG_CTRL, ctrl);
	}
}

static void zx279133_woe_free_band_mem(struct zx279133_eth *eth,
				       struct zx279133_woe_band *b)
{
	if (b->bp_ring_vaddr) {
		if (!b->bp_ring_from_idm)
			dma_free_coherent(eth->dev,
					  b->bp_ring_entries * sizeof(__be32),
					  b->bp_ring_vaddr, b->bp_ring_paddr);
		b->bp_ring_vaddr = NULL;
		b->bp_ring_from_idm = false;
	}
	if (b->tx_pool_vaddr) {
		dma_free_coherent(eth->dev, b->tx_pool_size,
				  b->tx_pool_vaddr, b->tx_pool_paddr);
		b->tx_pool_vaddr = NULL;
	}
}

int zx279133_woe_attach_band(const struct zx279133_woe_wifi_info *info,
			     struct zx279133_woe_band_handle *out)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	struct zx279133_eth *eth;
	struct zx279133_woe_band *b;
	u8 mode = zx279133_woe_get_mode();
	u32 buf_cnt, ring_id, i;
	int ret = 0;

	if (!woe || mode == ZX279133_WOE_MODE_OFF)
		return -EOPNOTSUPP;
	if (!info || !out || info->band_id >= ZX279133_WOE_MAX_BANDS)
		return -EINVAL;
	if (!info->tcl_ring_paddr || !info->reo_ring_paddr ||
	    !info->tcl_hp_mmio_phys || !info->reo_tp_mmio_phys)
		return -EINVAL;
	if (upper_32_bits(info->tcl_ring_paddr) ||
	    upper_32_bits(info->reo_ring_paddr))
		return -ERANGE;

	buf_cnt = roundup_pow_of_two(clamp_t(u32, woe_tx_bufs, 1024, 16384));
	eth = woe->eth;

	mutex_lock(&woe->lock);
	b = &woe->bands[info->band_id];
	if (b->attached) {
		ret = -EBUSY;
		goto unlock;
	}

	ring_id = info->band_id == 0 ? ZX279133_WOE_BAND0_RING :
				       ZX279133_WOE_BAND1_RING;

	b->band_id = info->band_id;
	b->ring_id = ring_id;
	b->active_mode = mode;
	b->ppu_port = ZX279133_WOE_PPU_PORT_BASE + info->band_id;
	b->pdev_id = 1;
	b->wifi = *info;
	if (info->rbm_id)
		woe->tx_ring_field = info->rbm_id & 0xfU;
	b->tx_buf_count = buf_cnt;
	b->tx_pool_size = buf_cnt * ZX279133_WOE_TX_BUF_SIZE;
	b->bp_ring_entries = buf_cnt;
	spin_lock_init(&b->bp_lock);

	b->tx_pool_vaddr = dma_alloc_coherent(eth->dev, b->tx_pool_size,
					      &b->tx_pool_paddr, GFP_KERNEL);
	if (!b->tx_pool_vaddr) {
		ret = -ENOMEM;
		goto unlock;
	}
	if (upper_32_bits(b->tx_pool_paddr + b->tx_pool_size - 1)) {
		dev_err(eth->dev, "woe band%u TX pool exceeds 32-bit DMA\n",
			b->band_id);
		ret = -ERANGE;
		goto err_free;
	}
	/* eth->dev lacks dma-coherent in DTS while IDM CCI snoops A53 L1/L2,
	 * and arm64 arch_dma_prep_coherent() only runs dcache_clean_poc().
	 * Invalidate any stale linear-map cache lines in tx_pool so CCI snoops
	 * never hit old CMA userspace pages.
	 */
	dma_sync_single_for_cpu(eth->dev, b->tx_pool_paddr,
				b->tx_pool_size, DMA_FROM_DEVICE);

	{
		size_t bp_bytes = b->bp_ring_entries * sizeof(__be32);
		size_t idm_off = ZX279133_WOE_IDM_BP_RING_OFFSET +
				 b->band_id * ZX279133_WOE_IDM_BP_RING_STRIDE;

		if (eth->idm_mem &&
		    bp_bytes <= ZX279133_WOE_IDM_BP_RING_STRIDE &&
		    idm_off + bp_bytes <= eth->idm_size) {
			b->bp_ring_vaddr = (__force __be32 *)((u8 __iomem *)eth->idm_mem + idm_off);
			b->bp_ring_paddr = eth->idm_base + idm_off;
			b->bp_ring_from_idm = true;
		} else {
			b->bp_ring_vaddr = dma_alloc_coherent(eth->dev, bp_bytes,
							      &b->bp_ring_paddr, GFP_KERNEL);
			b->bp_ring_from_idm = false;
			if (!b->bp_ring_vaddr) {
				ret = -ENOMEM;
				goto err_free;
			}
			dma_sync_single_for_cpu(eth->dev, b->bp_ring_paddr,
						bp_bytes, DMA_FROM_DEVICE);
		}
	}
	{
		u32 init_cnt = clamp_t(u32, woe_tx_budget, 256, b->tx_buf_count);

		for (i = 0; i < b->bp_ring_entries; i++) {
			if (i < init_cnt) {
				u32 paddr = (u32)(b->tx_pool_paddr +
						  i * ZX279133_WOE_TX_BUF_SIZE);
				b->bp_ring_vaddr[i] = cpu_to_be32(paddr);
			} else {
				b->bp_ring_vaddr[i] = 0;
			}
		}
		wmb();
		b->bp_wr_ptr = init_cnt - 1;
	}

	/* Only program WOE/IDM MMIO registers when mode >= TX_ONLY (2) */
	if (mode >= ZX279133_WOE_MODE_TX_ONLY) {
		/* Stock np.ko idm_woe_set_band_bp_ring_depth(): (entries >> 12) - 1 (NOT bytes!) */
		u32 bp_depth_4k = (b->bp_ring_entries >> 12) - 1;

		zx279133_woe_hw_init_qcn9224(woe);

		if (woe_rd32(eth, ZX279133_IDM_REG_WOE_BP_RD_PTR(b->band_id)) != 0 ||
		    woe_rd32(eth, ZX279133_IDM_REG_WOE_BP_WR_PTR(b->band_id)) != 0) {
			u32 rst_bits = (0x9U << b->band_id) << 25;
			int poll;

			woe_rmw32(eth, ZX279133_IDM_REG_WOE_BP_SER,
				  BIT(b->band_id), BIT(b->band_id));
			woe_rmw32(eth, ZX279133_CRM_REG_IDM_RST, rst_bits, 0);
			for (poll = 0; poll < 100; poll++) {
				if ((woe_rd32(eth, ZX279133_IDM_REG_WOE_BP_FIFO_LEFT(b->band_id)) & 0x1ffU) == 0)
					break;
				udelay(10);
			}
			woe_rmw32(eth, ZX279133_CRM_REG_IDM_RST, rst_bits, rst_bits);
			woe_wr32(eth, ZX279133_IDM_REG_WOE_BP_RPTR_CFG(b->band_id), BIT(16));
			woe_wr32(eth, ZX279133_IDM_REG_WOE_BP_RPTR_CFG(b->band_id), 0);
			woe_wr32(eth, ZX279133_IDM_REG_WOE_BP_BASE(b->band_id),
				 lower_32_bits(b->bp_ring_paddr));
			woe_rmw32(eth, ZX279133_IDM_REG_WOE_BP_DEPTH(b->band_id),
				  0x7ffU << 21, (bp_depth_4k & 0x7ffU) << 21);
			woe_wr32(eth, ZX279133_IDM_REG_WOE_BP_WR_PTR(b->band_id),
				 b->bp_wr_ptr);
			woe_rmw32(eth, ZX279133_IDM_REG_WOE_BP_SER, BIT(b->band_id), 0);
		} else {
			woe_wr32(eth, ZX279133_IDM_REG_WOE_BP_BASE(b->band_id),
				 lower_32_bits(b->bp_ring_paddr));
			woe_rmw32(eth, ZX279133_IDM_REG_WOE_BP_DEPTH(b->band_id),
				  0x7ffU << 21, (bp_depth_4k & 0x7ffU) << 21);
			woe_wr32(eth, ZX279133_IDM_REG_WOE_BP_WR_PTR(b->band_id),
				 b->bp_wr_ptr);
		}

		woe_rmw32(eth, ZX279133_NPPT_REG_GLB_TX_RING_MAP,
			  0x3U << (ring_id * 4), (b->band_id & 0x3U) << (ring_id * 4));
		woe_rmw32(eth, ZX279133_WOE_REG_TXBM_BAND_SEL,
			  0x3U << (ring_id * 2), (b->band_id & 0x3U) << (ring_id * 2));

		woe_wr32(eth, ZX279133_WOE_REG_TX_RING_BASE(ring_id),
			 lower_32_bits(info->tcl_ring_paddr));
		woe_wr32(eth, ZX279133_WOE_REG_TX_RING_DEPTH(ring_id),
			 info->tcl_ring_entries);
		woe_wr32(eth, ZX279133_WOE_REG_TX_RING_RD_PTR(ring_id), 0);
		woe_wr32(eth, ZX279133_WOE_REG_TRIG_WR_ADDR(ring_id),
			 lower_32_bits(info->tcl_hp_mmio_phys));
		woe_wr32(eth, ZX279133_WOE_REG_TX_TRIG_PKTCNT(ring_id), 0x40);
		woe_wr32(eth, ZX279133_WOE_REG_TX_TRIG_TIMER(ring_id), 0x14);
		woe_rmw32(eth, ZX279133_WOE_REG_TX_RX_TIMEOUT_CFG,
			  ZX279133_WOE_TX_TRIG_TIMEOUT_EN(ring_id),
			  ZX279133_WOE_TX_TRIG_TIMEOUT_EN(ring_id));
		/* Stock woe_global_cfg.dat: tx_ring_rd_updater=3 (WLAN_HW pushes TP to 0x2044b4) */
		woe_rmw32(eth, ZX279133_WOE_REG_TX_DMAD_CFG,
			  BIT(ring_id), 0);
		woe_rmw32(eth, ZX279133_WOE_REG_TXQM_DMAD_RING_EN,
			  BIT(ring_id), BIT(ring_id));

		if (mode >= ZX279133_WOE_MODE_FULL) {
			woe_rmw32(eth, ZX279133_SPA_REG_WOE_RING2BAND,
				  0x3U << (ring_id * 2),
				  (b->band_id & 0x3U) << (ring_id * 2));
			woe_wr32(eth, ZX279133_WOE_REG_RX_RING_BASE(ring_id),
				 lower_32_bits(info->reo_ring_paddr));
			woe_wr32(eth, ZX279133_WOE_REG_RX_RING_DEPTH(ring_id),
				 info->reo_ring_entries);
			woe_wr32(eth, ZX279133_WOE_REG_RX_RING_WR_PTR(ring_id), 0);
			woe_wr32(eth, ZX279133_WOE_REG_RX_RING_PCIE_BASE(ring_id),
				 lower_32_bits(info->reo_tp_mmio_phys));
			woe_wr32(eth, ZX279133_WOE_REG_RX_RD_PTR_ADDR(ring_id),
				 lower_32_bits(info->reo_tp_mmio_phys));
			woe_wr32(eth, ZX279133_WOE_REG_RX_TRIG_PKTCNT(ring_id), 128);
			woe_wr32(eth, ZX279133_WOE_REG_RX_TRIG_TIMER(ring_id), 0x30d40);
			woe_rmw32(eth, ZX279133_WOE_REG_RX_PCIE_RDP_UPD_EN,
				  BIT(ring_id), BIT(ring_id));
			/* Stock np.ko chip_id=6 (QCN9224/QCN9274): wrp_mode=0 (not 1!) */
			woe_rmw32(eth, ZX279133_WOE_REG_RX_RING_WRP_MODE,
				  BIT(ring_id), 0);
			woe_rmw32(eth, ZX279133_WOE_REG_TX_RX_TIMEOUT_CFG,
				  ZX279133_WOE_RX_RDP_TIMEOUT_EN(ring_id),
				  ZX279133_WOE_RX_RDP_TIMEOUT_EN(ring_id));
			zx279133_woe_se_program_band_locked(woe, b, true);
		}
	}

	WRITE_ONCE(b->attached, true);
	if (mode >= ZX279133_WOE_MODE_TX_ONLY)
		zx279133_woe_update_enable_regs(woe);

	out->band_id = b->band_id;
	out->ring_id = b->ring_id;
	out->mode = mode;
	out->active = true;
	out->tx_hw_enabled = (mode >= ZX279133_WOE_MODE_TX_ONLY);
	out->rx_hw_enabled = (mode >= ZX279133_WOE_MODE_FULL);
	out->ppu_port = b->ppu_port;
	out->tx_pool_paddr = b->tx_pool_paddr;
	out->tx_pool_size = b->tx_pool_size;
	out->tx_buf_count = b->tx_buf_count;
	out->tx_rd_ptr_phys = ZX279133_NPPT_PHYS_BASE +
			      ZX279133_WOE_REG_TX_RING_RD_PTR(ring_id);
	out->rx_wr_ptr_phys = ZX279133_NPPT_PHYS_BASE +
			      ZX279133_WOE_REG_RX_RING_WR_PTR(ring_id);

	dev_info(eth->dev,
		 "woe band%u attached (mode=%u): ring=%u ppu=0x%02x tx_pool=%pad+%uK tx_budget=%u bp=%pad tcl=%pad(%u) tcl_hp=%pa reo=%pad(%u) reo_tp=%pa\n",
		 b->band_id, mode, ring_id, b->ppu_port,
		 &b->tx_pool_paddr, b->tx_pool_size >> 10, b->bp_wr_ptr + 1,
		 &b->bp_ring_paddr,
		 &info->tcl_ring_paddr, info->tcl_ring_entries,
		 &info->tcl_hp_mmio_phys,
		 &info->reo_ring_paddr, info->reo_ring_entries,
		 &info->reo_tp_mmio_phys);
	zx279133_woe_dump_regs_locked(woe, "attach");
	mutex_unlock(&woe->lock);
	return 0;

err_free:
	zx279133_woe_free_band_mem(eth, b);
unlock:
	mutex_unlock(&woe->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(zx279133_woe_attach_band);

void zx279133_woe_detach_band(struct zx279133_woe_band_handle *handle)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	struct zx279133_woe_band *b;
	u16 ppu_port = 0;
	bool need_flush = false;

	if (!woe || !handle || !handle->active ||
	    handle->band_id >= ZX279133_WOE_MAX_BANDS)
		return;

	mutex_lock(&woe->lock);
	b = &woe->bands[handle->band_id];
	if (b->attached) {
		/* Block new flow offload binds for this band immediately. */
		RCU_INIT_POINTER(b->ndev, NULL);
		b->netdev_name[0] = '\0';
		ppu_port = b->ppu_port;
		need_flush = true;
	}
	mutex_unlock(&woe->lock);

	if (need_flush && ppu_port) {
		unsigned int flushed = zx279133_offload_flush_ppu(woe->eth, ppu_port);

		if (flushed)
			dev_info(woe->eth->dev,
				 "woe band%u detach flushed %u hardware flows (ppu=0x%02x)\n",
				 handle->band_id, flushed, ppu_port);
	}

	mutex_lock(&woe->lock);
	b = &woe->bands[handle->band_id];
	if (b->attached) {
		u8 ring_id = b->ring_id;
		int k;

		for (k = 0; k < ZX279133_WOE_MAX_STAS; k++) {
			if (woe->stas[k].used && woe->stas[k].band_id == b->band_id)
				zx279133_woe_sta_clear_locked(woe, &woe->stas[k]);
		}
		if (woe->hw_initialized) {
			woe_rmw32(woe->eth, ZX279133_WOE_REG_TXQM_DMAD_RING_EN,
				  BIT(ring_id), 0);
			woe_rmw32(woe->eth, ZX279133_WOE_REG_RX_RING_EN,
				  BIT(ring_id), 0);
			woe_rmw32(woe->eth, ZX279133_WOE_REG_RX_PCIE_RDP_UPD_EN,
				  BIT(ring_id), 0);
			woe_rmw32(woe->eth, ZX279133_WOE_REG_TX_RX_TIMEOUT_CFG,
				  ZX279133_WOE_TX_TRIG_TIMEOUT_EN(ring_id) |
				  ZX279133_WOE_RX_RDP_TIMEOUT_EN(ring_id), 0);
			zx279133_woe_se_program_band_locked(woe, b, false);
		}
		WRITE_ONCE(b->attached, false);
		b->active_mode = ZX279133_WOE_MODE_OFF;
		RCU_INIT_POINTER(b->ndev, NULL);
		WRITE_ONCE(b->rx_np1_cb, NULL);
		WRITE_ONCE(b->rx_np1_ctx, NULL);
		WRITE_ONCE(b->rx_rls_cb, NULL);
		WRITE_ONCE(b->rx_rls_ctx, NULL);
		if (woe->hw_initialized)
			zx279133_woe_update_enable_regs(woe);
		if (system_state == SYSTEM_RUNNING) {
			msleep(5);
			synchronize_rcu();
			if (woe->rls_irq_enabled)
				napi_synchronize(&woe->rls_napi);
			zx279133_woe_free_band_mem(woe->eth, b);
		}
	}
	handle->active = false;
	handle->tx_hw_enabled = false;
	handle->rx_hw_enabled = false;
	mutex_unlock(&woe->lock);
}
EXPORT_SYMBOL_GPL(zx279133_woe_detach_band);

int zx279133_woe_tx_reclaim_buf(struct zx279133_woe_band_handle *handle,
				dma_addr_t paddr)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	struct zx279133_woe_band *b;
	unsigned long flags;
	u32 next_wr;

	if (unlikely(!woe || !handle || !handle->active ||
		     !handle->tx_hw_enabled ||
		     handle->band_id >= ZX279133_WOE_MAX_BANDS))
		return -EINVAL;

	b = &woe->bands[handle->band_id];
	if (unlikely(paddr < b->tx_pool_paddr ||
		     paddr >= b->tx_pool_paddr + b->tx_pool_size)) {
		atomic64_inc(&b->tx_reclaim_oob);
		return -ERANGE;
	}

	spin_lock_irqsave(&b->bp_lock, flags);
	next_wr = (b->bp_wr_ptr + 1) & (b->bp_ring_entries - 1);
	b->bp_ring_vaddr[next_wr] = cpu_to_be32((u32)paddr);
	wmb();
	b->bp_wr_ptr = next_wr;
	woe_wr32(woe->eth, ZX279133_IDM_REG_WOE_BP_WR_PTR(b->band_id), next_wr);
	spin_unlock_irqrestore(&b->bp_lock, flags);

	atomic64_inc(&b->tx_reclaim_ok);
	return 0;
}
EXPORT_SYMBOL_GPL(zx279133_woe_tx_reclaim_buf);

int zx279133_woe_tx_reclaim_batch(struct zx279133_woe_band_handle *handle,
				  const u32 *paddrs, u32 count)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	struct zx279133_woe_band *b;
	unsigned long flags;
	u32 i, wr, mask, ok = 0, oob = 0;
	u32 pool_start, pool_end;

	if (unlikely(!woe || !handle || !handle->active ||
		     !handle->tx_hw_enabled || !paddrs || !count ||
		     handle->band_id >= ZX279133_WOE_MAX_BANDS))
		return -EINVAL;

	b = &woe->bands[handle->band_id];
	pool_start = lower_32_bits(b->tx_pool_paddr);
	pool_end = pool_start + b->tx_pool_size;
	mask = b->bp_ring_entries - 1;

	spin_lock_irqsave(&b->bp_lock, flags);
	wr = b->bp_wr_ptr;
	for (i = 0; i < count; i++) {
		u32 p = paddrs[i];

		if (unlikely(p < pool_start || p >= pool_end)) {
			oob++;
			continue;
		}
		wr = (wr + 1) & mask;
		b->bp_ring_vaddr[wr] = cpu_to_be32(p);
		ok++;
	}
	if (likely(ok)) {
		wmb();
		b->bp_wr_ptr = wr;
		woe_wr32(woe->eth, ZX279133_IDM_REG_WOE_BP_WR_PTR(b->band_id), wr);
	}
	spin_unlock_irqrestore(&b->bp_lock, flags);

	if (likely(ok))
		atomic64_add(ok, &b->tx_reclaim_ok);
	if (unlikely(oob))
		atomic64_add(oob, &b->tx_reclaim_oob);
	return ok;
}
EXPORT_SYMBOL_GPL(zx279133_woe_tx_reclaim_batch);

u32 zx279133_woe_get_rx_rd_ptr(const struct zx279133_woe_band_handle *handle)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);

	if (unlikely(!woe || !handle || !handle->active || !handle->rx_hw_enabled))
		return 0;
	return woe_rd32(woe->eth, ZX279133_WOE_REG_RX_RING_RD_PTR(handle->ring_id));
}
EXPORT_SYMBOL_GPL(zx279133_woe_get_rx_rd_ptr);

void zx279133_woe_get_tx_debug(const struct zx279133_woe_band_handle *handle,
			       u32 *hw_tx_wr, u32 *hw_tx_rd,
			       u32 *hw_bp_wr, u32 *hw_bp_rd,
			       u64 *reclaim_ok)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	struct zx279133_woe_band *b;

	if (unlikely(!woe || !handle || !handle->active ||
		     handle->band_id >= ZX279133_WOE_MAX_BANDS)) {
		if (hw_tx_wr)
			*hw_tx_wr = 0;
		if (hw_tx_rd)
			*hw_tx_rd = 0;
		if (hw_bp_wr)
			*hw_bp_wr = 0;
		if (hw_bp_rd)
			*hw_bp_rd = 0;
		if (reclaim_ok)
			*reclaim_ok = 0;
		return;
	}
	b = &woe->bands[handle->band_id];
	if (hw_tx_wr)
		*hw_tx_wr = woe_rd32(woe->eth, ZX279133_WOE_REG_TX_RING_WR_PTR(handle->ring_id));
	if (hw_tx_rd)
		*hw_tx_rd = woe_rd32(woe->eth, ZX279133_WOE_REG_TX_RING_RD_PTR(handle->ring_id));
	if (hw_bp_wr)
		*hw_bp_wr = woe_rd32(woe->eth, ZX279133_IDM_REG_WOE_BP_WR_PTR(handle->band_id));
	if (hw_bp_rd)
		*hw_bp_rd = woe_rd32(woe->eth, ZX279133_IDM_REG_WOE_BP_RD_PTR(handle->band_id));
	if (reclaim_ok)
		*reclaim_ok = (u64)atomic64_read(&b->tx_reclaim_ok);
}
EXPORT_SYMBOL_GPL(zx279133_woe_get_tx_debug);

bool zx279133_woe_np1_pipe_idle(const struct zx279133_woe_band_handle *handle)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	u32 in_cnt, out_cnt, q;

	if (unlikely(!woe || !handle || !handle->active || !handle->rx_hw_enabled))
		return true;
	in_cnt = woe_rd32(woe->eth, ZX279133_WOE_REG_RXQM_RING_ENTER(handle->ring_id)) & 0xffff;
	out_cnt = woe_rd32(woe->eth, ZX279133_WOE_REG_RXQM_RING_EXIT(handle->ring_id)) & 0xffff;
	if (in_cnt != out_cnt)
		return false;
	for (q = 0; q < 4; q++) {
		if (woe_rd32(woe->eth, ZX279133_IDM_REG_Q16_CNT + q * 4))
			return false;
	}
	return true;
}
EXPORT_SYMBOL_GPL(zx279133_woe_np1_pipe_idle);

void zx279133_woe_note_rx_reclaim(struct zx279133_woe_band_handle *handle,
				  u32 count)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);

	if (unlikely(!woe || !handle || !count ||
		     handle->band_id >= ZX279133_WOE_MAX_BANDS))
		return;
	atomic64_add(count, &woe->bands[handle->band_id].rx_offload_reclaim);
}
EXPORT_SYMBOL_GPL(zx279133_woe_note_rx_reclaim);

int zx279133_woe_register_rx_np1_cb(u8 band_id, zx279133_woe_rx_np1_cb_t cb,
				    void *ctx)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	struct zx279133_woe_band *b;

	int ret = 0;

	if (!woe || band_id >= ZX279133_WOE_MAX_BANDS)
		return -EINVAL;

	mutex_lock(&woe->lock);
	b = &woe->bands[band_id];
	if (cb) {
		WRITE_ONCE(b->rx_np1_ctx, ctx);
		smp_wmb();
		WRITE_ONCE(b->rx_np1_cb, cb);
	} else {
		WRITE_ONCE(b->rx_np1_cb, NULL);
		WRITE_ONCE(b->rx_np1_ctx, NULL);
		if (system_state == SYSTEM_RUNNING)
			synchronize_rcu();
	}
	mutex_unlock(&woe->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(zx279133_woe_register_rx_np1_cb);

int zx279133_woe_register_rx_rls_cb(u8 band_id, zx279133_woe_rx_rls_cb_t cb,
				    void *ctx)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	struct zx279133_woe_band *b;

	if (!woe || band_id >= ZX279133_WOE_MAX_BANDS)
		return -EINVAL;

	mutex_lock(&woe->lock);
	b = &woe->bands[band_id];
	if (cb) {
		unsigned long flags;
		u32 band_mask = (band_id == 0) ? BIT(24) : (BIT(25) | BIT(26));
		bool kick = false;

		WRITE_ONCE(b->rx_rls_ctx, ctx);
		smp_wmb();
		WRITE_ONCE(b->rx_rls_cb, cb);
		spin_lock_irqsave(&woe->eth->irq_lock, flags);
		if (woe->rls_deferred_mask & band_mask) {
			woe->rls_deferred_mask &= ~band_mask;
			if (READ_ONCE(woe->rls_irq_enabled))
				kick = true;
		}
		spin_unlock_irqrestore(&woe->eth->irq_lock, flags);
		if (kick) {
			local_bh_disable();
			napi_schedule(&woe->rls_napi);
			local_bh_enable();
		}
	} else {
		WRITE_ONCE(b->rx_rls_cb, NULL);
		WRITE_ONCE(b->rx_rls_ctx, NULL);
		if (system_state == SYSTEM_RUNNING) {
			synchronize_rcu();
			if (woe->rls_irq_enabled)
				napi_synchronize(&woe->rls_napi);
		}
	}
	mutex_unlock(&woe->lock);
	return 0;
}
EXPORT_SYMBOL_GPL(zx279133_woe_register_rx_rls_cb);

bool zx279133_woe_rx_handle_np1(struct zx279133_eth *eth, unsigned int queue,
				u32 word1, const __le32 metadata[4],
				const void *data, u16 len,
				struct napi_struct *napi)
{
	struct zx279133_woe *woe = eth ? eth->woe : NULL;
	u16 src_ppu = (word1 >> 16) & 0x3f;
	u8 ring_id, band_id;
	struct zx279133_woe_band *b;
	zx279133_woe_rx_np1_cb_t cb;
	void *ctx;
	__le32 reo_desc[8];
	const __be32 *src = data;
	int i, ret;

	if (unlikely(!woe || src_ppu < 0x31 || src_ppu > 0x36))
		return false;

	if ((le32_to_cpu(metadata[0]) & 0xff) != 0x62 || len != 32)
		return false;

	ring_id = src_ppu - 0x31;
	band_id = ring_id >> 1;
	if (unlikely(band_id >= ZX279133_WOE_MAX_BANDS)) {
		atomic64_inc(&woe->rx_drop_dbg);
		return true;
	}

	if (READ_ONCE(woe->rxd_swap)) {
		memcpy(reo_desc, data, sizeof(reo_desc));
	} else {
		for (i = 0; i < 8; i++)
			reo_desc[i] = cpu_to_le32(be32_to_cpu(src[i]));
	}

	if (atomic_inc_return(&woe->rx_trap_log_cnt) <= 16) {
		dev_info(eth->dev,
			 "WOE[rx_np1] band%u ppu=0x%02x q=%u meta=%08x/%08x/%08x/%08x len=%u w=%08x/%08x/%08x/%08x/%08x/%08x/%08x/%08x\n",
			 band_id, src_ppu, queue,
			 le32_to_cpu(metadata[0]), le32_to_cpu(metadata[1]),
			 le32_to_cpu(metadata[2]), le32_to_cpu(metadata[3]), len,
			 le32_to_cpu(reo_desc[0]), le32_to_cpu(reo_desc[1]),
			 le32_to_cpu(reo_desc[2]), le32_to_cpu(reo_desc[3]),
			 le32_to_cpu(reo_desc[4]), le32_to_cpu(reo_desc[5]),
			 le32_to_cpu(reo_desc[6]), le32_to_cpu(reo_desc[7]));
	}

	b = &woe->bands[band_id];
	rcu_read_lock();
	cb = READ_ONCE(b->rx_np1_cb);
	smp_rmb();
	ctx = READ_ONCE(b->rx_np1_ctx);
	if (likely(cb && ctx && b->attached)) {
		ret = cb(ctx, reo_desc, napi);
		if (!ret)
			atomic64_inc(&b->rx_np1_ok);
		else
			atomic64_inc(&b->rx_np1_drop);
	} else {
		atomic64_inc(&b->rx_np1_drop);
	}
	rcu_read_unlock();
	return true;
}

void zx279133_woe_rx_inspect_trap(struct zx279133_eth *eth, unsigned int queue,
				  u32 word1, const __le32 metadata[4], u16 len)
{
	struct zx279133_woe *woe = eth ? eth->woe : NULL;
	u32 m0, m1;

	if (likely(!woe || !woe->hw_initialized))
		return;

	m0 = le32_to_cpu(metadata[0]);
	if (likely((m0 & 0xffU) != 0x64U))
		return;

	m1 = le32_to_cpu(metadata[1]);
	atomic64_inc(&woe->tx_trap_cnt);
	WRITE_ONCE(woe->last_tx_trap_m0, m0);
	WRITE_ONCE(woe->last_tx_trap_m1, m1);
	WRITE_ONCE(woe->last_tx_trap_w1, word1);
	if (atomic_inc_return(&woe->tx_trap_log_cnt) <= 16) {
		dev_info(eth->dev,
			 "WOE[np2_tx_trap] src_ppu=0x%02x q=%u detail=0x%02x len=%u w1=0x%08x meta=%08x/%08x/%08x/%08x\n",
			 (word1 >> 16) & 0x3fU, queue, (m0 >> 8) & 0xffU, len,
			 word1, m0, m1, le32_to_cpu(metadata[2]),
			 le32_to_cpu(metadata[3]));
	}
}

bool zx279133_woe_rx_handle_np2_tx(struct zx279133_eth *eth, unsigned int queue,
				   u32 word1, const __le32 metadata[4],
				   struct sk_buff *skb)
{
	struct zx279133_woe *woe = eth ? eth->woe : NULL;
	struct net_device *ndev = NULL;
	u32 m0;
	u16 dst_ppu;
	int i;

	if (likely(!woe || !woe->hw_initialized))
		return false;

	m0 = le32_to_cpu(metadata[0]);
	if (likely((m0 & 0xffU) != 0x64U))
		return false;

	dst_ppu = (m0 >> 16) & 0x3fU;
	if (dst_ppu < ZX279133_WOE_PPU_PORT_BASE)
		return false;

	rcu_read_lock();
	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		struct zx279133_woe_band *b = &woe->bands[i];

		if (b->attached && b->ppu_port == dst_ppu) {
			ndev = rcu_dereference(b->ndev);
			if (ndev && netif_running(ndev)) {
				skb->dev = ndev;
				skb_reset_mac_header(skb);
				skb->protocol = ((const struct ethhdr *)skb->data)->h_proto;
				dev_queue_xmit(skb);
				atomic64_inc(&woe->tx_trap_fwd);
				rcu_read_unlock();
				return true;
			}
			break;
		}
	}
	rcu_read_unlock();
	return false;
}

struct net_device *zx279133_woe_rx_ndev_get(struct zx279133_eth *eth,
					    u16 src_ppu, unsigned int queue,
					    u32 word1, const __le32 metadata[4],
					    struct sk_buff *skb)
{
	struct zx279133_woe *woe = eth ? eth->woe : NULL;
	struct net_device *result = NULL;
	int i;

	if (!woe || src_ppu < ZX279133_WOE_PPU_PORT_BASE)
		return NULL;

	rcu_read_lock();
	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		struct zx279133_woe_band *b = &woe->bands[i];

		if (!b->attached || b->ppu_port != src_ppu)
			continue;
		if (atomic_inc_return(&woe->rx_np2_trap_log_cnt) <= 16) {
			u32 m0 = le32_to_cpu(metadata[0]);
			u32 m1 = le32_to_cpu(metadata[1]);
			u32 m2 = le32_to_cpu(metadata[2]);
			u32 m3 = le32_to_cpu(metadata[3]);

			dev_info(eth->dev,
				 "WOE[rx_trap] band%d ppu=0x%02x q=%u word1=0x%08x meta=%08x/%08x/%08x/%08x len=%u head=%*phN\n",
				 i, src_ppu, queue, word1, m0, m1, m2, m3,
				 skb ? skb->len : 0,
				 skb ? min_t(int, skb_headlen(skb), 20) : 0,
				 skb ? skb->data : NULL);
		}
		result = rcu_dereference(b->ndev);
		if (result && netif_running(result)) {
			dev_hold(result);
			atomic64_inc(&b->rx_trap_ok);
		} else {
			result = NULL;
			atomic64_inc(&b->rx_trap_drop);
		}
		break;
	}
	rcu_read_unlock();
	return result;
}

void zx279133_woe_rx_debug_drop(struct zx279133_eth *eth, u16 src_ppu,
				unsigned int queue, u32 word1,
				const __le32 metadata[4],
				struct sk_buff *skb)
{
	struct zx279133_woe *woe = eth ? eth->woe : NULL;

	if (!woe || zx279133_woe_get_mode() < ZX279133_WOE_MODE_FULL)
		return;
	atomic64_inc(&woe->rx_drop_dbg);
	if (atomic_inc_return(&woe->rx_drop_log_cnt) <= 16) {
		dev_info(eth->dev,
			 "WOE[rx_drop_dbg] ppu=0x%02x q=%u word1=0x%08x meta=%08x/%08x/%08x/%08x len=%u head=%*phN\n",
			 src_ppu, queue, word1,
			 le32_to_cpu(metadata[0]), le32_to_cpu(metadata[1]),
			 le32_to_cpu(metadata[2]), le32_to_cpu(metadata[3]),
			 skb ? skb->len : 0,
			 skb ? min_t(int, skb_headlen(skb), 24) : 0,
			 skb ? skb->data : NULL);
	}
}

/* Match the attached physical radio, never a phy number or an interface name
 * alone. cfg80211 stores this parent before register_netdevice().
 */
static bool zx279133_woe_netdev_matches(struct zx279133_woe_band *b,
				      struct net_device *ndev)
{
	struct wireless_dev *wdev = ndev->ieee80211_ptr;

	return b->attached && dev_net(ndev) == &init_net && wdev &&
	       wdev->iftype == NL80211_IFTYPE_AP && wdev->wiphy &&
	       wiphy_dev(wdev->wiphy) == b->wifi.wifi_dev;
}

static void zx279133_woe_bind_netdev_locked(struct zx279133_woe *woe,
					  struct zx279133_woe_band *b,
					  struct net_device *ndev)
{
	rcu_assign_pointer(b->ndev, ndev);
	strscpy(b->netdev_name, ndev->name, sizeof(b->netdev_name));
	if (b->active_mode >= ZX279133_WOE_MODE_TX_ONLY)
		zx279133_woe_se_program_band_locked(woe, b, true);
	dev_info(woe->eth->dev, "woe band%u bound netdev %s (%pM) -> PPU port 0x%02x (bank=%u vdev=%u)\n",
		 b->band_id, ndev->name, ndev->dev_addr, b->ppu_port,
		 b->bank_id, b->vdev_id);
}

static int zx279133_woe_bind_netdev_internal(u8 band_id,
					     struct net_device *ndev,
					     u16 *out_ppu_port, bool force)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	struct zx279133_woe_band *b;
	struct net_device *cur;
	bool need_flush;
	u16 flush_ppu;

	if (!woe || !ndev || band_id >= ZX279133_WOE_MAX_BANDS)
		return -EINVAL;

	/* Callers either hold wiphy_lock (ath12k sync_vif) or RTNL (woe_ctl).
	 * Never acquire rtnl_lock() here to avoid wiphy_lock <-> rtnl_lock ABBA.
	 */
	mutex_lock(&woe->lock);
	b = &woe->bands[band_id];
	if (ndev->reg_state != NETREG_REGISTERED ||
	    !zx279133_woe_netdev_matches(b, ndev)) {
		mutex_unlock(&woe->lock);
		return -ENODEV;
	}
	cur = rcu_access_pointer(b->ndev);
	if (!force && cur && cur != ndev) {
		mutex_unlock(&woe->lock);
		return -EBUSY;
	}
	if (!force && cur == ndev) {
		if (out_ppu_port)
			*out_ppu_port = b->ppu_port;
		mutex_unlock(&woe->lock);
		return 0;
	}
	need_flush = force && cur && cur != ndev && b->ppu_port;
	flush_ppu = b->ppu_port;
	zx279133_woe_bind_netdev_locked(woe, b, ndev);
	if (out_ppu_port)
		*out_ppu_port = b->ppu_port;
	mutex_unlock(&woe->lock);
	if (need_flush) {
		unsigned int flushed;

		if (system_state == SYSTEM_RUNNING)
			synchronize_rcu();
		flushed = zx279133_offload_flush_ppu(woe->eth, flush_ppu);
		if (flushed)
			dev_info(woe->eth->dev,
				 "woe band%u force-rebind %s flushed %u hardware flows (ppu=0x%02x)\n",
				 band_id, ndev->name, flushed, flush_ppu);
	}
	return 0;
}

int zx279133_woe_bind_netdev(u8 band_id, struct net_device *ndev,
			     u16 *out_ppu_port)
{
	return zx279133_woe_bind_netdev_internal(band_id, ndev, out_ppu_port,
						 false);
}
EXPORT_SYMBOL_GPL(zx279133_woe_bind_netdev);

static void zx279133_woe_unbind_netdev_locked(struct zx279133_woe *woe,
					    struct net_device *ndev,
					    bool remember)
{
	u16 flush_ppu[ZX279133_WOE_MAX_BANDS] = {};
	int flush_cnt = 0;
	bool unbound = false;
	int i;

	mutex_lock(&woe->lock);
	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		struct zx279133_woe_band *b = &woe->bands[i];

		if (rcu_access_pointer(b->ndev) == ndev) {
			RCU_INIT_POINTER(b->ndev, NULL);
			if (!remember)
				b->netdev_name[0] = '\0';
			if (b->ppu_port)
				flush_ppu[flush_cnt++] = b->ppu_port;
			if (b->active_mode >= ZX279133_WOE_MODE_TX_ONLY)
				zx279133_woe_se_program_band_locked(woe, b, false);
			unbound = true;
			dev_info(woe->eth->dev, "woe band%d unbound netdev %s\n",
				 i, ndev->name);
		}
	}
	mutex_unlock(&woe->lock);
	/* Do not nest offload->lock under woe->lock. RTNL keeps a recreated AP
	 * from being rebound until the old PPU rules and RCU readers are gone.
	 */
	if (unbound && system_state == SYSTEM_RUNNING)
		synchronize_rcu();
	for (i = 0; i < flush_cnt; i++) {
		unsigned int flushed = zx279133_offload_flush_ppu(woe->eth,
								  flush_ppu[i]);

		if (flushed)
			dev_info(woe->eth->dev,
				 "woe unbind %s flushed %u hardware flows (ppu=0x%02x)\n",
				 ndev->name, flushed, flush_ppu[i]);
	}
}

void zx279133_woe_unbind_netdev(struct net_device *ndev)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);

	if (!woe || !ndev)
		return;
	rtnl_lock();
	zx279133_woe_unbind_netdev_locked(woe, ndev, false);
	rtnl_unlock();
}
EXPORT_SYMBOL_GPL(zx279133_woe_unbind_netdev);

int zx279133_woe_sync_vif(u8 band_id, u8 vdev_id, u8 bank_id,
			  u16 ast_idx, u8 ast_hash, u8 lmac_id, u8 pdev_id)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	struct zx279133_woe_band *b;

	if (!woe || band_id >= ZX279133_WOE_MAX_BANDS)
		return -EINVAL;

	mutex_lock(&woe->lock);
	b = &woe->bands[band_id];
	b->vdev_id = vdev_id;
	b->bank_id = bank_id;
	b->ast_idx = ast_idx;
	b->ast_hash = ast_hash;
	b->lmac_id = lmac_id;
	b->pdev_id = pdev_id;
	if (b->attached && b->active_mode >= ZX279133_WOE_MODE_TX_ONLY)
		zx279133_woe_se_program_band_locked(woe, b, true);
	dev_info(woe->eth->dev,
		 "woe band%u sync_vif vdev=%u bank=%u ast_idx=%u ast_hash=%u lmac=%u pdev=%u\n",
		 band_id, vdev_id, bank_id, ast_idx, ast_hash, lmac_id, pdev_id);
	mutex_unlock(&woe->lock);
	return 0;
}
EXPORT_SYMBOL_GPL(zx279133_woe_sync_vif);

static int zx279133_woe_sta_sync_z6b_locked(struct zx279133_woe *woe,
					    struct zx279133_woe_sta *s)
{
	u8 key6b[4], rsp6b[8] = {}, e6b[16] = {};
	u32 w6b[4], k6b;
	bool want;
	int i, ret;

	if (!s->used)
		return 0;

	if (s->z6b_valid) {
		zx279133_offload_zcam_hash_del(woe->eth, s->z6b_blk,
					       s->z6b_cell, s->z6b_addr, 4);
		s->z6b_valid = false;
	}

	want = woe->rx_z6b_enable && s->authorized;
	if (!want)
		return 0;

	/*
	 * SE SDT 0x6b (WifiStaidV2Table, ZCAM 128-bit, t=6, footer=0xa6).
	 * Stock dcdp.ko:wlan_offload_add_sta_entry + wltbl.ko:set_staid_v2_table:
	 *   rsp6b[4..5] = tid_addr
	 *   rsp6b[6]    = ppu_port & 0x3f
	 *   rsp6b[7]    = BIT(7) hit | BIT(6) isolation | BIT(5) mode(1=NP1) |
	 *                 BIT(4) a4_conn | BIT(3) mlo (0x00 allows intra-BSS)
	 */
	k6b = (((u32)s->band_id & 0x3U) << 18) |
	      (((u32)s->vdev_id & 0xfU) << 14) |
	      ((u32)s->peer_id & 0x3fffU);
	if (woe->z6b_be)
		put_unaligned_be32(k6b, key6b);
	else
		put_unaligned_le32(k6b, key6b);
	rsp6b[4] = s->tid_addr & 0xffU;
	rsp6b[5] = (s->tid_addr >> 8) & 0xffU;
	rsp6b[6] = s->ppu_port & 0x3fU;
	rsp6b[7] = woe->sta_rsp6b_flags;
	memcpy(&e6b[3], rsp6b, sizeof(rsp6b));
	memcpy(&e6b[11], key6b, sizeof(key6b));
	e6b[15] = 0xa6;
	for (i = 0; i < 4; i++)
		w6b[i] = get_unaligned_le32(&e6b[4 * i]);

	ret = zx279133_offload_zcam_hash_add(woe->eth, 0x06, key6b, 4,
					     w6b, 4, &s->z6b_blk,
					     &s->z6b_cell, &s->z6b_addr);
	if (ret)
		return ret;
	s->z6b_valid = true;
	dev_info(woe->eth->dev,
		 "woe band%u sync_z6b %pM peer_id=%u vdev=%u ppu=0x%02x tid=%u rsp7=0x%02x -> (%u,%u,%u)\n",
		 s->band_id, s->mac, s->peer_id, s->vdev_id, s->ppu_port,
		 s->tid_addr, rsp6b[7], s->z6b_blk, s->z6b_cell, s->z6b_addr);
	return 0;
}

static void zx279133_woe_reprogram_all_z6b_locked(struct zx279133_woe *woe)
{
	int i;

	for (i = 0; i < ZX279133_WOE_MAX_STAS; i++) {
		if (woe->stas[i].used)
			zx279133_woe_sta_sync_z6b_locked(woe, &woe->stas[i]);
	}
}

static int zx279133_woe_add_sta_locked(struct zx279133_woe *woe, u8 band_id,
				       u8 vdev_id, const u8 *mac, u16 peer_id)
{
	struct zx279133_woe_band *b = &woe->bands[band_id];
	struct zx279133_woe_sta *s = NULL;
	unsigned long slot;
	u16 tid_addr, tx_que_id;
	u8 key6e[6], rsp6e[16] = {}, e6e[32] = {};
	u32 w6e[8], w3;
	int i, ret;

	if (!b->attached || b->active_mode < ZX279133_WOE_MODE_TX_ONLY)
		return -ENODEV;

	for (i = 0; i < ZX279133_WOE_MAX_STAS; i++) {
		if (woe->stas[i].used &&
		    woe->stas[i].band_id == band_id &&
		    ether_addr_equal(woe->stas[i].mac, mac)) {
			zx279133_woe_sta_clear_locked(woe, &woe->stas[i]);
			s = &woe->stas[i];
			break;
		}
	}
	if (!s) {
		for (i = 0; i < ZX279133_WOE_MAX_STAS; i++) {
			if (!woe->stas[i].used) {
				s = &woe->stas[i];
				break;
			}
		}
	}
	if (!s)
		return -ENOSPC;

	slot = find_first_zero_bit(woe->tid_slot_used, ZX279133_WOE_TID_SLOTS);
	if (slot >= ZX279133_WOE_TID_SLOTS)
		return -ENOSPC;
	set_bit(slot, woe->tid_slot_used);
	tid_addr = (u16)(slot * 8);
	tx_que_id = woe->tx_que_base + band_id * 2;

	memset(s, 0, sizeof(*s));
	s->used = true;
	s->authorized = false;
	s->band_id = band_id;
	s->vdev_id = vdev_id;
	s->ppu_port = b->ppu_port;
	s->peer_id = peer_id;
	s->tid_addr = tid_addr;
	ether_addr_copy(s->mac, mac);

	/* 1. Program 8 TID entries in SE SDT 0x67 (WifiTidTable, stock QCN9274 STA ba_flag=0) */
	ret = zx279133_woe_se_write_tid(woe->eth, tid_addr, tx_que_id,
					woe->tx_ring_field, 16,
					woe->rx_pkt_offset,
					woe->sta_ba_flag, true);
	if (ret)
		goto err_clear;

	/* 2. Program SE SDT 0x6e (WifiStaidTable, ZCAM 256-bit, t=0, footer=0xc0) */
	for (i = 0; i < ETH_ALEN; i++)
		key6e[i] = mac[ETH_ALEN - 1 - i];
	rsp6e[4] = band_id & 0x3U;
	rsp6e[9] = vdev_id;
	rsp6e[10] = tid_addr & 0xffU;
	rsp6e[11] = (tid_addr >> 8) & 0xffU;
	/* Stock wlan_offload_add_sta_entry: mode=0 is AP, mode=1 (BIT(29)/0x20) is client/STA! */
	w3 = (b->ppu_port & 0x3fU) | (((u32)peer_id & 0x3fffU) << 6);
	put_unaligned_le32(w3, &rsp6e[12]);
	memcpy(&e6e[9], rsp6e, sizeof(rsp6e));
	memcpy(&e6e[25], key6e, sizeof(key6e));
	e6e[31] = 0xc0;
	for (i = 0; i < 8; i++)
		w6e[i] = get_unaligned_le32(&e6e[4 * i]);

	ret = zx279133_offload_zcam_hash_add(woe->eth, 0x00, key6e, 6,
					     w6e, 8, &s->z6e_blk,
					     &s->z6e_cell, &s->z6e_addr);
	if (ret)
		goto err_clear;
	s->z6e_valid = true;

	/*
	 * 3. SE SDT 0x6b (WifiStaidV2Table) is installed upon IEEE80211_STA_AUTHORIZED
	 * via zx279133_woe_sta_authorize() so pre-auth EAPOL 4-way handshake always
	 * traverses NP1 trap -> ath12k -> mac80211 -> hostapd.
	 */
	dev_info(woe->eth->dev,
		 "woe band%u add_sta %pM peer_id=%u vdev=%u ppu=0x%02x tid=%u txq=0x%x ba=%u z6e=(%u,%u,%u)\n",
		 band_id, mac, peer_id, vdev_id, b->ppu_port, tid_addr,
		 tx_que_id, woe->sta_ba_flag, s->z6e_blk, s->z6e_cell, s->z6e_addr);
	return 0;

err_clear:
	zx279133_woe_sta_clear_locked(woe, s);
	return ret;
}

int zx279133_woe_add_sta(u8 band_id, u8 vdev_id, const u8 *mac, u16 peer_id)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	int ret;

	if (!woe || !mac || band_id >= ZX279133_WOE_MAX_BANDS)
		return -EINVAL;

	mutex_lock(&woe->lock);
	ret = zx279133_woe_add_sta_locked(woe, band_id, vdev_id, mac, peer_id);
	mutex_unlock(&woe->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(zx279133_woe_add_sta);

int zx279133_woe_sta_authorize(u8 band_id, u8 vdev_id, const u8 *mac,
			       bool authorized)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	int i, ret = -ENOENT;

	if (!woe || !mac || band_id >= ZX279133_WOE_MAX_BANDS)
		return -EINVAL;

	mutex_lock(&woe->lock);
	for (i = 0; i < ZX279133_WOE_MAX_STAS; i++) {
		struct zx279133_woe_sta *s = &woe->stas[i];

		if (s->used && s->band_id == band_id &&
		    ether_addr_equal(s->mac, mac)) {
			s->authorized = authorized;
			ret = zx279133_woe_sta_sync_z6b_locked(woe, s);
			break;
		}
	}
	mutex_unlock(&woe->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(zx279133_woe_sta_authorize);

void zx279133_woe_del_sta(u8 band_id, u8 vdev_id, const u8 *mac)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	int i;

	if (!woe || !mac || band_id >= ZX279133_WOE_MAX_BANDS)
		return;

	mutex_lock(&woe->lock);
	for (i = 0; i < ZX279133_WOE_MAX_STAS; i++) {
		if (woe->stas[i].used &&
		    woe->stas[i].band_id == band_id &&
		    ether_addr_equal(woe->stas[i].mac, mac)) {
			dev_info(woe->eth->dev,
				 "woe band%u del_sta %pM peer_id=%u tid=%u\n",
				 band_id, mac, woe->stas[i].peer_id,
				 woe->stas[i].tid_addr);
			zx279133_woe_sta_clear_locked(woe, &woe->stas[i]);
			break;
		}
	}
	mutex_unlock(&woe->lock);
}
EXPORT_SYMBOL_GPL(zx279133_woe_del_sta);

bool zx279133_woe_lookup_dev(struct zx279133_eth *eth,
			     const struct net_device *dev,
			     u16 *ppu_port)
{
	struct zx279133_woe *woe = eth ? eth->woe : NULL;
	int i;

	if (!woe || !dev || zx279133_woe_get_mode() < ZX279133_WOE_MODE_TX_ONLY)
		return false;

	rcu_read_lock();
	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		if (woe->bands[i].attached &&
		    woe->bands[i].active_mode >= ZX279133_WOE_MODE_TX_ONLY &&
		    rcu_dereference(woe->bands[i].ndev) == dev) {
			if (ppu_port)
				*ppu_port = woe->bands[i].ppu_port;
			rcu_read_unlock();
			return true;
		}
	}
	rcu_read_unlock();
	return false;
}

bool zx279133_woe_is_wifi_dev(struct zx279133_eth *eth,
			      const struct net_device *dev)
{
	return zx279133_woe_lookup_dev(eth, dev, NULL);
}

/* Sysfs UART control attribute on 19000000.ethernet: woe_ctl */
static ssize_t woe_ctl_show(struct device *dev,
			    struct device_attribute *attr, char *buf)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	int n = 0, i;

	if (!woe)
		return -ENODEV;

	n += sysfs_emit_at(buf, n, "mode=%u woe_enable=%u tx_bufs=%u hw_init=%u\n",
			   zx279133_woe_get_mode(), woe_enable, woe_tx_bufs,
			   woe->hw_initialized);
	mutex_lock(&woe->lock);
	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		struct zx279133_woe_band *b = &woe->bands[i];
		struct net_device *ndev = rcu_access_pointer(b->ndev);

		n += sysfs_emit_at(buf, n,
				   "band%d attached=%u active_mode=%u ring=%u ppu=0x%02x dev=%s reclaim_ok=%lld oob=%lld np1_ok=%lld np1_drop=%lld trap_ok=%lld\n",
				   i, b->attached, b->active_mode, b->ring_id,
				   b->ppu_port, ndev ? ndev->name : "none",
				   atomic64_read(&b->tx_reclaim_ok),
				   atomic64_read(&b->tx_reclaim_oob),
				   atomic64_read(&b->rx_np1_ok),
				   atomic64_read(&b->rx_np1_drop),
				   atomic64_read(&b->rx_trap_ok));
	}
	mutex_unlock(&woe->lock);
	return n;
}

static ssize_t woe_ctl_store(struct device *dev,
			     struct device_attribute *attr,
			     const char *buf, size_t count)
{
	struct zx279133_woe *woe = READ_ONCE(g_zx279133_woe);
	char cmd[64], arg1[32];
	unsigned int val;

	if (!woe)
		return -ENODEV;

	if (sscanf(buf, "mode %u", &val) == 1) {
		int i;

		if (val > ZX279133_WOE_MODE_FULL)
			return -EINVAL;
		mutex_lock(&woe->lock);
		for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
			if (woe->bands[i].attached && woe->bands[i].active_mode != val) {
				mutex_unlock(&woe->lock);
				dev_warn(woe->eth->dev,
					 "woe_ctl: refusing mode=%u while band%d is attached (mode=%u); rmmod ath12k first\n",
					 val, i, woe->bands[i].active_mode);
				return -EBUSY;
			}
		}
		WRITE_ONCE(woe_mode, val);
		WRITE_ONCE(woe_enable, val > 0);
		mutex_unlock(&woe->lock);
		dev_info(woe->eth->dev,
			 "woe_ctl: set mode=%u (reload ath12k with sr7410_woe_enable=%u to apply)\n",
			 val, val > 0 ? 1 : 0);
		return count;
	}

	if (sscanf(buf, "bind %u %31s", &val, arg1) == 2) {
		struct net_device *ndev;
		u16 ppu_port = 0;
		int ret;

		if (val >= ZX279133_WOE_MAX_BANDS)
			return -EINVAL;
		ndev = dev_get_by_name(&init_net, arg1);
		if (!ndev)
			return -ENODEV;
		rtnl_lock();
		if (ndev->reg_state != NETREG_REGISTERED) {
			rtnl_unlock();
			dev_put(ndev);
			return -ENODEV;
		}
		ret = zx279133_woe_bind_netdev_internal((u8)val, ndev,
							&ppu_port, true);
		rtnl_unlock();
		dev_put(ndev);
		return ret ? ret : count;
	}

	if (sscanf(buf, "unbind %31s", arg1) == 1) {
		struct net_device *ndev = dev_get_by_name(&init_net, arg1);

		if (!ndev)
			return -ENODEV;
		zx279133_woe_unbind_netdev(ndev);
		dev_put(ndev);
		return count;
	}

	if (sscanf(buf, "qid %u", &val) == 1) {
		int i;

		if (val > 23)
			return -EINVAL;
		mutex_lock(&woe->lock);
		woe->trap_qid = (u8)val;
		if (woe->hw_initialized) {
			zx279133_woe_se_write_global(woe->eth, woe->trap_qid,
						     woe->global_flags);
			for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++)
				if (woe->bands[i].attached &&
				    woe->bands[i].active_mode >= ZX279133_WOE_MODE_FULL)
					zx279133_woe_se_program_band_locked(woe, &woe->bands[i], true);
		}
		mutex_unlock(&woe->lock);
		return count;
	}

	if (sscanf(buf, "gflags %x", &val) == 1) {
		mutex_lock(&woe->lock);
		woe->global_flags = (u8)(val & 0xff);
		if (woe->hw_initialized)
			zx279133_woe_se_write_global(woe->eth, woe->trap_qid,
						     woe->global_flags);
		mutex_unlock(&woe->lock);
		return count;
	}

	if (sscanf(buf, "np1_trap %u", &val) == 1) {
		int i;

		mutex_lock(&woe->lock);
		woe->np1_trap = !!val;
		if (woe->hw_initialized) {
			for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++)
				if (woe->bands[i].attached &&
				    woe->bands[i].active_mode >= ZX279133_WOE_MODE_FULL)
					zx279133_woe_se_program_band_locked(woe, &woe->bands[i], true);
		}
		mutex_unlock(&woe->lock);
		return count;
	}

	if (sscanf(buf, "z6b %u", &val) == 1) {
		mutex_lock(&woe->lock);
		woe->rx_z6b_enable = !!val;
		if (woe->hw_initialized)
			zx279133_woe_reprogram_all_z6b_locked(woe);
		mutex_unlock(&woe->lock);
		return count;
	}

	if (sscanf(buf, "rsp6b %x", &val) == 1) {
		mutex_lock(&woe->lock);
		woe->sta_rsp6b_flags = (u8)(val & 0xffU);
		if (woe->hw_initialized)
			zx279133_woe_reprogram_all_z6b_locked(woe);
		mutex_unlock(&woe->lock);
		dev_info(woe->eth->dev, "woe_ctl: sta_rsp6b_flags=0x%02x\n",
			 woe->sta_rsp6b_flags);
		return count;
	}

	if (sscanf(buf, "rx_off %x", &val) == 1) {
		mutex_lock(&woe->lock);
		woe->rx_pkt_offset = (u8)(val & 0xffU);
		if (woe->hw_initialized)
			zx279133_woe_reprogram_all_tids_locked(woe);
		mutex_unlock(&woe->lock);
		dev_info(woe->eth->dev, "woe_ctl: rx_pkt_offset=0x%02x\n",
			 woe->rx_pkt_offset);
		return count;
	}

	if (sscanf(buf, "rxd_swap %x", &val) == 1) {
		mutex_lock(&woe->lock);
		WRITE_ONCE(woe->rxd_swap, !!(val & BIT(1)));
		if (woe->hw_initialized)
			woe_rmw32(woe->eth, ZX279133_WOE_REG_RX_BM_CFG, 0x0fU, val & 0x0fU);
		mutex_unlock(&woe->lock);
		dev_info(woe->eth->dev, "woe_ctl: 0x205010=0x%08x rxd_swap=%u\n",
			 woe_rd32(woe->eth, ZX279133_WOE_REG_RX_BM_CFG),
			 READ_ONCE(woe->rxd_swap));
		return count;
	}

	if (sscanf(buf, "z6b_be %u", &val) == 1) {
		mutex_lock(&woe->lock);
		woe->z6b_be = !!val;
		if (woe->hw_initialized)
			zx279133_woe_reprogram_all_z6b_locked(woe);
		mutex_unlock(&woe->lock);
		dev_info(woe->eth->dev, "woe_ctl: z6b_be=%u\n", woe->z6b_be);
		return count;
	}

	if (sscanf(buf, "ul_offload %u", &val) == 1) {
		int i;
		bool en = !!val;

		mutex_lock(&woe->lock);
		WRITE_ONCE(woe_ul_offload, en);
		woe->rx_z6b_enable = en;
		woe->np1_trap = !en;
		if (woe->hw_initialized) {
			if (en)
				zx279133_woe_rls_enable_locked(woe);
			zx279133_woe_reprogram_all_z6b_locked(woe);
			for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++)
				if (woe->bands[i].attached &&
				    woe->bands[i].active_mode >= ZX279133_WOE_MODE_FULL)
					zx279133_woe_se_program_band_locked(woe, &woe->bands[i], true);
		}
		mutex_unlock(&woe->lock);
		dev_info(woe->eth->dev,
			 "woe_ctl: ul_offload=%u (np1_trap=%u z6b=%u baflag=%u rsp6b=0x%02x)\n",
			 en, woe->np1_trap, woe->rx_z6b_enable,
			 woe->sta_ba_flag, woe->sta_rsp6b_flags);
		return count;
	}

	if (!strncmp(buf, "reset_log", 9)) {
		atomic_set(&woe->rx_trap_log_cnt, 0);
		atomic_set(&woe->rx_np2_trap_log_cnt, 0);
		atomic_set(&woe->rx_drop_log_cnt, 0);
		atomic_set(&woe->rls_log_cnt, 0);
		return count;
	}

	if (sscanf(buf, "txq %x", &val) == 1) {
		mutex_lock(&woe->lock);
		woe->tx_que_base = (u16)(val & 0x1ffU);
		if (woe->hw_initialized)
			zx279133_woe_reprogram_all_tids_locked(woe);
		mutex_unlock(&woe->lock);
		return count;
	}

	if (sscanf(buf, "txring %u", &val) == 1) {
		mutex_lock(&woe->lock);
		woe->tx_ring_field = (u8)(val & 0xfU);
		if (woe->hw_initialized)
			zx279133_woe_reprogram_all_tids_locked(woe);
		mutex_unlock(&woe->lock);
		return count;
	}

	if (sscanf(buf, "bqid %u", &val) == 1) {
		if (val > 23)
			return -EINVAL;
		mutex_lock(&woe->lock);
		woe->bssid_qid = (u8)val;
		if (woe->hw_initialized)
			zx279133_woe_reprogram_all_tids_locked(woe);
		mutex_unlock(&woe->lock);
		return count;
	}

	if (sscanf(buf, "dmode %u", &val) == 1) {
		mutex_lock(&woe->lock);
		woe->desc_mode = (u8)(val & 0x7U);
		if (woe->hw_initialized)
			woe_rmw32(woe->eth, ZX279133_NPPT_REG_GLB_WOE_DESC_MODE,
				  0x7U, woe->desc_mode);
		mutex_unlock(&woe->lock);
		return count;
	}

	if (!strncmp(buf, "dw5_sw", 6)) {
		mutex_lock(&woe->lock);
		if (woe->hw_initialized) {
			woe_wr32(woe->eth, ZX279133_WOE_REG_TXD_NP_SEC(9), 0);
			woe_wr32(woe->eth, ZX279133_WOE_REG_TXD_NP_SEC(10), 0);
			woe_wr32(woe->eth, ZX279133_WOE_REG_DEFAULT_TXD(5), 1);
			dev_info(woe->eth->dev,
				 "woe_ctl: dw5_sw applied (np_sec[9]=0 np_sec[10]=0 default_txd[5]=0x1)\n");
		}
		mutex_unlock(&woe->lock);
		return count;
	}

	if (!strncmp(buf, "dw5_stock", 9)) {
		mutex_lock(&woe->lock);
		if (woe->hw_initialized) {
			woe_wr32(woe->eth, ZX279133_WOE_REG_DEFAULT_TXD(5), 0);
			woe_wr32(woe->eth, ZX279133_WOE_REG_TXD_NP_SEC(9), 0x4bU << 25);
			woe_wr32(woe->eth, ZX279133_WOE_REG_TXD_NP_SEC(10), 0x4aU << 25);
			dev_info(woe->eth->dev,
				 "woe_ctl: dw5_stock restored (np_sec[9]=0x%08x np_sec[10]=0x%08x default_txd[5]=0)\n",
				 0x4bU << 25, 0x4aU << 25);
		}
		mutex_unlock(&woe->lock);
		return count;
	}

	{
		unsigned int idx, hval;

		if (sscanf(buf, "npsec %u %x", &idx, &hval) == 2 && idx < 11) {
			mutex_lock(&woe->lock);
			if (woe->hw_initialized) {
				woe_wr32(woe->eth, ZX279133_WOE_REG_TXD_NP_SEC(idx), hval);
				dev_info(woe->eth->dev, "woe_ctl: np_sec[%u]=0x%08x\n", idx, hval);
			}
			mutex_unlock(&woe->lock);
			return count;
		}
		if (sscanf(buf, "deftxd %u %x", &idx, &hval) == 2 && idx < 8) {
			mutex_lock(&woe->lock);
			if (woe->hw_initialized) {
				woe_wr32(woe->eth, ZX279133_WOE_REG_DEFAULT_TXD(idx), hval);
				dev_info(woe->eth->dev, "woe_ctl: default_txd[%u]=0x%08x\n", idx, hval);
			}
			mutex_unlock(&woe->lock);
			return count;
		}
	}

	if (sscanf(buf, "baflag %u", &val) == 1) {
		mutex_lock(&woe->lock);
		woe->sta_ba_flag = !!val;
		if (woe->hw_initialized)
			zx279133_woe_reprogram_all_tids_locked(woe);
		mutex_unlock(&woe->lock);
		return count;
	}

	if (sscanf(buf, "%63s", cmd) == 1 && !strcmp(cmd, "dump")) {
		mutex_lock(&woe->lock);
		zx279133_woe_dump_regs_locked(woe, "uart");
		mutex_unlock(&woe->lock);
		return count;
	}

	if (sscanf(buf, "tx_budget %u", &val) == 1) {
		woe_tx_budget = clamp_t(u32, val, 256, 16384);
		dev_info(woe->eth->dev, "woe_ctl: tx_budget=%u (applies on next attach)\n",
			 woe_tx_budget);
		return count;
	}

	if (sscanf(buf, "%63s", cmd) == 1 && !strcmp(cmd, "unmask")) {
		struct zx279133_eth *eth = woe->eth;
		unsigned long flags;
		u32 before, after;

		spin_lock_irqsave(&eth->irq_lock, flags);
		before = woe_rd32(eth, ZX279133_IDM_BASE + ZX279133_IDM_INT_MASK);
		if (eth->rx_running)
			zx279133_idm_set_masked(eth, ZX279133_IDM_NAPI_MASK, false);
		after = woe_rd32(eth, ZX279133_IDM_BASE + ZX279133_IDM_INT_MASK);
		spin_unlock_irqrestore(&eth->irq_lock, flags);
		napi_schedule(&eth->napi);
		napi_schedule(&eth->lan_napi);
		dev_info(eth->dev,
			 "woe_ctl: unmask INT_MASK 0x%08x -> 0x%08x, scheduled napi\n",
			 before, after);
		return count;
	}

	return -EINVAL;
}
static DEVICE_ATTR_RW(woe_ctl);

#ifdef CONFIG_DEBUG_FS
static int zx279133_woe_debugfs_show(struct seq_file *s, void *unused)
{
	struct zx279133_woe *woe = s->private;
	struct zx279133_eth *eth = woe->eth;
	u32 se64[4] = {}, se65_0[4] = {}, se65_1[4] = {}, se68_0[4] = {}, se68_4[4] = {};
	u32 se6a_0[4] = {}, se67_0[4] = {}, se67_8[4] = {};
	int i;

	seq_printf(s,
		   "mode=%u woe_enable=%u hw_init=%u spa=%u qid=%u bqid=%u dmode=%u txq=0x%x txring=%u ba=%u gflags=0x%02x np1_trap=%u z6b=%u tx_budget=%u GLB_EXT=0x%08x DESC_MODE=0x%08x WSCH_SP=0x%08x CTRL=0x%08x TX_LEN=%u RX_DSZ=0x%08x RX_EN=0x%08x TXQM_EN=0x%08x\n",
		   zx279133_woe_get_mode(), woe_enable, woe->hw_initialized,
		   woe->spa_ports_enabled, woe->trap_qid, woe->bssid_qid,
		   woe->desc_mode, woe->tx_que_base, woe->tx_ring_field,
		   woe->sta_ba_flag, woe->global_flags, woe->np1_trap,
		   woe->rx_z6b_enable, woe_tx_budget,
		   woe_rd32(eth, ZX279133_NPPT_REG_GLB_EXT_MODE),
		   woe_rd32(eth, ZX279133_NPPT_REG_GLB_WOE_DESC_MODE),
		   woe_rd32(eth, ZX279133_WSCH_REG_WOE_SPEND_BYTE),
		   woe_rd32(eth, ZX279133_WOE_REG_CTRL),
		   woe_rd32(eth, ZX279133_WOE_REG_TX_DESC_LEN),
		   woe_rd32(eth, ZX279133_WOE_REG_RX_DESC_SIZE_CFG),
		   woe_rd32(eth, ZX279133_WOE_REG_RX_RING_EN),
		   woe_rd32(eth, ZX279133_WOE_REG_TXQM_DMAD_RING_EN));

	seq_printf(s,
		   "tx_cnt: que_sop=%u que_eop=%u wsch_sop=%u wsch_eop=%u red_r0=%u/%u/%u/%u red_r2=%u/%u/%u/%u wrong_qid=%u proto_trap=%u wifi_trap=%u np2_tx_trap=%lld tx_trap_fwd=%lld last_trap=%08x/%08x/%08x\n",
		   woe_rd32(eth, ZX279133_WOE_REG_QUE_DESC_FIFO_SOP),
		   woe_rd32(eth, ZX279133_WOE_REG_QUE_DESC_FIFO_EOP),
		   woe_rd32(eth, ZX279133_WOE_REG_WSCH_DESC_FIFO_SOP),
		   woe_rd32(eth, ZX279133_WOE_REG_WSCH_DESC_FIFO_EOP),
		   woe_rd32(eth, ZX279133_RED_REG_WOE_R0_ENQ),
		   woe_rd32(eth, ZX279133_RED_REG_WOE_R0_DROP),
		   woe_rd32(eth, ZX279133_RED_REG_WOE_R0_OUT_FWD),
		   woe_rd32(eth, ZX279133_RED_REG_WOE_R0_OUT_DROP),
		   woe_rd32(eth, ZX279133_RED_REG_WOE_R2_ENQ),
		   woe_rd32(eth, ZX279133_RED_REG_WOE_R2_DROP),
		   woe_rd32(eth, ZX279133_RED_REG_WOE_R2_OUT_FWD),
		   woe_rd32(eth, ZX279133_RED_REG_WOE_R2_OUT_DROP),
		   woe_rd32(eth, ZX279133_RED_REG_WOE_WRONG_QID),
		   woe_rd32(eth, ZX279133_IDM_REG_PROTO_TRAP_CNT),
		   woe_rd32(eth, ZX279133_IDM_REG_WIFI_TRAP_CNT),
		   atomic64_read(&woe->tx_trap_cnt),
		   atomic64_read(&woe->tx_trap_fwd),
		   READ_ONCE(woe->last_tx_trap_m0),
		   READ_ONCE(woe->last_tx_trap_m1),
		   READ_ONCE(woe->last_tx_trap_w1));

	seq_printf(s,
		   "tx_pipe: fc=0x%08x qmg=%08x/%08x/%08x/%08x qmg_idm=%08x/%08x/%08x qmg_hs=%08x/%08x/%08x wsch=%08x/%08x/%08x/%08x woesch=%08x/%08x/%08x/%08x/%08x dmad_cfg=0x%08x tmo=0x%08x rmap=0x%08x txbm=0x%08x\n",
		   woe_rd32(eth, ZX279133_WOE_REG_TX_FC_STAT),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_ENQ_PKT),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_DDR_RAM),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_ENQ_SCH),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_SCH_RES),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_BP_REQ),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_IDM_WR),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_IDM_RD),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_RED_WM),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_RED_HS),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_SCH_HS),
		   woe_rd32(eth, ZX279133_WSCH_REG_DBG_ENQ_REQ),
		   woe_rd32(eth, ZX279133_WSCH_REG_DBG_FAIL),
		   woe_rd32(eth, ZX279133_WSCH_REG_DBG_EXT_Q01),
		   woe_rd32(eth, ZX279133_WSCH_REG_DBG_RDY),
		   woe_rd32(eth, ZX279133_WOE_SCH_REG_DBG_RDY),
		   woe_rd32(eth, ZX279133_WOE_SCH_REG_DBG_AFUL),
		   woe_rd32(eth, ZX279133_WOE_SCH_REG_DBG_ENQ),
		   woe_rd32(eth, ZX279133_WOE_SCH_REG_DBG_HS),
		   woe_rd32(eth, ZX279133_WOE_SCH_REG_DBG_VLD),
		   woe_rd32(eth, ZX279133_WOE_REG_TX_DMAD_CFG),
		   woe_rd32(eth, ZX279133_WOE_REG_TX_RX_TIMEOUT_CFG),
		   woe_rd32(eth, ZX279133_NPPT_REG_GLB_TX_RING_MAP),
		   woe_rd32(eth, ZX279133_WOE_REG_TXBM_BAND_SEL));

	seq_printf(s,
		   "tx_dbg: txd_len=%u fifo=0x%08x err=%08x/%08x/%08x ent=%08x/%08x\n",
		   woe_rd32(eth, ZX279133_WOE_REG_TX_TXD_LEN),
		   woe_rd32(eth, ZX279133_WOE_REG_TX_FIFO_STAT),
		   woe_rd32(eth, ZX279133_WOE_REG_TX_INT_ERR2),
		   woe_rd32(eth, ZX279133_WOE_REG_TX_FC_STAT),
		   woe_rd32(eth, ZX279133_WOE_REG_TX_INT_ERR),
		   woe_rd32(eth, ZX279133_WOE_REG_TX_ENT_R01),
		   woe_rd32(eth, ZX279133_WOE_REG_TX_ENT_R23));

	seq_printf(s,
		   "rx_cnt: rxqm_throw=%u sipc_tot=0x%08x np1_in=%u np1_out=%u q16_cnt=0x%08x rx_drop_dbg=%lld RX_DBG=%08x/%08x/%08x/%08x\n",
		   woe_rd32(eth, ZX279133_WOE_REG_RXQM_DESC_THROW),
		   woe_rd32(eth, ZX279133_SIPC_REG_WOE2SIPC_CNT),
		   woe_rd32(eth, ZX279133_NP1_REG_IN_FWD),
		   woe_rd32(eth, ZX279133_NP1_REG_OUT_FWD),
		   woe_rd32(eth, ZX279133_IDM_REG_Q16_CNT),
		   atomic64_read(&woe->rx_drop_dbg),
		   woe_rd32(eth, ZX279133_WOE_REG_RX_DBG(0)),
		   woe_rd32(eth, ZX279133_WOE_REG_RX_DBG(1)),
		   woe_rd32(eth, ZX279133_WOE_REG_RX_DBG(2)),
		   woe_rd32(eth, ZX279133_WOE_REG_RX_DBG(3)));

	seq_printf(s,
		   "bmu: en=0x%08x norm=%u jumbo=%u bppi=0x%08x bpo=0x%08x usable=0x%08x cfg=0x%08x/0x%08x greg=0x%08x/0x%08x\n",
		   woe_rd32(eth, ZX279133_BMU_ENABLE),
		   woe_rd32(eth, ZX279133_BMU_NORMAL_COUNT_REG),
		   woe_rd32(eth, ZX279133_BMU_JUMBO_COUNT_REG),
		   woe_rd32(eth, ZX279133_BMU_BPPI_THRESH),
		   woe_rd32(eth, ZX279133_BMU_BPO_THRESH),
		   woe_rd32(eth, ZX279133_BMU_USABLE_SIZE),
		   woe_rd32(eth, ZX279133_BMU_NORMAL_CFG),
		   woe_rd32(eth, ZX279133_BMU_JUMBO_CFG),
		   woe_rd32(eth, ZX279133_GREG_BUFFER_SIZE),
		   woe_rd32(eth, ZX279133_GREG_BUFFER_USABLE));

	seq_printf(s,
		   "red_tm: cfg=0x%08x wm=0x%08x/0x%08x tot=%u/%u/%u/%u np1=%u/%u/%u/%u ppu_pc=0x%08x rdy=0x%08x ikey=0x%08x blk=0x%08x smct=0x%08x/0x%08x/0x%08x\n",
		   woe_rd32(eth, ZX279133_RED_CFG),
		   woe_rd32(eth, ZX279133_RED_DESC_WATERMARK),
		   woe_rd32(eth, ZX279133_RED_IDM_DESC_WATERMARK),
		   woe_rd32(eth, 0x20200),
		   woe_rd32(eth, 0x20204),
		   woe_rd32(eth, 0x20208),
		   woe_rd32(eth, 0x2020c),
		   woe_rd32(eth, 0x201f0),
		   woe_rd32(eth, 0x201f4),
		   woe_rd32(eth, 0x201f8),
		   woe_rd32(eth, 0x201fc),
		   eth->pps_base ? readl(eth->pps_base + ZX279133_PPU_CLUSTER_PC) : 0,
		   eth->pps_base ? readl(eth->pps_base + ZX279133_PPU_CLUSTER_RDY) : 0,
		   eth->pps_base ? readl(eth->pps_base + ZX279133_PPU_IKEY_AFULL) : 0,
		   eth->pps_base ? readl(eth->pps_base + ZX279133_PPU_BLOCK_RDY) : 0,
		   woe_rd32(eth, ZX279133_SMCT_CTRL),
		   woe_rd32(eth, ZX279133_SMCT_NP1_TH),
		   woe_rd32(eth, ZX279133_SMCT_IDM_SSCH_TH));

	seq_printf(s,
		   "np1_pipe: r0_occ=0x%08x r2_occ=0x%08x red_fc=0x%08x np1_err=0x%08x np1_cnt=0x%08x np1_r01=0x%08x np1_r23=0x%08x np1_r45=0x%08x wsch_q=0x%08x wsch_se=0x%08x wsch_st=0x%08x smct_st=%08x/%08x smct_err=%08x/%08x/%08x/%08x wrx_fc=0x%08x isu=%08x/%08x\n",
		   woe_rd32(eth, 0x20194),
		   woe_rd32(eth, 0x201ac),
		   woe_rd32(eth, 0x20184),
		   woe_rd32(eth, 0x20188),
		   woe_rd32(eth, 0x2018c),
		   woe_rd32(eth, 0x20190),
		   woe_rd32(eth, 0x201bc),
		   woe_rd32(eth, 0x20198),
		   woe_rd32(eth, 0x2c618),
		   woe_rd32(eth, 0x2c640),
		   woe_rd32(eth, 0x2c644),
		   woe_rd32(eth, 0xc0c4),
		   woe_rd32(eth, 0xc0cc),
		   woe_rd32(eth, 0xc0d8),
		   woe_rd32(eth, 0xc0dc),
		   woe_rd32(eth, 0xc0e4),
		   woe_rd32(eth, 0xc0e8),
		   woe_rd32(eth, 0x205814),
		   woe_rd32(eth, 0x10100),
		   woe_rd32(eth, 0x10094));

	seq_printf(s,
		   "rx_cfg: 5008=0x%08x 500c=0x%08x 5010=0x%08x(rst=0x%08x) 5048=0x%08x r2b=0x%08x rxd_swap=%u z6b_be=%u\n",
		   woe_rd32(eth, ZX279133_WOE_REG_RX_DESC_SIZE_CFG),
		   woe_rd32(eth, ZX279133_WOE_REG_RX_INTERCEPT_CFG),
		   woe_rd32(eth, ZX279133_WOE_REG_RX_BM_CFG),
		   woe->rx_bm_cfg_reset,
		   woe_rd32(eth, ZX279133_WOE_REG_RX_SDP0_CFG),
		   woe_rd32(eth, ZX279133_SPA_REG_WOE_RING2BAND),
		   READ_ONCE(woe->rxd_swap), woe->z6b_be);

	seq_printf(s,
		   "ul_offload: en=%u np1_trap=%u z6b=%u baflag=%u rsp6b=0x%02x rx_off=0x%02x rls_en=%u rls_r4c=0x%08x rls_irq=%lld rls_poll=%lld rls_cnt=%lld/%lld/%lld rls_rd=%u/%u/%u rls_hw=%u/%u/%u\n",
		   READ_ONCE(woe_ul_offload), woe->np1_trap, woe->rx_z6b_enable,
		   woe->sta_ba_flag, woe->sta_rsp6b_flags, woe->rx_pkt_offset,
		   READ_ONCE(woe->rls_irq_enabled),
		   woe_rd32(eth, ZX279133_IDM_REG_RLS_INT_ROUTE),
		   atomic64_read(&woe->rls_irq_cnt),
		   atomic64_read(&woe->rls_poll_cnt),
		   atomic64_read(&woe->rls_ring_cnt[0]),
		   atomic64_read(&woe->rls_ring_cnt[1]),
		   atomic64_read(&woe->rls_ring_cnt[2]),
		   woe->rls_rd[0], woe->rls_rd[1], woe->rls_rd[2],
		   woe_rd32(eth, ZX279133_IDM_REG_RLS_CNT0) & 0xffffU,
		   woe_rd32(eth, ZX279133_IDM_REG_RLS_CNT1) & 0xffffU,
		   woe_rd32(eth, ZX279133_IDM_REG_RLS_CNT2) & 0xffffU);

	seq_printf(s,
		   "idm_dbg: ctrl=0x%08x mask=0x%08x cpu=0x%08x r48=0x%08x r50=0x%08x rls=0x%08x refill=0x%08x state=%u/%u/%u act=0x%x map=%u def=%u cons=%u/%u/%u bp=%u q=%08x/%08x/%08x/%08x/%08x/%08x/%08x/%08x/%08x/%08x\n",
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x0000),
		   woe_rd32(eth, ZX279133_IDM_BASE + ZX279133_IDM_INT_MASK),
		   woe_rd32(eth, ZX279133_IDM_BASE + ZX279133_IDM_INT_CPU),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x0048),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x0050),
		   woe_rd32(eth, ZX279133_IDM_BASE + ZX279133_IDM_RX_RELEASE),
		   woe_rd32(eth, ZX279133_IDM_BASE + ZX279133_IDM_BP_REFILL),
		   READ_ONCE(eth->rx_running),
		   READ_ONCE(eth->napi_enabled),
		   READ_ONCE(eth->hardware_prepared),
		   atomic_read(&eth->rx_poll_active),
		   READ_ONCE(eth->rx_page_map_count),
		   READ_ONCE(eth->rx_refill_deficit),
		   READ_ONCE(eth->rx_cons[0]),
		   READ_ONCE(eth->rx_cons[8]),
		   READ_ONCE(eth->rx_cons[16]),
		   READ_ONCE(eth->rx_bp_prod),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00c4),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00c8),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00cc),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00d0),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00d4),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00d8),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00dc),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00e0),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00e4),
		   woe_rd32(eth, ZX279133_IDM_BASE + 0x00e8));

	seq_printf(s,
		   "qmg_ext: r30=%08x/%08x/%08x/%08x ssch=0x%08x q80=%08x/%08x/%08x/%08x/%08x fifo=%08x/%08x qmg2se=%08x cfg=%08x/%08x/%08x/%08x/%08x\n",
		   woe_rd32(eth, 0x240c0),
		   woe_rd32(eth, 0x240c4),
		   woe_rd32(eth, 0x240c8),
		   woe_rd32(eth, 0x240cc),
		   woe_rd32(eth, ZX279133_SSCH_CFG),
		   woe_rd32(eth, 0x24200),
		   woe_rd32(eth, 0x24204),
		   woe_rd32(eth, 0x24208),
		   woe_rd32(eth, 0x2420c),
		   woe_rd32(eth, 0x24210),
		   woe_rd32(eth, ZX279133_IDM_REG_WOE_BP_FIFO_LEFT(0)),
		   woe_rd32(eth, ZX279133_IDM_REG_WOE_BP_FIFO_LEFT(1)),
		   woe_rd32(eth, ZX279133_QMG_REG_WOE_QMG2SE),
		   woe_rd32(eth, ZX279133_QMG_WOE_RED_WATERMARK),
		   woe_rd32(eth, ZX279133_QMG_WATERMARK),
		   woe_rd32(eth, ZX279133_QMG_DESC_OUT),
		   woe_rd32(eth, ZX279133_QMG_WOE_OUT),
		   woe_rd32(eth, ZX279133_QMG_DESC_IN));

	zx279133_woe_se_read_eram(eth, ZX279133_SE_WIFI_GLOBAL_BLK, se64);
	zx279133_woe_se_read_eram(eth, ZX279133_SE_WIFI_BSSID_BLK + 0, se65_0);
	zx279133_woe_se_read_eram(eth, ZX279133_SE_WIFI_BSSID_BLK + 1, se65_1);
	zx279133_woe_se_read_eram(eth, ZX279133_SE_WIFI_SSID_BLK + 0, se68_0);
	zx279133_woe_se_read_eram(eth, ZX279133_SE_WIFI_SSID_BLK + 4, se68_4);
	zx279133_woe_se_read_eram(eth, ZX279133_SE_WIFI_BSSID_EXT_BLK, se6a_0);
	zx279133_woe_se_read_eram(eth, ZX279133_SE_WIFI_TID_BLK + 0, se67_0);
	zx279133_woe_se_read_eram(eth, ZX279133_SE_WIFI_TID_BLK + 8, se67_8);
	seq_printf(s,
		   "se64=%08x/%08x se65_0=%08x/%08x/%08x/%08x se65_1=%08x/%08x/%08x/%08x se68_0=%08x se68_16=%08x se6a=%08x/%08x se67_0=%08x/%08x se67_16=%08x/%08x\n",
		   se64[0], se64[1],
		   se65_0[0], se65_0[1], se65_0[2], se65_0[3],
		   se65_1[0], se65_1[1], se65_1[2], se65_1[3],
		   se68_0[0], se68_4[0],
		   se6a_0[0], se6a_0[1],
		   se67_0[0], se67_0[1],
		   se67_8[0], se67_8[1]);

	mutex_lock(&woe->lock);
	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		struct zx279133_woe_band *b = &woe->bands[i];
		struct net_device *ndev = rcu_access_pointer(b->ndev);
		u32 r = i == 0 ? ZX279133_WOE_BAND0_RING : ZX279133_WOE_BAND1_RING;

		seq_printf(s,
			   "band%d attached=%u active_mode=%u ring=%u ppu=0x%02x vdev=%u bank=%u btid=%u dev=%s tx_pool=%pad+%uK bp_wr=%u hw_tx_wr=0x%08x hw_tx_rd=0x%08x hw_rx_wr=0x%08x hw_rx_rd=0x%08x rxqm_in=%u rxqm_out=%u sop=%u eop=%u hw_bp_wr=0x%08x hw_bp_rd=0x%08x reclaim_ok=%lld oob=%lld np1_ok=%lld np1_drop=%lld rls_rec=%lld off_reclaim=%lld trap_ok=%lld trap_drop=%lld\n",
			   i, b->attached, b->active_mode, r, b->ppu_port,
			   b->vdev_id, b->bank_id, b->bssid_tid_addr,
			   ndev ? ndev->name : "none",
			   &b->tx_pool_paddr, b->tx_pool_size >> 10,
			   b->bp_wr_ptr,
			   woe_rd32(eth, ZX279133_WOE_REG_TX_RING_WR_PTR(r)),
			   woe_rd32(eth, ZX279133_WOE_REG_TX_RING_RD_PTR(r)),
			   woe_rd32(eth, ZX279133_WOE_REG_RX_RING_WR_PTR(r)),
			   woe_rd32(eth, ZX279133_WOE_REG_RX_RING_RD_PTR(r)),
			   woe_rd32(eth, ZX279133_WOE_REG_RXQM_RING_ENTER(r)) & 0xffff,
			   woe_rd32(eth, ZX279133_WOE_REG_RXQM_RING_EXIT(r)) & 0xffff,
			   woe_rd32(eth, ZX279133_WOE_REG_RXQM2SIPC_SOP(r)) & 0xffff,
			   woe_rd32(eth, ZX279133_WOE_REG_RXQM2SIPC_EOP(r)) & 0xffff,
			   woe_rd32(eth, ZX279133_IDM_REG_WOE_BP_WR_PTR(i)),
			   woe_rd32(eth, ZX279133_IDM_REG_WOE_BP_RD_PTR(i)),
			   atomic64_read(&b->tx_reclaim_ok),
			   atomic64_read(&b->tx_reclaim_oob),
			   atomic64_read(&b->rx_np1_ok),
			   atomic64_read(&b->rx_np1_drop),
			   atomic64_read(&b->rx_rls_recycled),
			   atomic64_read(&b->rx_offload_reclaim),
			   atomic64_read(&b->rx_trap_ok),
			   atomic64_read(&b->rx_trap_drop));
	}
	for (i = 0; i < ZX279133_WOE_MAX_STAS; i++) {
		struct zx279133_woe_sta *st = &woe->stas[i];

		if (!st->used)
			continue;
		seq_printf(s,
			   "sta[%d] band=%u vdev=%u ppu=0x%02x mac=%pM peer_id=%u tid=%u auth=%u z6e=(%u,%u,%u) z6b=%u(%u,%u,%u)\n",
			   i, st->band_id, st->vdev_id, st->ppu_port,
			   st->mac, st->peer_id, st->tid_addr, st->authorized,
			   st->z6e_blk, st->z6e_cell, st->z6e_addr,
			   st->z6b_valid, st->z6b_blk, st->z6b_cell, st->z6b_addr);
	}
	mutex_unlock(&woe->lock);
	return 0;
}
DEFINE_SHOW_ATTRIBUTE(zx279133_woe_debugfs);
#endif

static int zx279133_woe_netdev_notify(struct notifier_block *nb,
				      unsigned long event, void *ptr)
{
	struct zx279133_woe *woe = container_of(nb, struct zx279133_woe, netdev_nb);
	struct net_device *dev = netdev_notifier_info_to_dev(ptr);
	int i;

	/* The notifier already holds RTNL. Explicit sysfs unbind forgets the
	 * AP; unregister remembers its name for a same-radio recreation only.
	 */
	if (event == NETDEV_UNREGISTER) {
		zx279133_woe_unbind_netdev_locked(woe, dev, true);
	} else if (event == NETDEV_UP) {
		mutex_lock(&woe->lock);
		for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
			struct zx279133_woe_band *b = &woe->bands[i];

			if (!rcu_access_pointer(b->ndev) && b->netdev_name[0] &&
			    !strcmp(b->netdev_name, dev->name) &&
			    zx279133_woe_netdev_matches(b, dev))
				zx279133_woe_bind_netdev_locked(woe, b, dev);
		}
		mutex_unlock(&woe->lock);
	}
	/* Never veto netdev registration/open on an optional offload engine. */
	return NOTIFY_DONE;
}

static int zx279133_woe_reboot_notify(struct notifier_block *nb,
				      unsigned long action, void *data)
{
	struct zx279133_woe *woe = container_of(nb, struct zx279133_woe, reboot_nb);

	pr_emerg("zx279133-woe: reboot_notifier action=%lu hw_init=%u\n",
		 action, woe->hw_initialized);
	if (woe->hw_initialized) {
		zx279133_woe_hw_quiesce(woe->eth);
		woe->hw_initialized = false;
		pr_emerg("zx279133-woe: reboot_notifier quiesce done\n");
	}
	return NOTIFY_DONE;
}

int zx279133_woe_init(struct zx279133_eth *eth)
{
	struct zx279133_woe *woe;
	int ret;

	woe = devm_kzalloc(eth->dev, sizeof(*woe), GFP_KERNEL);
	if (!woe)
		return -ENOMEM;

	woe->eth = eth;
	woe->trap_qid = 16;
	woe->bssid_qid = 16;
	woe->desc_mode = 1;
	woe->tx_ring_field = 5;
	woe->tx_que_base = 0x1b1;
	woe->global_flags = 0x82;
	woe->sta_rsp6b_flags = 0x00;
	woe->rx_pkt_offset = 0x80;
	woe->sta_ba_flag = false;
	woe->rx_z6b_enable = woe_ul_offload;
	woe->np1_trap = !woe_ul_offload;
	set_bit(0, woe->tid_slot_used);
	set_bit(1, woe->tid_slot_used);
	mutex_init(&woe->lock);
	eth->woe = woe;
	WRITE_ONCE(g_zx279133_woe, woe);

	if (eth->ndev && eth->irqs[3] > 0) {
		netif_napi_add_weight(eth->ndev, &woe->rls_napi,
				      zx279133_woe_rls_poll, 64);
		ret = devm_request_irq(eth->dev, eth->irqs[3],
				       zx279133_woe_rls_irq, IRQF_NO_AUTOEN,
				       "zx279133-idm-rls", eth);
		if (ret) {
			dev_warn(eth->dev,
				 "zx279133-woe: failed to request IDM RLS IRQ %d: %d\n",
				 eth->irqs[3], ret);
			netif_napi_del(&woe->rls_napi);
		} else {
			woe->rls_irq_requested = true;
			/* Keep IDM RLS IRQ on CPU0 (5GHz MSI stays isolated on CPU1). */
			irq_set_affinity_and_hint(eth->irqs[3], cpumask_of(0));
		}
	}

	woe->reboot_nb.notifier_call = zx279133_woe_reboot_notify;
	woe->reboot_nb.priority = INT_MAX;
	if (!register_reboot_notifier(&woe->reboot_nb))
		woe->reboot_nb_registered = true;

	woe->netdev_nb.notifier_call = zx279133_woe_netdev_notify;
	if (!register_netdevice_notifier(&woe->netdev_nb))
		woe->netdev_nb_registered = true;

	ret = device_create_file(eth->dev, &dev_attr_woe_ctl);
	if (ret)
		dev_warn(eth->dev, "failed to create woe_ctl sysfs: %d\n", ret);

#ifdef CONFIG_DEBUG_FS
	woe->debugfs_entry = debugfs_create_file("zx279133-woe", 0400, NULL,
						 woe, &zx279133_woe_debugfs_fops);
#endif
	dev_info(eth->dev,
		 "ZX279133 WOE Lab bridge initialized (mode=%u ul_offload=%u rls_irq=%d)\n",
		 zx279133_woe_get_mode(), woe_ul_offload,
		 woe->rls_irq_requested ? eth->irqs[3] : -1);
	return 0;
}

void zx279133_woe_exit(struct zx279133_eth *eth)
{
	struct zx279133_woe *woe = eth ? eth->woe : NULL;
	int i;

	if (!woe)
		return;

	WRITE_ONCE(g_zx279133_woe, NULL);
	if (woe->netdev_nb_registered && system_state == SYSTEM_RUNNING) {
		unregister_netdevice_notifier(&woe->netdev_nb);
		woe->netdev_nb_registered = false;
	}
	if (woe->reboot_nb_registered && system_state == SYSTEM_RUNNING) {
		unregister_reboot_notifier(&woe->reboot_nb);
		woe->reboot_nb_registered = false;
	}
	if (woe->rls_irq_enabled)
		zx279133_woe_rls_disable_locked(woe);
	if (woe->rls_irq_requested) {
		irq_update_affinity_hint(eth->irqs[3], NULL);
		netif_napi_del(&woe->rls_napi);
		woe->rls_irq_requested = false;
	}
	if (woe->hw_initialized) {
		pr_emerg("zx279133-woe: exit quiesce start\n");
		zx279133_woe_hw_quiesce(eth);
		woe->hw_initialized = false;
		pr_emerg("zx279133-woe: exit quiesce done\n");
	}
	for (i = 0; i < ZX279133_WOE_MAX_BANDS; i++) {
		WRITE_ONCE(woe->bands[i].attached, false);
		woe->bands[i].active_mode = ZX279133_WOE_MODE_OFF;
		RCU_INIT_POINTER(woe->bands[i].ndev, NULL);
		WRITE_ONCE(woe->bands[i].rx_np1_cb, NULL);
		WRITE_ONCE(woe->bands[i].rx_np1_ctx, NULL);
		WRITE_ONCE(woe->bands[i].rx_rls_cb, NULL);
		WRITE_ONCE(woe->bands[i].rx_rls_ctx, NULL);
	}
	eth->woe = NULL;
}
