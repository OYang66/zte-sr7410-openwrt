#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Regression tests for ZX279133 WOE AP discovery, rebind, hotplug, and STA+AP watchdog."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FILES = REPO / "files"

RUNTIME_PATH = re.compile(
    r"(?<![A-Za-z0-9_.-])/(?:var|etc|usr|sys|proc|run|tmp|dev|sbin|bin)(?=/|\b)"
)


def private_source(text):
    lines = text.splitlines(keepends=True)
    if lines and lines[0].startswith("#!"):
        return lines[0] + RUNTIME_PATH.sub(lambda m: "sandbox" + m.group(0), "".join(lines[1:]))
    return RUNTIME_PATH.sub(lambda m: "sandbox" + m.group(0), text)


def extract_function(relative, name):
    text = (FILES / relative).read_text(encoding="utf-8")
    start = re.search(r"(?m)^" + re.escape(name) + r"\(\)\s*\{[^\n]*\n", text)
    if start is None:
        raise AssertionError(f"Missing function {name} in {relative}")
    end = re.search(r"(?m)^\}[ \t]*$", text[start.end():])
    if end is None:
        raise AssertionError(f"Missing end of function {name} in {relative}")
    return text[start.start():start.end() + end.end()] + "\n"


def woe_ctl_text(band0_dev="none", band1_dev="none", mode=3, active0=3, active1=3, att0=1, att1=1):
    return (
        f"mode={mode} woe_enable={1 if mode else 0} tx_bufs=4096 hw_init=1\n"
        f"band0 attached={att0} active_mode={active0} ring=0 ppu=0x10 dev={band0_dev} "
        f"reclaim_ok=0 oob=0 np1_ok=0 np1_drop=0 trap_ok=0\n"
        f"band1 attached={att1} active_mode={active1} ring=2 ppu=0x11 dev={band1_dev} "
        f"reclaim_ok=0 oob=0 np1_ok=0 np1_drop=0 trap_ok=0\n"
    )


def mock_main(cmd, args):
    state_file = Path(os.environ["WOE_TEST_STATE"])
    state = json.loads(state_file.read_text(encoding="utf-8"))
    state["events"].append({"cmd": cmd, "args": args})
    out = ""
    rc = 0

    if cmd == "iw":
        if args[:2] == ["dev"] and len(args) == 1:
            out = state.get("iw_dev", "")
        elif len(args) >= 3 and args[0] == "dev" and args[2] == "info":
            ifname = args[1]
            info_map = state.get("iw_info", {})
            if ifname in info_map:
                out = info_map[ifname]
            else:
                out = f"Interface {ifname}\n\tchannel 44 (5220 MHz), width: 80 MHz\n"
    elif cmd == "uci":
        cleaned = [a for a in args if a != "-q"]
        op = cleaned[0] if cleaned else ""
        key = cleaned[1] if len(cleaned) > 1 else ""
        cfg = state.get("uci", {})
        if op == "get":
            if key in cfg:
                out = str(cfg[key]) + "\n"
            else:
                rc = 1
        elif op == "show":
            rows = []
            for k, v in cfg.items():
                if k == key or k.startswith(key + "."):
                    rendered = str(v) if k.count(".") == 1 else f"'{v}'"
                    rows.append(f"{k}={rendered}")
            out = "\n".join(rows) + ("\n" if rows else "")
    elif cmd == "nft":
        out = state.get("flowtable", "")
        rc = 0 if out else 1
    elif cmd == "fw4":
        if args == ["reload"]:
            # Simulate fw4 picking up currently bound WOE devices into flowtable ft
            ctl_path = state.get("ctl_path")
            devs = ["eth0", "lan-cpu0", "lan-cpu1", "lan-cpu2", "lan1"]
            if ctl_path and Path(ctl_path).is_file():
                for ln in Path(ctl_path).read_text(encoding="utf-8").splitlines():
                    m = re.search(r"\bdev=(\S+)", ln)
                    if m and m.group(1) != "none":
                        devs.append(m.group(1))
            devs_str = ", ".join(f'"{d}"' for d in sorted(set(devs)))
            state["flowtable"] = (
                f"table inet fw4 {{\n\tflowtable ft {{\n\t\thook ingress priority 0\n"
                f"\t\tdevices = {{ {devs_str} }}\n\t\tflags offload;\n\t}}\n}}\n"
            )
    elif cmd == "pidof":
        rc = 0 if args == ["clash"] and state.get("clash_running", False) else 1
        out = "1234\n" if rc == 0 else ""
    elif cmd == "flock":
        if state.get("flock_fail", False):
            rc = 1
        else:
            rc = 0
    elif cmd == "sleep":
        hook = state.get("sleep_step")
        if hook is not None:
            idx = state.get("sleep_idx", 0)
            state["sleep_idx"] = idx + 1
            if idx < len(hook):
                step = hook[idx]
                if "iw_dev" in step:
                    state["iw_dev"] = step["iw_dev"]
    elif cmd == "jsonfilter":
        try:
            value = json.loads(sys.stdin.read())
            expr = args[args.index("-e") + 1]
            for name, idx in re.findall(r"\.([A-Za-z0-9_]+)|\[([0-9]+)\]", expr):
                value = value[name] if name else value[int(idx)]
            if isinstance(value, bool):
                out = "true\n" if value else "false\n"
            elif isinstance(value, (dict, list)):
                out = json.dumps(value) + "\n"
            else:
                out = str(value) + "\n"
        except (ValueError, KeyError, IndexError, TypeError):
            rc = 1
    elif cmd == "ubus":
        if any(a.startswith("hostapd.") for a in args):
            out = json.dumps(state.get("hostapd", {})) + "\n"
        else:
            out = json.dumps(state.get("wireless_status", {})) + "\n"
    elif cmd in ("logger", "wifi", "irq-balance", "openclash", "woe-lab-stub"):
        rc = 0
    else:
        raise AssertionError(f"Unexpected mock command: {cmd} {args}")

    state_file.write_text(json.dumps(state), encoding="utf-8")
    sys.stdout.write(out)
    return rc


class WoeCtlSimulator:
    """Apply written sysfs commands ('bind 0 dev', 'bind 1 dev', 'unbind dev') to a mock woe_ctl file."""

    @staticmethod
    def apply_writes(ctl_file: Path, log_file: Path):
        if not log_file.is_file():
            return
        lines = ctl_file.read_text(encoding="utf-8").splitlines()
        b0 = re.search(r"\bdev=(\S+)", lines[1]).group(1)
        b1 = re.search(r"\bdev=(\S+)", lines[2]).group(1)
        for raw in log_file.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if raw.startswith("bind 0 "):
                b0 = raw.split()[2]
            elif raw.startswith("bind 1 "):
                b1 = raw.split()[2]
            elif raw.startswith("unbind "):
                target = raw.split()[1]
                if b0 == target:
                    b0 = "none"
                if b1 == target:
                    b1 = "none"
        ctl_file.write_text(woe_ctl_text(band0_dev=b0, band1_dev=b1), encoding="utf-8")


class TestWoeRebind(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sr7410-woe-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sb = self.root / "sandbox"
        for d in (
            "bin",
            "etc/init.d",
            "etc/hotplug.d/net",
            "etc/hotplug.d/iface",
            "usr/sbin",
            "var/lock",
            "var/run",
            "sys/devices/platform/soc/19000000.ethernet",
            "sys/class/net/eth0/queues/rx-0",
            "sys/class/net/phy2-ap0/queues/rx-0",
            "sys/class/net/phy3-ap0/queues/rx-0",
            "sys/class/net/phy2-sta0/queues/rx-0",
            "dev",
        ):
            (self.sb / d).mkdir(parents=True, exist_ok=True)
        (self.sb / "dev/null").touch()
        for dev in ("eth0", "phy2-ap0", "phy3-ap0", "phy2-sta0"):
            (self.sb / f"sys/class/net/{dev}/operstate").write_text("up\n", encoding="utf-8")
            (self.sb / f"sys/class/net/{dev}/queues/rx-0/rps_cpus").write_text("0\n", encoding="utf-8")
            (self.sb / f"sys/class/net/{dev}/queues/rx-0/rps_flow_cnt").write_text("0\n", encoding="utf-8")

        self.ctl = self.sb / "sys/devices/platform/soc/19000000.ethernet/woe_ctl"
        self.ctl.write_text(woe_ctl_text(), encoding="utf-8")
        self.state_file = self.root / "state.json"
        self.save_state({
            "events": [],
            "uci": {
                "firewall.@defaults[0].flow_offloading": "1",
                "firewall.@defaults[0].flow_offloading_hw": "1",
                "openclash.config.enable": "0",
            },
            "iw_dev": "",
            "flowtable": 'table inet fw4 { flowtable ft { devices = { "eth0", "lan1" }; flags offload; } }\n',
            "ctl_path": str(self.ctl),
            "hostapd": {"dfs": {"cac_active": False}},
        })
        self.env = dict(os.environ)
        self.env.update({
            "WOE_TEST_STATE": str(self.state_file),
            "WOE_TEST_PYTHON": sys.executable,
            "WOE_TEST_HARNESS": str(Path(__file__).resolve()),
            "PATH": str(self.sb / "bin") + os.pathsep + self.env.get("PATH", ""),
        })
        for cmd in ("iw", "uci", "nft", "fw4", "pidof", "flock", "sleep", "logger", "wifi", "jsonfilter", "ubus"):
            self.install_mock(self.sb / "bin" / cmd, cmd)
        self.install_mock(self.sb / "etc/init.d/sr7410-irq-balance", "irq-balance")
        self.install_mock(self.sb / "etc/init.d/openclash", "openclash")

        # Install sandboxed copy of sr7410-woe-lab where echo "bind ..." updates mock woe_ctl & records writes
        self.bind_log = self.root / "woe_ctl_writes.log"
        self.install_sandboxed_woe_lab()

    def install_mock(self, path: Path, cmd: str):
        path.write_text(
            '#!/bin/sh\nexec "$WOE_TEST_PYTHON" -I "$WOE_TEST_HARNESS" --mock '
            + shlex.quote(cmd) + ' "$@"\n',
            encoding="utf-8",
        )
        path.chmod(0o755)

    def install_sandboxed_woe_lab(self):
        src = (FILES / "usr/sbin/sr7410-woe-lab").read_text(encoding="utf-8")
        # Intercept writes to "$CTL" so mock sysfs updates band dev=... like kernel woe_ctl_store
        helper = (
            "_mock_ctl_write() {\n"
            "\tprintf '%s\\n' \"$1\" >> " + shlex.quote(str(self.bind_log)) + "\n"
            "\t\"$WOE_TEST_PYTHON\" -I \"$WOE_TEST_HARNESS\" --ctl-write \"$CTL\" \"$1\"\n"
            "}\n"
        )
        patched = private_source(src)
        patched = re.sub(
            r'echo "([^"]+)" > "\$CTL"',
            r'_mock_ctl_write "\1"',
            patched,
        )
        patched = patched.replace("set -eu\n", "set -eu\n" + helper, 1)
        dst = self.sb / "usr/sbin/sr7410-woe-lab"
        dst.write_text(patched, encoding="utf-8")
        dst.chmod(0o755)

    def save_state(self, data):
        self.state_file.write_text(json.dumps(data), encoding="utf-8")

    def state(self):
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def update_state(self, **kwargs):
        st = self.state()
        st.update(kwargs)
        self.save_state(st)

    def events(self, cmd=None):
        ev = self.state()["events"]
        return [e for e in ev if cmd is None or e["cmd"] == cmd]

    def ctl_writes(self):
        if not self.bind_log.is_file():
            return []
        return [ln for ln in self.bind_log.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def shells(self):
        shells = [["sh"]]
        if shutil.which("busybox"):
            shells.append(["busybox", "ash"])
        return shells

    def run_woe_lab(self, *args, shell=None, expected=0):
        sh_cmd = shell or ["sh"]
        res = subprocess.run(
            sh_cmd + [str(self.sb / "usr/sbin/sr7410-woe-lab"), *args],
            cwd=self.root,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, expected, f"{sh_cmd} {args}: {res.stdout}\n{res.stderr}")
        return res

    # --- 1. Syntax & POSIX ash checks ---

    def test_shell_syntax_posix_and_busybox_ash(self):
        scripts = [
            "files/usr/sbin/sr7410-woe-lab",
            "files/etc/init.d/sr7410-woe",
            "files/etc/hotplug.d/net/95-sr7410-woe",
            "files/usr/sbin/sr7410-wifi-watchdog",
            "files/etc/hotplug.d/iface/95-sr7410-pppoe-rps",
            "files/etc/init.d/sr7410-rom-sync",
            "scripts/apply_overlay.sh",
        ]
        for rel in scripts:
            path = str(REPO / rel)
            for sh_cmd in self.shells():
                res = subprocess.run(sh_cmd + ["-n", path], text=True, capture_output=True)
                self.assertEqual(res.returncode, 0, f"{sh_cmd} -n {rel} failed: {res.stderr}")

    # --- 2. Mock iw dev discovery matrix ---

    def test_discover_ap_devs_matrix(self):
        cases = [
            (
                "ap_only_dualband",
                "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 36 (5180 MHz), width: 160 MHz\n"
                "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n",
                ("phy2-ap0", "phy3-ap0"),
            ),
            (
                "sta_before_ap_same_radio",
                "phy#2\n\tInterface phy2-sta0\n\t\ttype managed\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n",
                ("phy2-ap0", "phy3-ap0"),
            ),
            (
                "ap_before_sta_same_radio",
                "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "\tInterface phy2-sta0\n\t\ttype managed\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n",
                ("phy2-ap0", "phy3-ap0"),
            ),
            (
                "multi_ap_primary_first",
                "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 36 (5180 MHz), width: 80 MHz\n"
                "\tInterface phy2-ap1\n\t\ttype AP\n\t\tchannel 36 (5180 MHz), width: 80 MHz\n",
                ("phy2-ap0", ""),
            ),
            (
                "multi_ap_guest_first",
                "phy#2\n\tInterface phy2-ap1\n\t\ttype AP\n\t\tchannel 36 (5180 MHz), width: 80 MHz\n"
                "\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 36 (5180 MHz), width: 80 MHz\n",
                ("phy2-ap0", ""),
            ),
            (
                "only_secondary_ap_enabled",
                "phy#2\n\tInterface phy2-ap1\n\t\ttype AP\n\t\tchannel 36 (5180 MHz), width: 80 MHz\n",
                ("phy2-ap1", ""),
            ),
            (
                "dfs_cac_no_channel_yet",
                "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n"
                "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n",
                ("", "phy3-ap0"),
            ),
            (
                "ssid_with_reserved_words",
                "phy#2\n\tInterface phy2-ap0\n\t\tssid My Interface fake0 type managed channel 1 (2412 MHz)\n"
                "\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n",
                ("phy2-ap0", ""),
            ),
            (
                "empty_iw_output",
                "",
                ("", ""),
            ),
        ]

        code = (
            "set -eu\nDEV5=''\nDEV2=''\n"
            + extract_function("usr/sbin/sr7410-woe-lab", "_select_ap_dev")
            + extract_function("usr/sbin/sr7410-woe-lab", "discover_ap_devs")
            + 'discover_ap_devs\nprintf "%s|%s\\n" "$DEV5" "$DEV2"\n'
        )
        script = self.root / "discover.sh"
        script.write_text(code, encoding="utf-8")

        for name, iw_out, expected in cases:
            for sh_cmd in self.shells():
                with self.subTest(case=name, shell=" ".join(sh_cmd)):
                    self.update_state(iw_dev=iw_out)
                    res = subprocess.run(
                        sh_cmd + [str(script)],
                        cwd=self.root,
                        env=self.env,
                        text=True,
                        capture_output=True,
                        check=True,
                    )
                    got = tuple(res.stdout.strip().split("|"))
                    self.assertEqual(got, expected)

    # --- 3. sr7410-woe-lab rebind, idempotency, guards, lock timeout, bind5g/bind2g ---

    def test_rebind_restores_unbound_sta_ap_and_is_idempotent(self):
        self.update_state(
            iw_dev=(
                "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "\tInterface phy2-sta0\n\t\ttype managed\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n"
            )
        )
        for sh_cmd in self.shells():
            with self.subTest(shell=" ".join(sh_cmd)):
                self.ctl.write_text(woe_ctl_text(), encoding="utf-8")
                self.bind_log.unlink(missing_ok=True)
                self.update_state(
                    events=[],
                    flowtable='table inet fw4 { flowtable ft { devices = { "eth0", "lan1" }; flags offload; } }\n',
                )
                # First rebind: binds both APs (never phy2-sta0), reloads fw4 once, sets RPS/RFS
                self.run_woe_lab("rebind", shell=sh_cmd)
                self.assertEqual(self.ctl_writes(), ["bind 0 phy2-ap0", "bind 1 phy3-ap0"])
                self.assertEqual(len(self.events("fw4")), 1)
                self.assertEqual(len(self.events("irq-balance")), 1)
                for dev in ("eth0", "phy2-ap0", "phy3-ap0"):
                    self.assertEqual((self.sb / f"sys/class/net/{dev}/queues/rx-0/rps_cpus").read_text().strip(), "3")
                    self.assertEqual((self.sb / f"sys/class/net/{dev}/queues/rx-0/rps_flow_cnt").read_text().strip(), "2048")
                # STA interface must NOT have RPS written by AP loop
                self.assertEqual((self.sb / "sys/class/net/phy2-sta0/queues/rx-0/rps_cpus").read_text().strip(), "0")

                # Second rebind (steady state): strict no-op (zero bind writes, zero fw4 reload)
                self.bind_log.unlink(missing_ok=True)
                self.update_state(events=[])
                self.run_woe_lab("rebind", shell=sh_cmd)
                self.assertEqual(self.ctl_writes(), [])
                self.assertEqual(self.events("fw4"), [])
                self.assertEqual(self.events("irq-balance"), [])

    def test_rebind_reloads_fw4_when_kernel_already_bound_but_flowtable_stale(self):
        # Kernel auto-bind already bound phy2-ap0 & phy3-ap0, but fw4 flowtable lacks them
        self.ctl.write_text(woe_ctl_text(band0_dev="phy2-ap0", band1_dev="phy3-ap0"), encoding="utf-8")
        self.update_state(
            iw_dev=(
                "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n"
            ),
            flowtable='table inet fw4 { flowtable ft { devices = { "eth0", "lan1" }; flags offload; } }\n',
        )
        self.run_woe_lab("rebind")
        self.assertEqual(self.ctl_writes(), [])
        self.assertEqual(len(self.events("fw4")), 1)
        self.assertIn('"phy2-ap0"', self.state()["flowtable"])
        self.assertIn('"phy3-ap0"', self.state()["flowtable"])

        # Subsequent call sees flowtable up-to-date -> no reload
        self.update_state(events=[])
        self.run_woe_lab("rebind")
        self.assertEqual(self.events("fw4"), [])

    def test_rebind_sw_only_offload_does_not_loop_fw4_reload(self):
        self.ctl.write_text(woe_ctl_text(band0_dev="phy2-ap0", band1_dev="phy3-ap0"), encoding="utf-8")
        st = self.state()
        st["uci"]["firewall.@defaults[0].flow_offloading_hw"] = "0"
        st["flowtable"] = 'table inet fw4 { flowtable ft { devices = { "br-lan", "eth0" }; } }\n'
        st["iw_dev"] = (
            "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
            "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n"
        )
        self.save_state(st)
        self.run_woe_lab("rebind")
        self.assertEqual(self.events("fw4"), [])

    def test_rebind_respects_all_policy_guards(self):
        iw_both = (
            "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
            "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n"
        )
        guard_cases = [
            ("disable_file", {}, True, 3),
            ("woe_mode_0", {}, False, 0),
            ("openclash_tun", {"openclash.config.enable": "1", "openclash.config.en_mode": "redir-host-tun"}, False, 3),
            ("sqm_enabled", {"sqm.eth0.enabled": "1"}, False, 3),
            ("qos_enabled", {"qos.wan.enabled": "1"}, False, 3),
            ("eqos_enabled", {"eqos.cfg.enable": "1"}, False, 3),
            ("mwan3_enabled", {"mwan3.wan.enabled": "1"}, False, 3),
        ]
        disable_flag = self.sb / "etc/sr7410-woe-disable"
        for name, uci_extra, touch_disable, mode in guard_cases:
            with self.subTest(guard=name):
                disable_flag.unlink(missing_ok=True)
                if touch_disable:
                    disable_flag.touch()
                self.ctl.write_text(woe_ctl_text(mode=mode, active0=mode, active1=mode), encoding="utf-8")
                self.bind_log.unlink(missing_ok=True)
                uci_cfg = {
                    "firewall.@defaults[0].flow_offloading": "1",
                    "firewall.@defaults[0].flow_offloading_hw": "1",
                    "openclash.config.enable": "0",
                }
                uci_cfg.update(uci_extra)
                self.update_state(events=[], iw_dev=iw_both, uci=uci_cfg)
                self.run_woe_lab("rebind")
                self.assertEqual(self.ctl_writes(), [])
                self.assertEqual(self.events("fw4"), [])
        disable_flag.unlink(missing_ok=True)

    def test_rebind_non_tun_openclash_reloads_openclash_firewall(self):
        self.update_state(
            iw_dev="phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n",
            clash_running=True,
            uci={
                "firewall.@defaults[0].flow_offloading": "1",
                "firewall.@defaults[0].flow_offloading_hw": "1",
                "openclash.config.enable": "1",
                "openclash.config.en_mode": "fake-ip",
            },
        )
        self.run_woe_lab("rebind")
        self.assertEqual(self.ctl_writes(), ["bind 0 phy2-ap0"])
        self.assertEqual(len(self.events("fw4")), 1)
        self.assertEqual(self.events("openclash"), [{"cmd": "openclash", "args": ["reload", "firewall"]}])

    def test_lock_timeout_does_not_run_fw4_unlocked(self):
        self.update_state(
            iw_dev="phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n",
            flock_fail=True,
        )
        # With feature-guard lock contended, post_bind_sync must refuse unlocked fw4 reload
        code = (
            "set -eu\nCTL=" + shlex.quote(str(self.ctl)) + "\n"
            + private_source(extract_function("usr/sbin/sr7410-woe-lab", "woe_active"))
            + private_source(extract_function("usr/sbin/sr7410-woe-lab", "woe_policy_blocked"))
            + private_source(extract_function("usr/sbin/sr7410-woe-lab", "flowtable_needs_reload"))
            + private_source(extract_function("usr/sbin/sr7410-woe-lab", "apply_rps_rfs"))
            + private_source(extract_function("usr/sbin/sr7410-woe-lab", "post_bind_sync"))
            + 'post_bind_sync 0 1 phy2-ap0 ""\n'
        )
        script = self.root / "lock_test.sh"
        script.write_text(code, encoding="utf-8")
        res = subprocess.run(["sh", str(script)], cwd=self.root, env=self.env, text=True, capture_output=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.events("fw4"), [])

    def test_bind5g_and_bind2g_autodiscover_and_reload_fw4(self):
        self.update_state(
            iw_dev=(
                "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n"
            )
        )
        self.run_woe_lab("bind5g")
        self.run_woe_lab("bind2g")
        self.assertEqual(self.ctl_writes(), ["bind 0 phy2-ap0", "bind 1 phy3-ap0"])
        self.assertEqual(len(self.events("fw4")), 2)

    # --- 4. sr7410-woe DFS-CAC no-storm regression ---

    def test_sr7410_woe_dfs_cac_loop_no_fw4_storm(self):
        # Iteration 0..2: only 2.4G has channel (5G in DFS CAC). Iteration 3: 5G channel ready.
        iw_2g_only = (
            "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n"
            "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n"
        )
        iw_both = (
            "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 100 (5500 MHz), width: 160 MHz\n"
            "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n"
        )
        self.update_state(
            iw_dev=iw_2g_only,
            sleep_step=[{}, {}, {"iw_dev": iw_both}],
        )
        code = (
            "CTL=" + shlex.quote(str(self.ctl)) + "\n"
            + private_source(extract_function("etc/init.d/sr7410-woe", "woe_policy_blocked"))
            + private_source(extract_function("etc/init.d/sr7410-woe", "current_bind_mask"))
            + """
sandbox/usr/sbin/sr7410-woe-lab rebind >/dev/null 2>&1 || true
b="$(current_bind_mask "$CTL")"
k=0
while [ "$k" -lt 10 ]; do
	[ "$b" = "3" ] && break
	sleep 3
	woe_policy_blocked && exit 0
	sandbox/usr/sbin/sr7410-woe-lab rebind >/dev/null 2>&1 || true
	b="$(current_bind_mask "$CTL")"
	k=$((k + 1))
done
printf 'MASK=%s\\n' "$b"
"""
        )
        script = self.root / "dfs_loop.sh"
        script.write_text(code, encoding="utf-8")
        res = subprocess.run(["sh", str(script)], cwd=self.root, env=self.env, text=True, capture_output=True, check=True)
        self.assertIn("MASK=3", res.stdout)
        # Exactly 1 bind for 2.4G + 1 bind for 5G (never repeated on CAC iterations!)
        self.assertEqual(self.ctl_writes(), ["bind 1 phy3-ap0", "bind 0 phy2-ap0"])
        # Exactly 2 fw4 reloads (1 on 2.4G bind, 1 when 5G finishes CAC) — zero DFS storm!
        self.assertEqual(len(self.events("fw4")), 2)

    # --- 5. Hotplug 95-sr7410-woe filtering & coalescing ---

    def test_hotplug_filters_non_ap_and_rebinds_on_ap_add(self):
        src = (FILES / "etc/hotplug.d/net/95-sr7410-woe").read_text(encoding="utf-8")
        hp = self.sb / "etc/hotplug.d/net/95-sr7410-woe"
        hp.write_text(private_source(src), encoding="utf-8")
        hp.chmod(0o755)

        self.update_state(
            iw_dev=(
                "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "\tInterface phy2-sta0\n\t\ttype managed\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n"
            )
        )
        base_env = dict(self.env)
        base_env.update({
            "SR7410_WOE_CTL": str(self.ctl),
            "SR7410_WOE_HOTPLUG_DIRTY": str(self.sb / "var/run/hp.dirty"),
            "SR7410_WOE_HOTPLUG_LOCK": str(self.sb / "var/lock/hp.lock"),
            "SR7410_WOE_HOTPLUG_SETTLE": "0",
            "SR7410_WOE_HOTPLUG_RETRIES": "2",
            "SR7410_WOE_HOTPLUG_RETRY_SLEEP": "0",
        })

        # Ignored events: remove, phy2-sta0, eth0
        for action, iface in [("remove", "phy2-ap0"), ("add", "phy2-sta0"), ("add", "eth0")]:
            ev_env = dict(base_env, ACTION=action, INTERFACE=iface)
            subprocess.run(["sh", str(hp)], cwd=self.root, env=ev_env, check=True)
        self.assertEqual(self.ctl_writes(), [])

        # Valid event: ACTION=add INTERFACE=phy2-ap0 -> triggers background rebind
        ev_env = dict(base_env, ACTION="add", INTERFACE="phy2-ap0")
        subprocess.run(["sh", str(hp)], cwd=self.root, env=ev_env, check=True)
        # Wait briefly for detached worker to complete bind + fw4 reload
        for _ in range(60):
            if len(self.ctl_writes()) >= 2 and len(self.events("fw4")) >= 1:
                break
            time.sleep(0.05)
        self.assertEqual(self.ctl_writes(), ["bind 0 phy2-ap0", "bind 1 phy3-ap0"])
        self.assertEqual(len(self.events("fw4")), 1)

    def test_hotplug_devicename_fallback_and_move_action(self):
        src = (FILES / "etc/hotplug.d/net/95-sr7410-woe").read_text(encoding="utf-8")
        hp = self.sb / "etc/hotplug.d/net/95-sr7410-woe"
        hp.write_text(private_source(src), encoding="utf-8")
        hp.chmod(0o755)

        self.update_state(
            iw_dev=(
                "phy#2\n\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "\tInterface phy2-sta0\n\t\ttype managed\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
                "phy#3\n\tInterface phy3-ap0\n\t\ttype AP\n\t\tchannel 6 (2437 MHz), width: 20 MHz\n"
            )
        )
        base_env = dict(self.env)
        base_env.pop("INTERFACE", None)
        base_env.update({
            "SR7410_WOE_CTL": str(self.ctl),
            "SR7410_WOE_HOTPLUG_DIRTY": str(self.sb / "var/run/hp-move.dirty"),
            "SR7410_WOE_HOTPLUG_LOCK": str(self.sb / "var/lock/hp-move.lock"),
            "SR7410_WOE_HOTPLUG_SETTLE": "0",
            "SR7410_WOE_HOTPLUG_RETRIES": "2",
            "SR7410_WOE_HOTPLUG_RETRY_SLEEP": "0",
        })

        # ACTION=move with DEVICENAME=phy2-sta0 (INTERFACE unset) must be ignored
        ev_sta = dict(base_env, ACTION="move", DEVICENAME="phy2-sta0")
        subprocess.run(["sh", str(hp)], cwd=self.root, env=ev_sta, check=True)
        self.assertEqual(self.ctl_writes(), [])

        # ACTION=move with DEVICENAME=phy2-ap0 (INTERFACE unset) must trigger rebind
        for sh_cmd in self.shells():
            with self.subTest(shell=" ".join(sh_cmd)):
                self.ctl.write_text(woe_ctl_text(), encoding="utf-8")
                self.bind_log.unlink(missing_ok=True)
                self.update_state(
                    events=[],
                    flowtable='table inet fw4 { flowtable ft { devices = { "eth0", "lan1" }; flags offload; } }\n',
                )
                ev_ap = dict(base_env, ACTION="move", DEVICENAME="phy2-ap0")
                subprocess.run(sh_cmd + [str(hp)], cwd=self.root, env=ev_ap, check=True)
                for _ in range(60):
                    if len(self.ctl_writes()) >= 2 and len(self.events("fw4")) >= 1:
                        break
                    time.sleep(0.05)
                self.assertEqual(self.ctl_writes(), ["bind 0 phy2-ap0", "bind 1 phy3-ap0"])
                self.assertEqual(len(self.events("fw4")), 1)

    # --- 6. Watchdog STA+AP & WOE backstop ---

    def _run_watchdog_check(self, radio="radio0", count=1):
        code = (
            "INTERVAL=30\nFAIL_THRESHOLD_NOCHAN=2\nFAIL_THRESHOLD_DOWN=4\n"
            + private_source(extract_function("usr/sbin/sr7410-wifi-watchdog", "get_fail_count"))
            + private_source(extract_function("usr/sbin/sr7410-wifi-watchdog", "set_fail_count"))
            + private_source(extract_function("usr/sbin/sr7410-wifi-watchdog", "has_enabled_iface"))
            + private_source(extract_function("usr/sbin/sr7410-wifi-watchdog", "check_radio"))
            + f'i=0\nwhile [ "$i" -lt {count} ]; do check_radio {radio} "$STATUS_JSON"; i=$((i + 1)); done\n'
        )
        script = self.root / "wd.sh"
        script.write_text(code, encoding="utf-8")
        res = subprocess.run(["sh", str(script)], cwd=self.root, env=self.env, text=True, capture_output=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res

    def test_watchdog_sta_first_does_not_restart_healthy_ap_and_rebinds_woe(self):
        # STA is interfaces[0] (down, no channel!), AP is interfaces[1] (healthy) + guest AP at interfaces[2]
        (self.sb / "sys/class/net/phy2-sta0/operstate").write_text("down\n", encoding="utf-8")
        (self.sb / "sys/class/net/phy2-ap1/queues/rx-0").mkdir(parents=True, exist_ok=True)
        (self.sb / "sys/class/net/phy2-ap1/operstate").write_text("up\n", encoding="utf-8")
        (self.sb / "sys/class/net/phy2-ap1/queues/rx-0/rps_cpus").write_text("0\n", encoding="utf-8")
        (self.sb / "sys/class/net/phy2-ap1/queues/rx-0/rps_flow_cnt").write_text("0\n", encoding="utf-8")

        self.update_state(
            uci={
                "wireless.radio0": "wifi-device",
                "wireless.radio0.disabled": "0",
                "wireless.wwan": "wifi-iface",
                "wireless.wwan.device": "radio0",
                "wireless.wwan.mode": "sta",
                "wireless.wwan.disabled": "0",
                "wireless.default_radio0": "wifi-iface",
                "wireless.default_radio0.device": "radio0",
                "wireless.default_radio0.mode": "ap",
                "wireless.default_radio0.disabled": "0",
                "firewall.@defaults[0].flow_offloading": "1",
                "firewall.@defaults[0].flow_offloading_hw": "1",
                "openclash.config.enable": "0",
            },
            iw_info={
                "phy2-sta0": "Interface phy2-sta0\n\ttype managed\n",
                "phy2-ap0": "Interface phy2-ap0\n\ttype AP\n\tchannel 44 (5220 MHz), width: 80 MHz\n",
            },
            iw_dev=(
                "phy#2\n\tInterface phy2-sta0\n\t\ttype managed\n"
                "\tInterface phy2-ap0\n\t\ttype AP\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
            ),
        )
        self.env["STATUS_JSON"] = json.dumps({
            "radio0": {
                "up": True,
                "pending": False,
                "autostart": True,
                "interfaces": [
                    {"ifname": "phy2-sta0", "config": {"mode": "sta"}},
                    {"ifname": "phy2-ap0", "config": {"mode": "ap"}},
                    {"ifname": "phy2-ap1", "config": {"mode": "ap"}},
                ],
            }
        })
        # Run 4 ticks: must NEVER call wifi down/up despite phy2-sta0 being down!
        self._run_watchdog_check("radio0", count=4)
        self.assertEqual(self.events("wifi"), [])
        # Both AP interfaces get RPS/RFS refreshed
        for ap in ("phy2-ap0", "phy2-ap1"):
            self.assertEqual((self.sb / f"sys/class/net/{ap}/queues/rx-0/rps_cpus").read_text().strip(), "3")
            self.assertEqual((self.sb / f"sys/class/net/{ap}/queues/rx-0/rps_flow_cnt").read_text().strip(), "2048")
        # WOE backstop rebinds phy2-ap0 ONCE and does not re-trigger on subsequent ticks
        self.assertEqual(self.ctl_writes(), ["bind 0 phy2-ap0"])

    def test_watchdog_sta_only_radio_never_restarts(self):
        (self.sb / "sys/class/net/phy2-sta0/operstate").write_text("down\n", encoding="utf-8")
        self.update_state(
            uci={
                "wireless.radio0": "wifi-device",
                "wireless.radio0.disabled": "0",
                "wireless.wwan": "wifi-iface",
                "wireless.wwan.device": "radio0",
                "wireless.wwan.mode": "sta",
                "wireless.wwan.disabled": "0",
            },
            iw_info={"phy2-sta0": "Interface phy2-sta0\n\ttype managed\n"},
        )
        self.env["STATUS_JSON"] = json.dumps({
            "radio0": {
                "up": True,
                "pending": False,
                "autostart": True,
                "interfaces": [{"ifname": "phy2-sta0", "config": {"mode": "sta"}}],
            }
        })
        self._run_watchdog_check("radio0", count=5)
        self.assertEqual(self.events("wifi"), [])

    # --- 7. Supporting files: pppoe-rps, sr7410_hw, rom-sync, apply_overlay ---

    def test_pppoe_rps_covers_dynamic_phy_ap_not_sta(self):
        src = (FILES / "etc/hotplug.d/iface/95-sr7410-pppoe-rps").read_text(encoding="utf-8")
        script = self.root / "rps.sh"
        script.write_text(private_source(src), encoding="utf-8")
        ev = dict(self.env, ACTION="ifup")
        subprocess.run(["sh", str(script)], cwd=self.root, env=ev, check=True)
        for dev in ("eth0", "phy2-ap0", "phy3-ap0"):
            self.assertEqual((self.sb / f"sys/class/net/{dev}/queues/rx-0/rps_cpus").read_text().strip(), "3")
            self.assertEqual((self.sb / f"sys/class/net/{dev}/queues/rx-0/rps_flow_cnt").read_text().strip(), "2048")
        self.assertEqual((self.sb / "sys/class/net/phy2-sta0/queues/rx-0/rps_cpus").read_text().strip(), "0")

    def test_sr7410_hw_rom_sync_and_overlay_wiring(self):
        hw_src = (FILES / "usr/share/rpcd/ucode/sr7410_hw").read_text(encoding="utf-8")
        self.assertIn(r"match(ft_devs_str, /phy\d+-ap\d+/)", hw_src)
        self.assertNotIn("index(ft_devs_str, 'phy0-ap0')", hw_src)

        sync_src = (FILES / "etc/init.d/sr7410-rom-sync").read_text(encoding="utf-8")
        self.assertIn("etc/hotplug.d/net/95-sr7410-woe", sync_src)
        self.assertIn("etc/hotplug.d/iface/95-sr7410-pppoe-rps", sync_src)
        self.assertIn("rom/etc/hotplug.d/net/95-sr7410-woe", sync_src)

        ov_src = (REPO / "scripts/apply_overlay.sh").read_text(encoding="utf-8")
        self.assertEqual(ov_src.count("etc/hotplug.d/net/95-sr7410-woe"), 2)
        self.assertEqual(ov_src.count("etc/hotplug.d/iface/95-sr7410-pppoe-rps"), 2)
        self.assertGreaterEqual(ov_src.count("etc/init.d/sr7410-woe"), 2)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--mock":
        sys.exit(mock_main(sys.argv[2], sys.argv[3:]))
    if len(sys.argv) == 4 and sys.argv[1] == "--ctl-write":
        ctl_path = Path(sys.argv[2])
        cmd_line = sys.argv[3].strip()
        tmp_log = ctl_path.parent / ".one_write"
        tmp_log.write_text(cmd_line + "\n", encoding="utf-8")
        WoeCtlSimulator.apply_writes(ctl_path, tmp_log)
        tmp_log.unlink(missing_ok=True)
        sys.exit(0)
    unittest.main(verbosity=2)
