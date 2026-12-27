"""Offline service and keep-config synchronization regression."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
ASSETS = ['usr/libexec/sr7410-rpcd-sync', 'etc/init.d/rpcd',
          'usr/share/ucode/luci/sr7410_conntrack.uc', 'usr/share/rpcd/ucode/luci',
          'www/luci-static/resources/view/status/connections.js']

class RpcdAssets(unittest.TestCase):
    def test_atomic_sync_and_idempotence_preserve_accounts_and_network(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for rel in ASSETS:
                (root/'rom'/rel).parent.mkdir(parents=True,exist_ok=True)
                (root/rel).parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(REPO/'files'/rel, root/'rom'/rel)
                (root/rel).write_text('old')
            for rel in ['etc/shadow','etc/passwd','etc/config/network','etc/config/rpcd']:
                (root/rel).parent.mkdir(parents=True,exist_ok=True)
                (root/rel).write_text('user setting')
            env=dict(os.environ,SR7410_SYSROOT=root.as_posix())
            helper=REPO/'files/usr/libexec/sr7410-rpcd-sync'
            subprocess.run(['sh',str(helper)],env=env,check=True)
            for rel in ASSETS:
                self.assertEqual((root/rel).read_bytes(),(root/'rom'/rel).read_bytes())
            os.chmod(root/'usr/libexec/sr7410-rpcd-sync',0o644)
            times={rel:(root/rel).stat().st_mtime_ns for rel in ASSETS}
            subprocess.run(['sh',str(helper)],env=env,check=True)
            self.assertEqual(times,{rel:(root/rel).stat().st_mtime_ns for rel in ASSETS})
            if os.name != 'nt':
                self.assertEqual((root/'usr/libexec/sr7410-rpcd-sync').stat().st_mode & 0o777, 0o755)
            for rel in ['etc/shadow','etc/passwd','etc/config/network','etc/config/rpcd']:
                self.assertEqual((root/rel).read_text(),'user setting')
            self.assertFalse(list(root.rglob('*.sr7410.*')))

    def test_rpcd_command_and_backoff_preserve_uci_arguments(self):
        source=(REPO/'files/etc/init.d/rpcd').read_text().replace('#!/bin/sh /etc/rc.common','')
        source=source.replace('/usr/libexec/sr7410-rpcd-sync','sync_assets')
        harness='''
uci() { case "$*" in *socket) printf '/var/run/ubus/ubus.sock';; *timeout) printf '30';; esac; }
sync_assets() { printf 'sync\n'; }
procd_open_instance() { printf 'open\n'; }
procd_set_param() { printf 'param'; printf ' <%s>' "$@"; printf '\n'; }
procd_close_instance() { printf 'close\n'; }
logger() { printf 'logged\n'; }
'''
        run=subprocess.run(['sh','-c',harness+source+'\nstart_service\n'],capture_output=True,text=True,check=True)
        self.assertIn('param <command> </sbin/rpcd> <-s> </var/run/ubus/ubus.sock> <-t> <30>',run.stdout)
        self.assertIn('param <respawn> <3600> <10> <0>',run.stdout)
        self.assertLess(run.stdout.index('sync'),run.stdout.index('open'))

    def test_sync_failure_does_not_stop_login_service(self):
        source=(REPO/'files/etc/init.d/rpcd').read_text().replace('#!/bin/sh /etc/rc.common','')
        source=source.replace('/usr/libexec/sr7410-rpcd-sync','sync_assets')
        harness='''
uci() { return 0; }
sync_assets() { return 1; }
logger() { return 0; }
procd_open_instance() { printf 'open\n'; }
procd_set_param() { printf '%s\n' "$*"; }
procd_close_instance() { return 0; }
'''
        run=subprocess.run(['sh','-c',harness+source+'\nstart_service\n'],capture_output=True,text=True,check=True)
        self.assertIn('command /sbin/rpcd',run.stdout)

    def test_new_boot_hook_precedes_rpcd(self):
        source=(REPO/'files/etc/init.d/sr7410-rpcd-assets').read_text()
        self.assertIn('START=11',source)
        self.assertIn('/bin/sh /rom/usr/libexec/sr7410-rpcd-sync',source)
        overlay=(REPO/'scripts/apply_overlay.sh').read_text()
        self.assertIn('S11sr7410-rpcd-assets',overlay)

    def test_shell_syntax(self):
        for rel in ['etc/init.d/rpcd','etc/init.d/sr7410-rpcd-assets','usr/libexec/sr7410-rpcd-sync','etc/init.d/sr7410-rom-sync']:
            with self.subTest(path=rel):
                subprocess.run(['sh','-n',str(REPO/'files'/rel)],check=True)

if __name__=='__main__': unittest.main(verbosity=2)
