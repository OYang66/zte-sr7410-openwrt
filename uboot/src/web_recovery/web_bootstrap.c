/* Cold-boot Reset-key Web Recovery bootstrap for SR7410 6B3 U-Boot (0x840f8000) */
#include <stdint.h>
#include "web_recovery.h"
#include "web_bootstrap_bindings.h"

static void cp(uint8_t *d, const uint8_t *s, uint32_t n) { while (n--) *d++ = *s++; }
static uint64_t gd(void) { uint64_t p; __asm__ volatile("mov %0, x18" : "=r"(p)); return p; }

static void icache_sync(uint64_t a, uint64_t n) {
    uint64_t ctr, line, p, end = a + n;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    line = 4ull << ((ctr >> 16) & 15);
    for (p = a & ~(line - 1); p < end; p += line)
        __asm__ volatile("dc cvac, %0" :: "r"(p) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
    line = 4ull << (ctr & 15);
    for (p = a & ~(line - 1); p < end; p += line)
        __asm__ volatile("ic ivau, %0" :: "r"(p) : "memory");
    __asm__ volatile("dsb sy; isb" ::: "memory");
}

static uint32_t crc32_calc(const uint8_t *p, uint32_t n) {
    uint32_t c = 0xffffffffu;
    while (n--) {
        c ^= *p++;
        for (int b = 0; b < 8; b++)
            c = (c >> 1) ^ (0xedb88320u & (0u - (c & 1u)));
    }
    return ~c;
}

static int reset_held(void) {
    volatile uint32_t *di = (volatile uint32_t *)(uintptr_t)0x10d10014ull;
    return ((*di) & 1u) == 0u;
}

static void led_set(int red_on, int white_on) {
    volatile uint32_t *do_reg = (volatile uint32_t *)(uintptr_t)0x10d10060ull;
    uint32_t v = *do_reg;
    if (red_on)   v &= ~(1u << 11); else v |= (1u << 11);
    if (white_on) v &= ~(1u << 1);  else v |= (1u << 1);
    *do_reg = v;
}

int __attribute__((section(".text.prefix_boot"))) prefix_boot(void) {
    typedef int (*loop_fn)(void);
    typedef unsigned long (*timer_fn)(unsigned long);
    typedef void (*puts_fn)(const char *);
    typedef int (*web_fn)(void *, int, int, char *const []);

    uint64_t g = gd();
    if (g < 0xa0000000ull || g >= 0xc0000000ull) return 0;
    uint64_t base = *(volatile uint64_t *)(uintptr_t)(g + 0x70);
    if (base < 0xa0000000ull || base >= 0xc0000000ull) return 0;

    /* 1. Always restore native main_loop entry first so normal boot is 100% safe */
    cp((uint8_t *)(uintptr_t)(base + LOOP_OFFSET), original_loop, 16);
    icache_sync(base + LOOP_OFFSET, 16);

    /* 2. Verify embedded Web Recovery blob CRC32 before loading to 0x88000000 */
    const uint8_t *src = (const uint8_t *)(uintptr_t)WEB_BLOB_SOURCE;
    if (crc32_calc(src, WEB_BLOB_SIZE) != WEB_BLOB_CRC32)
        goto normal_boot;

    cp((uint8_t *)(uintptr_t)WEB_BLOB_DEST, src, WEB_BLOB_SIZE);
    icache_sync(WEB_BLOB_DEST, WEB_BLOB_SIZE);

    /* 3. Hook 'netdebug' command so serial console can also run 'netdebug' -> Web Recovery */
    *(volatile uint64_t *)(uintptr_t)(base + UB6B3_NETDEBUG_SLOT) = WEB_BLOB_DEST;
    icache_sync(base + UB6B3_NETDEBUG_SLOT, 8);

    /* 4. Check Reset button: 300ms debounce (no blink yet); blink starts ONLY once inside Web Recovery! */
    if (reset_held()) {
        timer_fn get_ms = (timer_fn)(uintptr_t)(base + UB6B3_GET_TIMER);
        puts_fn  say    = (puts_fn)(uintptr_t)(base + UB6B3_PUTS);
        uint32_t t0 = (uint32_t)get_ms(0);
        int held_ok = 1;
        while ((uint32_t)get_ms(0) - t0 < 300u) {
            if (!reset_held()) { held_ok = 0; break; }
        }
        if (held_ok) {
            led_set(0, 1); /* Solid WHITE immediately to signal Web Recovery entered */
            say("\n[SR7410] Reset held -> Entering Web Recovery at http://192.168.5.1/ ...\n");
            ((web_fn)(uintptr_t)WEB_BLOB_DEST)(0, 0, 0, 0);
        }
    }

    /* 5. If sr7410_boot=stock, patch pdt_getimgindex return in RAM to 0 (Stock A-slot)
     *    while keeping B-slot header & Web U-Boot 100% intact for future Reset recovery!
     */
    {
        typedef char *(*getenv_fn)(const char *);
        const char *bt = ((getenv_fn)(uintptr_t)(base + UB6B3_GETENV))("sr7410_boot");
        if (bt && bt[0] == 's' && bt[1] == 't' && bt[2] == 'o' && bt[3] == 'c' && bt[4] == 'k' && bt[5] == 0) {
            puts_fn say = (puts_fn)(uintptr_t)(base + UB6B3_PUTS);
            volatile uint32_t *patch = (volatile uint32_t *)(uintptr_t)(base + UB6B3_PDT_RET_PATCH);
            if (*patch == 0x2a1303e0u) { /* verify original 'mov w0, w19' before patching! */
                *patch = 0x52800000u;    /* 'mov w0, #0' -> boot Stock A-slot (slot 0) */
                icache_sync(base + UB6B3_PDT_RET_PATCH, 4);
                say("[SR7410] Boot target: Stock A-slot (Web U-Boot kept active on Reset)\n");
            }
        }
    }

normal_boot:
    return ((loop_fn)(uintptr_t)(base + LOOP_OFFSET))();
}
