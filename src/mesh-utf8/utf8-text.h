/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef ZTE_MESH_UTF8_TEXT_H
#define ZTE_MESH_UTF8_TEXT_H

#include <stddef.h>
#include <stdint.h>

static int mesh_utf8_text(const char *text, size_t length)
{
    uint32_t code = 0, minimum = 0;
    unsigned int need = 0;
    size_t i;
    for (i = 0; i < length; i++) {
        unsigned int byte = (unsigned char)text[i];
        if (need == 0) {
            if (byte < 0x80) {
                if (byte < 0x20 || byte == 0x7f)
                    return 0;
            } else if (byte >= 0xc2 && byte <= 0xdf) {
                need = 1;
                code = byte - 0xc0;
                minimum = 0x80;
            } else if (byte >= 0xe0 && byte <= 0xef) {
                need = 2;
                code = byte - 0xe0;
                minimum = 0x800;
            } else if (byte >= 0xf0 && byte <= 0xf4) {
                need = 3;
                code = byte - 0xf0;
                minimum = 0x10000;
            } else {
                return 0;
            }
        } else {
            if (byte < 0x80 || byte > 0xbf)
                return 0;
            code = code * 64 + byte - 0x80;
            need--;
            if (need == 0 && (code < minimum || code > 0x10ffff ||
                (code >= 0xd800 && code <= 0xdfff) ||
                (code >= 0x80 && code <= 0x9f) || code == 0x2028 || code == 0x2029))
                return 0;
        }
    }
    return need == 0;
}

#endif
