"""Execute the real Mesh shell code with private paths and command stubs.

Run: python -I tests/test_mesh_runtime.py
Uses a native local dash (or sh), not a router, vendor daemon or network namespace.
All system-facing commands and /etc, /run, /sys paths are isolated.
"""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
INIT = "etc/init.d/zte-mesh"
SYNC = "usr/libexec/zte-mesh/wlan-sync"
ATTACH = "usr/libexec/zte-mesh/attach"
ABSOLUTE = re.compile(r"(?<![A-Za-z0-9_.])/(?:etc|usr|sys|proc|run|tmp|dev|sbin|bin|lib)(?=/|\b)")


def private_source(relative):
    if os.environ.get("MESH_TEST_BASELINE") == "1":
        text = subprocess.check_output(["git", "show", "HEAD:files/" + relative], cwd=REPO).decode("utf-8")
    else:
        text = (REPO / "files" / relative).read_text(encoding="utf-8")
    return ABSOLUTE.sub(lambda m: "sandbox" + m.group(), text)


def values(state):
    current = dict(state["committed"])
    for key, value in state["pending"].items():
        if value is None:
            current.pop(key, None)
        else:
            current[key] = value
    return current


def mock(command, args):
    root = Path(os.environ["MESH_TEST_ROOT"]).resolve()
    state_path = root / "state.json"
    if not (root / "sandbox").is_dir():
        raise RuntimeError("Mesh stubs require a private sandbox")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    event = {"command": command, "args": args}
    state["events"].append(event)
    cleaned = [arg for arg in args if arg != "-q"]
    failure = command + ":" + ":".join(cleaned)
    failed = state["failures"].get(failure, 0) > 0
    rc, out = (1 if failed else 0), ""
    if failed:
        state["failures"][failure] -= 1
        event["failed"] = True
    elif command == "uci":
        op, *rest = cleaned
        key = rest[0] if rest else ""
        effective = values(state)
        if op == "get":
            rc = 0 if key in effective else 1
            out = str(effective[key]) + "\n" if key in effective else ""
        elif op == "show":
            for name, value in effective.items():
                if name == key or name.startswith(key + "."):
                    rendered = str(value) if name.count(".") == 1 else shlex.quote(str(value))
                    out += name + "=" + rendered + "\n"
        elif op == "set":
            name, value = key.split("=", 1)
            state["pending"][name] = value
        elif op == "delete":
            matching = [name for name in effective if name == key or name.startswith(key + ".")]
            rc = 0 if matching else 1
            for name in matching:
                state["pending"][name] = None
        elif op == "commit":
            for name in list(state["pending"]):
                if name == key or name.startswith(key + "."):
                    value = state["pending"].pop(name)
                    if value is None:
                        state["committed"].pop(name, None)
                    else:
                        state["committed"][name] = value
        else:
            raise AssertionError("Unexpected UCI operation: " + repr(args))
    elif command == "hexdump":
        if args != ['-v', '-e', '1/1 "%u\\n"']:
            raise AssertionError("Unexpected hexdump format")
        out = ''.join(str(byte) + '\n' for byte in sys.stdin.buffer.read())
    elif command == "sleep":
        state["sleeps"] = state.get("sleeps", 0) + 1
        hook = state.get("sleep_hooks", {}).get(str(state["sleeps"]), {})
        state["pending"].update(hook.get("pending", {}))
        for path in hook.get("remove", []):
            target = root / "sandbox" / path
            if target.is_dir():
                shutil.rmtree(target)
            elif target.exists():
                target.unlink()
        for path in hook.get("mkdir", []):
            (root / "sandbox" / path).mkdir(parents=True, exist_ok=True)
        if state["sleeps"] >= state.get("max_sleeps", 2):
            rc = 95
    elif command == "ip":
        if args == ["link", "set", "dev", "lab-peer", "name", "zmesh0"]:
            (root / "sandbox/sys/class/net/lab-peer").rename(root / "sandbox/sys/class/net/zmesh0")
        elif args[:5] == ["link", "set", "dev", "zmesh0", "master"]:
            (root / "sandbox/sys/class/net" / args[5] / "brif/zmesh0").mkdir(parents=True, exist_ok=True)
        elif args == ["link", "set", "dev", "zmesh0", "up"]:
            state["port_up"] = True
        elif args[:2] == ["link", "del"]:
            pass
        else:
            raise AssertionError("Unexpected IP command: " + repr(args))
    elif command not in {"logger", "wifi", "procd", "restart", "stop", "uname"}:
        raise AssertionError("Unexpected command: " + command)
    elif command == "uname":
        out = "aarch64\n"
    state_path.write_text(json.dumps(state), encoding="utf-8", newline="\n")
    sys.stdout.buffer.write(out.encode("utf-8"))
    return rc


CONFIG_FUNCTIONS = r'''
config_load() { PACKAGE=$1; }
config_get() {
    local __value
    __value=$(uci -q get "$PACKAGE.$2.$3" 2>sandbox/dev/null) || __value=${4:-}
    eval "$1=\$__value"
}
config_get_bool() {
    local __boolean
    config_get __boolean "$2" "$3" "${4:-0}"
    __boolean=$(bool01 "$__boolean") || __boolean=${4:-0}
    eval "$1=\$__boolean"
}
config_foreach() {
    local __section
    for __section in $(uci -q show "$PACKAGE" | sed -n "s/^$PACKAGE\.\([^.=]*\)=$2$/\1/p"); do
        "$1" "$__section"
    done
}
procd_open_instance() { mesh_mock procd open "$@"; }
procd_set_param() { mesh_mock procd param "$@"; }
procd_close_instance() { mesh_mock procd close; }
procd_running() { return 0; }
restart() { mesh_mock restart; }
stop() { mesh_mock stop; }
'''


class MeshRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sr7410-mesh-tests-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sandbox = self.root / "sandbox"
        for relative in ("bin", "run/zte-mesh", "sys/class/net/br-lan/bridge", "dev", "usr/lib/zte-mesh/root", "usr/libexec/zte-mesh"):
            (self.sandbox / relative).mkdir(parents=True, exist_ok=True)
        (self.sandbox / "dev/null").touch()
        (self.sandbox / "sys/class/net/br-lan/address").write_text("02:aa:bb:cc:dd:11\n")
        for name in ("ns-run", "attach", "wlan-sync", "mesh-search"):
            executable = self.sandbox / "usr/libexec/zte-mesh" / name
            executable.write_text("#!/bin/sh\nexit 97\n")
            executable.chmod(0o755)
        self.shell = shutil.which("dash") or shutil.which("sh")
        if not self.shell:
            self.skipTest("A native local dash/sh is required")
        self.state_path = self.root / "state.json"
        self.save({"committed": {}, "pending": {}, "events": [], "failures": {}, "max_sleeps": 2})
        python = sys.executable
        if os.name == "nt":
            python = subprocess.check_output(["cygpath", "-u", python], text=True).strip()
        self.env = dict(os.environ, MESH_TEST_ROOT=str(self.root), MESH_TEST_PYTHON=python,
                        MESH_TEST_HARNESS=str(Path(__file__).resolve()), BASH_ENV="", ENV="")
        for command in ("uci", "logger", "wifi", "ip", "uname", "hexdump"):
            executable = self.sandbox / "bin" / command
            executable.write_text('#!/bin/sh\n"$MESH_TEST_PYTHON" -I "$MESH_TEST_HARNESS" --mock ' + command + ' "$@"\n', newline="\n")
            executable.chmod(0o755)
        helper = self.sandbox / 'usr/libexec/zte-mesh/utf8-text'
        helper.write_text(private_source('usr/libexec/zte-mesh/utf8-text'), encoding='utf-8', newline='\n')
        prefix = self.sandbox / "bin"
        self.env["PATH"] = str(prefix) + os.pathsep + self.env.get("PATH", "")
        self.plan = self.sandbox / "run/zte-mesh/wlan-plan"

    def save(self, state):
        self.state_path.write_text(json.dumps(state), encoding="utf-8", newline="\n")

    def state(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def update(self, **kwargs):
        state = self.state()
        state.update(kwargs)
        self.save(state)

    def events(self, command, args=None):
        return [e for e in self.state()["events"] if e["command"] == command and (args is None or e["args"] == args)]

    def run_code(self, code, args=(), expected=0):
        self.assertIsNone(ABSOLUTE.search(code), "Unredirected absolute runtime path")
        script = self.root / "case.sh"
        script.write_text(r'''
mesh_mock() { "$MESH_TEST_PYTHON" -I "$MESH_TEST_HARNESS" --mock "$@"; }
sleep() { mesh_mock sleep "$@"; local result=$?; [ "$result" = 95 ] && exit 0; [ "$result" = 0 ] || exit "$result"; }
''' + code, encoding="utf-8", newline="\n")
        result = subprocess.run([self.shell, str(script), *args], cwd=self.root, env=self.env,
                                text=True, capture_output=True, timeout=180)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def init_code(self, code):
        return self.run_code(private_source(INIT) + CONFIG_FUNCTIONS + code)

    def seed_profile(self, role="main"):
        self.update(pending={}, events=[], failures={}, committed={
            "zte_mesh.main": "zte_mesh", "zte_mesh.main.enabled": "1", "zte_mesh.main.mesh_role": role,
            "zte_mesh.main.wifi_24g_ssid": "fixture", "zte_mesh.main.wifi_24g_key": "test-passphrase",
            "zte_mesh.main.wifi_dual_band_sync": "1", "zte_mesh.main.emulator": "none",
            **self.wireless(),
        })

    def wireless(self):
        return {
            "wireless.radio0": "wifi-device", "wireless.radio0.band": "5g",
            "wireless.radio1": "wifi-device", "wireless.radio1.band": "2g",
            "wireless.default_radio0": "wifi-iface", "wireless.default_radio0.device": "radio0",
            "wireless.default_radio0.mode": "ap", "wireless.default_radio0.network": "lan",
            "wireless.default_radio1": "wifi-iface", "wireless.default_radio1.device": "radio1",
            "wireless.default_radio1.mode": "ap", "wireless.default_radio1.network": "lan",
            "wireless.radio0.macaddr": "02:ab:cd:ef:00:02", "wireless.radio1.macaddr": "02:ab:cd:ef:00:03",
            "wireless.default_radio0.macaddr": "02:ab:cd:ef:00:04", "wireless.default_radio1.macaddr": "02:ab:cd:ef:00:05",
            "network.lan.proto": "static", "network.lan.ipaddr": "192.0.2.1",
            "network.wan.proto": "dhcp", "dhcp.lan.ignore": "0", "dhcp.lan.ra": "server",
            "dhcp.lan.dhcpv6": "server", "dhcp.@dnsmasq[0].server": "192.0.2.53",
        }

    def write_plan(self, rows=None):
        rows = rows if rows is not None else [{"radio": "0", "slot": "0", "ssid": "joined", "key": "test-passphrase", "enabled": "1", "hidden": "0", "beacon_type": "3", "access": "32"}]
        self.plan.write_text("rows=" + str(len(rows)) + "\n" + "".join(
            f"{i}.{key}={value}\n" for i, row in enumerate(rows) for key, value in row.items()), encoding="utf-8", newline="\n")

    def run_sync(self, once=True, expected=0):
        return self.run_code(private_source(SYNC), ["sandbox/run/zte-mesh/wlan-plan"] + (["--once"] if once else []), expected)

    def status(self):
        return (self.sandbox / "run/zte-mesh/wlan-sync.status").read_text()

    def assert_unchanged_network_and_macs(self, baseline):
        after = values(self.state())
        for name, value in baseline.items():
            if name.startswith(("network.", "dhcp.")) or name.endswith(".macaddr"):
                self.assertEqual(after.get(name), value, name)

    def test_role_changes_restart_but_auto_to_main_is_equivalent(self):
        self.seed_profile("master")
        self.init_code('write_config || exit 1\nuci set zte_mesh.main.mesh_role=main\nreload_service\n')
        self.assertEqual(len(self.events("restart")), 1)
        self.update(events=[])
        self.init_code('uci set zte_mesh.main.mesh_role=auto\nwrite_config || exit 1\nuci set zte_mesh.main.mesh_role=main\nreload_service\n')
        self.assertFalse(self.events("restart"))
        self.init_code('uci set zte_mesh.main.mesh_role=slave\nreload_service\n')
        self.assertEqual(len(self.events("restart")), 1)

    def test_bridge_change_requires_restart(self):
        self.seed_profile()
        self.init_code('write_config || exit 1\nuci set zte_mesh.main.bridge=br-test\nreload_service\n')
        self.assertEqual(len(self.events("restart")), 1)

    def test_profile_change_does_not_restart_controller(self):
        self.seed_profile()
        self.init_code('write_config || exit 1\nuci set zte_mesh.main.wifi_24g_ssid=renamed\nreload_service\n')
        self.assertFalse(self.events("restart"))
        self.assertIn("0.ssid=renamed\n", self.plan.read_text())

    def test_main_master_slave_instances_and_slave_keeps_producer_plan(self):
        for role, expected in (("master", ["controller", "attach", "search"]), ("main", ["controller", "attach", "wlan-sync", "search"]), ("auto", ["controller", "attach", "wlan-sync", "search"]), ("slave", ["controller", "attach", "wlan-sync"])):
            with self.subTest(role=role):
                self.seed_profile(role)
                self.plan.write_text("rows=0\n# child producer\n")
                self.init_code("start_service\n")
                opened = [e["args"][1] for e in self.events("procd") if e["args"][0] == "open"]
                self.assertEqual(opened, expected)
                if role == "slave":
                    self.assertIn("# child producer", self.plan.read_text())
                elif role == "master":
                    self.assertFalse(self.plan.exists())
                self.assertFalse(self.events("wifi"))

    def test_slave_borrows_profile_and_does_not_copy_device_mac(self):
        self.seed_profile("slave")
        state = self.state()
        for name in ("wifi_24g_ssid", "wifi_24g_key"):
            del state["committed"]["zte_mesh.main." + name]
        state["committed"].update({"wireless.default_radio1.ssid": "existing", "wireless.default_radio1.key": "existing-pass"})
        self.save(state)
        self.init_code("write_config || exit 1\n")
        config = (self.sandbox / "run/zte-mesh/config").read_text()
        self.assertIn("radio0.ssid=existing\n", config)
        self.assertNotIn("macaddr", config)
        self.assert_unchanged_network_and_macs(state["committed"])

    def test_restart_rebuilds_main_plan_and_stops_stale_state(self):
        self.seed_profile()
        for name in ("state.json", "wlan-plan", "config", "restart.sig"):
            (self.sandbox / "run/zte-mesh" / name).write_text("stale\n")
        self.init_code("stop_service\nwrite_config || exit 1\n")
        self.assertFalse((self.sandbox / "run/zte-mesh/state.json").exists())
        self.assertIn("0.ssid=fixture\n", self.plan.read_text())

    def test_sync_idempotent_and_network_ipv4_ipv6_dns_dhcp_mac_preserved(self):
        baseline = self.wireless()
        self.update(committed=baseline)
        self.write_plan()
        self.run_sync()
        self.run_sync()
        self.assertEqual(len(self.events("uci", ["commit", "wireless"])), 1)
        self.assertEqual(len(self.events("wifi", ["reload"])), 1)
        self.assertIn("result=ok\n", self.status())
        self.assert_unchanged_network_and_macs(baseline)

    def test_unknown_security_reports_failure_without_mutation(self):
        self.update(committed=self.wireless())
        self.write_plan([{"radio": "0", "slot": "0", "ssid": "joined", "enabled": "1", "beacon_type": "999"}])
        self.run_sync(expected=1)
        self.assertIn("result=error\n", self.status())
        self.assertFalse(self.state()["pending"])
        self.assertFalse(self.events("wifi"))

    def test_failed_uci_set_reports_error_and_retries_same_plan(self):
        self.update(committed=self.wireless(), failures={"uci:set:wireless.default_radio1.ssid=joined": 1})
        self.write_plan()
        self.run_sync(once=False)
        failed = [e for e in self.events("uci") if e.get("failed")]
        self.assertEqual(len(failed), 1)
        self.assertEqual(self.state()["committed"].get("wireless.default_radio1.ssid"), "joined")
        self.assertEqual(len(self.events("wifi")), 1)
        self.assertIn("result=ok\n", self.status())

    def test_failed_commit_retries_without_new_config_change(self):
        self.update(committed=self.wireless(), failures={"uci:commit:wireless": 1})
        self.write_plan()
        self.run_sync(once=False)
        self.assertEqual(len(self.events("uci", ["commit", "wireless"])), 2)
        self.assertEqual(len(self.events("wifi")), 1)
        self.assertIn("result=ok\n", self.status())

    def test_failed_reload_survives_applier_process_restart(self):
        self.update(committed=self.wireless(), failures={"wifi:reload": 1})
        self.write_plan()
        self.run_sync(expected=1)
        self.assertIn("result=error\n", self.status())
        self.run_sync()
        self.assertEqual(len(self.events("wifi", ["reload"])), 2)
        self.assertIn("result=ok\n", self.status())

    def test_malformed_plan_does_not_clear_existing_backhaul(self):
        baseline = {**self.wireless(), "wireless.zte_backhaul_2g": "wifi-iface", "wireless.zte_backhaul_2g.ssid": "private-backhaul"}
        self.update(committed=baseline)
        self.plan.write_text("rows=not-a-number\n")
        self.run_sync(expected=1)
        self.assertEqual(values(self.state()), baseline)
        self.assertFalse(self.state()["pending"])

    def test_backhaul_option_change_applies_unchanged_plan(self):
        baseline = {**self.wireless(), "zte_mesh.main.backhaul": "multi_ap"}
        self.update(committed=baseline, sleep_hooks={"1": {"pending": {"zte_mesh.main.backhaul": "off"}}})
        self.write_plan([{"radio": "0", "slot": "3", "ssid": "backhaul", "key": "test-passphrase", "enabled": "1", "hidden": "1", "beacon_type": "3", "access": "64"}])
        self.run_sync(once=False)
        self.assertNotIn("wireless.zte_backhaul_2g", values(self.state()))
        self.assertEqual(len(self.events("wifi")), 2)

    def test_attach_retries_up_after_master_succeeded(self):
        (self.sandbox / "sys/class/net/lab-peer").mkdir()
        self.update(failures={"ip:link:set:dev:zmesh0:up": 1})
        self.run_code(private_source(ATTACH))
        self.assertTrue(self.state().get("port_up"))
        self.assertEqual(len(self.events("ip", ["link", "set", "dev", "zmesh0", "master", "br-lan"])), 1)
        self.assertEqual(len(self.events("ip", ["link", "set", "dev", "zmesh0", "up"])), 2)

    def test_attach_backhaul_disappears_then_returns(self):
        (self.sandbox / "sys/class/net/lab-peer").mkdir()
        self.update(max_sleeps=3, sleep_hooks={"1": {"remove": ["sys/class/net/zmesh0", "sys/class/net/br-lan/brif/zmesh0"]}, "2": {"mkdir": ["sys/class/net/lab-peer"]}})
        self.run_code(private_source(ATTACH))
        self.assertEqual(len(self.events("ip", ["link", "set", "dev", "zmesh0", "master", "br-lan"])), 2)
        self.assertTrue(self.state().get("port_up"))
    def test_missing_enable_option_does_not_start_on_reload(self):
        self.seed_profile()
        state = self.state()
        del state["committed"]["zte_mesh.main.enabled"]
        self.save(state)
        self.init_code("reload_service\n")
        self.assertEqual(len(self.events("stop")), 1)
        self.assertFalse(self.events("restart"))

    def test_search_has_bounded_period_and_respawn(self):
        self.seed_profile()
        self.init_code("start_service\n")
        params = [e["args"] for e in self.events("procd") if e["args"][0] == "param"]
        searches = [p for p in params if len(p) > 2 and p[1] == "command" and p[2].endswith("mesh-search")]
        self.assertEqual(len(searches), 1)
        self.assertEqual(searches[0][3:5], ["br-lan", "300"])
        self.assertIn(["param", "respawn", "240", "5", "5"], params)
        self.assertFalse(self.events("wifi"))

    def test_new_radio_pin_retries_ambiguous_mapping(self):
        baseline = {**self.wireless(), "wireless.radio2": "wifi-device", "wireless.radio2.band": "2g",
                    "wireless.default_radio2": "wifi-iface", "wireless.default_radio2.device": "radio2", "wireless.default_radio2.mode": "ap"}
        self.update(committed=baseline, sleep_hooks={"1": {"pending": {"zte_mesh.main.wifi_2g": "radio2"}}})
        self.write_plan()
        self.run_sync(once=False)
        self.assertEqual(self.state()["committed"].get("wireless.default_radio2.ssid"), "joined")
        self.assertNotIn("wireless.default_radio1.ssid", values(self.state()))
        self.assertIn("result=ok\n", self.status())

    def test_open_network_removes_old_credentials_idempotently(self):
        baseline = {**self.wireless(), "wireless.default_radio1.key": "old-test-key", "wireless.default_radio1.password": "old-test-key"}
        self.update(committed=baseline)
        self.write_plan([{"radio": "0", "slot": "0", "ssid": "open-test", "enabled": "1", "beacon_type": "0"}])
        self.run_sync()
        self.run_sync()
        self.assertNotIn("wireless.default_radio1.key", values(self.state()))
        self.assertNotIn("wireless.default_radio1.password", values(self.state()))
        self.assertEqual(len(self.events("wifi")), 1)

    def test_invalid_access_or_excess_rows_never_mutates_config(self):
        baseline = {**self.wireless(), "wireless.zte_backhaul_2g": "wifi-iface"}
        for invalid in ("rows=999999999999999999999\n", "rows=9\n", "rows=1\n0.radio=0\n0.access=999999999999999999999\n"):
            with self.subTest(plan=invalid):
                self.update(committed=baseline, pending={}, events=[])
                self.plan.write_text(invalid, newline="\n")
                self.run_sync(expected=1)
                self.assertEqual(values(self.state()), baseline)
                self.assertFalse(self.events("wifi"))

    def test_zero_padded_access_is_not_octal(self):
        self.update(committed=self.wireless())
        self.write_plan([{"radio": "0", "slot": "0", "ssid": "joined", "key": "test-passphrase", "enabled": "1", "beacon_type": "3", "access": "008"}])
        self.run_sync()
        self.assertIn("result=ok\n", self.status())

    def test_radio_enable_failure_is_visible_and_retryable(self):
        baseline = {**self.wireless(), "wireless.radio1.disabled": "1"}
        self.update(committed=baseline, failures={"uci:set:wireless.radio1.disabled=0": 1})
        self.write_plan()
        self.run_sync(expected=1)
        self.assertIn("result=error\n", self.status())
        self.assertFalse(self.events("wifi"))
        self.run_sync()
        self.assertEqual(values(self.state())["wireless.radio1.disabled"], "0")
        self.assertEqual(len(self.events("wifi")), 1)
        self.assert_unchanged_network_and_macs(baseline)

    def test_backhaul_delete_failure_is_visible_and_retryable(self):
        baseline = {**self.wireless(), "wireless.zte_backhaul_2g": "wifi-iface", "wireless.zte_backhaul_2g.ssid": "backhaul-test"}
        self.update(committed=baseline, failures={"uci:delete:wireless.zte_backhaul_2g": 1})
        self.write_plan()
        self.run_sync(expected=1)
        self.assertIn("result=error\n", self.status())
        self.assertFalse(self.events("wifi"))
        self.run_sync()
        self.assertNotIn("wireless.zte_backhaul_2g", values(self.state()))
        self.assertEqual(len(self.events("wifi")), 1)
    def test_chinese_profile_preserves_exact_bytes_and_mac(self):
        self.seed_profile()
        state = self.state()
        baseline = dict(state['committed'])
        state['committed']['zte_mesh.main.wifi_24g_ssid'] = '中兴家庭网络'
        self.save(state)
        self.init_code('write_config || exit 1\n')
        self.assertIn('0.ssid=中兴家庭网络\n'.encode(), self.plan.read_bytes())
        self.assertIn('1.ssid=中兴家庭网络\n'.encode(), self.plan.read_bytes())
        self.run_sync()
        self.assertEqual(values(self.state())['wireless.default_radio1.ssid'], '中兴家庭网络')
        self.assert_unchanged_network_and_macs(baseline)

    def test_chinese_ssid_byte_limit_and_suffix(self):
        self.seed_profile()
        self.init_code('uci set zte_mesh.main.wifi_24g_ssid=中文中文中文中文中文x\nwrite_config || exit 1\n')
        self.assertEqual(len('中文中文中文中文中文x'.encode()), 31)
        self.init_code('uci set zte_mesh.main.wifi_24g_ssid=中文中文中文中文中文xx\nif write_config; then exit 1; fi\ntrue\n')
        self.seed_profile()
        self.init_code('uci set zte_mesh.main.wifi_dual_band_sync=0\nuci set zte_mesh.main.wifi_24g_ssid=家庭\nuci set zte_mesh.main.wifi_5g_suffix=高速\nwrite_config || exit 1\n')
        self.assertIn('1.ssid=家庭高速\n'.encode(), self.plan.read_bytes())

    def test_invalid_utf8_plan_does_not_modify_configuration(self):
        baseline = self.wireless()
        self.update(committed=baseline)
        self.write_plan()
        data = self.plan.read_bytes().replace(b'0.ssid=joined', b'0.ssid=bad\xed\xa0\x80')
        self.plan.write_bytes(data)
        self.run_sync(expected=1)
        self.assertEqual(values(self.state()), baseline)
        self.assertFalse(self.events('wifi'))


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--mock":
        sys.exit(mock(sys.argv[2], sys.argv[3:]))
    unittest.main(verbosity=2)
