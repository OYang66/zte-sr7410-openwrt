/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SR7410_WEB_QUALIFICATION_H
#define SR7410_WEB_QUALIFICATION_H
#include <string.h>

/* Issue 25: 8B4 recovery networking is NOT device-qualified. CRC32 and
 * embedded markers identify an image; they cannot prove DHCP/ARP/HTTP.
 * This is an installation gate only, never a shutdown of an existing rescue.
 */
static int sr7410_web_install_qualified(const char *profile_id)
{
    return profile_id && (!strcmp(profile_id, "6B3") || !strcmp(profile_id, "7B4"));
}
#endif
