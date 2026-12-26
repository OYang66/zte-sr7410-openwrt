"""Execute real service shell functions with private, file-backed mocks.

Run with: python -I tests/test_service_optimization.py
No project shell script is sourced wholesale. Absolute runtime paths in the
extracted code are redirected beneath each test's TemporaryDirectory, and all
system-facing commands are replaced by mocks. This file also implements the
mock dispatcher so no project modules or third-party dependencies are imported.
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
FILES = REPO / "files"
RUNTIME_PATH = re.compile(
    r"(?<![A-Za-z0-9_.-])(?:/sysupgrade\.tgz\b|"
    r"/(?:var|etc|usr|sys|proc|run|tmp|dev|sbin|bin)(?=/|\b))"
)


def source(relative):
    return (FILES / relative).read_text(encoding="utf-8")


def function(relative, name):
    """Extract one top-level function, retaining its actual nested branches."""
    text = source(relative)
    start = re.search(r"(?m)^" + re.escape(name) + r"\(\)\s*\{[^\n]*\n", text)
    if start is None:
        raise AssertionError(f"Missing real function {name} in {relative}")
    end = re.search(r"(?m)^\}[ \t]*$", text[start.end():])
    if end is None:
        raise AssertionError(f"Missing function terminator for {name}")
    return text[start.start():start.end() + end.end()] + "\n"


def fragment(relative, start, end):
    text = source(relative)
    return text[text.index(start):text.index(end, text.index(start))]


def private_source(text):
    # Relative paths avoid spaces/drive-letter quoting issues in Git Bash.
    # Every shell is run with cwd set to its new private TemporaryDirectory.
    return RUNTIME_PATH.sub(lambda match: "sandbox" + match.group(0), text)


def effective(state):
    result = dict(state.get("committed", {}))
    for key, value in state.get("pending", {}).items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = value
    return result


def mock_main(command, args):
    root = Path(os.environ["SERVICE_TEST_ROOT"]).resolve()
    state_file = Path(os.environ["SERVICE_TEST_STATE"]).resolve()
    if state_file.parent != root or not (root / "sandbox").is_dir():
        raise RuntimeError("Mocks require a private test directory")
    state = json.loads(state_file.read_text(encoding="utf-8"))
    event = {"command": command, "args": args}
    state["events"].append(event)
    cleaned = list(args)
    while cleaned and cleaned[0] in ("-q", "-c"):
        option = cleaned.pop(0)
        if option == "-c":
            cleaned.pop(0)
    failure_key = command + ":" + ":".join(cleaned)
    failures = state.setdefault("failures", {})
    failed = failures.get(failure_key, 0) > 0
    if failed:
        failures[failure_key] -= 1
        event["failed"] = True
    result = 1 if failed else 0
    output = ""

    if not failed and command == "pidof":
        result = 0 if cleaned == ["clash"] and state.get("clash_running", False) else 1
        output = "7410\n" if result == 0 else ""
    elif not failed and command == "uci":
        op, *rest = cleaned
        values = effective(state)
        key = rest[0] if rest else ""
        if op == "get":
            if key not in values:
                result = 1
            else:
                output = str(values[key]) + "\n"
        elif op == "show":
            rows = []
            for name, value in values.items():
                if name == key or name.startswith(key + "."):
                    rendered = str(value) if name.count(".") == 1 else "'" + str(value) + "'"
                    rows.append(name + "=" + rendered)
            output = "\n".join(rows) + ("\n" if rows else "")
        elif op == "changes":
            output = "".join(
                f"{name}='{value}'\n" for name, value in state["pending"].items()
                if name == key or name.startswith(key + ".")
            )
        elif op == "set":
            name, value = key.split("=", 1)
            state["pending"][name] = value
        elif op == "revert":
            for name in list(state["pending"]):
                if name == key or name.startswith(key + "."):
                    del state["pending"][name]
        elif op == "commit":
            for name in list(state["pending"]):
                if name == key or name.startswith(key + "."):
                    value = state["pending"].pop(name)
                    if value is None:
                        state["committed"].pop(name, None)
                    else:
                        state["committed"][name] = value
        elif op == "delete":
            matches = [name for name in values if name == key or name.startswith(key + ".")]
            if not matches:
                result = 1
            for name in matches:
                state["pending"][name] = None
        elif op == "del_list":
            # The cleanup tests only need to observe the real operation.
            pass
        else:
            raise AssertionError(f"Unsupported UCI mock operation: {cleaned}")
    elif not failed and command == "jsonfilter":
        try:
            value = json.loads(sys.stdin.read())
            expression = args[args.index("-e") + 1]
            for name, index in re.findall(r"\.([A-Za-z0-9_]+)|\[([0-9]+)\]", expression):
                value = value[name] if name else value[int(index)]
            if isinstance(value, bool):
                output = "true\n" if value else "false\n"
            elif isinstance(value, (dict, list)):
                output = json.dumps(value) + "\n"
            else:
                output = str(value) + "\n"
        except (ValueError, KeyError, IndexError, TypeError):
            result = 1
    elif not failed and command == "ubus":
        if any(arg.startswith("hostapd.") for arg in args):
            output = json.dumps(state.get("hostapd", {})) + "\n"
        else:
            output = json.dumps(state.get("wireless_status", {})) + "\n"
    elif not failed and command == "iw":
        if state.get("iw_channel", True):
            output = "Interface phy0-ap0\n\tchannel 36 (5180 MHz), width: 80 MHz\n"
    elif not failed and command == "sleep":
        hook = state.get("sleep_hooks", {}).pop(args[0], {})
        state["pending"].update(hook.get("pending", {}))
    elif not failed and command == "fw4" and args == ["reload"]:
        values = effective(state)
        if values.get("firewall.@defaults[0].flow_offloading") == "1":
            flags = "flags offload;" if values.get("firewall.@defaults[0].flow_offloading_hw") == "1" else ""
            state["flowtable"] = "table inet fw4 { flowtable ft { " + flags + " } }\n"
        else:
            state["flowtable"] = ""
    elif not failed and command == "nft":
        if args != ["list", "flowtable", "inet", "fw4", "ft"]:
            event["unexpected"] = True
            result = 97
        else:
            output = state.get("flowtable", "")
            result = 0 if output else 1
    elif not failed and command == "guard":
        event["runtime_check"] = os.environ.get("SR7410_CHECK_RUNTIME", "0")
    elif not failed and command == "mesh-write":
        signature = root / "sandbox/run/zte-mesh/restart.sig"
        signature.write_text(state["new_signature"], encoding="utf-8")
    elif not failed and command == "mesh-running":
        result = 0 if state.get("mesh_running", True) else 1
    elif not failed and command == "ip":
        if args[:2] == ["link", "del"]:
            state["kernel_devices"] = [dev for dev in state.get("kernel_devices", []) if dev != args[2]]
        else:
            # Do not allow a regression to silently enumerate global macvlans.
            result = 97
            event["unexpected"] = True
    elif command not in {
        "uci", "jsonfilter", "ubus", "iw", "sleep", "mesh-write", "mesh-running",
        "ip", "nft", "fw4", "logger", "wifi", "modprobe", "sysctl", "guard",
        "openclash", "wan-ports", "mount_root", "sync", "mesh-stop", "mesh-restart",
        "firewall-service", "mwan3-service", "ifdown", "ifup",
    }:
        raise AssertionError(f"Unexpected system-facing command: {command}")

    state_file.write_text(json.dumps(state), encoding="utf-8")
    sys.stdout.write(output)
    return result


class ShellServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sr7410-service-tests-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sandbox = self.root / "sandbox"
        for path in ("bin", "var/run", "etc/init.d", "usr/libexec", "sys/class/net", "run/zte-mesh", "dev"):
            (self.sandbox / path).mkdir(parents=True, exist_ok=True)
        (self.sandbox / "dev/null").touch()
        self.state_file = self.root / "state.json"
        self.save({
            "committed": {}, "pending": {}, "events": [], "failures": {},
            "hostapd": {"dfs": {"cac_active": False}}, "iw_channel": True,
        })
        self.env = dict(os.environ)
        self.env.update({
            "SERVICE_TEST_ROOT": str(self.root),
            "SERVICE_TEST_STATE": str(self.state_file),
            "SERVICE_TEST_PYTHON": sys.executable,
            "SERVICE_TEST_HARNESS": str(Path(__file__).resolve()),
            "PATH": str(self.sandbox / "bin") + os.pathsep + self.env.get("PATH", ""),
            "BASH_ENV": "", "ENV": "", "RUNDIR": "sandbox/run/zte-mesh",
            "SR7410_CHECK_RUNTIME": "0",
        })
        self.bash = shutil.which("bash")
        if not self.bash:
            self.skipTest("Local Bash is required")
        for name in ("uci", "fw4", "nft", "logger", "wifi", "ubus", "iw", "sleep", "jsonfilter", "modprobe", "sysctl", "ip", "mount_root", "sync", "ifdown", "ifup", "pidof"):
            self.install_mock(self.sandbox / "bin" / name, name)
        self.install_mock(self.sandbox / "etc/init.d/openclash", "openclash")
        self.install_mock(self.sandbox / "etc/init.d/firewall", "firewall-service")
        self.install_mock(self.sandbox / "etc/init.d/mwan3", "mwan3-service")
        self.install_mock(self.sandbox / "usr/libexec/zx279133-wan-ports", "wan-ports")
        guard = self.root / "guard-functions.sh"
        # Extracted functions still need their real global lock and helper context.
        # Keep the lock beneath the sandbox; otherwise flock retries on an invalid fd.
        guard_text = source("etc/init.d/sr7410-feature-guard")
        lock = re.search(r"^LOCK_FILE=.*$", guard_text, re.M)
        self.assertIsNotNone(lock)
        self.guard_code = (lock.group(0) + "\n"
                           + function("etc/init.d/sr7410-feature-guard", "disable_woe_if_active")
                           + function("etc/init.d/sr7410-feature-guard", "apply_guard"))
        guard.write_text(private_source(self.guard_code), encoding="utf-8")
        self.env["SERVICE_TEST_GUARD"] = str(guard)
        self.install_mock(
            self.sandbox / "etc/init.d/sr7410-feature-guard", "guard",
            '. "$SERVICE_TEST_GUARD"\napply_guard\n',
        )

    def install_mock(self, path, command, after=""):
        path.write_text(
            '#!/bin/bash\n"$SERVICE_TEST_PYTHON" -I "$SERVICE_TEST_HARNESS" --mock '
            + shlex.quote(command) + ' "$@" || exit $?\n' + after,
            encoding="utf-8",
        )
        path.chmod(0o755)

    def save(self, state):
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

    def state(self):
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def configure(self, **updates):
        state = self.state()
        state.update(updates)
        self.save(state)

    def run_shell(self, code, expected=0):
        script = self.root / "case.sh"
        script.write_text(private_source(code), encoding="utf-8")
        result = subprocess.run(
            [self.bash, "--noprofile", "--norc", str(script)],
            cwd=self.root, env=self.env, text=True, capture_output=True, timeout=120,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def events(self, command, args=None):
        return [event for event in self.state()["events"] if event["command"] == command and (args is None or event["args"] == args)]

    def success_logs(self):
        return [event for event in self.events("logger") if "Applied offload policy" in " ".join(event["args"])]

    def seed_guard(self, firewall="1", conflict=None, oc_mode=None):
        config = {
            "firewall.@defaults[0].flow_offloading": firewall,
            "firewall.@defaults[0].flow_offloading_hw": firewall,
            "turboacc.config.enabled": "1", "turboacc.config.sw_flow": "1",
            "turboacc.config.hw_flow": "1", "turboacc.config.bbr_cca": "1",
            "openclash.config.enable": "0",
        }
        if conflict:
            config[conflict + ".test.enabled"] = "1"
        if oc_mode:
            config.update({
                "openclash.config.enable": "1", "openclash.config.en_mode": oc_mode,
                "openclash.config.ipv6_enable": "1", "openclash.config.china_ip_route": "1",
                "openclash.config.enable_meta_sniffer": "1", "openclash.config.router_self_proxy": "1",
            })
        self.configure(committed=config, clash_running=bool(oc_mode))

    def run_guard(self, expected=0):
        return self.run_shell(self.guard_code + "apply_guard\n", expected)

    def assert_offload(self, value):
        values = effective(self.state())
        for key in ("flow_offloading", "flow_offloading_hw"):
            self.assertEqual(values["firewall.@defaults[0]." + key], value)

    def test_guard_disables_each_conflict_and_restores_preferences(self):
        for conflict in ("sqm", "qos", "eqos", "mwan3"):
            with self.subTest(conflict=conflict):
                self.configure(pending={}, events=[], failures={})
                self.seed_guard(conflict=conflict)
                self.run_guard()
                self.assert_offload("0")
                state = self.state()
                self.assertEqual(state["committed"]["turboacc.config.hw_flow"], "1")
                state["committed"][conflict + ".test.enabled"] = "0"
                self.save(state)
                self.run_guard()
                self.assert_offload("1")
                self.assertEqual(len(self.events("fw4", ["reload"])), 2)

    def test_guard_tun_conflict_and_release(self):
        self.seed_guard(oc_mode="redir-host-tun")
        self.run_guard()
        self.assert_offload("0")
        state = self.state()
        state["committed"]["openclash.config.enable"] = "0"
        self.save(state)
        self.run_guard()
        self.assert_offload("1")

    def test_guard_no_change_skips_commit_and_firewall_reload(self):
        self.seed_guard()
        self.run_guard()
        self.assertFalse(self.events("fw4"))
        self.assertFalse(self.events("uci", ["commit", "firewall"]))
        self.assertFalse(self.success_logs())

    def test_guard_hardware_requires_software_offload(self):
        self.seed_guard()
        state = self.state()
        state["committed"]["turboacc.config.sw_flow"] = "0"
        self.save(state)
        self.run_guard()
        self.assert_offload("0")

    def assert_guard_retries_failure(self, failure):
        self.seed_guard(conflict="mwan3", oc_mode="redir-host")
        self.configure(failures={failure: 1})
        self.run_guard(expected=1)
        self.assert_offload("0")
        pending = self.sandbox / "var/run/sr7410-offload.pending"
        self.assertTrue(pending.is_file())
        self.assertFalse(self.success_logs())
        self.assertFalse(self.events("openclash"))
        sets = len([event for event in self.events("uci") if "set" in event["args"]])
        previous_values = effective(self.state())
        self.run_guard()
        self.assertEqual(effective(self.state()), previous_values)
        self.assertEqual(len([event for event in self.events("uci") if "set" in event["args"]]), sets)
        self.assertFalse(pending.exists())
        self.assertEqual(len(self.success_logs()), 1)
        self.assertEqual(len(self.events("openclash", ["reload", "firewall"])), 1)
        reloads = len(self.events("fw4", ["reload"]))
        self.run_guard()
        self.assertEqual(len(self.events("fw4", ["reload"])), reloads)
        self.assertEqual(len(self.success_logs()), 1)

    def test_guard_retries_failed_check_without_new_uci_changes(self):
        self.assert_guard_retries_failure("fw4:check")

    def test_guard_retries_failed_reload_without_new_uci_changes(self):
        self.assert_guard_retries_failure("fw4:reload")

    def test_guard_retries_failed_commit_without_new_uci_changes(self):
        self.assert_guard_retries_failure("uci:commit:firewall")

    def test_guard_runtime_missing_flowtable_retries_without_uci_changes(self):
        self.seed_guard()
        self.env["SR7410_CHECK_RUNTIME"] = "1"
        self.configure(flowtable="", failures={"fw4:reload": 1})
        original = effective(self.state())
        self.run_guard(expected=1)
        self.assertEqual(effective(self.state()), original)
        self.assertTrue((self.sandbox / "var/run/sr7410-offload.pending").exists())
        self.assertFalse(self.success_logs())
        self.run_guard()
        self.assertEqual(effective(self.state()), original)
        self.assertFalse([event for event in self.events("uci") if "set" in event["args"]])
        self.assertIn("flags offload", self.state()["flowtable"])
        self.assertFalse((self.sandbox / "var/run/sr7410-offload.pending").exists())
        self.assertEqual(len(self.success_logs()), 1)
        self.run_guard()
        self.assertEqual(len(self.events("fw4", ["reload"])), 2)
        self.assertEqual(len(self.events("nft")), 3)
        self.assertFalse([event for event in self.events("nft") if event.get("unexpected")])

    def test_guard_runtime_hardware_flags_mismatch_reloads_without_uci_changes(self):
        self.env["SR7410_CHECK_RUNTIME"] = "1"
        for wanted_hw in ("1", "0"):
            with self.subTest(wanted_hw=wanted_hw):
                self.configure(pending={}, events=[], failures={})
                self.seed_guard()
                state = self.state()
                state["committed"]["firewall.@defaults[0].flow_offloading_hw"] = wanted_hw
                state["committed"]["turboacc.config.hw_flow"] = wanted_hw
                wrong_flags = "flags offload;" if wanted_hw == "0" else ""
                state["flowtable"] = "table inet fw4 { flowtable ft { " + wrong_flags + " } }"
                self.save(state)
                original = effective(state)
                self.run_guard()
                self.assertEqual(effective(self.state()), original)
                self.assertFalse([event for event in self.events("uci") if "set" in event["args"]])
                self.assertEqual("flags offload" in self.state()["flowtable"], wanted_hw == "1")
                self.run_guard()
                self.assertEqual(len(self.events("fw4", ["reload"])), 1)

    def test_guard_runtime_matching_flowtable_skips_firewall_application(self):
        self.seed_guard()
        self.env["SR7410_CHECK_RUNTIME"] = "1"
        self.configure(flowtable="table inet fw4 { flowtable ft { flags offload; } }")
        self.run_guard()
        self.assertEqual(len(self.events("nft", ["list", "flowtable", "inet", "fw4", "ft"])), 1)
        self.assertFalse(self.events("fw4"))
        self.assertFalse(self.events("uci", ["commit", "firewall"]))
        self.assertFalse(self.success_logs())

    def test_guard_runtime_disabled_offload_removes_leftover_flowtable(self):
        self.seed_guard(firewall="0", conflict="mwan3")
        self.env["SR7410_CHECK_RUNTIME"] = "1"
        self.configure(flowtable="table inet fw4 { flowtable ft { flags offload; } }")
        self.run_guard()
        self.assertEqual(self.state()["flowtable"], "")
        self.assertFalse([event for event in self.events("uci") if "set" in event["args"]])
        self.run_guard()
        self.assertEqual(len(self.events("fw4", ["reload"])), 1)

    def run_turboacc(self, expected=0):
        return self.run_shell(function("etc/init.d/turboacc", "apply_acceleration") + "apply_acceleration\n", expected)

    def test_turboacc_calls_real_guard_and_does_not_reenable_mwan_offload(self):
        self.seed_guard(conflict="mwan3")
        self.run_turboacc()
        self.assertEqual(len(self.events("guard", ["reload"])), 1)
        self.assertEqual(self.events("guard")[0]["runtime_check"], "1")
        self.assertEqual(len(self.events("nft")), 1)
        self.assert_offload("0")
        self.assertEqual(len(self.events("fw4", ["reload"])), 1)
        self.assertEqual(len(self.events("sysctl", ["-w", "net.ipv4.tcp_congestion_control=bbr"])), 1)

    def test_turboacc_disabled_has_no_actions(self):
        self.configure(committed={"turboacc.config.enabled": "0"})
        self.run_turboacc()
        self.assertEqual([event["command"] for event in self.state()["events"]], ["uci"])

    def test_turboacc_failed_guard_does_not_apply_bbr(self):
        self.seed_guard()
        self.configure(failures={"guard:reload": 1})
        self.run_turboacc(expected=1)
        self.assertFalse(self.events("sysctl"))
        self.assertFalse(self.events("modprobe"))

    def seed_watchdog(self, up=False, pending=False, autostart=True, cac=False):
        self.configure(committed={
            "wireless.radio0": "wifi-device", "wireless.radio0.disabled": "0",
            "wireless.default_radio0": "wifi-iface", "wireless.default_radio0.device": "radio0",
            "wireless.default_radio0.disabled": "0",
        }, hostapd={"dfs": {"cac_active": cac}})
        self.env["STATUS_JSON"] = json.dumps({"radio0": {
            "up": up, "pending": pending, "autostart": autostart,
            "interfaces": [{"ifname": "phy0-ap0"}],
        }})
        interface = self.sandbox / "sys/class/net/phy0-ap0"
        (interface / "queues/rx-0").mkdir(parents=True)
        (interface / "operstate").write_text("down\n", encoding="utf-8")
        for name in ("rps_cpus", "rps_flow_cnt"):
            (interface / "queues/rx-0" / name).write_text("0\n", encoding="utf-8")

    def run_watchdog(self, count=8, expected_count=0):
        code = "INTERVAL=30\nFAIL_THRESHOLD_NOCHAN=2\nFAIL_THRESHOLD_DOWN=4\n"
        for name in ("get_fail_count", "set_fail_count", "has_enabled_iface", "check_radio"):
            code += function("usr/sbin/sr7410-wifi-watchdog", name)
        code += f'for ((attempt=0; attempt<{count}; attempt++)); do check_radio radio0 "$STATUS_JSON"; done\n'
        code += f'[[ "$(get_fail_count radio0)" == {expected_count} ]]\n'
        self.run_shell(code)

    def test_watchdog_up_false_pending_false_cac_true_never_recovers(self):
        self.seed_watchdog(cac=True)
        self.run_watchdog(count=8)
        self.assertFalse(self.events("wifi"))
        self.assertFalse(self.events("logger"))
        self.assertEqual(len(self.events("ubus")), 8)

    def test_watchdog_real_down_recovers_at_threshold(self):
        self.seed_watchdog()
        self.run_watchdog(count=2)
        self.assertEqual([event["args"] for event in self.events("wifi")], [["down", "radio0"], ["up", "radio0"]])
        self.assertEqual(len(self.events("logger")), 1)

    def test_watchdog_pending_skips_recovery(self):
        self.seed_watchdog(pending=True)
        self.run_watchdog()
        self.assertFalse(self.events("wifi"))
        self.assertFalse(self.events("ubus"))

    def test_watchdog_intentionally_disabled_skips_recovery(self):
        for intent in ("radio", "iface", "autostart"):
            with self.subTest(intent=intent):
                # Reuse this test's private interface directory.
                if not (self.sandbox / "sys/class/net/phy0-ap0").exists():
                    self.seed_watchdog()
                state = self.state()
                state["events"] = []
                state["committed"]["wireless.radio0.disabled"] = "1" if intent == "radio" else "0"
                state["committed"]["wireless.default_radio0.disabled"] = "1" if intent == "iface" else "0"
                self.save(state)
                status = json.loads(self.env["STATUS_JSON"])
                status["radio0"]["autostart"] = intent != "autostart"
                self.env["STATUS_JSON"] = json.dumps(status)
                self.run_watchdog()
                self.assertFalse(self.events("wifi"))
                self.assertFalse(self.events("ubus"))

    def test_watchdog_healthy_interface_keeps_rps(self):
        self.seed_watchdog(up=True)
        interface = self.sandbox / "sys/class/net/phy0-ap0"
        (interface / "operstate").write_text("up\n", encoding="utf-8")
        self.run_watchdog(count=1)
        self.assertEqual((interface / "queues/rx-0/rps_cpus").read_text().strip(), "3")
        self.assertEqual((interface / "queues/rx-0/rps_flow_cnt").read_text().strip(), "2048")
        self.assertFalse(self.events("wifi"))

    def seed_done(self, pending=None, hook=None):
        self.configure(committed={"wireless.radio1.rxantenna": "6"}, pending=pending or {}, sleep_hooks={"5": hook} if hook else {})
        (self.sandbox / "sys/class/net/phy1-ap0").mkdir()
        (self.sandbox / "etc/diag.sh").write_text("set_state() { :; }\n", encoding="utf-8")

    def run_done(self):
        self.run_shell(function("etc/init.d/done", "boot") + "boot\nwait\n")

    def test_done_preserves_initial_pending_and_skips_calibration(self):
        initial = {"wireless.default_radio1.hidden": "1"}
        self.seed_done(pending=initial)
        self.run_done()
        self.assertEqual(self.state()["pending"], initial)
        self.assertFalse(self.events("wifi"))
        self.assertFalse([event for event in self.events("uci") if "set" in event["args"]])

    def test_done_restores_only_own_rxantenna_without_commit(self):
        self.seed_done()
        self.run_done()
        self.assertEqual(self.state()["pending"], {})
        self.assertEqual(self.state()["committed"]["wireless.radio1.rxantenna"], "6")
        self.assertEqual([event["args"] for event in self.events("uci") if "revert" in event["args"]], [["revert", "wireless.radio1.rxantenna"]])
        self.assertEqual(len(self.events("wifi", ["reload", "radio1"])), 2)
        self.assertFalse([event for event in self.events("uci") if "commit" in event["args"]])

    def test_done_preserves_pending_added_during_calibration(self):
        added = {"wireless.default_radio1.hidden": "1"}
        self.seed_done(hook={"pending": added})
        self.run_done()
        self.assertEqual(self.state()["pending"], added)
        self.assertEqual(len(self.events("wifi", ["reload", "radio1"])), 2)

    def test_done_does_not_revert_rxantenna_changed_by_another_writer(self):
        added = {"wireless.radio1.rxantenna": "4", "wireless.default_radio1.hidden": "1"}
        self.seed_done(hook={"pending": added})
        self.run_done()
        self.assertEqual(self.state()["pending"], added)
        self.assertFalse([event for event in self.events("uci") if "revert" in event["args"]])
        self.assertEqual(len(self.events("wifi", ["reload", "radio1"])), 1)

    def run_mesh(self, enabled="1", old="same", new="same", running=True, fail=False, expected=0):
        self.configure(committed={"zte_mesh.main.enabled": enabled}, new_signature=new, mesh_running=running, failures={"mesh-write:": 1} if fail else {})
        (self.sandbox / "run/zte-mesh/restart.sig").write_text(old, encoding="utf-8")
        mocks = '''
config_load() { :; }
config_get_bool() { local value; value="$(uci -q get "zte_mesh.$2.$3")"; printf -v "$1" '%s' "${value:-$4}"; }
write_config() { "$SERVICE_TEST_PYTHON" -I "$SERVICE_TEST_HARNESS" --mock mesh-write; }
procd_running() { "$SERVICE_TEST_PYTHON" -I "$SERVICE_TEST_HARNESS" --mock mesh-running "$@"; }
stop() { "$SERVICE_TEST_PYTHON" -I "$SERVICE_TEST_HARNESS" --mock mesh-stop; }
restart() { "$SERVICE_TEST_PYTHON" -I "$SERVICE_TEST_HARNESS" --mock mesh-restart; }
'''
        self.run_shell(mocks + function("etc/init.d/zte-mesh", "reload_service") + "reload_service\n", expected)

    def test_mesh_disabled_reload_stops_without_writing_config(self):
        self.run_mesh(enabled="0")
        self.assertEqual(len(self.events("mesh-stop")), 1)
        self.assertFalse(self.events("mesh-write"))
        self.assertFalse(self.events("mesh-restart"))

    def test_mesh_identical_signature_does_not_restart(self):
        self.run_mesh()
        self.assertEqual(len(self.events("mesh-write")), 1)
        self.assertFalse(self.events("mesh-restart"))
        self.assertFalse(self.events("mesh-stop"))

    def test_mesh_changed_signature_restarts(self):
        self.run_mesh(new="changed")
        self.assertEqual(len(self.events("mesh-restart")), 1)

    def test_mesh_stopped_controller_restarts_even_with_same_signature(self):
        self.run_mesh(running=False)
        self.assertEqual(len(self.events("mesh-restart")), 1)

    def test_mesh_invalid_config_stops_and_returns_failure(self):
        self.run_mesh(fail=True, expected=1)
        self.assertEqual(len(self.events("mesh-stop")), 1)
        self.assertFalse(self.events("mesh-restart"))

    def run_syncdial_preflight_collision(self, collision, dual=False):
        config = {
            "syncdial.config.enabled": "1", "syncdial.config.nomwan": "0",
            "syncdial.config.wanselect": "wan", "syncdial.config.wannum": "2" if dual else "3",
            "syncdial.config.dial_type": "2" if dual else "1",
            "network.wan": "interface", "network.wan.proto": "dhcp", "network.wan.device": "eth0",
            "firewall.wan_zone": "zone", "firewall.wan_zone.name": "wan",
        }
        if dual:
            config.update({
                "syncdial.config.wanselect2": "wan2", "syncdial.config.wannum2": "2",
                "network.wan2": "interface", "network.wan2.proto": "dhcp", "network.wan2.device": "eth1",
            })
        config.update(collision)
        initial_pending = {"network.keep.metric": "7"}
        self.configure(committed=config, pending=initial_pending)
        for device in ("eth0", "eth1"):
            (self.sandbox / "sys/class/net" / device).mkdir()
        relative = "bin/genwancfg"
        code = "set -eu\nCFG=sandbox/etc/config\nAPPLY=0\n"
        code += fragment(relative, "u() {", "derive_mac() {")
        code += function(relative, "derive_mac") + function(relative, "run_once") + "run_once\n"
        result = self.run_shell(code, expected=1)
        self.assertIn("not managed by syncdial", result.stderr)
        self.assertEqual(self.state()["committed"], config)
        self.assertEqual(self.state()["pending"], initial_pending)
        self.assertTrue(self.events("uci"))
        self.assertFalse([event for event in self.events("uci") if any(
            op in event["args"] for op in ("set", "delete", "commit", "add_list", "del_list", "reorder")
        )])
        self.assertFalse(self.events("ubus"))
        self.assertFalse(self.events("ip"))
        self.assertFalse(self.events("guard"))

    def test_syncdial_late_interface_collision_has_zero_configuration_writes(self):
        # vwan1 is free; collision in the NEXT target must be found before the
        # primary mwan3 interface or vwan1 is staged.
        self.run_syncdial_preflight_collision({"network.vwan2": "interface"})

    def test_syncdial_second_upstream_device_collision_has_zero_configuration_writes(self):
        # The second upstream's first generated device collides, despite a
        # claimed marker: its wrong type prevents verified ownership.
        self.run_syncdial_preflight_collision({
            "network.macvlandev_macvlan2": "device",
            "network.macvlandev_macvlan2.type": "bridge",
            "network.macvlandev_macvlan2.name": "unrelated-bridge",
            "network.macvlandev_macvlan2.syncdial_managed": "1",
        }, dual=True)

    def run_syncdial_cleanup(self, desired_vwan="", desired_devs=""):
        # Execute ownership discovery AND both real cleanup loops. No generation,
        # network reload, redial, firewall service, or global device enumeration.
        relative = "bin/genwancfg"
        code = 'enabled=0\nu() { uci -q "$@"; }\nget() { u get "$1" 2>/dev/null || true; }\n'
        code += fragment(relative, "\told=$(u show network", "\told_mwan_srcs=")
        code += "desired_vwan=" + shlex.quote(desired_vwan) + "\n"
        code += "desired_devs=" + shlex.quote(desired_devs) + "\nzone=wan\n"
        code += fragment(relative, "\t# Clean up removed or disabled vwan interfaces", "\t# Restore mwan3 primary source interfaces")
        code += fragment(relative, "\t\t# Only devices with a verified syncdial owner", "\t\t# Concurrent redial")
        self.run_shell(code)
        self.assertFalse([event for event in self.events("ip") if event.get("unexpected")])

    def test_syncdial_cleanup_preserves_active_legacy_and_unknown_prefix_devices(self):
        config = {
            "network.vwan1": "interface", "network.vwan1.syncdial_managed": "1",
            "network.macvlandev_macvlan1": "device", "network.macvlandev_macvlan1.type": "macvlan",
            "network.macvlandev_macvlan1.name": "macvlan1",
            "network.macvlandev_macvlan2": "device", "network.macvlandev_macvlan2.type": "macvlan",
            "network.macvlandev_macvlan2.name": "macvlan2", "network.macvlandev_macvlan2.syncdial_managed": "1",
            "network.macvlandev_macvlan3": "device", "network.macvlandev_macvlan3.type": "macvlan",
            "network.macvlandev_macvlan3.name": "macvlan3",
            "network.macvlandev_macvlan4": "device", "network.macvlandev_macvlan4.type": "bridge",
            "network.macvlandev_macvlan4.name": "macvlan4", "network.macvlandev_macvlan4.syncdial_managed": "1",
        }
        self.configure(committed=config, kernel_devices=["macvlan1", "macvlan2", "macvlan3", "macvlan4", "user-macvlan"])
        self.run_syncdial_cleanup("vwan1", "macvlandev_macvlan1")
        values = effective(self.state())
        self.assertNotIn("network.macvlandev_macvlan2", values)
        for index in (1, 3, 4):
            self.assertIn(f"network.macvlandev_macvlan{index}", values)
        self.assertEqual(self.state()["kernel_devices"], ["macvlan1", "macvlan3", "macvlan4", "user-macvlan"])
        self.assertEqual([event["args"] for event in self.events("ip")], [["link", "del", "macvlan2"]])

    def test_syncdial_cleanup_removes_verified_retired_legacy_device(self):
        self.configure(committed={
            "network.vwan1": "interface", "network.vwan1.syncdial_managed": "1",
            "network.macvlandev_macvlan1": "device", "network.macvlandev_macvlan1.type": "macvlan",
            "network.macvlandev_macvlan1.name": "macvlan1",
        }, kernel_devices=["macvlan1", "user-macvlan"])
        self.run_syncdial_cleanup()
        self.assertNotIn("network.macvlandev_macvlan1", effective(self.state()))
        self.assertEqual(self.state()["kernel_devices"], ["user-macvlan"])

    def test_syncdial_cleanup_preserves_unverified_device_even_with_removed_vwan(self):
        self.configure(committed={
            "network.vwan1": "interface", "network.vwan1.syncdial_managed": "1",
            "network.macvlandev_macvlan1": "device", "network.macvlandev_macvlan1.type": "bridge",
            "network.macvlandev_macvlan1.name": "unrelated-bridge",
        }, kernel_devices=["unrelated-bridge"])
        self.run_syncdial_cleanup()
        self.assertIn("network.macvlandev_macvlan1", effective(self.state()))
        self.assertEqual(self.state()["kernel_devices"], ["unrelated-bridge"])


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--mock":
        sys.exit(mock_main(sys.argv[2], sys.argv[3:]))
    unittest.main(verbosity=2)
