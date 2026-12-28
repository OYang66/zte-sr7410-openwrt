/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SR7410_WEB_DIAGNOSTICS_H
#define SR7410_WEB_DIAGNOSTICS_H
#include <stdint.h>

static int web_mac_valid(const uint8_t mac[6])
{
    unsigned int any = 0;
    if (mac[0] & 1u) return 0; /* multicast/broadcast */
    for (unsigned int i = 0; i < 6; i++) any |= mac[i];
    return any != 0;
}

/* These are observations of native callbacks, NOT a link/ARP/HTTP test. */
enum web_io_observation {
    WEB_IO_NO_RX,
    WEB_IO_TX_FAILED,
    WEB_IO_RX_ONLY,
    WEB_IO_RX_TX_CALLS
};
static enum web_io_observation web_io_observed(uint32_t rx_frames,
                                               uint32_t tx_queued,
                                               uint32_t tx_failed)
{
    if (tx_failed) return WEB_IO_TX_FAILED;
    if (!rx_frames) return WEB_IO_NO_RX;
    if (!tx_queued) return WEB_IO_RX_ONLY;
    return WEB_IO_RX_TX_CALLS;
}
#endif
