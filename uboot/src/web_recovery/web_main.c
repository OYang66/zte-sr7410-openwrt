#include "web_recovery.h"
#include "web_diagnostics.h"

static struct web_runtime g_rt;
static uint8_t g_tx_frame[1536] __attribute__((aligned(64)));
static uint8_t g_saved_pkt_code[16];
static int g_pkt_hooked = 0;

typedef int (*void_int_fn)(void);
typedef unsigned long (*timer_fn)(unsigned long);
typedef void (*puts_fn)(const char *);
typedef int (*send_fn)(void *, int);
typedef int (*cmd_fn)(void *, int, int, char *const []);

static uint64_t g_gd = 0;
static uint64_t get_gd(void) { uint64_t p; __asm__ volatile("mov %0, x18" : "=r"(p)); return p; }
static void restore_gd(void) { if (g_gd) __asm__ volatile("mov x18, %0" :: "r"(g_gd) : "x18"); }
static uint64_t nat(uint32_t off) { restore_gd(); return g_rt.boot_base + off; }

static void dcache_clean(uint64_t a, uint64_t n) {
    uint64_t ctr, line, end = a + n;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    line = 4ull << ((ctr >> 16) & 15);
    for (a &= ~(line - 1); a < end; a += line)
        __asm__ volatile("dc cvac, %0" :: "r"(a) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
}

static void dcache_inval(uint64_t a, uint64_t n) {
    uint64_t ctr, line, end = a + n;
    if (!n) return;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    line = 4ull << ((ctr >> 16) & 15);
    for (a &= ~(line - 1); a < end; a += line)
        __asm__ volatile("dc ivac, %0" :: "r"(a) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
}

static void dcache_clean_inval(uint64_t a, uint64_t n) {
    uint64_t ctr, line, end = a + n;
    if (!n) return;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    line = 4ull << ((ctr >> 16) & 15);
    for (a &= ~(line - 1); a < end; a += line)
        __asm__ volatile("dc civac, %0" :: "r"(a) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
}

static void code_sync(uint64_t a, uint64_t n) {
    uint64_t ctr, line, p, end = a + n;
    dcache_clean(a, n);
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    line = 4ull << (ctr & 15);
    for (p = a & ~(line - 1); p < end; p += line)
        __asm__ volatile("ic ivau, %0" :: "r"(p) : "memory");
    __asm__ volatile("dsb sy; isb" ::: "memory");
}

void web_puts(const char *s) { ((puts_fn)(uintptr_t)nat(UB6B3_PUTS))(s); }
uint32_t web_now_ms(void) { return (uint32_t)((timer_fn)(uintptr_t)nat(UB6B3_GET_TIMER))(0); }

int web_eth_tx(const uint8_t *frame, uint32_t len) {
    if (len > sizeof(g_tx_frame)) return -1;
    for (uint32_t i = 0; i < len; i++) g_tx_frame[i] = frame[i];
    dcache_clean((uint64_t)(uintptr_t)g_tx_frame, len);
    int rc = ((send_fn)(uintptr_t)nat(UB6B3_ETH_SEND))(g_tx_frame, (int)len);
    if (rc < 0) {
        g_rt.diag_tx_failed++;
        if (g_rt.diag_tx_failed == 1) web_puts("[WEB] native eth_send returned an error\n");
    } else {
        g_rt.diag_tx_queued++;
    }
    return rc;
}

int web_nand_cmd(int argc, char *const argv[]) {
    return ((cmd_fn)(uintptr_t)nat(UB6B3_CMD_NAND_FN))((void *)(uintptr_t)nat(UB6B3_CMD_NAND_TBL), 0, argc, argv);
}

int web_set_boot_target(const char *val) {
    if (val && val[0]) {
        char *argv_set[3] = { "setenv", "sr7410_boot", (char *)val };
        ((cmd_fn)(uintptr_t)nat(UB6B3_CMD_SETENV_FN))((void *)(uintptr_t)nat(UB6B3_CMD_SETENV_TBL), 0, 3, argv_set);
    } else {
        char *argv_clr[2] = { "setenv", "sr7410_boot" };
        ((cmd_fn)(uintptr_t)nat(UB6B3_CMD_SETENV_FN))((void *)(uintptr_t)nat(UB6B3_CMD_SETENV_TBL), 0, 2, argv_clr);
    }
    char *argv_sav[1] = { "saveenv" };
    return ((cmd_fn)(uintptr_t)nat(UB6B3_CMD_SAVEENV_FN))((void *)(uintptr_t)nat(UB6B3_CMD_SAVEENV_TBL), 0, 1, argv_sav);
}

void web_do_reset(void) {
    char *argv[1] = { "reset" };
    ((cmd_fn)(uintptr_t)nat(UB6B3_CMD_RESET_FN))((void *)(uintptr_t)nat(UB6B3_CMD_RESET_TBL), 0, 1, argv);
}

int web_reset_pressed(void) {
    volatile uint32_t *di = (volatile uint32_t *)(uintptr_t)(ZX_GPIO0_BASE + ZX_GPIO_DI_OFF);
    return ((*di) & 1u) == 0u; /* Active low */
}

void web_led_set(int red_on, int white_on) {
    volatile uint32_t *do_reg = (volatile uint32_t *)(uintptr_t)(ZX_GPIO1_BASE + ZX_GPIO_DO_OFF);
    uint32_t v = *do_reg;
    /* Active low: bit 11 = RED, bit 1 = WHITE */
    if (red_on)   v &= ~(1u << 11); else v |= (1u << 11);
    if (white_on) v &= ~(1u << 1);  else v |= (1u << 1);
    *do_reg = v;
}

static void web_packet_hook(uint8_t *pkt, uint32_t len) {
#if defined(__aarch64__) && !defined(SR7410_HOST_TEST)
    uint64_t p = (uint64_t)(uintptr_t)pkt;
    if (p < 0x80000000ull || p >= 0xc0000000ull - 0x800u || len > 2048u) {
        return;
    }
    dcache_inval(p, len);
#endif
    g_rt.diag_rx_frames++;
    web_net_rx(&g_rt, pkt, len, web_now_ms());
}

static uint64_t web_idm_base(uint64_t g) {
    uint64_t b = *(volatile uint64_t *)(uintptr_t)(g + 0x110u);
    if (b >= 0x80000000ull && b <= 0xc0000000ull - 0x450000ull) return b;
    return 0;
}

static void web_idm_pre_init(uint64_t idm_base) {
    if (!idm_base) return;
    /* Clear stale TX/RX descriptor rings and flush entire IDM DMA pool before eth_init */
    for (uint64_t off = 0x8000ull; off < 0xe8000ull; off += 8ull) {
        *(volatile uint64_t *)(uintptr_t)(idm_base + off) = 0ull;
    }
    dcache_clean_inval(idm_base, 0x450000ull);
}

static void web_idm_post_init(uint64_t idm_base) {
    if (!idm_base) return;
    dcache_clean(idm_base, 0x2000ull);
    dcache_clean_inval(idm_base + 0x8000ull, 0xe0000ull);
}

static void web_idm_poll_rx(uint64_t idm_base) {
    int had_rx = 0;
    if (idm_base) {
        for (uint32_t q = 0; q < 12u; q++) {
            if (*(volatile uint32_t *)(uintptr_t)(0x192800c4ull + (uint64_t)q * 4ull) != 0u) {
                dcache_inval(idm_base + 0x28000ull + (uint64_t)q * 0x10000ull, 0x10000ull);
                had_rx = 1;
            }
        }
    }
    ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_RX))();
    if (idm_base && had_rx) {
        dcache_clean(idm_base, 0x2000ull);
    }
}

static void hook_packet_rx(void) {
    uint8_t *p = (uint8_t *)(uintptr_t)nat(UB6B3_PACKET_PROCESS);
    for (int i = 0; i < 16; i++) g_saved_pkt_code[i] = p[i];
    *(uint32_t *)p       = 0x58000050u; /* ldr x16, #8 */
    *(uint32_t *)(p + 4) = 0xd61f0200u; /* br x16 */
    *(uint64_t *)(p + 8) = (uint64_t)(uintptr_t)web_packet_hook;
    code_sync((uint64_t)(uintptr_t)p, 16);
    g_pkt_hooked = 1;
}

static void unhook_packet_rx(void) {
    if (!g_pkt_hooked) return;
    uint8_t *p = (uint8_t *)(uintptr_t)nat(UB6B3_PACKET_PROCESS);
    for (int i = 0; i < 16; i++) p[i] = g_saved_pkt_code[i];
    code_sync((uint64_t)(uintptr_t)p, 16);
    g_pkt_hooked = 0;
}

/* Entry point: can be called from U-Boot 'go 0x88000000' (argc, argv)
 * Use 'go 0x88000000 dry' for read-only dry-run verification!
 */
extern uint8_t __bss_start[], __bss_end[];

int __attribute__((section(".text.web_recovery_entry"))) web_recovery_entry(void *cmd, int flag, int argc, char *const argv[]) {
    (void)cmd; (void)flag;
    for (uint8_t *p = __bss_start; p < __bss_end; p++) *p = 0;
    uint64_t g = get_gd();
    if (g < 0xa0000000ull || g >= 0xc0000000ull - 0x78u) return -1;
    uint64_t base = *(volatile uint64_t *)(uintptr_t)(g + 0x70);
    if (base < 0xa0000000ull || base >= 0xc0000000ull) return -1;

    g_gd = g;
    g_rt.boot_base = base;
    g_rt.server_ip[0] = 192; g_rt.server_ip[1] = 168; g_rt.server_ip[2] = 5; g_rt.server_ip[3] = 1;
    g_rt.client_ip[0] = 192; g_rt.client_ip[1] = 168; g_rt.client_ip[2] = 5; g_rt.client_ip[3] = 2;
    g_rt.netmask[0]   = 255; g_rt.netmask[1]   = 255; g_rt.netmask[2]   = 255; g_rt.netmask[3] = 0;
    g_rt.upload_buf   = (uint8_t *)(uintptr_t)WEB_UPLOAD_BUF_ADDR;
    g_rt.upload_cap   = WEB_UPLOAD_BUF_CAP;
    g_rt.upload_len   = 0;
    g_rt.pending_action = WEB_ACT_NONE;
    g_rt.dry_run = (argc >= 2 && argv && argv[1] && argv[1][0] == 'd') ? 1u : 0u;

    web_puts("\n========================================\n");
    web_puts(" SR7410 U-Boot Web Recovery (192.168.5.1)\n");
    if (g_rt.dry_run) web_puts(" [MODE: DRY-RUN READ-ONLY]\n");
    web_puts(" Press Ctrl-C on serial to exit.\n");
    web_puts("========================================\n");

    uint64_t idm_base = web_idm_base(g);
    web_idm_pre_init(idm_base);

    web_puts("[WEB] stage: native net_init\n");
    ((void_int_fn)(uintptr_t)nat(UB6B3_NET_INIT))();
    web_puts("[WEB] stage: native eth_init\n");
    int rc = ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_INIT))();
    if (rc < 0) {
        web_puts("[WEB] eth_init failed!\n");
        return rc;
    }
    web_idm_post_init(idm_base);
    web_puts("[WEB] stage: IDM DMA cache coherency synced\n");

    uint64_t dev = *(volatile uint64_t *)(uintptr_t)nat(UB6B3_DEVICE_SLOT);
    if (dev >= 0x80000000ull && dev < 0xc0000000ull - 0x60u) {
        for (int i = 0; i < 6; i++) g_rt.server_mac[i] = *(volatile uint8_t *)(uintptr_t)(dev + 0x14 + i);
    } else {
        web_puts("[WEB] invalid native device pointer; protocol loop not started\n");
        ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_HALT))();
        return -1;
    }
    if (!web_mac_valid(g_rt.server_mac)) {
        web_puts("[WEB] invalid native MAC; protocol loop not started\n");
        ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_HALT))();
        return -1;
    }

    web_net_init(&g_rt);
    hook_packet_rx();
    web_puts("[WEB] protocol loop initialized; physical RX/TX and HTTP reachability unverified\n");

    uint32_t last_blink = web_now_ms();
    uint32_t last_diag = last_blink;
    int blink = 0;

    while (1) {
        web_idm_poll_rx(idm_base);
        uint32_t t = web_now_ms();
        web_net_tick(&g_rt, t);

        if (t - last_diag >= 5000u) {
            last_diag = t;
            switch (web_io_observed(g_rt.diag_rx_frames, g_rt.diag_tx_queued, g_rt.diag_tx_failed)) {
            case WEB_IO_NO_RX: web_puts("[WEB] diag: no frame reached RX hook\n"); break;
            case WEB_IO_TX_FAILED: web_puts("[WEB] diag: native TX callback failed\n"); break;
            case WEB_IO_RX_ONLY: web_puts("[WEB] diag: RX frames seen, no TX queued\n"); break;
            default: web_puts("[WEB] diag: RX/TX callbacks seen; protocol reachability still unverified\n"); break;
            }
        }

        if (t - last_blink >= 350u) {
            last_blink = t;
            blink = !blink;
            web_led_set(blink, !blink);
        }

        if (g_rt.pending_action != WEB_ACT_NONE) {
            /* Drain a few ms so browser receives final HTTP ACK/FIN cleanly */
            uint32_t wait_end = web_now_ms() + 600u;
            while (web_now_ms() < wait_end) {
                web_idm_poll_rx(idm_base);
            }
            enum web_pending_action act = g_rt.pending_action;
            g_rt.pending_action = WEB_ACT_NONE;

            if (act == WEB_ACT_FLASH_B) {
                web_puts("[WEB] action: FLASH_B (unhook + eth_halt)\n");
                unhook_packet_rx();
                ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_HALT))();
                web_puts("[WEB] eth_halt done, calling web_flash_b_slot\n");
                char msg[160];
                int frc = web_flash_b_slot(g_rt.upload_buf, g_rt.upload_len, web_geom_6b3(), (int)g_rt.dry_run, msg, sizeof(msg));
                web_puts(msg); web_puts("\n");
                if (frc == 0 && !g_rt.dry_run) {
                    web_set_boot_target(0); /* Boot newly flashed B-slot ImmortalWrt */
                    web_do_reset();
                }
                /* Re-enter Web UI if dry-run or flash error */
                ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_INIT))();
                hook_packet_rx();
            } else if (act == WEB_ACT_BOOT_STOCK_KEEP) {
                unhook_packet_rx();
                ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_HALT))();
                if (!g_rt.dry_run) {
                    web_puts("[WEB] Setting sr7410_boot=stock (keeping Web U-Boot)...\n");
                    web_set_boot_target("stock");
                    web_do_reset();
                } else {
                    web_puts("[WEB] DRY-RUN boot-stock skipped.\n");
                    ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_INIT))();
                    hook_packet_rx();
                }
            } else if (act == WEB_ACT_BOOT_OPENWRT) {
                unhook_packet_rx();
                ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_HALT))();
                if (!g_rt.dry_run) {
                    web_puts("[WEB] Clearing sr7410_boot (booting B-slot ImmortalWrt)...\n");
                    web_set_boot_target(0);
                    web_do_reset();
                } else {
                    web_puts("[WEB] DRY-RUN boot-openwrt skipped.\n");
                    ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_INIT))();
                    hook_packet_rx();
                }
            } else if (act == WEB_ACT_RESTORE_STOCK) {
                unhook_packet_rx();
                ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_HALT))();
                char msg[160];
                if (!g_rt.dry_run) web_set_boot_target(0);
                int rrc = web_restore_stock_a(web_geom_6b3(), (int)g_rt.dry_run, msg, sizeof(msg));
                web_puts(msg); web_puts("\n");
                if (rrc == 0 && !g_rt.dry_run) {
                    web_do_reset();
                }
                ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_INIT))();
                hook_packet_rx();
            } else if (act == WEB_ACT_REBOOT) {
                unhook_packet_rx();
                ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_HALT))();
                if (!g_rt.dry_run) web_do_reset();
                else { web_puts("[WEB] DRY-RUN reboot skipped.\n"); break; }
            }
        }

        if (((void_int_fn)(uintptr_t)nat(UB6B3_CTRL_C))()) {
            web_puts("\n[WEB] Ctrl-C received, exiting.\n");
            break;
        }
    }

    unhook_packet_rx();
    ((void_int_fn)(uintptr_t)nat(UB6B3_ETH_HALT))();
    return 0;
}
