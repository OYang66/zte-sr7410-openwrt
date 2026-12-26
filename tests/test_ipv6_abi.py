# SPDX-License-Identifier: GPL-2.0-only
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

abi = load('ipv6_abi')
build = load('build_ipv6_kernel')
LAYOUT = {'net_device_ip6_ptr': 184, 'inet6_dev_stats_ipv6': 944,
          'net_mib_ipv6_statistics': 512}

def disassembly(stats=944, net=512, dev=184):
    lines = ['00000000 <nf_ct_frag6_expire>:', 'bl dev_get_by_index_rcu']
    for _ in range(2):
        lines += [f'ldr x0, [x0, #{dev}]', f'ldr x1, [x0, #{stats}]',
                  'mrs x2, tpidr_el1', 'ldr x0, [x1, x2]',
                  f'ldr x1, [x22, #{net}]']
    return '\n'.join(lines)

class ExpireAbiTests(unittest.TestCase):
    def check_module(self, text):
        with patch.object(abi.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, text)):
            return abi.verify_expire_access('fixture.ko', LAYOUT)

    def test_coherent_module_passes(self):
        self.assertEqual(self.check_module(disassembly()), disassembly())

    def test_published_2260_offset_rejected(self):
        with self.assertRaisesRegex(ValueError, 'ABI mismatch'):
            self.check_module(disassembly(stats=928))

    def test_wrong_net_namespace_layout_rejected(self):
        with self.assertRaisesRegex(ValueError, 'ABI mismatch'):
            self.check_module(disassembly(net=520))

    def test_wrong_device_layout_rejected(self):
        with self.assertRaisesRegex(ValueError, 'ABI mismatch'):
            self.check_module(disassembly(dev=192))

    def test_one_counter_wrong_rejected(self):
        text = disassembly().replace('ldr x1, [x0, #944]', 'ldr x1, [x0, #928]', 1)
        with self.assertRaisesRegex(ValueError, 'ABI mismatch'):
            self.check_module(text)

    def test_missing_symbol_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Missing expiry'):
            self.check_module(disassembly().replace('nf_ct_frag6_expire', 'another'))

    def test_unrelated_constants_do_not_mask_wrong_access(self):
        with self.assertRaisesRegex(ValueError, 'ABI mismatch'):
            self.check_module(disassembly(stats=928) + '\nmov x1, #944')

class BuildConfigTests(unittest.TestCase):
    def config(self):
        return '\n'.join('CONFIG_' + name + '=' + value for name, value in build.REQUIRED.items())

    def test_complete_config_passes(self):
        build.validate_config(self.config())

    def test_missing_microcode_rejected_before_build(self):
        with tempfile.TemporaryDirectory() as directory:
            kernel = Path(directory) / 'kernel'
            kernel.mkdir()
            (kernel / '.config').write_text(self.config())
            output = Path(directory) / 'output'
            with self.assertRaisesRegex(ValueError, 'NPU microcode missing'):
                build.build(kernel, output)
            self.assertFalse(output.exists())

    def test_core_exports_derived_without_stale_symbol_file(self):
        core = '0x0\tcore_symbol\tvmlinux\tEXPORT_SYMBOL_GPL\t'
        module = '0x0\tmodule_symbol\tnet/ipv6/nf_defrag_ipv6\tEXPORT_SYMBOL_GPL\t'
        self.assertEqual(build.core_symbols(core + '\n' + module + '\n'), core + '\n')

    def test_missing_core_exports_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No core symbols'):
            build.core_symbols('0x0\tmodule_symbol\ta_module\tEXPORT_SYMBOL\n')

    def test_each_required_feature_is_mandatory(self):
        for name in build.REQUIRED:
            with self.subTest(feature=name), self.assertRaises(ValueError):
                build.validate_config('\n'.join(line for line in self.config().splitlines()
                                               if not line.startswith('CONFIG_' + name + '=')))

    def test_multiple_tables_disabled_rejected(self):
        with self.assertRaisesRegex(ValueError, 'MULTIPLE_TABLES'):
            build.validate_config(self.config().replace('CONFIG_IPV6_MULTIPLE_TABLES=y',
                                                       '# CONFIG_IPV6_MULTIPLE_TABLES is not set'))

    def test_module_instead_of_builtin_ipv6_rejected(self):
        with self.assertRaisesRegex(ValueError, 'CONFIG_IPV6=y'):
            build.validate_config(self.config().replace('CONFIG_IPV6=y', 'CONFIG_IPV6=m'))

    def test_local_generator_does_not_disable_policy_routing(self):
        generator = ROOT.parent / 'woe-re-20261221/build_track2_full_kernel.py'
        if not generator.exists():
            self.skipTest('Private historical source generator not present')
        text = generator.read_text()
        self.assertNotIn('"--disable IPV6_MULTIPLE_TABLES "', text)
        self.assertIn('"--enable IPV6_SUBTREES "', text)
        self.assertIn('Image modules -j', text)
        self.assertIn('kernel.config', text)

    def test_never_use_warn_only_modpost_in_unified_builder(self):
        text = (ROOT / 'scripts/build_ipv6_kernel.py').read_text()
        self.assertIn("env.pop('KBUILD_MODPOST_WARN', None)", text)
        self.assertIn("['Image', 'modules']", text)

class HotfixApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hotfix = load('apply_ipv6_hotfix')

    def test_unknown_image_rejected_before_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'root'
            module = root / self.hotfix.RELATIVE
            module.parent.mkdir(parents=True)
            module.write_bytes(b'old module')
            image = Path(directory) / 'Image'
            image.write_bytes(b'unknown image')
            with self.assertRaisesRegex(ValueError, 'exact V5R31'):
                self.hotfix.apply(image, root)
            self.assertEqual(module.read_bytes(), b'old module')

    def test_checksums_all_required(self):
        with patch.object(self.hotfix, 'digest', side_effect=[self.hotfix.IMAGE_SHA, 'bad']):
            with self.assertRaisesRegex(ValueError, 'Unknown existing'):
                self.hotfix.validate(b'image', b'old', b'fixed')
        with patch.object(self.hotfix, 'digest', side_effect=[self.hotfix.IMAGE_SHA, self.hotfix.OLD_SHA, 'bad']):
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                self.hotfix.validate(b'image', b'old', b'fixed')

    def test_atomic_replacement_and_idempotence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'root'
            module = root / self.hotfix.RELATIVE
            module.parent.mkdir(parents=True)
            module.write_bytes(b'old module')
            image = Path(directory) / 'Image'
            image.write_bytes(b'fixture')
            with patch.object(self.hotfix, 'validate'):
                self.assertEqual(self.hotfix.apply(image, root), 'offline RootFS repaired')
                self.assertEqual(self.hotfix.digest(module.read_bytes()), self.hotfix.NEW_SHA)
                self.assertEqual(self.hotfix.apply(image, root), 'already repaired')
            self.assertEqual([p.name for p in module.parent.iterdir()], ['nf_defrag_ipv6.ko'])

    def test_failed_replace_leaves_original_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'root'
            module = root / self.hotfix.RELATIVE
            module.parent.mkdir(parents=True)
            module.write_bytes(b'old module')
            image = Path(directory) / 'Image'
            image.write_bytes(b'fixture')
            with patch.object(self.hotfix, 'validate'), patch.object(self.hotfix.os, 'replace', side_effect=OSError('disk failure')):
                with self.assertRaises(OSError):
                    self.hotfix.apply(image, root)
            self.assertEqual(module.read_bytes(), b'old module')
            self.assertEqual([p.name for p in module.parent.iterdir()], ['nf_defrag_ipv6.ko'])

    def test_running_root_rejected(self):
        with self.assertRaisesRegex(ValueError, 'running system root'):
            self.hotfix.apply('missing', Path(Path.cwd().anchor))


class SourcePreparationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prepare = load('prepare_ipv6_kernel')

    def test_exact_source_bundle_passes(self):
        manifest = self.prepare.verify_inputs()
        self.assertEqual(manifest['base_commit'], 'e1efdeed1398eeb9e6b950a757ae9d6f7293736d')

    def test_corrupted_patch_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory)
            (bundle / 'SOURCE.json').write_bytes((self.prepare.BUNDLE / 'SOURCE.json').read_bytes())
            (bundle / 'kernel-source.patch').write_bytes(b'corrupted')
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                self.prepare.verify_inputs(bundle)

    def test_changed_config_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'kernel.config'
            config.write_bytes(b'CONFIG_IPV6=n')
            with self.assertRaisesRegex(ValueError, 'configuration checksum mismatch'):
                self.prepare.verify_inputs(config=config)

    def test_changed_microcode_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            firmware = Path(directory) / 'microcode.bin'
            firmware.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'microcode checksum mismatch'):
                self.prepare.verify_inputs(firmware=firmware)

    def test_existing_destination_rejected_before_clone(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(self.prepare.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'new destination'):
                self.prepare.prepare(directory, directory)
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
