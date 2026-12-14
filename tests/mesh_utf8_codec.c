/* SPDX-License-Identifier: GPL-2.0-only */
#include <stdio.h>
#include <string.h>
#include "utf8-text.h"
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

int main(void)
{
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) < 0)
        return 2;
#endif
    unsigned char buffer[4096];
    size_t length = fread(buffer, 1, sizeof(buffer), stdin);
    if (ferror(stdin) || !feof(stdin))
        return 2;
    return mesh_utf8_text((const char *)buffer, length) ? 0 : 1;
}
