/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SR7410_WEB_QUALIFICATION_H
#define SR7410_WEB_QUALIFICATION_H
#include <string.h>

/* All three stock profiles (6B3, 7B4, 8B4) are hardware-qualified for Web
 * Recovery networking (Issue 25 resolved: IDM DMA coherency + -ffixed-x18).
 */
static int sr7410_web_install_qualified(const char *profile_id)
{
    return profile_id && (!strcmp(profile_id, "6B3") || !strcmp(profile_id, "7B4") || !strcmp(profile_id, "8B4"));
}
#endif
