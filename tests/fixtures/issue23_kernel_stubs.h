/* SPDX-License-Identifier: GPL-2.0-only
 * Minimal host harness, NOT a kernel implementation or hardware emulator. */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <stddef.h>
#include <errno.h>
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#define IFNAMSIZ 16
#define ZX279133_WOE_MAX_BANDS 2
#define ZX279133_WOE_MODE_TX_ONLY 2
#define NL80211_IFTYPE_AP 3
#define NETREG_REGISTERED 1
#define NETDEV_REGISTER 1
#define NETDEV_UNREGISTER 2
#define NETDEV_UP 3
#define NOTIFY_DONE 0
#define SYSTEM_RUNNING 1
#define ATH12K_DBG_MAC 0
#define WMI_HOST_WLAN_2GHZ_CAP 1
#define WMI_HOST_WLAN_5GHZ_CAP 2
#define WMI_PDEV_PARAM_TXPOWER_LIMIT2G 10
#define WMI_PDEV_PARAM_TXPOWER_LIMIT5G 11
#define GFP_KERNEL 0
#define FLOW_BLOCK_BIND 1
#define FLOW_BLOCK_UNBIND 2
#define FLOW_BLOCK_BINDER_TYPE_CLSACT_INGRESS 1
#define TC_SETUP_FT 1
#define READ_ONCE(x) (x)
#define EXPORT_SYMBOL_GPL(x)
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))
#define rcu_access_pointer(p) (p)
#define rcu_assign_pointer(p, v) ((p) = (v))
#define RCU_INIT_POINTER(p, v) ((p) = (v))
#define clamp_t(t, v, lo, hi) ((t)(v) < (t)(lo) ? (t)(lo) : ((t)(v) > (t)(hi) ? (t)(hi) : (t)(v)))
#define min(a,b) ((a) < (b) ? (a) : (b))
#define strscpy(d,s,n) snprintf(d,n,"%s",s)
#define kzalloc(n,f) calloc(1,n)
#define kfree(p) free(p)
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define dev_info(dev,...) ((void)(dev))
#define ath12k_dbg(ab, mask,...) ((void)(ab))
static int warnings;
#define ath12k_warn(ab,...) ((void)(ab), warnings++)
#define lockdep_assert_wiphy(w) ((void)(w))
struct device { struct device *parent; };
struct wiphy { struct device dev; };
struct wireless_dev { int iftype; struct wiphy *wiphy; };
static int init_net, other_net;
struct net_device { char name[IFNAMSIZ]; int reg_state; int *net; struct wireless_dev *ieee80211_ptr; u8 dev_addr[6]; };
#define dev_net(d) ((d)->net)
#define wiphy_dev(w) ((w)->dev.parent)
struct notifier_block { int unused; };
struct zx279133_eth { struct device *dev; };
struct zx279133_woe_band { bool attached; u8 band_id, active_mode, bank_id, vdev_id; u16 ppu_port; struct net_device *ndev; char netdev_name[IFNAMSIZ]; struct { struct device *wifi_dev; } wifi; };
struct zx279133_woe { int lock; struct zx279133_eth *eth; struct notifier_block netdev_nb; struct zx279133_woe_band bands[2]; };
static struct zx279133_woe *g_zx279133_woe;
static int system_state = SYSTEM_RUNNING;
static int rtnl_depth, flushes, programs, rcu_syncs;
static void rtnl_lock(void) { assert(!rtnl_depth); rtnl_depth++; }
static void rtnl_unlock(void) { assert(rtnl_depth == 1); rtnl_depth--; }
static void mutex_lock(int *m) { assert(!*m); *m = 1; }
static void mutex_unlock(int *m) { assert(*m == 1); *m = 0; }
static void synchronize_rcu(void) { assert(rtnl_depth == 1); rcu_syncs++; }
static unsigned int zx279133_offload_flush_ppu(struct zx279133_eth *eth, u16 port) { (void)eth; assert(port); assert(!g_zx279133_woe->lock); assert(rtnl_depth == 1); flushes++; return 1; }
static void zx279133_woe_se_program_band_locked(struct zx279133_woe *w, struct zx279133_woe_band *b, bool valid) { assert(w->lock); assert(valid ? b->ndev != NULL : b->ndev == NULL); programs++; }
#define netdev_notifier_info_to_dev(p) ((struct net_device *)(p))
struct ath12k_base { int unused; };
struct ath12k_link_vif { int txpower; };
struct ath12k_pdev { struct { unsigned int supported_bands; } cap; unsigned int pdev_id; };
struct ath12k { struct ath12k_base *ab; struct ath12k_pdev *pdev; u32 min_tx_power, max_tx_power, txpower_limit_2g, txpower_limit_5g; struct ath12k_link_vif links[4]; int nlinks, arvifs; };
struct ieee80211_hw { void *wiphy; };
struct ieee80211_vif { int type; };
enum tc_setup_type { OTHER_TC = 0, FT_TC = TC_SETUP_FT };
static struct ieee80211_hw hw;
#define ath12k_ar_to_hw(ar) (&hw)
#define list_for_each_entry(p, head, member) for (int i = 0; i < ar->nlinks && ((p) = &ar->links[i]); i++)
static int wmi_calls, fail_wmi;
static u32 last_value;
static int ath12k_wmi_pdev_set_param(struct ath12k *a, u32 p, int value, u32 id) { (void)a; (void)p; (void)id; last_value = value; wmi_calls++; return fail_wmi ? -EIO : 0; }
struct list_head { int unused; };
struct flow_block { int unused; };
struct flow_block_offload { int binder_type, command; struct flow_block *block; struct list_head *driver_block_list; };
struct zx279133_flow_offload { struct zx279133_eth *eth; struct list_head block_cb_list; };
struct zx279133_flow_block { struct zx279133_flow_offload *offload; struct net_device *ndev; struct flow_block *fblock; };
struct flow_block_cb { struct net_device *dev; struct flow_block *block; struct zx279133_flow_block *priv; int refs; struct list_head driver_list; };
static struct zx279133_flow_offload *g_zx279133_flow_offload;
static struct flow_block_cb *callbacks[4];
static int allocation_failure, cleared_blocks;
static void zx279133_flow_block_cb(void) {}
static void zx279133_flow_block_release(void *p) { free(p); }
static struct flow_block_cb *flow_block_cb_lookup(struct flow_block *f, void (*cb)(void), struct net_device *d) { (void)cb; for (int i=0;i<4;i++) if (callbacks[i] && callbacks[i]->block==f && callbacks[i]->dev==d) return callbacks[i]; return NULL; }
static struct flow_block_cb *flow_block_cb_alloc(void (*cb)(void), struct net_device *dev, struct zx279133_flow_block *priv, void (*release)(void *)) { (void)cb; (void)release; if (allocation_failure) return (void *)(intptr_t)-ENOMEM; struct flow_block_cb *r=calloc(1,sizeof(*r)); assert(r); r->dev=dev; r->priv=priv; return r; }
static void flow_block_cb_incref(struct flow_block_cb *p) { p->refs++; }
static int flow_block_cb_decref(struct flow_block_cb *p) { return --p->refs; }
static void flow_block_cb_add(struct flow_block_cb *p, struct flow_block_offload *f) { p->block=f->block; for (int i=0;i<4;i++) if (!callbacks[i]) { callbacks[i]=p; return; } assert(0); }
/* Kernel remove defers release until the driver has unlinked driver_list. */
static struct flow_block_cb *removed_cb;
static void flow_block_cb_remove(struct flow_block_cb *p, struct flow_block_offload *f) { (void)f; for (int i=0;i<4;i++) if(callbacks[i]==p) callbacks[i]=NULL; removed_cb=p; }
static void list_add_tail(struct list_head *a, struct list_head *b) { (void)a; (void)b; }
static void list_del(struct list_head *p) { (void)p; assert(removed_cb); zx279133_flow_block_release(removed_cb->priv); free(removed_cb); removed_cb=NULL; }
static bool zx279133_flow_block_bound(struct zx279133_flow_offload *o, struct flow_block *b) { (void)o; for (int i=0;i<4;i++) if(callbacks[i] && callbacks[i]->block==b) return true; return false; }
static void zx279133_flow_entries_clear_block(struct zx279133_flow_offload *o, struct flow_block *b) { (void)o;(void)b; cleared_blocks++; }
