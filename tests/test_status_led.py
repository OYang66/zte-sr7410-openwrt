"""Run the actual status-LED shell in private paths with no GPIO/network access.

A bounded dummy owner replaces only the GPIO executable. UCI/ubus/ip/ping and
sleep are shell stubs; the LED selection, parsing gate, hysteresis and loop are
unchanged. This does not measure a physical light.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
ABSOLUTE = re.compile(r'(?<![A-Za-z0-9_.])/(?:etc|usr|sys|proc|run|var|tmp|dev|sbin|bin|lib)(?=/|\b)')

JSON_STUB = r'''
json_load() {
    case "$1" in
        '{"up":true,"l3_device":"br-lan"}') LED_UP=1; LED_DEVICE=br-lan ;;
        '{"up":false,"l3_device":"br-lan"}') LED_UP=0; LED_DEVICE=br-lan ;;
        '{"up":true,"l3_device":"pppoe-wan"}') LED_UP=1; LED_DEVICE=pppoe-wan ;;
        '{"up":false,"l3_device":"pppoe-wan"}') LED_UP=0; LED_DEVICE=pppoe-wan ;;
        '{}') LED_UP=''; LED_DEVICE='' ;;
        *) return 1 ;;
    esac
}
json_get_vars() { up=$LED_UP; l3_device=$LED_DEVICE; }
'''

DRIVER = r'''
CYCLE=0
led_owner() { exec "$LED_REAL_SLEEP" 30; }
fixture() {
    if [ -f "fixtures/$1-$CYCLE" ]; then cat "fixtures/$1-$CYCLE"; else cat "fixtures/$1"; fi
}
uci() {
    printf 'uci %s\n' "$*" >> events
    [ "$1" = -q ] && [ "$2" = get ] || return 98
    case "$3" in
        zte_mesh.main.mesh_role) fixture role ;;
        zte_mesh.main.enabled) fixture enabled ;;
        *) return 98 ;;
    esac
}
ubus() {
    printf 'ubus %s\n' "$*" >> events
    [ "$1" = call ] && [ "$3" = status ] || return 98
    case "$2" in
        network.interface.wan) fixture wan ;;
        network.interface.lan) fixture lan ;;
        *) return 98 ;;
    esac
}
ip() {
    printf 'ip %s\n' "$*" >> events
    fixture "route-$6"
}
ping() {
    device=''; target=''
    while [ "$#" -gt 0 ]; do
        if [ "$1" = -I ]; then shift; device=$1; fi
        target=$1
        shift
    done
    printf 'ping %s %s\n' "$device" "$target" >> events
    ok=$(fixture ping-ok)
    case " $ok " in *" $target "*) return 0 ;; *) return 1 ;; esac
}
sleep() {
    printf '%s\n' "$(cat sandbox/var/run/sr7410-status-led.state)" >> states
    if [ -f sandbox/run/zte-mesh/led-control/applied ]; then
        printf 'applied ' >> events
        tr '\n' ' ' < sandbox/run/zte-mesh/led-control/applied >> events
        printf '\n' >> events
    fi
    CYCLE=$((CYCLE + 1))
    case "$CYCLE" in
        0) ;; *)
            if [ -f "fixtures/request-$CYCLE" ]; then
                cp "fixtures/request-$CYCLE" sandbox/run/zte-mesh/led-control/request
            fi ;;
    esac
    [ "$CYCLE" -lt "$LED_CYCLES" ] || exit 0
}
. ./led.sh
'''


class StatusLedTests(unittest.TestCase):
    def run_case(self, *, role='slave', enabled='1', cycles=1, board='ZTE SR7410', fixtures=None):
        shell = shutil.which('dash') or shutil.which('sh')
        self.assertIsNotNone(shell, 'Native dash/sh is required')
        real_sleep = subprocess.check_output([shell, '-c', 'command -v sleep'], text=True).strip()
        if os.environ.get('STATUS_LED_TEST_BASELINE') == '1':
            source = subprocess.check_output(['git', 'show', 'HEAD:files/usr/sbin/sr7410-status-led'], cwd=REPO).decode()
        else:
            source = (REPO / 'files/usr/sbin/sr7410-status-led').read_text(encoding='utf-8')
        source = ABSOLUTE.sub(lambda match: 'sandbox' + match.group(), source)
        source = source.replace('sandbox/usr/sbin/sr7410-ledgpio', 'led_owner')
        self.assertIsNone(ABSOLUTE.search(source), 'No absolute runtime paths may escape the sandbox')
        with tempfile.TemporaryDirectory(prefix='sr7410-led-') as name:
            root = Path(name)
            for folder in ('fixtures', 'sandbox/proc/device-tree', 'sandbox/var/run', 'sandbox/usr/share/libubox', 'sandbox/dev', 'sandbox/etc/config', 'sandbox/run/zte-mesh/led-control'):
                (root / folder).mkdir(parents=True, exist_ok=True)
            (root / 'sandbox/proc/device-tree/model').write_text(board, encoding='utf-8')
            (root / 'sandbox/dev/null').write_text('')
            for config in ('network', 'wireless', 'dhcp', 'firewall', 'zte_mesh'):
                (root / 'sandbox/etc/config' / config).write_text('protected-' + config)
            protected = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (root / 'sandbox/etc/config').iterdir()}
            data = {
                'role': role, 'enabled': enabled,
                'wan': '{"up":false,"l3_device":"pppoe-wan"}',
                'lan': '{"up":true,"l3_device":"br-lan"}',
                'route-br-lan': 'default via 192.0.2.1 dev br-lan\n',
                'route-pppoe-wan': 'default via 192.0.2.254 dev pppoe-wan\n',
                'ping-ok': '1.1.1.1',
            }
            data.update(fixtures or {})
            for key, value in data.items():
                (root / 'fixtures' / key).write_text(value, encoding='utf-8', newline='\n')
            if 'request' in data:
                (root / 'sandbox/run/zte-mesh/led-control/request').write_text(data['request'], encoding='utf-8', newline='\n')
            for filename, content in (('led.sh', source), ('driver.sh', DRIVER), ('sandbox/usr/share/libubox/jshn.sh', JSON_STUB)):
                (root / filename).write_text(content, encoding='utf-8', newline='\n')
            env = dict(os.environ, LED_REAL_SLEEP=real_sleep, LED_CYCLES=str(cycles))
            result = subprocess.run([shell, 'driver.sh'], cwd=root, env=env, text=True, capture_output=True, timeout=30)
            states = (root / 'states').read_text().splitlines() if (root / 'states').exists() else []
            events = (root / 'events').read_text().splitlines() if (root / 'events').exists() else []
            self.assertEqual(protected, {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (root / 'sandbox/etc/config').iterdir()})
            self.assertFalse(any(' set ' in event or ' commit ' in event for event in events))
            self.assertFalse((root / 'sandbox/var/run/sr7410-status-led.lock').exists())
            self.assertFalse((root / 'sandbox/var/run/sr7410-status-led.state').exists())
            return result, states, events

    def test_enabled_slave_uses_lan_and_recovers_red_blink(self):
        result, states, events = self.run_case()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['white'])
        self.assertTrue(any('network.interface.lan' in event for event in events))
        self.assertFalse(any('network.interface.wan' in event for event in events))
        self.assertIn('ping br-lan 1.1.1.1', events)

    def test_true_spellings_select_child_lan(self):
        for value in ('true', 'yes', 'on', 'enabled'):
            with self.subTest(value=value):
                result, states, _ = self.run_case(enabled=value)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(states, ['white'])

    def test_gateway_only_does_not_mean_child_internet(self):
        result, states, events = self.run_case(cycles=3, fixtures={'ping-ok': '192.0.2.1'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['boot', 'boot', 'red'])
        self.assertNotIn('ping br-lan 192.0.2.1', events)

    def test_child_missing_gateway_does_not_probe_or_turn_white(self):
        result, states, events = self.run_case(cycles=3, fixtures={'route-br-lan': ''})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['boot', 'boot', 'red'])
        self.assertFalse(any(event.startswith('ping ') for event in events))

    def test_child_lan_down_stays_boot(self):
        result, states, events = self.run_case(fixtures={'lan': '{"up":false,"l3_device":"br-lan"}'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['boot'])
        self.assertFalse(any(event.startswith('ping ') for event in events))

    def test_disabled_or_invalid_mesh_does_not_use_lan(self):
        for value in ('0', 'false', 'invalid', ''):
            with self.subTest(value=value):
                result, states, events = self.run_case(enabled=value)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(states, ['boot'])
                self.assertTrue(any('network.interface.wan' in event for event in events))
                self.assertFalse(any('network.interface.lan' in event for event in events))

    def test_main_master_auto_and_unknown_preserve_wan_behavior(self):
        for role in ('main', 'master', 'auto', 'unknown', ''):
            with self.subTest(role=role):
                result, states, events = self.run_case(role=role, fixtures={'wan': '{"up":true,"l3_device":"pppoe-wan"}', 'ping-ok': '192.0.2.254'})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(states, ['white'])
                self.assertIn('ping pppoe-wan 192.0.2.254', events)
                self.assertFalse(any('network.interface.lan' in event for event in events))

    def test_invalid_json_cannot_reuse_previous_up_state(self):
        result, states, _ = self.run_case(cycles=2, fixtures={'lan-1': 'MALFORMED'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['white', 'boot'])

    def test_recovery_resets_failure_hysteresis(self):
        result, states, _ = self.run_case(cycles=6, fixtures={'ping-ok': '', 'ping-ok-2': '1.1.1.1'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['boot', 'boot', 'white', 'boot', 'boot', 'red'])

    def test_role_change_resets_old_failure_count(self):
        result, states, _ = self.run_case(role='main', cycles=3, fixtures={'wan': '{"up":true,"l3_device":"pppoe-wan"}', 'ping-ok': '', 'role-2': 'slave'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['boot', 'boot', 'boot'])

    def test_remote_off_persists_without_connectivity_probes(self):
        result, states, events = self.run_case(cycles=3, fixtures={'request': 'request=12-34\non=0\n'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['off', 'off', 'off'])
        self.assertFalse(any(event.startswith('ping ') or event.startswith('ubus ') for event in events))
        self.assertEqual(sum(event == 'applied request=12-34 on=0 ' for event in events), 3)

    def test_remote_on_restores_lan_connectivity_state(self):
        result, states, events = self.run_case(cycles=3, fixtures={
            'request': 'request=1-1\non=0\n', 'request-2': 'request=1-2\non=1\n'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['off', 'off', 'white'])
        self.assertIn('applied request=1-2 on=1 ', events)
        self.assertIn('ping br-lan 1.1.1.1', events)

    def test_remote_on_does_not_force_white_when_internet_fails(self):
        result, states, _ = self.run_case(cycles=4, fixtures={
            'request': 'request=1-1\non=0\n', 'request-1': 'request=1-2\non=1\n', 'ping-ok': ''})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['off', 'boot', 'boot', 'red'])

    def test_invalid_request_does_not_override_previous_off(self):
        result, states, events = self.run_case(cycles=2, fixtures={
            'request': 'request=12-1\non=0\n', 'request-1': 'request=12-2\non=1\non=0\n'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['off', 'off'])
        self.assertIn('applied request=12-1 on=0 ', events)

    def test_invalid_requests_are_not_executed(self):
        for request in ('request=../../x\non=0\n', 'request=---\non=0\n', 'request=1\non=2\n',
                        'request=1\non=0\nextra=1\n', 'request=1\non=-1\n', 'request=' + '1' * 64 + '\non=0\n'):
            with self.subTest(request=request):
                result, states, events = self.run_case(fixtures={'request': request})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(states, ['white'])
                self.assertIn('applied request=0 on=1 ', events)

    def test_non_slave_roles_ignore_remote_off(self):
        for role in ('main', 'master', 'auto', 'unknown'):
            with self.subTest(role=role):
                result, states, events = self.run_case(role=role, fixtures={
                    'request': 'request=12-1\non=0\n', 'wan': '{"up":true,"l3_device":"pppoe-wan"}',
                    'ping-ok': '192.0.2.254'})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(states, ['white'])
                self.assertFalse(any(event.startswith('applied ') for event in events))

    def test_disabled_slave_ignores_remote_off(self):
        result, states, events = self.run_case(enabled='0', fixtures={'request': 'request=12-1\non=0\n'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ['boot'])
        self.assertFalse(any(event.startswith('applied ') for event in events))

    def test_wrong_board_never_starts_owner(self):
        result, states, events = self.run_case(board='Other board')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(states, [])
        self.assertEqual(events, [])

    def test_duplicate_instance_cannot_bypass_lock(self):
        source = (REPO / 'files/usr/sbin/sr7410-status-led').read_text(encoding='utf-8')
        self.assertNotIn('rm -rf "$LOCK"', source)
        self.assertIn('flock -n 9', source)


if __name__ == '__main__':
    unittest.main()
