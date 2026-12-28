"""Issue 23: execute extracted production C functions and real sync shell code.

Host stubs exercise control flow/units/cleanup, NOT QCN9274 firmware or locking
under live traffic. A full ARM64 Image/modules build is a separate requirement.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
ATH = REPO / 'kernel-sources/drivers/net/wireless/ath/ath12k/mac.c'
ZTE = REPO / 'kernel-sources/drivers/net/ethernet/zte'


def function(path, name):
    text = path.read_text()
    hit = re.search(r'^(?:static )?(?:int|void|bool) ' + name + r'\(', text, re.M)
    if not hit:
        raise AssertionError('Production function missing: ' + name)
    start = text.index('{', hit.start())
    depth = 1
    end = start + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[hit.start():end] + '\n'


MAIN = r'''
static void power_test(void) {
 struct ath12k_base ab={0}; struct ath12k_pdev p={.cap={3},.pdev_id=1};
 struct ath12k a={.ab=&ab,.pdev=&p,.max_tx_power=60,.txpower_limit_2g=60,.txpower_limit_5g=60,.nlinks=1};
 a.links[0].txpower=25;
 assert(ath12k_mac_txpower_recalc(&a)==0 && wmi_calls==2 && last_value==50);
 a.links[0].txpower=-1;
 assert(ath12k_mac_txpower_recalc(&a)==0 && wmi_calls==4 && last_value==60);
 assert(ath12k_mac_txpower_recalc(&a)==0 && wmi_calls==4); /* cached */
 a.links[0].txpower=33;
 assert(ath12k_mac_txpower_recalc(&a)==0 && last_value==60 && warnings==1);
 a.nlinks=2; a.links[0].txpower=29; a.links[1].txpower=20;
 assert(ath12k_mac_txpower_recalc(&a)==0 && last_value==40);
 a.nlinks=1; a.links[0].txpower=26; fail_wmi=1;
 assert(ath12k_mac_txpower_recalc(&a)==-EIO && a.txpower_limit_5g==40 && a.txpower_limit_2g==40);
 fail_wmi=0;
 assert(ath12k_mac_txpower_recalc(&a)==0 && last_value==52);
 a.nlinks=0;
 assert(ath12k_mac_txpower_recalc(&a)==0 && last_value==60); /* last vif removed */
 puts("power: fixed->auto, half-dBm clamp, multiple vifs, error/retry, empty vif list passed");
}
static void flow_test(void) {
 struct device d={0}; struct zx279133_eth eth={.dev=&d};
 struct zx279133_flow_offload o={.eth=&eth}; struct flow_block block={0};
 struct net_device dev={.name="phy2-ap0"}, dev2={.name="phy3-ap0"};
 struct ieee80211_vif vif={.type=NL80211_IFTYPE_AP};
 struct flow_block_offload f={.binder_type=1,.command=FLOW_BLOCK_BIND,.block=&block};
 g_zx279133_flow_offload=&o;
 /* No WOE band mapping exists yet: registration must still succeed. */
 assert(ath12k_mac_op_net_setup_tc(&hw,&vif,&dev,FT_TC,&f)==0);
 assert(ath12k_mac_op_net_setup_tc(&hw,&vif,&dev,FT_TC,&f)==0 && callbacks[0]->refs==2);
 assert(ath12k_mac_op_net_setup_tc(&hw,&vif,&dev2,FT_TC,&f)==0);
 f.command=FLOW_BLOCK_UNBIND;
 assert(zx279133_woe_setup_tc(&dev,FT_TC,&f)==0 && callbacks[0]->refs==1);
 assert(zx279133_woe_setup_tc(&dev,FT_TC,&f)==0 && cleared_blocks==0);
 assert(zx279133_woe_setup_tc(&dev2,FT_TC,&f)==0 && cleared_blocks==1);
 assert(zx279133_woe_setup_tc(&dev,FT_TC,&f)==-ENOENT);
 f.command=FLOW_BLOCK_BIND; allocation_failure=1;
 assert(zx279133_woe_setup_tc(&dev,FT_TC,&f)==-ENOMEM);
 allocation_failure=0; vif.type=2;
 assert(ath12k_mac_op_net_setup_tc(&hw,&vif,&dev,FT_TC,&f)==-EOPNOTSUPP);
 vif.type=NL80211_IFTYPE_AP; f.binder_type=99;
 assert(zx279133_woe_setup_tc(&dev,FT_TC,&f)==-EOPNOTSUPP);
 g_zx279133_flow_offload=NULL; f.binder_type=1;
 assert(zx279133_woe_setup_tc(&dev,FT_TC,&f)==-EOPNOTSUPP);
 puts("flow: pre-bind AP registration, duplicate refs, two radios, cleanup, failures, station rejection passed");
}
static void notify(struct zx279133_woe *w, unsigned long e, struct net_device *d) {
 rtnl_lock(); assert(zx279133_woe_netdev_notify(&w->netdev_nb,e,d)==NOTIFY_DONE); rtnl_unlock();
}
static void woe_test(void) {
 struct device radio[2]={{0}}, ethdev={0}; struct zx279133_eth eth={.dev=&ethdev};
 struct wiphy wiphy[2]={ {.dev={.parent=&radio[0]}}, {.dev={.parent=&radio[1]}} };
 struct wireless_dev wd[2]={ {.iftype=NL80211_IFTYPE_AP,.wiphy=&wiphy[0]}, {.iftype=NL80211_IFTYPE_AP,.wiphy=&wiphy[1]} };
 struct net_device old[2]={ {.name="phy2-ap0",.reg_state=1,.net=&init_net,.ieee80211_ptr=&wd[0]}, {.name="phy3-ap0",.reg_state=1,.net=&init_net,.ieee80211_ptr=&wd[1]} };
 struct net_device fresh[2]={old[0],old[1]}, wrong=old[0];
 struct zx279133_woe w={.eth=&eth,.bands={ {.attached=true,.band_id=0,.active_mode=3,.ppu_port=0x10,.wifi={.wifi_dev=&radio[0]}}, {.attached=true,.band_id=1,.active_mode=3,.ppu_port=0x11,.wifi={.wifi_dev=&radio[1]}} }};
 g_zx279133_woe=&w;
 for (int i=0;i<2;i++) assert(zx279133_woe_bind_netdev(i,&old[i],NULL)==0);
 assert(zx279133_woe_bind_netdev(0,&fresh[0],NULL)==-EBUSY);
 assert(zx279133_woe_bind_netdev(0,&old[0],NULL)==0);
 for (int cycle=0;cycle<20;cycle++) {
  for (int i=0;i<2;i++) {
   struct net_device *current=w.bands[i].ndev;
   notify(&w,NETDEV_UNREGISTER,current);
   assert(!w.bands[i].ndev && w.bands[i].netdev_name[0]);
   notify(&w,NETDEV_REGISTER,&fresh[i]); assert(!w.bands[i].ndev);
   wrong=fresh[i]; wrong.ieee80211_ptr=&wd[1-i];
   notify(&w,NETDEV_UP,&wrong); assert(!w.bands[i].ndev); /* same name, wrong radio */
   wrong=fresh[i]; wrong.net=&other_net;
   notify(&w,NETDEV_UP,&wrong); assert(!w.bands[i].ndev);
   wrong=fresh[i]; strcpy(wrong.name,"guest-ap1");
   notify(&w,NETDEV_UP,&wrong); assert(!w.bands[i].ndev);
   wd[i].iftype=2; notify(&w,NETDEV_UP,&fresh[i]); assert(!w.bands[i].ndev); wd[i].iftype=NL80211_IFTYPE_AP;
   notify(&w,NETDEV_UP,&fresh[i]); assert(w.bands[i].ndev==&fresh[i]);
   wrong=fresh[i]; notify(&w,NETDEV_UP,&wrong); assert(w.bands[i].ndev==&fresh[i]); /* no takeover */
  }
 }
 assert(flushes==40 && rcu_syncs==40);
 zx279133_woe_unbind_netdev(&fresh[0]); assert(!w.bands[0].netdev_name[0]);
 notify(&w,NETDEV_UP,&fresh[0]); assert(!w.bands[0].ndev); /* explicit opt-out */
 fresh[0].reg_state=0; assert(zx279133_woe_bind_netdev(0,&fresh[0],NULL)==-ENODEV);
 assert(!rtnl_depth && !w.lock);
 puts("woe: 20 dual-radio recreate cycles, physical/name/namespace/AP guards, no takeover, explicit unbind passed");
}
int main(int argc,char **argv) {
 assert(argc==2);
 if (!strcmp(argv[1],"power")) power_test();
 else if (!strcmp(argv[1],"flow")) flow_test();
 else if (!strcmp(argv[1],"woe")) woe_test();
 else return 2;
 return 0;
}
'''


class KernelControlFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which('cc') or shutil.which('gcc')
        if not compiler:
            raise unittest.SkipTest('A host C compiler is required')
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        folder = Path(cls.temp.name)
        source = (REPO / 'tests/fixtures/issue23_kernel_stubs.h').read_text()
        source += function(ATH, 'ath12k_mac_txpower_recalc')
        source += function(ZTE / 'zx279133-offload.c', 'zx279133_woe_setup_tc')
        source += function(ATH, 'ath12k_mac_op_net_setup_tc')
        for name in ['zx279133_woe_netdev_matches', 'zx279133_woe_bind_netdev_locked',
                     'zx279133_woe_bind_netdev_internal', 'zx279133_woe_bind_netdev',
                     'zx279133_woe_unbind_netdev_locked', 'zx279133_woe_unbind_netdev',
                     'zx279133_woe_netdev_notify']:
            source += function(ZTE / 'zx279133-woe.c', name)
        src = folder / 'harness.c'
        src.write_text(source + MAIN)
        cls.exe = folder / 'harness'
        flags = ['-std=gnu11', '-O1', '-g', '-Wall']
        if os.environ.get('SR7410_TEST_SANITIZE') == '1':
            flags += ['-fsanitize=address,undefined', '-fno-omit-frame-pointer']
        result = subprocess.run([compiler, *flags, str(src), '-o', str(cls.exe)], capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def run_case(self, name):
        result = subprocess.run([str(self.exe), name], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('passed', result.stdout)

    def test_txpower_units_restore_clamp_retry(self):
        self.run_case('power')

    def test_flowblock_before_hardware_bind(self):
        self.run_case('flow')

    def test_dual_radio_recreate_and_safe_rebinding(self):
        self.run_case('woe')

    def test_real_rule_path_keeps_live_mapping_guard(self):
        text = (ZTE / 'zx279133-offload.c').read_text()
        self.assertIn('zx279133_woe_lookup_dev(eth, dev, gemport)', text)
        indirect = function(ZTE / 'zx279133-offload.c', 'zx279133_flow_indr_bind_cb')
        self.assertIn('zx279133_woe_is_wifi_dev', indirect)


class RadioAssets(unittest.TestCase):
    def test_parameter_paths_agree_and_fit_loader_buffer(self):
        boot = (REPO / 'files/etc/modules.d/50-sr7410-radio').read_text()
        conf = (REPO / 'files/etc/modprobe.d/sr7410-radio.conf').read_text()
        boot_args = next(line.split()[1:] for line in boot.splitlines() if line.startswith('ath12k '))
        conf_args = next(line.split()[2:] for line in conf.splitlines() if line.startswith('options ath12k '))
        self.assertEqual(boot_args, conf_args)
        self.assertIn('sr7410_woe_enable=1', conf_args)
        self.assertTrue(all(len(line.encode()) < 511 for line in conf.splitlines()))

    def test_preinit_and_overlay_wiring(self):
        preinit = (REPO / 'files/lib/preinit/89-sr7410-radio-params').read_text()
        self.assertIn('/rom/usr/libexec/sr7410-radio-sync', preinit)
        self.assertIn('boot_hook_add preinit_main', preinit)
        apply = (REPO / 'scripts/apply_overlay.sh').read_text()
        self.assertIn('lib/preinit/89-sr7410-radio-params', apply)
        self.assertIn('usr/libexec/sr7410-radio-sync', apply)
        rom = (REPO / 'files/etc/init.d/sr7410-rom-sync').read_text()
        self.assertIn('etc/modprobe.d/sr7410-radio.conf', rom)

    def test_woe_script_retains_bind_mask_and_checks_parameters(self):
        text = (REPO / 'files/etc/init.d/sr7410-woe').read_text()
        self.assertNotIn('$(bind_now)', text)
        self.assertIn('/usr/sbin/sr7410-woe-lab rebind', text)
        self.assertIn('b="$(current_bind_mask "$CTL")"', text)
        self.assertIn('params_ready', text)
        self.assertIn('sr7410_woe_enable sr7410_single_mlo_sync sr7410_ap_bss_ready', text)

    def test_shell_syntax(self):
        if os.name == 'nt':
            self.skipTest('Run shell tests in the Linux builder')
        for name in ['usr/libexec/sr7410-radio-sync', 'lib/preinit/89-sr7410-radio-params',
                     'etc/init.d/sr7410-woe', 'etc/init.d/sr7410-wifi-txpower']:
            subprocess.run(['sh', '-n', str(REPO / 'files' / name)], check=True)

    def sync_case(self, initial, symlink=False):
        if os.name == 'nt':
            self.skipTest('Run shell tests in the Linux builder')
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for rel in ['etc/modprobe.d/sr7410-radio.conf', 'etc/modules.d/50-sr7410-radio']:
                dst = root / 'rom' / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / 'files' / rel, dst)
            conf = root / 'etc/modules.conf'
            conf.parent.mkdir(parents=True, exist_ok=True)
            victim = root / 'untouched'
            victim.write_text(initial)
            if symlink:
                conf.symlink_to(victim)
            else:
                conf.write_text(initial)
            shadow = root / 'etc/shadow'
            shadow.write_text('private fixture\n')
            script = REPO / 'files/usr/libexec/sr7410-radio-sync'
            env = {**os.environ, 'SR7410_SYSROOT': str(root)}
            result = subprocess.run(['sh', str(script)], env=env, capture_output=True, text=True)
            if symlink or '# BEGIN SR7410 OEM RADIO' in initial:
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(victim.read_text(), initial)
                self.assertEqual(conf.read_text(), initial)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(initial.rstrip(), conf.read_text())
                self.assertIn('options ath12k ', conf.read_text())
                self.assertEqual(conf.read_text().count('# BEGIN SR7410 OEM RADIO'), 1)
                before = conf.stat().st_mtime_ns
                subprocess.run(['sh', str(script)], env=env, check=True)
                self.assertEqual(before, conf.stat().st_mtime_ns)
                self.assertEqual(conf.stat().st_mode & 0o777, 0o644)
                for rel in ['etc/modprobe.d/sr7410-radio.conf', 'etc/modules.d/50-sr7410-radio']:
                    self.assertEqual((root / rel).read_bytes(), (root / 'rom' / rel).read_bytes())
            self.assertEqual(shadow.read_text(), 'private fixture\n')
            self.assertEqual(list(root.rglob('*.sr7410.*')), [])

    def test_sync_preserves_other_options_blacklist_and_is_idempotent(self):
        self.sync_case('# admin options\noptions usb_storage delay_use=2\nblacklist unwanted\n')

    def test_sync_rejects_symlink(self):
        self.sync_case('private original\n', symlink=True)

    def test_sync_rejects_unterminated_managed_block(self):
        self.sync_case('# BEGIN SR7410 OEM RADIO\noriginal\n')


class SourcePreparation(unittest.TestCase):
    def load(self):
        path = REPO / 'scripts/prepare_v5r34_kernel.py'
        spec = importlib.util.spec_from_file_location('prepare_v5r34_kernel', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_source_manifest_matches_current_production_files(self):
        manifest = self.load().verify_sources()
        self.assertFalse(manifest['hardware_qualified'])
        self.assertFalse(manifest['flashable_firmware_created'])
        self.assertEqual(len(manifest['modified_sources']), 13)

    def test_modified_source_checksum_mismatch_is_rejected(self):
        module = self.load()
        manifest = json.loads(module.MANIFEST.read_text())
        manifest['modified_sources']['drivers/net/wireless/ath/ath12k/mac.c'] = '0' * 64
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'manifest.json'
            path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                module.verify_sources(manifest_path=path)


if __name__ == '__main__':
    unittest.main(verbosity=2)
