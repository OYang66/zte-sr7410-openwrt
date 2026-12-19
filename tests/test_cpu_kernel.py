"""Offline validation for the overclock DTB and unchanged-kernel FIT builder."""
import copy
import hashlib
import importlib.util
from pathlib import Path
import struct
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('overclock_build', ROOT / 'scripts/build_overclock_fits.py')
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def cell(n):
    return struct.pack('>I', n)


def encode(properties):
    tree = {'props': {}, 'children': {}}
    for key, value in properties.items():
        path, name = key.rsplit(':', 1)
        node = tree
        for part in path.split('/'):
            if part:
                node = node['children'].setdefault(part, {'props': {}, 'children': {}})
        node['props'][name] = value
    fdt = build.fitlib.FdtBuilder()

    def emit(name, node):
        fdt.begin(name)
        for key, value in node['props'].items():
            fdt.prop(key, value)
        for name, child in node['children'].items():
            emit(name, child)
        fdt.end()

    emit('', tree)
    return fdt.finish(0, '')


def fixture():
    before = {
        '/cpus/cpu@0:clocks': cell(2) + cell(16),
        '/cpus/cpu@0:cpu-supply': cell(3),
        '/cpus/cpu@1:cpu-supply': cell(3),
        '/soc/regulator-cpu:voltage-table': b''.join(cell(n) for n in [858000, 30, 865000, 20, 873000, 10, 881000, 0]),
        '/soc/watchdog@14f09000:status': b'disabled\0',
        '/soc/watchdog@14f09000:timeout-sec': cell(10),
        '/soc/watchdog@14f0a000:status': b'disabled\0',
        '/memory@80000000:reg': cell(0) + cell(0x80000000) + cell(0) + cell(0x40000000),
        '/chosen:bootargs': b'root=/dev/mtdblock8 rootfstype=squashfs ro\0',
        '/soc/spi@10d0f000/flash@0/partitions/partition@800000:read-only': b'',
    }
    for hz in [500000000, 688128000, 900000000, 1000000000]:
        before[f'/opp-table-cpu/opp-{hz}:opp-hz'] = struct.pack('>Q', hz)
        before[f'/opp-table-cpu/opp-{hz}:opp-microvolt'] = cell(858000)
    after = copy.deepcopy(before)
    for hz, voltage in build.HIGH_OPPS.items():
        after[f'/opp-table-cpu/opp-{hz}:opp-hz'] = struct.pack('>Q', hz)
        after[f'/opp-table-cpu/opp-{hz}:opp-microvolt'] = cell(voltage)
    after['/opp-table-cpu/opp-1000000000:opp-suspend'] = b''
    after['/cpus/cpu@0:assigned-clocks'] = before['/cpus/cpu@0:clocks']
    after['/cpus/cpu@0:assigned-clock-rates'] = cell(1000000000)
    after['/soc/watchdog@14f09000:status'] = b'okay\0'
    after['/soc/watchdog@14f09000:timeout-sec'] = cell(30)
    return before, after


class CpuKernelTests(unittest.TestCase):
    def test_unknown_kernel_program_rejected(self):
        with self.assertRaises(ValueError):
            build.validate_kernel_program(b'an unknown kernel program')

    def test_complete_overclock_dtb_is_valid(self):
        before, after = fixture()
        self.assertEqual(build.validate_dtb(encode(before), encode(after)), 8)

    def reject_change(self, name, value):
        before, after = fixture()
        after[name] = value
        with self.assertRaises(ValueError):
            build.validate_dtb(encode(before), encode(after))

    def test_unsafe_boot_clock_rejected(self):
        self.reject_change('/cpus/cpu@0:assigned-clock-rates', cell(1400000000))

    def test_wrong_clock_phandle_rejected(self):
        self.reject_change('/cpus/cpu@0:assigned-clocks', cell(99) + cell(16))

    def test_wrong_voltage_rejected(self):
        self.reject_change('/opp-table-cpu/opp-1400000000:opp-microvolt', cell(1000000))

    def test_missing_high_opp_rejected(self):
        before, after = fixture()
        del after['/opp-table-cpu/opp-1400000000:opp-hz']
        with self.assertRaises(ValueError):
            build.validate_dtb(encode(before), encode(after))

    def test_extra_high_opp_rejected(self):
        self.reject_change('/opp-table-cpu/opp-1500000000:opp-hz', struct.pack('>Q', 1500000000))

    def test_disabled_primary_watchdog_rejected(self):
        self.reject_change('/soc/watchdog@14f09000:status', b'disabled\0')

    def test_wrong_watchdog_timeout_rejected(self):
        self.reject_change('/soc/watchdog@14f09000:timeout-sec', cell(120))

    def test_enabled_second_watchdog_rejected(self):
        self.reject_change('/soc/watchdog@14f0a000:status', b'okay\0')

    def test_memory_layout_change_rejected(self):
        self.reject_change('/memory@80000000:reg', cell(0) * 4)

    def test_flash_readonly_change_rejected(self):
        self.reject_change('/soc/spi@10d0f000/flash@0/partitions/partition@800000:read-only', b'bad')

    def test_rootfs_boot_arguments_change_rejected(self):
        self.reject_change('/chosen:bootargs', b'root=/dev/mtdblock0\0')

    def test_turbo_hidden_opp_rejected(self):
        self.reject_change('/opp-table-cpu/opp-1400000000:turbo-mode', b'')

    def test_fit_rebuild_keeps_kernel_and_updates_fdt_sha256(self):
        kernel = b'unchanged compressed kernel fixture'
        original_dtb = b'old dtb'
        original = encode({
            ':description': b'Stable kernel\0',
            '/images/kernel-1:data': kernel,
            '/images/kernel-1/hash-1:algo': b'sha256\0',
            '/images/kernel-1/hash-1:value': hashlib.sha256(kernel).digest(),
            '/images/fdt-1:data': original_dtb,
            '/images/fdt-1/hash-1:algo': b'sha256\0',
            '/images/fdt-1/hash-1:value': hashlib.sha256(original_dtb).digest(),
            '/configurations/conf-1:kernel': b'kernel-1\0',
            '/configurations/conf-1:fdt': b'fdt-1\0',
        })
        _, after = fixture()
        dtb = encode(after)
        result = build.rebuild_fit(original, dtb)
        properties, _ = build.fitlib.parse_fit(result)
        self.assertEqual(properties['/images/kernel-1:data'], kernel)
        self.assertEqual(properties['/images/fdt-1:data'], dtb)
        self.assertEqual(properties['/images/fdt-1/hash-1:value'], hashlib.sha256(dtb).digest())
        self.assertEqual(properties[':description'], b'Stable kernel\0')

    def test_config_fragment_keeps_safe_governor_and_real_watchdog(self):
        config = (ROOT / 'configs/sr7410-overclock-kernel.config').read_text()
        for term in ['CONFIG_CPU_FREQ_DEFAULT_GOV_USERSPACE=y', 'CONFIG_ZTE_ZX279133_CPUFREQ_PROBE=y', 'CONFIG_ZX279133_WATCHDOG=y', 'CONFIG_WATCHDOG_OPEN_TIMEOUT=0']:
            self.assertIn(term, config)
        self.assertNotIn('CONFIG_CPU_FREQ_DEFAULT_GOV_PERFORMANCE=y', config)
        self.assertNotIn('CONFIG_SOFT_WATCHDOG=y', config)

    def test_stable_dts_still_excludes_high_opps(self):
        base = (ROOT / 'dts/sr7410-persistent-bdata.dts').read_text()
        variant = (ROOT / 'dts/sr7410-overclock.dts').read_text()
        self.assertNotIn('opp-1400000000', base)
        self.assertIn('/include/ "sr7410-persistent-bdata.dts"', variant)
        self.assertIn('assigned-clock-rates = <1000000000>', variant)
        self.assertIn('timeout-sec = <30>', variant)


if __name__ == '__main__':
    unittest.main(verbosity=2)
