"""Execute actual conntrack ucode with private file fixtures; no router access."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
UCODE = os.environ.get('SR7410_UCODE') or shutil.which('ucode')
LIB = os.environ.get('SR7410_UCODE_LIB', '/usr/lib/ucode/*.so')
SOURCE = REPO / 'files/usr/share/ucode/luci/sr7410_conntrack.uc'

LINE = ('ipv4 2 udp 17 29 src=192.0.2.1 dst=198.51.100.2 sport=1234 dport=443 '
        'packets=2 bytes=120 src=198.51.100.2 dst=192.0.2.1 sport=443 dport=1234 '
        'packets=3 bytes=180 [ASSURED] mark=0 use=1\n')

@unittest.skipUnless(UCODE, 'ucode runtime required')
class ConntrackRuntime(unittest.TestCase):
    def run_case(self, lines, *, total=15000, repeats=1, advance=0, read_error=False,
                 missing=False, clock_step=0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'lines.json').write_text(json.dumps(lines))
            fake = f'''
import {{ readfile as read }} from 'fs';
let lines = json(read({json.dumps(str(root / 'lines.json'))}));
export let stats = {{ opens: 0, reads: 0, closes: 0 }};
export function readfile(path, size) {{ return {json.dumps(str(total))}; }};
export function open(path, mode) {{
 stats.opens++;
 if ({str(missing).lower()}) return null;
 let i = 0;
 return {{ read: function(mode) {{ stats.reads++; if ({str(read_error).lower()}) die('fixture read failure'); return lines[i++]; }},
           close: function() {{ stats.closes++; }} }};
}};
'''
            (root / 'fake.uc').write_text(fake)
            source = SOURCE.read_text().replace("from 'fs'", f"from {json.dumps(str(root / 'fake.uc'))}")
            source = source.replace('let t = clock(true);', f'let t = [0, mock_now * 1000000]; mock_now += {clock_step};')
            source = source.replace('let cached = null;', 'let mock_now = 10000;\nexport function advance(ms) { mock_now += ms; };\nlet cached = null;')
            (root / 'snapshot.uc').write_text(source)
            runner = f'''import {{ conntrack_snapshot, advance }} from {json.dumps(str(root / 'snapshot.uc'))};
import {{ stats }} from {json.dumps(str(root / 'fake.uc'))};
let results=[];for(let i=0;i<{repeats};i++) {{ advance({advance});push(results,conntrack_snapshot()); }}
print(sprintf('%J',{{results,stats}}));'''
            (root / 'run.uc').write_text(runner)
            run = subprocess.run([UCODE, '-L', LIB, str(root / 'run.uc')],
                                 capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)

    def test_real_fs_large_table_is_bounded_and_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            table = root / 'conntrack'
            table.write_text(LINE * 15000)
            count = root / 'count'
            count.write_text('15000\n')
            source = SOURCE.read_text().replace('/proc/net/nf_conntrack', str(table)).replace('/proc/sys/net/netfilter/nf_conntrack_count', str(count))
            (root / 'snapshot.uc').write_text(source)
            runner = f'''import {{ conntrack_snapshot }} from {json.dumps(str(root / 'snapshot.uc'))};
let a=conntrack_snapshot(),b=conntrack_snapshot();print(sprintf('%J',{{a,b}}));'''
            (root / 'run.uc').write_text(runner)
            result = subprocess.run([UCODE, '-L', LIB, str(root / 'run.uc')], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            response = json.loads(result.stdout)
            self.assertEqual(response['a']['total'], 15000)
            self.assertTrue(response['a']['truncated'])
            self.assertIn(response['a']['reason'], ('entry_limit', 'time_limit', 'reply_limit'))
            self.assertGreater(len(response['a']['result']), 0)
            self.assertLessEqual(len(response['a']['result']), 256)
            self.assertTrue(response['b']['cached'])
            self.assertLess(len(json.dumps(response['a'])), 98304)

    def test_15000_connections_reply_bounded_and_cached(self):
        result = self.run_case([LINE] * 15000, repeats=20)
        self.assertEqual(result['stats'], {'opens':1, 'reads':256, 'closes':1})
        self.assertEqual(len(result['results'][0]['result']), 256)
        self.assertTrue(result['results'][0]['truncated'])
        self.assertTrue(result['results'][-1]['cached'])
        self.assertLess(len(json.dumps(result['results'][0])), 98304)

    def test_100000_skipped_entries_scan_bounded(self):
        result = self.run_case([LINE.replace('[ASSURED]', 'TIME_WAIT')] * 100000)
        self.assertEqual(result['stats']['reads'], 2048)
        self.assertEqual(result['results'][0]['reason'], 'scan_limit')

    def test_complete_table_preserves_original_tuple_and_both_counters(self):
        result = self.run_case([LINE], total=1)['results'][0]
        entry = result['result'][0]
        self.assertEqual(entry['src'], '192.0.2.1')
        self.assertEqual(entry['sport'], 1234)
        self.assertEqual(entry['bytes'], 300)
        self.assertEqual(entry['packets'], 5)
        self.assertFalse(result['truncated'])

    def test_offload_entries_not_silently_hidden(self):
        result = self.run_case([LINE.replace('[ASSURED]', '[HW_OFFLOAD]')])
        self.assertTrue(result['results'][0]['result'][0]['offloaded'])

    def test_ipv6_and_no_final_newline(self):
        line = LINE.replace('ipv4 2', 'ipv6 10').replace('192.0.2.1', '2001:db8::1').replace('198.51.100.2', '2001:db8::2').rstrip('\n')
        result = self.run_case([line])
        self.assertEqual(result['results'][0]['result'][0]['layer3'], 'ipv6')

    def test_malformed_and_long_lines_ignored(self):
        result = self.run_case(['bad\n', 'x' * 5000, LINE.replace('bytes=120', 'bytes=bad'), LINE])
        self.assertEqual(len(result['results'][0]['result']), 1)

    def test_monotonic_time_budget(self):
        result = self.run_case([LINE] * 15000, clock_step=50)
        self.assertEqual(result['results'][0]['reason'], 'time_limit')
        self.assertLess(result['stats']['reads'], 10)

    def test_cache_expires_and_fd_closed_each_scan(self):
        result = self.run_case([LINE], repeats=3, advance=11000)
        self.assertEqual(result['stats']['opens'], 3)
        self.assertEqual(result['stats']['closes'], 3)

    def test_missing_proc_never_runs_netlink_dump(self):
        result = self.run_case([], missing=True)
        self.assertFalse(result['results'][0]['available'])
        self.assertEqual(result['stats']['reads'], 0)
        self.assertNotIn('popen', SOURCE.read_text())

    def test_read_error_still_closes_fd(self):
        result = self.run_case([LINE], read_error=True)
        self.assertEqual(result['stats']['closes'], 1)
        self.assertEqual(result['results'][0]['reason'], 'read_error')


class RpcdIntegration(unittest.TestCase):
    @unittest.skipUnless(UCODE, 'ucode runtime required')
    def test_complete_rpc_plugin_closes_stats_pipe_on_parse_failure(self):
        # Execute the complete plugin, stub only platform imports and fs paths.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake = root / 'fake.uc'
            fake.write_text('''
export let stats = { closed: 0 };
export let stdin = null;
export function access() { return false; };
export function dirname() { return ''; };
export function basename(x) { return x; };
export function open() { return null; };
export function popen() { return { read: function() { return 'invalid-json'; }, close: function() { stats.closed++; } }; };
export function glob() { return []; };
export function lsdir() { return []; };
export function readfile() { return ''; };
export function writefile() { return true; };
export function stat() { return null; };
export function readlink() { return ''; };
export function realpath(x) { return x; };
export function error() { return 'fixture'; };
export function cursor() { return {}; };
export function init_list() { return []; };
export function init_index() { return []; };
export function init_enabled() { return false; };
export function init_action() { return false; };
export function process_list() { return []; };
export function conntrack_snapshot() { return { result:[], total:15000, truncated:true }; };
export let revision = 'fixture';
export let branch = 'fixture';
export function statvfs() { return {}; };
export function uname() { return {}; };
export function connect() { return {}; };
export default {};
''')
            plugin = (REPO / 'files/usr/share/rpcd/ucode/luci').read_text()
            plugin = re.sub(r"from '[^']+'", 'from ' + json.dumps(str(fake)), plugin)
            runner = "import { stats as fixture_stats } from " + json.dumps(str(fake)) + ";\n" + plugin + "\nlet s=methods.getRealtimeStats.call({args:{mode:'conntrack'}}); let c=methods.getConntrackList.call({}); print(sprintf('%J', {s,c,closed:fixture_stats.closed}));\n"
            # rpcd scripts return their signature; remove only that final return
            # so standalone CLI tests can invoke exported endpoint handlers.
            runner = runner.replace('return { luci: methods };', '')
            (root/'run.uc').write_text(runner)
            result = subprocess.run([UCODE, '-L', LIB, str(root/'run.uc')], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            value = json.loads(result.stdout)
            self.assertIn('error', value['s'])
            self.assertEqual(value['closed'], 1)
            self.assertEqual(value['c']['total'], 15000)

    def test_existing_endpoint_uses_bounded_snapshot(self):
        source = (REPO / 'files/usr/share/rpcd/ucode/luci').read_text()
        body = re.search(r'getConntrackList: \{(.*?)\n\t\},', source, re.S).group(1)
        self.assertIn('conntrack_snapshot()', body)
        self.assertNotIn('conntrack_list()', body)
        self.assertIn("from 'luci.sr7410_conntrack'", source)

    def test_sync_runs_before_service_and_retry_has_backoff(self):
        source = (REPO / 'files/etc/init.d/rpcd').read_text()
        self.assertLess(source.index('/usr/libexec/sr7410-rpcd-sync'), source.index('procd_open_instance'))
        self.assertIn('respawn 3600 10 0', source)
        self.assertNotRegex(source, r'(?m)^\s*(?:/sbin/)?reboot\b')
        self.assertIn('${socket:+-s "$socket"}', source)

    def test_rom_sync_is_atomic_and_keeps_credentials(self):
        source = (REPO / 'files/usr/libexec/sr7410-rpcd-sync').read_text()
        self.assertIn('mktemp', source)
        self.assertIn('mv -f', source)
        self.assertNotIn('etc/config/', source)
        self.assertNotIn('etc/shadow', source)

if __name__ == '__main__':
    unittest.main(verbosity=2)
