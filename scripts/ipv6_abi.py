# SPDX-License-Identifier: GPL-2.0-only
"""Probe kernel/module layout using the SAME generated headers as the build."""
from pathlib import Path
import json
import re
import shlex
import subprocess


PROBE_SOURCE = r'''
#include <linux/netdevice.h>
#include <linux/ipv6.h>
#include <linux/skbuff.h>
#include <net/if_inet6.h>
#include <net/ipv6_frag.h>
#include <net/net_namespace.h>
#define FIELD(type, field, name) const unsigned long name = __builtin_offsetof(type, field)
FIELD(struct net_device, ip6_ptr, net_device_ip6_ptr);
FIELD(struct inet6_dev, stats.ipv6, inet6_dev_stats_ipv6);
FIELD(struct frag_queue, iif, frag_queue_iif);
FIELD(struct net, mib.ipv6_statistics, net_mib_ipv6_statistics);
const unsigned long sk_buff_size = sizeof(struct sk_buff);
const unsigned long inet6_dev_size = sizeof(struct inet6_dev);
'''


def probe_layout(kernel, output, cross='aarch64-linux-gnu-'):
    """Do not run make/configure here: that could silently replace the headers."""
    kernel, output = Path(kernel).resolve(), Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    command_file = kernel / 'net/ipv6/netfilter/.nf_conntrack_reasm.o.cmd'
    line = command_file.read_text().splitlines()[0]
    if ':=' not in line:
        raise ValueError('Missing saved compiler command for nf_conntrack_reasm')
    args = shlex.split(line.split(':=', 1)[1])
    if not args or Path(args[0]).name != cross + 'gcc':
        raise ValueError('Unexpected compiler; refusing to execute saved command')
    # Only compiler argv, never shell evaluation of a .cmd file.
    args = [x for x in args if not x.startswith('-Wp,-MMD,')]
    index = args.index('-c')
    source, assembly = output / 'layout.c', output / 'layout.s'
    source.write_text(PROBE_SOURCE)
    subprocess.run(args[:index] + ['-S', '-o', str(assembly), str(source)],
                   cwd=kernel, check=True, capture_output=True)
    values = {name: int(value) for name, value in
              re.findall(r'^([a-z][a-z0-9_]+):\s*\n\s*\.xword\s+(\d+)',
                         assembly.read_text(), re.M)}
    required = {'net_device_ip6_ptr', 'inet6_dev_stats_ipv6', 'frag_queue_iif',
                'net_mib_ipv6_statistics', 'sk_buff_size', 'inet6_dev_size'}
    if set(values) != required:
        raise ValueError('Incomplete layout probe')
    (output / 'layout.json').write_text(json.dumps(values, indent=2) + '\n')
    return values


def verify_expire_access(module, layout, cross='aarch64-linux-gnu-'):
    """Check the exact device and per-net MIB accesses; vermagic is insufficient."""
    result = subprocess.run([cross + 'objdump', '-dr',
                             '--disassemble=nf_ct_frag6_expire', str(module)],
                            check=True, capture_output=True, text=True)
    text = result.stdout
    loads = [int(n, 0) for n in re.findall(
        r'\bldr\s+x\d+,\s*\[x\d+,\s*#(0x[0-9a-f]+|\d+)\]', text)]
    expected = [layout['net_device_ip6_ptr'], layout['inet6_dev_stats_ipv6'],
                layout['net_mib_ipv6_statistics']]
    if 'nf_ct_frag6_expire>:' not in text or 'dev_get_by_index_rcu' not in text:
        raise ValueError('Missing expiry function/device lookup')
    # The two counters must use the same per-device and per-net layouts.
    # Verify their ordered three-load sequence twice, not arbitrary constants.
    count = sum(loads[i:i+3] == expected for i in range(len(loads)-2))
    if count != 2:
        raise ValueError(f'IPv6 expiry ABI mismatch: expected two {expected} sequences, got {count}')
    return text
