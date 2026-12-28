#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Regression tests for SR7410 PR-B userspace/rpcd/LuCI/wwan fixes."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FILES = REPO / "files"


def read(rel):
    return (FILES / rel).read_text(encoding="utf-8")


class TestSr7410UserspaceFixes(unittest.TestCase):
    def test_shell_syntax_all_modified_scripts(self):
        scripts = [
            "files/usr/sbin/sr7410-fullcone-apply",
            "files/usr/sbin/sr7410-status-led",
            "files/etc/init.d/sr7410-feature-guard",
            "files/usr/sbin/sr7410-wifi-opt",
            "files/etc/hotplug.d/iface/99-sr7410-openclash-wan",
            "files/etc/init.d/done",
            "files/usr/libexec/zx279133-wan-ports",
            "files/usr/sbin/sr7410-openclash-guard",
            "scripts/repack_optimized_rootfs.sh",
        ]
        bash = shutil.which("bash")
        ash = shutil.which("busybox")
        for rel in scripts:
            path = REPO / rel
            with self.subTest(script=rel):
                if rel.endswith("repack_optimized_rootfs.sh"):
                    self.assertIsNotNone(bash)
                    subprocess.run([bash, "-n", str(path)], check=True)
                else:
                    subprocess.run(["sh", "-n", str(path)], check=True)
                    if ash:
                        subprocess.run([ash, "ash", "-n", str(path)], check=True)

    def test_hostapd_extended_features_uses_bitwise_and(self):
        src = read("usr/share/ucode/wifi/hostapd.uc")
        m = re.search(r"function device_extended_features\(data, flag\)\s*\{([^}]+)\}", src)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("& (1 << (flag % 8))", body)
        self.assertNotIn("| (1 << (flag % 8))", body)
        self.assertIn("int(flag / 8)", body)

    def test_fullcone_resolves_wwan_in_wan_zone(self):
        src = read("usr/sbin/sr7410-fullcone-apply")
        self.assertIn("resolve_wan_interface()", src)
        self.assertIn('wan_iface="$(resolve_wan_interface)"', src)
        self.assertIn('ubus call "network.interface.$wan_iface" status', src)
        # Behavioral check with mocked ubus/uci/firewall
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bindir = root / "bin"
            bindir.mkdir()
            (bindir / "ubus").write_text(
                "#!/bin/sh\n"
                'if [ "$2" = "network.interface.wan" ]; then\n'
                '  echo \'{"up":false}\'\n'
                'elif [ "$2" = "network.interface.wwan" ]; then\n'
                '  echo \'{"up":true,"l3_device":"phy2-sta0","ipv4-address":[{"address":"192.168.3.3"}],"route":[{"target":"0.0.0.0","mask":0}]}\'\n'
                "fi\n",
                encoding="utf-8",
            )
            (bindir / "uci").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            (bindir / "jsonfilter").write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "data = json.load(sys.stdin)\n"
                "expr = sys.argv[sys.argv.index('-e') + 1]\n"
                "if expr == '@.up':\n"
                "    print('true' if data.get('up') else 'false')\n"
                "elif 'ipv4-address' in expr:\n"
                "    addrs = data.get('ipv4-address') or []\n"
                "    if not addrs: sys.exit(1)\n"
                "    print(addrs[0]['address'])\n"
                "elif 'route' in expr:\n"
                "    rts = [r for r in (data.get('route') or []) if r.get('target') == '0.0.0.0' and r.get('mask') == 0]\n"
                "    if rts: print(json.dumps(rts[0]))\n"
                "else:\n"
                "    sys.exit(1)\n",
                encoding="utf-8",
            )
            for p in bindir.iterdir():
                p.chmod(0o755)
            m = re.search(r"(resolve_wan_interface\(\)\s*\{.*?\n\})", src, re.S)
            self.assertIsNotNone(m)
            driver = (
                "config_load() { return 0; }\n"
                "config_get() { eval \"$1=\\\"\\$MOCK_${3}\\\"\"; }\n"
                "config_foreach() { MOCK_name=wan MOCK_network='wan wwan' \"$1\" cfg01; }\n"
                + m.group(1)
                + "\nresolve_wan_interface\n"
            )
            env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
            res = subprocess.run(["sh", "-c", driver], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(res.stdout.strip(), "wwan")

    def test_status_led_falls_back_to_wwan(self):
        src = read("usr/sbin/sr7410-status-led")
        self.assertIn("ubus call network.interface.wwan status", src)
        self.assertNotIn("json_get_vars w_up", src)

    def test_feature_guard_fd_close_and_wireless_wan_hw_disable(self):
        src = read("etc/init.d/sr7410-feature-guard")
        self.assertIn("9>&- &", src)
        self.assertNotIn("flock -u 9", src)
        self.assertIn("exec 9>&-", src)
        unlock_pos = src.index("exec 9>&-")
        reload_pos = src.index('/etc/init.d/openclash reload "firewall"')
        self.assertLess(unlock_pos, reload_pos)
        self.assertIn('@.route[@.target="0.0.0.0" && @.mask=0]', src)
        self.assertNotIn('@.route[0].target="0.0.0.0"', src)
        self.assertIn("phy*-sta*|wlan*", src)
        # Dynamic wireless-only HW disable must NOT clobber turboacc.config.hw_flow
        # and must NOT force flow_offloading='1' when turboacc.config.enabled != 1
        hw_branch = re.search(r'elif \[ "\$disable_hw" = 1 \]; then(.*?)elif \[ "\$\(uci', src, re.S)
        self.assertIsNotNone(hw_branch)
        body = hw_branch.group(1)
        self.assertNotIn("turboacc.config.hw_flow='0'", body)
        self.assertNotIn('want_sw="1"', body)
        self.assertIn("flow_offloading_hw='0'", body)

    def test_rpcd_luci_get_builtin_ports_closes_resources(self):
        src = read("usr/share/rpcd/ucode/luci")
        m = re.search(r"getBuiltinEthernetPorts:\s*\{(.*?)\n\t\},", src, re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("ubus.disconnect()", body)
        self.assertIn("readfile('/etc/board.json')", body)
        self.assertNotIn("open('/etc/board.json'", body)

    def test_sr7410_hw_dynamic_wan_bounded_ct_and_degraded(self):
        src = read("usr/share/rpcd/ucode/sr7410_hw")
        self.assertIn("bus.call('network.interface', 'dump')", src)
        self.assertIn("MAX_CT_SCAN", src)
        self.assertIn("MAX_CT_MSEC", src)
        self.assertIn("nf_conntrack_count", src)
        self.assertIn("ct_truncated", src)
        self.assertIn("npu_state = 'degraded'", src)
        self.assertIn("tc_replace > 0 && tc_ok == 0", src)
        self.assertIn("bus.call(`hostapd.${ifname}`, 'get_status')", src)
        self.assertIn("if (noise == null)", src)
        self.assertIn("txpower_dbm == null", src)
        self.assertIn("wan_sw_covered", src)
        self.assertNotIn("if (noise == null && !hst)", src)
        self.assertNotIn("phy0-ap0", src)
        js = read("www/luci-static/resources/view/status/include/15_sr7410_hw.js")
        self.assertIn("npu.state === 'degraded'", js)

    def test_sr7410_wifi_opt_octal_cron_phy_and_sta_guards(self):
        src = read("usr/sbin/sr7410-wifi-opt")
        self.assertNotIn('index(x.name, "phy0")', src)
        self.assertNotIn('index(x.name, "phy1")', src)
        self.assertNotIn("/etc/init.d/cron restart", src)
        self.assertNotIn('crontab "$CRON_FILE"', src)
        self.assertIn("/etc/init.d/cron reload", src)
        self.assertNotIn('uci -q delete "wireless.${sec5}.txpower"', src)
        self.assertIn("phy_has_sta", src)
        self.assertIn("uci -q changes wireless", src)
        self.assertIn("skipped_sta_ap", src)
        # Verify leading-zero hour stripping works under busybox ash for 08 and 09
        m = re.search(r'(auto_hr="\$\{auto_hr#.*?\n\tauto_hr="\$\{auto_hr:-0\}")', src)
        self.assertIsNotNone(m)
        ash = shutil.which("busybox")
        shell = [ash, "ash"] if ash else ["sh"]
        for raw, expected in [("00", "15 0 * * *"), ("08", "15 8 * * *"), ("09", "15 9 * * *"), ("12", "15 12 * * *")]:
            with self.subTest(auto_hr=raw):
                code = f'set -e\nauto_hr="{raw}"\n{m.group(1)}\nprintf "15 %d * * *\\n" "$auto_hr"\n'
                res = subprocess.run(shell + ["-c", code], capture_output=True, text=True, check=True)
                self.assertEqual(res.stdout.strip(), expected)
                self.assertEqual(res.stderr, "")

    def test_rpcd_no_fixed_tmp_err_paths(self):
        sys_src = read("usr/share/rpcd/ucode/sr7410_system")
        wifi_src = read("usr/share/rpcd/ucode/sr7410_wifi_adv")
        self.assertNotIn("2>/tmp/sr7410-ota-rpc.err", sys_src)
        self.assertNotIn("2>/tmp/sr7410-wifi-opt-rpc.err", wifi_src)
        self.assertIn("mktemp /tmp/sr7410-ota-rpc.XXXXXX", sys_src)
        self.assertIn("mktemp /tmp/sr7410-wifi-opt-rpc.XXXXXX", wifi_src)
        self.assertIn(r'trap \'rm -f "$err"\' EXIT', sys_src)
        self.assertIn(r'trap \'rm -f "$err"\' EXIT', wifi_src)
        # Must not trim raw stdout before sentinel check (empty stdout + non-empty stderr)
        self.assertIn("run_cmd_raw(cmd)", sys_src)
        self.assertIn("index(stdout, marker + '\\n') === 0", sys_src)
        self.assertIn("let raw = fd.read('all') || '';", wifi_src)
        self.assertIn("index(out, marker + '\\n') === 0", wifi_src)

    def test_sr7410_extra_br_lan_lookup_and_error_checks(self):
        src = read("usr/share/rpcd/ucode/sr7410_extra")
        self.assertIn("find_br_lan_section", src)
        self.assertNotIn("network.@device[0]", src)
        self.assertIn("if [ -x /etc/init.d/igmpproxy ]", src)
        self.assertIn("if [ -x /etc/init.d/omcproxy ]", src)
        self.assertIn("uci -q revert network", src)
        self.assertIn("</dev/null >/dev/null 2>&1 &", src)

    def test_openclash_wan_hotplug_includes_wwan_and_redirects_fds(self):
        src = read("etc/hotplug.d/iface/99-sr7410-openclash-wan")
        self.assertIn("wwan", src)
        self.assertIn(") </dev/null >/dev/null 2>&1 &", src)

    def test_init_done_waits_for_dynamic_2g_ap(self):
        src = read("etc/init.d/done")
        self.assertNotIn("/sys/class/net/phy1-ap0", src)
        self.assertIn("24[0-9][0-9] MHz", src)

    def test_wan_ports_skips_redundant_writes(self):
        src = read("usr/libexec/zx279133-wan-ports")
        self.assertIn("is_currently_wan", src)
        self.assertIn("CUR_WAN_PORTS", src)

    def test_openclash_guard_only_resets_noresolv_when_clash_srv_present(self):
        src = read("usr/sbin/sr7410-openclash-guard")
        # noresolv='0' must be inside `if [ "$has_clash_srv" = 1 ]; then ... fi`
        m = re.search(r'if \[ "\$has_clash_srv" = 1 \]; then(.*?)\n\tfi', src, re.S)
        self.assertIsNotNone(m)
        self.assertIn("noresolv='0'", m.group(1))
        after = src[m.end():src.find("if [ \"$changed\" = 1 ]", m.end())]
        self.assertNotIn("noresolv='0'", after)

    def test_repack_script_filename_matches(self):
        src = (REPO / "scripts/repack_optimized_rootfs.sh").read_text(encoding="utf-8")
        self.assertIn("B-root-V5R30.bin", src)
        self.assertNotIn("B-root-V5R29.bin", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
