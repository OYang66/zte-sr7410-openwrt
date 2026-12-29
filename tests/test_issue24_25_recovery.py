"""Issue 24 stock evidence and Issue 25 installation/diagnostic regressions.

Never connect to a router. C harnesses use temporary files and native callback
stubs. Python tests execute selected production AST paths, not a Tk window.
"""
import ast
import dataclasses
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from typing import Optional
import unittest
import zipfile
import zlib

REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / 'tools/sr7410-ssh-flasher'
WEB = REPO / 'uboot/src/web_recovery'


def selected_code(path, names, globals):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    body = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names]
    body += [n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'WEB_INSTALL_QUALIFIED_PROFILES' for t in n.targets)]
    exec(compile(ast.fix_missing_locations(ast.Module(body=body, type_ignores=[])), str(path), 'exec'), globals)
    return globals


@dataclasses.dataclass
class Result:
    success: bool
    dry_run: bool
    message: str


def policy():
    profiles = {pid: SimpleNamespace(off_header=off) for pid, off in [('6B3',0x3be0000),('7B4',0x3f20000),('8B4',0x4020000)]}
    g = {'DeviceProbeResult':SimpleNamespace,'FlashResult':Result,'Optional':Optional,'Path':Path,'ProgressCb':object,'time':time,'COLLECTOR_PROFILES':profiles,'engine_supports_profile':lambda p:p in profiles}
    selected_code(TOOL / 'ssh_flasher.py', ['write_readiness_reason','web_install_readiness_reason','install_web_uboot'], g)
    selected_code(TOOL / 'app_gui.py', ['web_uboot_ready'], g)
    return g


def probe(pid='8B4'):
    offsets={'6B3':0x3be0000,'7B4':0x3f20000,'8B4':0x4020000}
    return SimpleNamespace(profile_id=pid, native_profile_id=pid, native_off_header=offsets.get(pid,0),off_header=offsets.get(pid,0),can_flash_b=True,b_header_valid=True,block_reason='')


class PythonQualification(unittest.TestCase):
    def test_8b4_real_install_qualified_without_disabling_geometry(self):
        g=policy()
        self.assertEqual(g['write_readiness_reason'](probe()),'')
        self.assertEqual(g['web_install_readiness_reason'](probe()),'')
        self.assertIn('6B3',g['WEB_INSTALL_QUALIFIED_PROFILES'])
        self.assertIn('7B4',g['WEB_INSTALL_QUALIFIED_PROFILES'])
        self.assertIn('8B4',g['WEB_INSTALL_QUALIFIED_PROFILES'])

    def test_8b4_readonly_dryrun_preserved(self):
        self.assertEqual(policy()['web_install_readiness_reason'](probe(),dry_run=True),'')

    def test_legacy_qualified_profiles_unchanged(self):
        g=policy()
        for pid in ['6B3','7B4']:
            self.assertEqual(g['web_install_readiness_reason'](probe(pid)),'')

    def test_unknown_profile_and_bad_native_probe_still_fail(self):
        g=policy()
        self.assertTrue(g['web_install_readiness_reason'](probe('unknown'),dry_run=True))
        bad=probe();bad.native_profile_id='7B4'
        self.assertTrue(g['web_install_readiness_reason'](bad,dry_run=True))

    def test_gui_write_and_dryrun_enabled(self):
        g=policy(); calls=[]
        g['get_embedded_web_uboot_path']=lambda pid:calls.append(pid)
        self.assertTrue(g['web_uboot_ready'](probe()))
        self.assertEqual(calls,['8B4'])
        self.assertTrue(g['web_uboot_ready'](probe(),dry_run=True))
        self.assertEqual(calls,['8B4','8B4'])

    def test_client_rejects_unqualified_before_backup_upload_or_command(self):
        g=policy()
        class NoDevice:
            is_connected=True
            def __getattr__(self,name):
                raise AssertionError('Unexpected device operation: '+name)
        result=g['install_web_uboot'](NoDevice(),probe('unknown'),dry_run=True)
        self.assertFalse(result.success)
        self.assertIn('安全门禁拦截',result.message)
        self.assertIn('禁止回退',result.message)


class NewStockEvidence(unittest.TestCase):
    def test_issue24_collection_matches_real_8b4_layout_not_web_qualification(self):
        path=os.environ.get('SR7410_STOCK_ZIP')
        if not path:
            self.skipTest('optional Issue 24 stock ZIP not supplied')
        spec=importlib.util.spec_from_file_location('issue24_engine',TOOL/'firmware_engine.py')
        engine=importlib.util.module_from_spec(spec);sys.modules[spec.name]=engine;spec.loader.exec_module(engine)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            p=json.loads(z.read('profile.json').decode('utf-8-sig'))
            data=z.read('prefixes/slotA_prefix_0x180000_955e3c9c.bin')
            self.assertEqual(hashlib.sha256(data).hexdigest(),'78a726c652d244f720059a6ce1957c80a0b61c17ea57e743e0bfe9e1a3496ff6')
            self.assertEqual(zlib.crc32(data)&0xffffffff,0x955e3c9c)
            self.assertEqual(p['recognized_profile_id'],'8B4')
            self.assertEqual(p['active_slot'],'A')
            for slot in ['A','B']:
                h=engine.parse_header_bytes(z.read(f'headers/slot{slot}_header_off_0x04020000.bin'))
                self.assertTrue(h.is_valid)
                self.assertEqual(h.profile_id,'8B4')
            # Original-prefix state at collection time is not the failed device's later B readback.
            self.assertEqual(p['prefix']['b_sha256'],p['prefix']['a_sha256'])
            self.assertEqual(p['system']['boot_version'],'')


def extract_function(path, name):
    s=path.read_text();hit=re.search(r'^(?:static )?(?:int|void) '+name+r'\(',s,re.M)
    if not hit:raise AssertionError('missing production function '+name)
    pos=s.index('{',hit.start());end=pos+1;depth=1
    while depth:
        depth+=(s[end]=='{')-(s[end]=='}');end+=1
    return s[hit.start():end]


class NativeAndNetwork(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc=shutil.which('cc') or shutil.which('gcc')
        if os.name=='nt' or not cc:
            raise unittest.SkipTest('real Linux host compiler/headers required')
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup)
        cls.folder=Path(cls.tmp.name)
        native=(REPO/'tests/fixtures/issue25_native_harness.c').read_text().replace('@NATIVE_SOURCE@',str(TOOL/'native/sr7410_flash_b.c'))
        net=(REPO/'tests/fixtures/issue25_web_network_harness.c').read_text()
        values={'@WEB_HEADER@':str(WEB/'web_recovery.h'),'@DIAG_HEADER@':str(WEB/'web_diagnostics.h'),'@NET_SOURCE@':str(WEB/'web_net.c'),'@PRODUCTION_TX@':extract_function(WEB/'web_main.c','web_eth_tx'),'@PRODUCTION_RX_HOOK@':extract_function(WEB/'web_main.c','web_packet_hook')}
        for key,value in values.items():net=net.replace(key,value)
        for name,source in [('native',native),('network',net)]:
            src=cls.folder/(name+'.c');src.write_text(source)
            command=[cc,'-std=gnu11','-O1','-g','-Wall',str(src),'-o',str(cls.folder/name)]
            if os.environ.get('SR7410_TEST_SANITIZE')=='1':command[1:1]=['-fsanitize=address,undefined','-fno-omit-frame-pointer']
            r=subprocess.run(command,capture_output=True,text=True)
            if r.returncode:raise AssertionError(r.stdout+r.stderr)

    def case(self,dry,pid='8B4',race=False):
        prefix=REPO/f'uboot/UBOOT-B-PREFIX-WEB-{pid}.bin'
        self.assertTrue(prefix.is_file(),'published prefix fixture missing')
        case=self.folder/f'{pid}-{dry}-{race}';case.mkdir()
        (case/'proc_mtd').write_text('dev: size erasesize name\nmtd6: 05000000 00020000 "kernel1"\nmtd7: 05000000 00020000 "kernel2"\n')
        off={'6B3':0x3be0000,'7B4':0x3f20000,'8B4':0x4020000}[pid]
        (case/'versionstates').write_text(f'curverBootStartPhyAddr: 0x00800000\ncurrentverphyaddr: 0x00800000\ncurverheaderaddr: 0x{0x800000+off:08x}\nbackverphyaddr: 0x05800000\nbackverheaderaddr: 0x{0x5800000+off:08x}\n')
        (case/'mtd6').write_bytes(b'')
        h=bytearray(0x20000);h[0x6c:0x78]=b'ZXSLC SR7410';struct.pack_into('<I',h,0xa4,zlib.crc32(h[:0xa4]));struct.pack_into('<I',h,0x1fc,zlib.crc32(h[:0x1fc]))
        with (case/'mtd7').open('wb') as f:
            f.write(prefix.read_bytes());f.seek(off);f.write(h);f.truncate(0x5000000)
        before=hashlib.sha256((case/'mtd7').read_bytes()).hexdigest()
        args=[str(self.folder/'native'),str(case),'install-web-uboot','--prefix',str(prefix)]
        if dry:args.append('--dry-run')
        env={**os.environ}
        if race:env['FIXTURE_B_CHANGED']='1'
        result=subprocess.run(args,capture_output=True,text=True,env=env)
        if dry:self.assertIn('FIXTURE_COUNTERS:0,0,0',result.stderr,result.stdout+result.stderr)
        if not race:self.assertEqual(hashlib.sha256((case/'mtd7').read_bytes()).hexdigest(),before)
        self.assertEqual((case/'mtd6').read_bytes(),b'')
        return result

    def test_complete_native_8b4_install_qualified_reaches_erase_failure(self):
        r=self.case(False,pid='8B4')
        self.assertIn('failed to erase B-slot header',r.stderr,r.stdout+r.stderr)
        self.assertIn('FIXTURE_COUNTERS:1,1,0',r.stderr)

    def test_complete_native_8b4_dryrun_is_readonly(self):
        r=self.case(True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertIn('PASS',r.stdout)

    def test_qualified_legacy_reopen_reaches_injected_erase_failure(self):
        for pid in ['6B3','7B4']:
            r=self.case(False,pid=pid)
            self.assertIn('failed to erase B-slot header',r.stderr,r.stdout+r.stderr)
            self.assertIn('FIXTURE_COUNTERS:1,1,0',r.stderr)

    def test_reopen_rejects_prefix_changed_after_readonly_gate(self):
        r=self.case(False,pid='6B3',race=True)
        self.assertIn('B-slot changed after the read-only gate',r.stderr,r.stdout+r.stderr)
        self.assertIn('FIXTURE_COUNTERS:1,0,0',r.stderr)

    def test_actual_arp_dhcp_http_and_tx_diagnostics(self):
        r=subprocess.run([str(self.folder/'network')],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertIn('hardware NOT simulated',r.stdout)


if __name__=='__main__':
    unittest.main(verbosity=2)
