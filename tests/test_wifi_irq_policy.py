"""Execute IRQ policy in private /proc fixtures; never write host/router IRQs."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
FILES = REPO / 'files'
BASH = shutil.which('bash')
if os.name == 'nt':
    BASH = r'C:\Program Files\Git\bin\bash.exe'


class WifiIrqTests(unittest.TestCase):
    def setUp(self):
        if not BASH or not Path(BASH).is_file():
            self.skipTest('bash unavailable')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'proc/irq').mkdir(parents=True)

    def run_policy(self, interrupts, irqs):
        (self.root / 'proc/interrupts').write_text(interrupts, encoding='utf-8')
        for irq in irqs:
            p = self.root / f'proc/irq/{irq}'
            p.mkdir()
            (p / 'smp_affinity').write_text('3\n', encoding='utf-8')
        text = (FILES / 'etc/init.d/sr7410-irq-balance').read_text(encoding='utf-8')
        text = text.replace('/proc/', 'proc/') + '\nstart\n'
        (self.root / 'policy.sh').write_text(text, encoding='utf-8', newline='\n')
        result = subprocess.run([BASH, 'policy.sh'], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return {irq: (self.root / f'proc/irq/{irq}/smp_affinity').read_text().strip() for irq in irqs}

    def test_wan_receive_separate_from_5g(self):
        result = self.run_policy('''CPU0 CPU1
22: 10 0 GICv3 19000000.ethernet
25: 0 10 GICv3 zx279133-idm-local
34: 0 10 MSI 0000:01:00.0 ce1, ce14
38: 0 10 MSI 0000:01:00.0 DP_EXT_IRQ
50: 10 0 MSI 0001:01:00.0 ce1, ce14
''', [22, 25, 34, 38, 50])
        self.assertEqual(result, {22: '1', 25: '1', 34: '2', 38: '2', 50: '1'})

    def test_irq_numbers_not_hardcoded(self):
        result = self.run_policy('''125: 0 10 GICv3 zx279133-idm-local
138: 0 10 MSI 0000:01:00.0 DP_EXT_IRQ
''', [125, 138])
        self.assertEqual(result, {125: '1', 138: '2'})

    def test_unrelated_irqs_unchanged(self):
        result = self.run_policy('''11: 10 10 GICv3 arch_timer
19: 10 0 GICv3 10d0f000.spi
20: 10 0 GICv3 xhci-hcd:usb1
''', [11, 19, 20])
        self.assertEqual(result, {11: '3', 19: '3', 20: '3'})

    def test_no_optional_devices_is_noop(self):
        self.assertEqual(self.run_policy('CPU0 CPU1\n', []), {})

    def test_migration_refreshes_only_managed_script(self):
        (self.root / 'rom/etc/init.d').mkdir(parents=True)
        (self.root / 'etc/init.d').mkdir(parents=True)
        (self.root / 'etc/config').mkdir()
        cfg = self.root / 'etc/config/wireless'
        cfg.write_text('user-settings-kept\n', encoding='utf-8')
        old = self.root / 'etc/init.d/sr7410-irq-balance'
        old.write_text('old policy\n', encoding='utf-8')
        new = self.root / 'rom/etc/init.d/sr7410-irq-balance'
        new.write_text('#!/bin/sh\n[ "$1" = enable ] || exit 99\nprintf enabled > calls\n', encoding='utf-8', newline='\n')
        src = (FILES / 'etc/uci-defaults/99-z-sr7410-wifi-irq-v1').read_text(encoding='utf-8')
        src = src.replace('TARGET=/etc/', 'TARGET=etc/').replace('"/rom$TARGET"', '"rom/$TARGET"')
        (self.root / 'migration.sh').write_text(src, encoding='utf-8', newline='\n')
        for _ in range(2):
            result = subprocess.run([BASH, 'migration.sh'], cwd=self.root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(old.read_bytes(), new.read_bytes())
            self.assertEqual(cfg.read_text(), 'user-settings-kept\n')
            self.assertEqual((self.root / 'calls').read_text(), 'enabled')

    def test_overlay_packages_boot_enablement(self):
        text = (REPO / 'scripts/apply_overlay.sh').read_text(encoding='utf-8')
        self.assertIn('S98sr7410-irq-balance', text)
        self.assertEqual(text.count('etc/uci-defaults/99-z-sr7410-wifi-irq-v1'), 2)


class TestWifiIrqHotplug(unittest.TestCase):
    def test_hotplug_wiring_and_lf(self):
        repo = Path(__file__).resolve().parent.parent
        hp = repo / 'files/etc/hotplug.d/net/98-sr7410-irq-balance'
        self.assertTrue(hp.is_file())
        self.assertNotIn(b'\r', hp.read_bytes())
        overlay_sh = (repo / 'scripts/apply_overlay.sh').read_text(encoding='utf-8')
        self.assertIn('etc/hotplug.d/net/98-sr7410-irq-balance', overlay_sh)
        rom_sync = (repo / 'files/etc/init.d/sr7410-rom-sync').read_text(encoding='utf-8')
        self.assertIn('etc/hotplug.d/net/98-sr7410-irq-balance', rom_sync)

    def test_hotplug_triggers_irq_balance_for_phy_only(self):
        import shutil
        repo = Path(__file__).resolve().parent.parent
        hp = repo / 'files/etc/hotplug.d/net/98-sr7410-irq-balance'
        git_bash = Path(r'C:\Program Files\Git\bin\bash.exe')
        shell = str(git_bash) if git_bash.is_file() else (shutil.which('bash') or shutil.which('sh'))
        if not shell:
            self.skipTest('No sh/bash available on host')
        res_n = subprocess.run([shell, '-n', str(hp)], capture_output=True, text=True)
        self.assertEqual(res_n.returncode, 0, res_n.stderr)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            calls = root / 'calls.log'
            mock_init = root / 'sr7410-irq-balance'
            mock_init.write_text(
                f'#!/bin/sh\nprintf "%s\\n" "$1" >> "{calls.as_posix()}"\n',
                encoding='utf-8',
                newline='\n',
            )
            mock_init.chmod(0o755)

            for action, iface, devname, expected in [
                ('add', 'phy2-ap0', '', 1),
                ('move', '', 'phy3-ap0', 2),
                ('remove', 'phy2-ap0', '', 2),
                ('add', 'eth0', 'eth0', 2),
            ]:
                env = os.environ.copy()
                env['SR7410_IRQ_INIT'] = mock_init.as_posix()
                env['ACTION'] = action
                env['INTERFACE'] = iface
                env['DEVICENAME'] = devname
                res = subprocess.run([shell, str(hp)], env=env, capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr)
                lines = calls.read_text(encoding='utf-8').splitlines() if calls.exists() else []
                self.assertEqual(lines, ['start'] * expected)


if __name__ == '__main__':
    unittest.main()
