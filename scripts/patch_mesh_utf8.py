"""Patch a pinned ZTE Mesh source copy without editing downloaded reference files.

Usage: python -I scripts/patch_mesh_utf8.py <reference-directory> <new-output-directory>
The caller must verify the reference commit before using this patch.
"""
import hashlib
from pathlib import Path
import shutil
import sys

EXPECTED = 'f98c7138393280ee76bdc3ec30c456d6bf6370e47436ce805c6197b018d3fe81'
REPO = Path(__file__).resolve().parents[1]


def patch(reference, destination):
    source = reference / 'controller-service.c'
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != EXPECTED:
        raise RuntimeError('controller-service.c does not match the pinned upstream source')
    shutil.copytree(reference, destination)
    text = raw.decode('utf-8')
    text = text.replace('#include "controller-service.h"', '#include "controller-service.h"\n#include "utf8-text.h"', 1)
    old = '    buffer[bytes] = 0;'
    if text.count(old) != 1:
        raise RuntimeError('Unexpected config buffer structure')
    text = text.replace(old, "    if (memchr(buffer, '\\0', (size_t)bytes))\n        reject(__LINE__);\n" + old, 1)
    start = text.index('static int set_text(')
    end = text.index('\nstatic int parse_acl_policy', start)
    original = text[start:end]
    added = original.replace('static int set_text(', 'static int set_utf8_text(', 1).replace('!printable(value, bytes)', '!mesh_utf8_text(value, bytes)', 1)
    text = text[:end] + '\n' + added + text[end:]
    replacements = {
        'set_text(config->profiles[radio].ssid,': 'set_utf8_text(config->profiles[radio].ssid,',
        'set_text(config->bss_ssid[radio][slot],': 'set_utf8_text(config->bss_ssid[radio][slot],',
        'bytes > 8 || !printable(equals, bytes)': 'bytes > 8 || !mesh_utf8_text(equals, bytes)',
    }
    for old, new in replacements.items():
        if text.count(old) != 1:
            raise RuntimeError('Unexpected upstream structure: ' + old)
        text = text.replace(old, new, 1)
    (destination / 'controller-service.c').write_text(text, encoding='utf-8', newline='\n')
    bridge = destination / 'mesh-bridge.c'
    if bridge.exists():
        if hashlib.sha256(bridge.read_bytes()).hexdigest() != 'db82265d4aef236c8cad5e2dd25d2afd66be3765442f58bb692ecec53c4708aa':
            raise RuntimeError('mesh-bridge.c does not match the pinned upstream source')
        text_bridge = bridge.read_text(encoding='utf-8')
        text_bridge = text_bridge.replace('#include "mesh-bridge.h"', '#include "mesh-bridge.h"\n#include "utf8-text.h"', 1)
        start_bridge = text_bridge.index('static int ascii_slot(')
        end_bridge = text_bridge.index('\nint mb_validate', start_bridge)
        added = '''
static int utf8_slot(const char *p, unsigned int used, unsigned int total)
{
    unsigned int i;
    if (used >= total || !mesh_utf8_text(p, used))
        return -1;
    for (i = used; i < total; i++)
        if (p[i])
            return -1;
    return 0;
}
'''
        text_bridge = text_bridge[:end_bridge] + added + text_bridge[end_bridge:]
        text_bridge = text_bridge.replace('ascii_slot(p->ssid,', 'utf8_slot(p->ssid,', 1)
        text_bridge = text_bridge.replace('ascii_slot(suffix,', 'utf8_slot(suffix,', 1)
        bridge.write_text(text_bridge, encoding='utf-8', newline='\n')
    agent = destination / 'agent-sync.c'
    if agent.exists():
        if hashlib.sha256(agent.read_bytes()).hexdigest() != 'c7dc37c18397611e7c4079937b5e2cb8d9de9f8939e18c5dbd23657c5fbec902':
            raise RuntimeError('agent-sync.c does not match the pinned upstream source')
        text_agent = agent.read_text(encoding='utf-8')
        text_agent = text_agent.replace('#include "agent-sync.h"', '#include "agent-sync.h"\n#include "utf8-text.h"', 1)
        old = '            copy_text(row->ssid, sizeof(row->ssid), (const char *)cfg + ssid.offset, sizeof(row->ssid) - 1, NULL);'
        new = '''            {
                const char *name = (const char *)cfg + ssid.offset;
                size_t length = strnlen(name, sizeof(row->ssid));
                if (length == 0 || length >= sizeof(row->ssid) || !mesh_utf8_text(name, length))
                    continue;
                memcpy(row->ssid, name, length + 1);
            }'''
        if text_agent.count(old) != 1:
            raise RuntimeError('Unexpected agent SSID copy structure')
        text_agent = text_agent.replace(old, new, 1)
        old = '        if (!row->readable)\n            continue;'
        new = '''        if (!row->readable)
            continue;
        size_t ssid_len = strnlen(row->ssid, sizeof(row->ssid));
        if (ssid_len == 0 || ssid_len >= sizeof(row->ssid) ||
            !mesh_utf8_text(row->ssid, ssid_len))
            return -1;'''
        if text_agent.count(old) != 1:
            raise RuntimeError('Unexpected agent plan structure')
        text_agent = text_agent.replace(old, new, 1)
        text_agent = text_agent.replace('plan_text(ssid, sizeof(ssid), row->ssid)', 'row->ssid', 1)
        text_agent = text_agent.replace('char ssid[sizeof(rows[0].ssid) + 1], key[AGENT_SYNC_KEY_BYTES + 1];', 'char key[AGENT_SYNC_KEY_BYTES + 1];', 1)
        agent.write_text(text_agent, encoding='utf-8', newline='\n')
    shutil.copyfile(REPO / 'src/mesh-utf8/utf8-text.h', destination / 'utf8-text.h')
    return text


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    patch(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    print('PINNED_MESH_UTF8_SOURCE_PATCHED')
