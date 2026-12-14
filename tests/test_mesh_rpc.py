"""Execute the complete Mesh RPC plugin with private paths and command stubs.

Run with: python -I tests/test_mesh_rpc.py
Only literal absolute runtime paths are redirected in a private copy. No source
parameters are introduced, router commands are never invoked, and no third-party
packages or project Python modules are imported.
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
PLUGIN = REPO / "files/usr/libexec/rpcd/luci.zte-mesh"
MAC = "aa:bb:cc:dd:ee:ff"
PATHS = re.compile(r"(?<![A-Za-z0-9_.-])/(?:usr|etc|sys|run|dev)(?=/|\b)")


def mock_main(command, args):
    root = Path(os.environ["MESH_TEST_ROOT"]).resolve()
    fixture = root / "fixture.json"
    if not (root / "sandbox/bin").is_dir():
        raise RuntimeError("Mocks require a private sandbox")
    data = json.loads(fixture.read_text(encoding="utf-8"))
    data["events"].append({"command": command, "args": args})
    output, result = "", 0
    if command == "ubus":
        if args != ["call", "service", "list", '{"name":"zte-mesh"}']:
            raise AssertionError(f"Unexpected ubus invocation: {args}")
        result = data.get("ubus_exit", 0)
        output = data.get("procd_raw", json.dumps(data["procd"]))
    elif command == "uci":
        if args != ["-q", "get", "zte_mesh.main.mesh_role"]:
            raise AssertionError(f"Unexpected uci invocation: {args}")
        output = data.get("role", "master")
    elif command == "date":
        if args == ["+%s"]:
            output = "200"
        elif len(args) == 3 and args[0] == "-r" and args[2] == "+%s":
            output = str(200 - data.get("age", 0))
        else:
            raise AssertionError(f"Unexpected date invocation: {args}")
    elif command == "sleep":
        if args != ["1"]:
            raise AssertionError(f"Unexpected sleep invocation: {args}")
        action_files = list((root / "sandbox/run/zte-mesh/actions").glob("*.act"))
        if data.get("stop_on_sleep"):
            data["procd"]["zte-mesh"]["instances"]["controller"]["running"] = False
        if action_files and "reply" in data:
            state_path = root / "sandbox/run/zte-mesh/state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            action_id = data.get("reply_id", action_files[0].stem)
            state["actions"] = [{"id": action_id, "status": status}
                                for status in data.get("reply_statuses", [data["reply"]])]
            state_path.write_text(json.dumps(state), encoding="utf-8")
    elif command == "restart":
        if args != ["restart"]:
            raise AssertionError(f"Unexpected service invocation: {args}")
    elif command == "jsonfilter":
        try:
            if "-s" in args:
                value = json.loads(args[args.index("-s") + 1])
            elif "-i" in args:
                value = json.loads((root / args[args.index("-i") + 1]).read_text(encoding="utf-8"))
            else:
                value = json.loads(sys.stdin.read())
            expr = args[args.index("-e") + 1]
            if expr == '@["zte-mesh"].instances.controller.running':
                values = [value["zte-mesh"]["instances"]["controller"]["running"]]
            elif expr == "@":
                values = [value]
            elif re.fullmatch(r"@\.[A-Za-z_]+", expr):
                values = [value[expr[2:]]]
            else:
                match = re.fullmatch(r"@\.(nodes|actions)\[@\.(mac|id)='([^']+)'\]\.(online|zte|status)", expr)
                if not match:
                    raise AssertionError(f"Unsupported jsonfilter expression: {expr}")
                array, key, expected, field = match.groups()
                values = [item[field] for item in value[array] if item.get(key) == expected and field in item]
            output = "\n".join(json.dumps(item, separators=(",", ":")) if not isinstance(item, str) else item for item in values)
            result = 0 if values else 1
        except (ValueError, KeyError, IndexError, TypeError, OSError):
            result = 1
    else:
        raise AssertionError(f"Unexpected system command: {command}")
    fixture.write_text(json.dumps(data), encoding="utf-8")
    if output:
        print(output)
    return result


class MeshRpcTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sr7410-mesh-rpc-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sandbox = self.root / "sandbox"
        for name in ("bin", "run/zte-mesh/actions", "usr/lib/zte-mesh/root", "usr/libexec/zte-mesh", "etc/init.d", "sys/class/net", "dev"):
            (self.sandbox / name).mkdir(parents=True, exist_ok=True)
        (self.sandbox / "dev/null").touch()
        self.fixture = self.root / "fixture.json"
        self.configure(events=[], procd={"zte-mesh": {"instances": {"controller": {"running": True}}}})
        self.state_path = self.sandbox / "run/zte-mesh/state.json"
        self.write_state()
        self.env = dict(os.environ)
        self.env.update({
            "MESH_TEST_ROOT": str(self.root), "MESH_TEST_PYTHON": sys.executable,
            "MESH_TEST_HARNESS": str(Path(__file__).resolve()),
            "PATH": str(self.sandbox / "bin") + os.pathsep + self.env.get("PATH", ""),
            "BASH_ENV": "", "ENV": "", "ZTE_MESH_RUNDIR": "sandbox/run/zte-mesh",
            "ZTE_MESH_ACTION_WAIT": "1",
        })
        self.bash = shutil.which("bash")
        if not self.bash:
            self.skipTest("Local Bash is required")
        for command in ("ubus", "uci", "jsonfilter", "date", "sleep"):
            self.install_mock(self.sandbox / "bin" / command, command)
        self.install_mock(self.sandbox / "etc/init.d/zte-mesh", "restart")
        launcher = self.sandbox / "usr/libexec/zte-mesh/ns-run"
        launcher.write_text("#!/bin/sh\nexit 97\n", encoding="utf-8")
        launcher.chmod(0o755)
        self.script = self.root / "rpc.sh"
        self.script.write_text(PATHS.sub(lambda match: "sandbox" + match.group(), PLUGIN.read_text(encoding="utf-8")), encoding="utf-8")

    def install_mock(self, path, command):
        path.write_text('#!/bin/bash\nexec "$MESH_TEST_PYTHON" -I "$MESH_TEST_HARNESS" --mock '
                        + shlex.quote(command) + ' "$@"\n', encoding="utf-8")
        path.chmod(0o755)

    def configure(self, **updates):
        state = json.loads(self.fixture.read_text(encoding="utf-8")) if self.fixture.exists() else {}
        state.update(updates)
        self.fixture.write_text(json.dumps(state), encoding="utf-8")

    def write_state(self, **updates):
        state = {"running": True, "nodes": [{"mac": MAC, "online": True, "zte": True}], "actions": []}
        state.update(updates)
        self.state_path.write_text(json.dumps(state), encoding="utf-8")

    def call(self, method, payload=None):
        result = subprocess.run(
            [self.bash, "--noprofile", "--norc", str(self.script), "call", method],
            input=json.dumps(payload or {}) + "\n", cwd=self.root, env=self.env,
            # Git Bash starts several isolated Python mocks per RPC on Windows;
            # allow host scheduling delays without changing the one-tick protocol wait.
            text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        try:
            return json.loads(result.stdout)
        except ValueError:
            self.fail(f"RPC produced invalid JSON: {result.stdout!r} {result.stderr!r}")

    def actions(self):
        return list((self.sandbox / "run/zte-mesh/actions").iterdir())

    def assert_rejected(self, method, payload, code):
        self.assertEqual(self.call(method, payload), {"result": code})
        self.assertEqual(self.actions(), [], "rejected requests must not be queued")

    def test_status_uses_only_controller_instance(self):
        for instances in (
            {"controller": {"running": False}, "attach": {"running": True}},
            {"wlan-sync": {"running": True}},
        ):
            with self.subTest(instances=instances):
                self.configure(procd={"zte-mesh": {"instances": instances}, "other": {"instances": {"controller": {"running": True}}}})
                self.assertIs(self.call("status")["running"], False)

    def test_status_accepts_compact_controller_json(self):
        self.configure(procd_raw='{"zte-mesh":{"instances":{"controller":{"running":true}}}}')
        self.assertIs(self.call("status")["running"], True)

    def test_status_failed_ubus_is_not_running_even_with_output(self):
        self.configure(ubus_exit=1, procd_raw='{"zte-mesh":{"instances":{"controller":{"running":true}}}}')
        self.assertIs(self.call("status")["running"], False)

    def test_runtime_dependencies_are_required(self):
        for name in ("usr/lib/zte-mesh/root", "usr/libexec/zte-mesh/ns-run", "etc/init.d/zte-mesh", "bin/jsonfilter", "bin/ubus", "bin/uci"):
            with self.subTest(missing=name):
                target = self.sandbox / name
                backup = target.with_name(target.name + ".saved")
                target.rename(backup)
                try:
                    self.assertIs(self.call("status")["installed"], False)
                    self.assert_rejected("reboot_node", {"mac": MAC}, -5)
                    self.assertEqual(self.call("restart"), {"result": -5})
                finally:
                    backup.rename(target)

    def test_roles_are_normalized_without_uci_writes(self):
        for role, expected in (("master", "master"), ("main", "main"), ("slave", "slave"), ("auto", "main"), ("", "master"), ("invalid", "master")):
            with self.subTest(role=role):
                self.configure(role=role)
                self.assertEqual(self.call("status")["role"], expected)
        events = json.loads(self.fixture.read_text())["events"]
        self.assertTrue(all(event["args"] == ["-q", "get", "zte_mesh.main.mesh_role"] for event in events if event["command"] == "uci"))

    def test_invalid_cached_state_does_not_break_status_json(self):
        self.state_path.write_text('{"running": true,', encoding="utf-8")
        reply = self.call("status")
        self.assertIsNone(reply["state"])
        self.assertEqual(reply["age"], -1)

    def test_missing_state_is_not_ready(self):
        self.state_path.unlink()
        self.assert_rejected("reboot_node", {"mac": MAC}, -4)

    def test_stopped_controller_cannot_queue_from_cached_state(self):
        self.configure(procd={"zte-mesh": {"instances": {"controller": {"running": False}, "attach": {"running": True}}}})
        self.assert_rejected("reboot_node", {"mac": MAC}, -5)

    def test_stale_future_or_stopped_state_is_not_ready(self):
        for age in (11, -1):
            with self.subTest(age=age):
                self.configure(age=age)
                self.assert_rejected("reboot_node", {"mac": MAC}, -4)
        self.configure(age=0)
        self.write_state(running=False)
        self.assert_rejected("reboot_node", {"mac": MAC}, -4)

    def test_child_role_cannot_queue_controller_actions(self):
        self.configure(role="slave")
        self.assert_rejected("reboot_node", {"mac": MAC}, -4)

    def test_target_must_be_an_online_zte_node(self):
        for nodes in ([], [{"mac": MAC, "online": False, "zte": True}], [{"mac": MAC, "online": True, "zte": False}], [{"mac": MAC}]):
            with self.subTest(nodes=nodes):
                self.write_state(nodes=nodes)
                self.assert_rejected("reboot_node", {"mac": MAC}, -3)

    def test_invalid_requests_are_rejected_before_queueing(self):
        for payload in ({}, {"mac": "not-a-mac"}, {"mac": MAC + "\nreboot " + MAC}, {"mac": [MAC]}):
            with self.subTest(payload=payload):
                self.assert_rejected("reboot_node", payload, -2)
        for on in (None, "bogus", {}, "true\nfalse"):
            with self.subTest(on=on):
                self.assert_rejected("light_node", {"mac": MAC, "on": on}, -2)

    def test_valid_requests_normalize_mac_and_keep_action_protocol(self):
        for method, payload, line in (
            ("reboot_node", {"mac": MAC.upper()}, "reboot " + MAC + "\n"),
            ("light_node", {"mac": MAC, "on": True}, "light " + MAC + " 1\n"),
            ("light_node", {"mac": MAC, "on": False}, "light " + MAC + " 0\n"),
        ):
            with self.subTest(method=method, payload=payload):
                self.configure(reply=0)
                self.assertEqual(self.call(method, payload), {"result": 0})
                files = self.actions()
                self.assertEqual(len(files), 1)
                self.assertEqual(files[0].read_text(), line)
                self.assertTrue(files[0].name.endswith(".act"))
                files[0].unlink()

    def test_daemon_rejection_is_returned(self):
        self.configure(reply=-3)
        self.assertEqual(self.call("reboot_node", {"mac": MAC}), {"result": -3})

    def test_negative_zero_reply_is_normalized_to_zero(self):
        self.configure(reply="-0")
        self.assertEqual(self.call("light_node", {"mac": MAC, "on": True}), {"result": 0})

    def test_invalid_daemon_reply_never_produces_invalid_json(self):
        self.configure(reply="invalid status")
        self.assertEqual(self.call("reboot_node", {"mac": MAC}), {"result": None})

    def test_terminal_helper_errors_are_returned_for_both_node_actions(self):
        for method in ("reboot_node", "light_node"):
            for reply in (3, -1000, -1001, 127, -2015, 42, -2147483648, 2147483647):
                with self.subTest(method=method, reply=reply):
                    self.configure(reply=reply)
                    try:
                        self.assertEqual(self.call(method, {"mac": MAC, "on": True}), {"result": reply})
                    finally:
                        for action in self.actions():
                            action.unlink()

    def test_only_a_single_valid_integer_reply_is_returned(self):
        for reply in ("invalid status", "0; reboot", "0\n3", "01", "-01", "+3", "-", " 3", "3 ",
                      "--3", "3x", 1.5, True, None, [0], {"status": 0}):
            with self.subTest(reply=reply):
                self.configure(reply=reply)
                try:
                    self.assertEqual(self.call("light_node", {"mac": MAC, "on": False}), {"result": None})
                finally:
                    for action in self.actions():
                        action.unlink()

    def test_multiple_matching_action_results_are_not_interpolated_into_json(self):
        self.configure(reply=0, reply_statuses=[0, 3])
        self.assertEqual(self.call("light_node", {"mac": MAC, "on": True}), {"result": None})

    def test_result_for_a_different_action_id_does_not_complete_request(self):
        self.configure(reply=0, reply_id="unrelated-action")
        self.assertEqual(self.call("light_node", {"mac": MAC, "on": True}), {"result": None})
        self.assertEqual(len(self.actions()), 1)

    def test_stale_light_report_does_not_block_a_fresh_online_node(self):
        node = {"mac": MAC, "online": True, "zte": True, "light": 0, "light_age": 6001}
        self.write_state(nodes=[node])
        self.configure(reply=0)
        self.assertEqual(self.call("light_node", {"mac": MAC, "on": True}), {"result": 0})
        self.assertEqual(self.actions()[0].read_text(), "light " + MAC + " 1\n")
        self.assertEqual(json.loads(self.state_path.read_text())["nodes"], [node])

    def test_light_action_timeout_preserves_pending_request_and_report(self):
        node = {"mac": MAC, "online": True, "zte": True, "light": 0, "light_age": 6001}
        self.write_state(nodes=[node])
        self.assertEqual(self.call("light_node", {"mac": MAC, "on": True}), {"result": None})
        self.assertEqual(self.actions()[0].read_text(), "light " + MAC + " 1\n")
        self.assertEqual(json.loads(self.state_path.read_text())["nodes"], [node])

    def test_controller_stopping_during_wait_removes_unconsumed_request(self):
        self.configure(stop_on_sleep=True)
        self.assertEqual(self.call("reboot_node", {"mac": MAC}), {"result": -5})
        self.assertEqual(self.actions(), [])

    def test_timeout_preserves_pending_protocol(self):
        self.assertEqual(self.call("reboot_node", {"mac": MAC}), {"result": None})
        self.assertEqual(len(self.actions()), 1)

    def test_corrupt_state_cannot_queue_actions(self):
        self.state_path.write_text('not JSON', encoding="utf-8")
        self.assert_rejected("light_node", {"mac": MAC, "on": True}, -4)

    def test_main_and_legacy_auto_roles_keep_controller_actions(self):
        for role in ("main", "auto"):
            with self.subTest(role=role):
                self.configure(role=role, age=10, reply=0)
                self.assertEqual(self.call("reboot_node", {"mac": MAC}), {"result": 0})
                for action in self.actions():
                    action.unlink()

    def test_restart_with_dependencies_reports_dispatched(self):
        self.assertEqual(self.call("restart"), {"result": 0})


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--mock":
        sys.exit(mock_main(sys.argv[2], sys.argv[3:]))
    unittest.main(verbosity=2)
