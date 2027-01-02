"""Offline SR7410 8B4 gates. No device sockets; real samples stay outside Git.

Run: python test_stock_8b4.py --stock-zip PATH
Or set SR7410_STOCK_ZIP before unittest discovery.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import firmware_engine as engine
import stock_collector as collector
import ssh_flasher as flasher
import app_gui as gui

ZIP_PATH = os.environ.get("SR7410_STOCK_ZIP", "")
ZIP_SHA256 = "d41a5c95e3945cbdb2bea9a69f743e41df329e3ed3a50ecc151982715354f0a1"
LAYOUT = collector.COLLECTOR_PROFILES["8B4"]


def native_data(profile="8B4", slot="A", tmp=19, var=84, best="/var", best_free=84):
    return dict(profile_id=profile, off_header="0x04020000" if profile == "8B4" else "0x0",
                active_slot=slot, mtd7_geometry_ok=True, b_prefix_ok=profile == "8B4",
                b_prefix_crc32="955e3c9c", a_header_valid=True,
                mtd7_bad_blocks=0, tmp_free_mib=tmp, var_free_mib=var,
                best_work_dir=best, best_work_free_mib=best_free)


def ready_probe():
    return flasher.DeviceProbeResult(connected=True, os_mode="stock_a", active_slot="A",
                                    profile_id="8B4", profile_label=LAYOUT.label,
                                    native_profile_id="8B4", native_off_header=LAYOUT.off_header,
                                    off_header=LAYOUT.off_header, can_flash_b=True,
                                    b_header_valid=True, a_header_valid=True)


class Widget:
    def __init__(self, value=""):
        self.value = value
        self.options = {}
    def get(self):
        return self.value
    def set(self, value):
        self.value = value
    def configure(self, **kw):
        self.options.update(kw)


class FakeSSH(flasher.SR7410SSHClient):
    def __init__(self, profile, entries, native=None):
        super().__init__()
        self.profile = profile
        self.entries = entries
        self.native = native_data() if native is None else native
        self.commands, self.uploads, self.reads = [], [], []
    @property
    def is_connected(self):
        return True
    def connect(self, *args, **kwargs):
        raise AssertionError("Offline test attempted device connection")
    def upload_file_stream(self, local_path, remote_path, **kwargs):
        self.uploads.append(remote_path)
        return hashlib.sha256(Path(local_path).read_bytes()).hexdigest()
    def exec_cmd(self, cmd, timeout=30):
        self.commands.append(cmd)
        if "===UID===" in cmd or "===UNAME===" in cmd:
            d = self.profile
            mtd = "\n".join(f'{p["dev"].replace("/dev/", "")}: {p["size"]:08x} {p["erasesize"]:08x} "{p["name"]}"'
                            for p in d["mtd_partitions"])
            sections = dict(UID="0", ARCH="aarch64", UNAME=d["system"]["uname"], MTD=mtd,
                            OPENWRT="", SOFTVER=d["system"]["soft_version"], HARDVER="V1.0.0",
                            VERSTATES=d["raw_texts"]["versionstates"], MEMDF=d["raw_texts"]["mem_and_df"],
                            DFTMP="", DFTMPK="", BOOTVER="", CMDLINE=d["raw_texts"]["cmdline"],
                            FDTCHK="40960", TOOLS="dd=MISSING\nsha256sum=MISSING\nmd5sum=MISSING")
            return 0, "\n".join(f"==={k}===\n{v}" for k, v in sections.items()), ""
        if " probe" in cmd:
            return 0, json.dumps(self.native), ""
        if cmd == "mount":
            return 0, self.profile["raw_texts"]["mem_and_df"], ""
        if "df -k" in cmd:
            return 127, "", "df not found"
        return 0, "", ""
    def download_dd_stream(self, dev_path, local_out, bs=0x20000, count=None, skip=0):
        self.reads.append((dev_path, bs, count, skip))
        if dev_path == "/sys/firmware/fdt":
            data = self.entries["dtb/live_fdt.dtb"]
        elif dev_path == "/dev/mtd1":
            data = self.entries["bootloader/bootloader.bin"]
        elif count == 12 and skip == 0:
            data = self.entries["prefixes/slotA_prefix_0x180000_955e3c9c.bin"]
        elif count == 1 and skip == 513:
            slot = "A" if dev_path == "/dev/mtd6" else "B"
            data = self.entries[f"headers/slot{slot}_header_off_0x04020000.bin"]
        elif count == 1 and skip == 12:
            data = self.entries["samples/slotA_kernel_head_128k.bin"]
        else:
            raise AssertionError(f"Unexpected read: {self.reads[-1]}")
        local_out = Path(local_out)
        local_out.parent.mkdir(parents=True, exist_ok=True)
        local_out.write_bytes(data)
        return len(data), hashlib.sha256(data).hexdigest(), zlib.crc32(data) & 0xffffffff


class OfflineTest(unittest.TestCase):
    def setUp(self):
        # Any accidental live connector is a test failure, not a network probe.
        self.network = mock.patch.object(socket, "create_connection", side_effect=AssertionError("network blocked"))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.ssh_connect = mock.patch.object(flasher.paramiko.SSHClient, "connect", side_effect=AssertionError("SSH blocked"))
        self.ssh_connect.start()
        self.addCleanup(self.ssh_connect.stop)


class GateTests(OfflineTest):
    def test_profiles_partition_slots(self):
        for p in collector.COLLECTOR_PROFILES.values():
            self.assertEqual(p.off_kernel + p.len_kernel, p.off_rootfs)
            self.assertEqual(p.off_rootfs + p.len_rootfs_max, p.off_header)
            self.assertEqual(p.off_header + 0x20000, p.off_overlay)
            self.assertEqual(p.off_overlay + p.len_overlay, 0x5000000)
        self.assertEqual(LAYOUT.len_rootfs_max, 0x3940000)
        self.assertEqual(LAYOUT.off_header, 0x4020000)

    def test_no_default_or_mirrored_header(self):
        for d in ({}, {"curverheaderaddr": 0x4820000}, {"backverheaderaddr": 0x9820000}):
            with self.subTest(d=d), self.assertRaises(ValueError):
                collector.resolve_header_offsets(d)

    def test_bad_header_addresses(self):
        for addr in (0, 0x7e0000, 0x4820001, 0x5800000, 0xa800000, 0xffffffff):
            with self.subTest(addr=addr), self.assertRaises(ValueError):
                collector.resolve_header_offsets(dict(curverheaderaddr=addr, backverheaderaddr=0x9820000))

    def test_slot_conflict(self):
        with self.assertRaises(ValueError):
            collector.resolve_header_offsets(dict(curverheaderaddr=0x4820000,backverheaderaddr=0x9820000,
                                                 backverphyaddr=0x980000))
        for current in (0, 0x5980000):
            with self.assertRaises(ValueError):
                collector.resolve_header_offsets(dict(curverheaderaddr=0x4820000, backverheaderaddr=0x9820000,
                                                     currentverphyaddr=current))

    def test_identification_is_three_way(self):
        self.assertEqual(collector.identify_stock_layout(0x955e3c9c, 0x4020000, LAYOUT.label).id, "8B4")
        for crc, off, ver in ((0xa8c44231, 0x4020000, LAYOUT.label),
                              (0x955e3c9c, 0x3f20000, LAYOUT.label),
                              (0x955e3c9c, 0x4020000, "V1.0.0.9B4.8000")):
            self.assertIsNone(collector.identify_stock_layout(crc, off, ver))

    def test_old_versions_resolve_without_fallback(self):
        for pid in ("6B3", "7B4"):
            p = collector.COLLECTOR_PROFILES[pid]
            vs = dict(curverheaderaddr=p.a_hdr_phy, backverheaderaddr=p.b_hdr_phy,
                      currentverphyaddr=0x800000)
            self.assertEqual(collector.resolve_header_offsets(vs), (p.off_header, p.off_header, "A"))
            self.assertEqual(collector.identify_stock_layout(p.expected_prefix_crc32, p.off_header, p.label).id, pid)

    def test_df_unknown_zero_and_wrapped(self):
        self.assertEqual(collector.parse_df_k("", "/tmp"), (None, None))
        self.assertEqual(collector.parse_df_k("tmpfs 20480 20480 0 100% /tmp", "/tmp"), (20*1024**2, 0))
        self.assertEqual(collector.parse_df_k("tmpfs\n 20480 1024 19456 5% /tmp", "/tmp"), (20*1024**2, 19*1024**2))
        self.assertEqual(collector.parse_df_k("tmpfs 20480 0 99999 0% /tmp", "/tmp"), (None, None))

    def test_engine_absence_geometry_and_native_absence_block(self):
        p = ready_probe()
        with mock.patch.object(flasher, "STOCK_PROFILES", {k:v for k,v in engine.STOCK_PROFILES.items() if k != "8B4"}):
            self.assertIn("engine", flasher.write_readiness_reason(p))
        with mock.patch.dict(flasher.STOCK_PROFILES, {"8B4": dataclasses.replace(LAYOUT, off_header=0x3f20000)}):
            self.assertIn("engine", flasher.write_readiness_reason(p))
        p.native_profile_id = "7B4"
        self.assertIn("native/assets", flasher.write_readiness_reason(p))

    def test_gui_selection_missing_clears_old_bundle(self):
        old = engine.FirmwareBundle(name="old7", source_kind="manual", version_tag="V5", profile_id="7B4")
        self.assertIsNone(gui.select_profile_bundle([old], "8B4"))
        app = SimpleNamespace(discovered_bundles=[old], var_selected_bundle=Widget(),
                              current_bundle=old, current_validation=object(), _render_validation=lambda rep: None,
                              _append_log=lambda *args: None)
        gui.SR7410FlasherApp._select_device_bundle(app, "8B4")
        self.assertIsNone(app.current_bundle)
        self.assertIsNone(app.current_validation)
        self.assertIn("8B4", app.var_selected_bundle.get())
        new = engine.FirmwareBundle(name="new8", source_kind="manual", version_tag="V5", profile_id="8B4")
        self.assertIs(gui.select_profile_bundle([old,new], "8B4"), new)
        self.assertIsNone(gui.select_profile_bundle([old,new], ""))

    def test_gui_unknown_header_and_wrong_version_disabled(self):
        p = ready_probe()
        bundle = engine.FirmwareBundle(name="manual", source_kind="manual", version_tag="x")
        for pid in ("", "7B4"):
            rep = SimpleNamespace(ok=True, header_info=SimpleNamespace(profile_id=pid))
            self.assertFalse(gui.matching_validation(p, bundle, rep))

    def test_gui_missing_web_resource_disabled(self):
        with mock.patch.object(gui, "get_embedded_web_uboot_path", side_effect=FileNotFoundError("missing 8B4")):
            self.assertFalse(gui.web_uboot_ready(ready_probe()))

    def test_web_resource_missing_and_unknown_no_path_fallback(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(flasher, "__file__", str(Path(td)/"ssh_flasher.py")):
            assets = Path(td)/"assets"; assets.mkdir()
            (assets/"UBOOT-B-PREFIX-WEB-7B4.bin").write_bytes(b"wrong-version")
            with self.assertRaises(FileNotFoundError):
                flasher.get_embedded_web_uboot_path("8B4")
            for pid in ("", "../7B4", "8b4", "9B4"):
                with self.assertRaises(ValueError):
                    flasher.get_embedded_web_uboot_path(pid)

    def test_backend_engine_not_ready_has_zero_remote_calls(self):
        p = ready_probe()
        client = flasher.SR7410SSHClient()
        with mock.patch.object(flasher.SR7410SSHClient, "is_connected", new_callable=mock.PropertyMock, return_value=True), \
             mock.patch.object(client, "exec_cmd", side_effect=AssertionError("remote reached")), \
             mock.patch.object(client, "upload_file_stream", side_effect=AssertionError("upload reached")), \
             mock.patch.object(flasher, "STOCK_PROFILES", {}):
            b = engine.FirmwareBundle(name="x", source_kind="manual", version_tag="x")
            self.assertFalse(client.execute_flash(b, p, flasher.FlashOptions(dry_run=True)).success)
            self.assertFalse(client.install_web_uboot(p, dry_run=True).success)

    def test_backup_unknown_header_offset_has_no_default(self):
        client=flasher.SR7410SSHClient()
        with tempfile.TemporaryDirectory() as td, mock.patch.object(client,"download_dd_stream",side_effect=AssertionError("read reached")):
            with self.assertRaisesRegex(ValueError,"禁止默认"):
                client.backup_critical_partitions(flasher.DeviceProbeResult(os_mode="stock_a"),Path(td))

    def test_download_short_read_rejected(self):
        client = flasher.SR7410SSHClient(); client.client = object()
        with mock.patch.object(flasher.SR7410SSHClient, "is_connected", new_callable=mock.PropertyMock, return_value=True), \
             mock.patch.object(client, "_stream_cmd_to_file", return_value=(0, 1, "hash", 1, "")):
            with self.assertRaisesRegex(RuntimeError, "长度不完整"):
                client.download_dd_stream("/dev/mtd7", Path("unused"), count=12)

    def test_upload_without_hash_applets_requires_full_sha256_readback(self):
        class Channel:
            def __init__(self): self.chunks = []
            def settimeout(self, n): pass
            def exec_command(self, cmd): self.command = cmd
            def sendall(self, data): self.chunks.append(data)
            def recv_stderr_ready(self): return False
            def shutdown_write(self): pass
            def exit_status_ready(self): return True
            def recv_exit_status(self): return 0
            def close(self): pass
        for corrupt in (False, True):
            channel = Channel()
            transport = SimpleNamespace(is_active=lambda: True, open_session=lambda **kw: channel)
            client = flasher.SR7410SSHClient()
            client.client = SimpleNamespace(get_transport=lambda: transport)
            with tempfile.TemporaryDirectory() as td:
                path = Path(td)/"payload.bin";path.write_bytes(b"payload"*5000)
                payload = path.read_bytes();sha = hashlib.sha256(payload).hexdigest()
                with mock.patch.object(flasher.SR7410SSHClient, "is_connected", new_callable=mock.PropertyMock, return_value=True), \
                     mock.patch.object(client, "exec_cmd", side_effect=[(0,"",""),(0,f"SIZE {len(payload)}","")]), \
                     mock.patch.object(client, "_stream_cmd_to_file", return_value=(0,len(payload),"0"*64 if corrupt else sha,0,"")) as readback:
                    if corrupt:
                        with self.assertRaisesRegex(RuntimeError, "SHA256"):
                            client.upload_file_stream(path,"/tmp/payload.bin",max_retries=1)
                    else:
                        self.assertEqual(client.upload_file_stream(path,"/tmp/payload.bin",max_retries=1),sha)
                    self.assertEqual(readback.call_args.args[0],"cat /tmp/payload.bin")
                    self.assertEqual(b"".join(channel.chunks),payload)
                    self.assertLessEqual(max(map(len,channel.chunks)),16384)

    def test_upload_malformed_hash_receipt_rejected(self):
        class Channel:
            def settimeout(self, n): pass
            def exec_command(self, cmd): pass
            def sendall(self, data): pass
            def recv_stderr_ready(self): return False
            def shutdown_write(self): pass
            def exit_status_ready(self): return True
            def recv_exit_status(self): return 0
            def close(self): pass
        transport = SimpleNamespace(is_active=lambda: True, open_session=lambda **kw: Channel())
        client = flasher.SR7410SSHClient();client.client = SimpleNamespace(get_transport=lambda: transport)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/"p";path.write_bytes(b"data")
            with mock.patch.object(flasher.SR7410SSHClient,"is_connected",new_callable=mock.PropertyMock,return_value=True), \
                 mock.patch.object(client,"exec_cmd",side_effect=[(0,"",""),(0,"SHA256","")]):
                with self.assertRaisesRegex(RuntimeError,"校验命令异常"):
                    client.upload_file_stream(path,"/tmp/p",max_retries=1)

    def test_native_download_short_read_rejected(self):
        client = flasher.SR7410SSHClient();client.client = object()
        with mock.patch.object(flasher.SR7410SSHClient,"is_connected",new_callable=mock.PropertyMock,return_value=True), \
             mock.patch.object(client,"_stream_cmd_to_file",side_effect=[(127,0,"",0,"dd missing"),(0,1,"",0,"")]), \
             mock.patch.object(client,"ensure_remote_flasher",return_value="/tmp/verified"):
            with self.assertRaises(RuntimeError):
                client.download_dd_stream("/dev/mtd7",Path("unused"),count=1)

    def test_gui_refresh_preserves_collection_but_disables_wrong_firmware(self):
        app = SimpleNamespace(var_dry_run=Widget(False), busy=False,
                              ssh=SimpleNamespace(is_connected=True), probe_res=ready_probe(),
                              current_bundle=engine.FirmwareBundle(name="old",source_kind="manual",version_tag="x",profile_id="7B4"),
                              current_validation=SimpleNamespace(ok=True,header_info=SimpleNamespace(profile_id="7B4")),
                              btn_start_flash=Widget(),btn_install_web_uboot=Widget(),
                              btn_dryrun_web_uboot=Widget(),btn_start_collect=Widget())
        with mock.patch.object(gui,"get_embedded_web_uboot_path",side_effect=FileNotFoundError("missing")):
            gui.SR7410FlasherApp._refresh_action_button(app)
        self.assertEqual(app.btn_start_flash.options["state"],"disabled")
        self.assertEqual(app.btn_install_web_uboot.options["state"],"disabled")
        self.assertEqual(app.btn_dryrun_web_uboot.options["state"],"disabled")
        self.assertEqual(app.btn_start_collect.options["state"],"normal")

    def test_gui_old_async_receipt_cannot_reenable_actions(self):
        bundle = object()
        app = SimpleNamespace(current_bundle=bundle,current_validation=None,_validation_generation=2)
        gui.SR7410FlasherApp._on_validation_done(app,bundle,object(),1)
        self.assertIsNone(app.current_validation)

    def test_execute_capacity_uses_actual_mode_bytes_and_stops_before_upload(self):
        client = flasher.SR7410SSHClient()
        with tempfile.TemporaryDirectory() as td:
            binary=Path(td)/"flasher";binary.write_bytes(b"x"*100)
            k=Path(td)/"kernel";k.write_bytes(b"k"*256)
            r=Path(td)/"root";r.write_bytes(b"r"*512)
            h=Path(td)/"header";h.write_bytes(b"h"*128)
            for mode, kfile, rfile, expected in (("full",k,r,996),("rootfs_only",None,r,740),("header_only",None,None,228)):
                with mock.patch.object(flasher.SR7410SSHClient,"is_connected",new_callable=mock.PropertyMock,return_value=True), \
                     mock.patch.dict(flasher.STOCK_PROFILES,{"8B4":LAYOUT}), \
                     mock.patch.object(flasher,"get_embedded_flasher_path",return_value=binary), \
                     mock.patch.object(flasher,"validate_bundle",return_value=SimpleNamespace(ok=True,header_info=SimpleNamespace(profile_id="8B4"))), \
                     mock.patch.object(flasher,"materialize_bundle_parts",return_value=(kfile,rfile,h)), \
                     mock.patch.object(client,"select_upload_root",side_effect=RuntimeError("insufficient")) as gate, \
                     mock.patch.object(client,"upload_file_stream",side_effect=AssertionError("upload reached")):
                    bundle=engine.FirmwareBundle(name="test",source_kind="manual",version_tag="x",profile_id="8B4")
                    result=client.execute_flash(bundle,ready_probe(),flasher.FlashOptions(mode=mode,dry_run=True,backup_before_flash=False))
                    self.assertFalse(result.success)
                    self.assertEqual(gate.call_args.args[1],expected)

    def test_web_missing_resource_backend_stops_before_remote_calls(self):
        client=flasher.SR7410SSHClient()
        with mock.patch.object(flasher.SR7410SSHClient,"is_connected",new_callable=mock.PropertyMock,return_value=True), \
             mock.patch.dict(flasher.STOCK_PROFILES,{"8B4":LAYOUT}), \
             mock.patch.object(flasher,"get_embedded_web_uboot_path",side_effect=FileNotFoundError("8B4 missing")), \
             mock.patch.object(client,"exec_cmd",side_effect=AssertionError("remote reached")), \
             mock.patch.object(client,"upload_file_stream",side_effect=AssertionError("upload reached")):
            self.assertFalse(client.install_web_uboot(ready_probe(),dry_run=True).success)



class Issue27Factory6B3Tests(OfflineTest):
    """Offline regression tests for stock V1.0.0.6B3.8000 (Issue #27) factory layout."""

    @staticmethod
    def _make_factory_6b3_fixture():
        eb = engine.EB_SIZE
        prefix = b"\xaa" * engine.LEN_PREFIX
        # Deterministic payload whose CRC32 does not matter here except consistency
        hdr = bytearray(b"\xff" * eb)
        hdr[0x10:0x20] = b"V1.0.0.6B3.8000\x00"
        hdr[0x6c:0x78] = engine.BOARD_MAGIC
        hdr[0xa8:0xbc] = b"20250527230034".ljust(20, b"\x00")
        for off, val in (
            (0x30, 0x03be0000), (0x34, 0x0055b710), (0x38, 0x00180334),
            (0x3c, 0x775c94f3), (0x40, 0x03500000), (0x44, 0x006e0314),
            (0x48, 0xa5e9239a), (0x98, 0xc605f32e), (0x1f4, 4),
        ):
            struct.pack_into("<I", hdr, off, val)
        struct.pack_into("<I", hdr, 0xa4, zlib.crc32(hdr[:0xa4]) & 0xffffffff)
        struct.pack_into("<I", hdr, 0x1fc, zlib.crc32(hdr[:0x1fc]) & 0xffffffff)

        khead = engine.KERNEL_MAGIC + b"\x00" * (eb - 16)
        vs = (
            "curverBootStartPhyAddr: 0x00800000\n"
            "currentverphyaddr: 0x00980000\n"
            "curverheaderaddr: 0x043e0000\n"
            "curverSerialNumber: 0x00000004\n"
            "backverphyaddr: 0x05980000\n"
            "backverheaderaddr: 0x093e0000\n"
            "backverSerialNumber: 0x00000004\n"
        )
        mem_df = (
            "---df---\n---mount---\n"
            "tmpfs on /var type tmpfs (rw,relatime,size=87040k)\n"
            "tmpfs on /tmp type tmpfs (rw,relatime,size=20480k)\n"
            "tmpfs on /DPITMP type tmpfs (rw,relatime,size=61440k)\n"
            "tmpfs on /tmp type tmpfs (rw,relatime,size=225280k)\n"
        )
        mtd_parts = [
            {"dev": "/dev/mtd0", "size": 0x10000000, "erasesize": eb, "name": "whole flash"},
            {"dev": "/dev/mtd1", "size": 0x00100000, "erasesize": eb, "name": "bootloader"},
            {"dev": "/dev/mtd6", "size": 0x05000000, "erasesize": eb, "name": "kernel1"},
            {"dev": "/dev/mtd7", "size": 0x05000000, "erasesize": eb, "name": "kernel2"},
            {"dev": "/dev/mtd8", "size": 0x03500000, "erasesize": eb, "name": "rootfs1"},
            {"dev": "/dev/mtd9", "size": 0x05000000, "erasesize": eb, "name": "rootfs2"},
        ]
        # Craft prefix bytes so crc32 == 0xc605f32e
        # Using real 6B3 web/stock prefix if available, otherwise solve crc suffix
        p6 = flasher.get_embedded_web_uboot_path("6B3").read_bytes()
        profile = {
            "system": {
                "soft_version": "V1.0.0.6B3.8000",
                "hard_version": "V1.0.0",
                "uname": "Linux SR7410 5.4.196 #2 SMP Tue May 27 22:29:06 CST 2025 aarch64 GNU/Linux",
            },
            "mtd_partitions": mtd_parts,
            "raw_texts": {"versionstates": vs, "mem_and_df": mem_df, "cmdline": "mem=1024M"},
        }
        entries = {
            "prefix": p6,
            "hdr_a": bytes(hdr),
            "hdr_b": bytes(hdr),
            "khead": khead,
            "dtb": b"\xd0\x0d\xfe\xed" + b"\x00" * 36,
            "bootloader": b"\x00" * 0x100000,
        }
        native = dict(
            profile_id="6B3", off_header="0x03be0000", active_slot="A",
            mtd7_geometry_ok=True, b_prefix_ok=True, b_prefix_crc32="c605f32e",
            a_header_valid=True, mtd7_bad_blocks=0,
            tmp_free_mib=219, var_free_mib=84, best_work_dir="/tmp", best_work_free_mib=219,
        )
        return profile, entries, native

    def _fake_ssh(self, profile, entries, native):
        ssh = FakeSSH(profile, entries, native)
        def _dl(dev_path, local_out, bs=0x20000, count=None, skip=0):
            if dev_path == "/sys/firmware/fdt":
                data = ssh.entries["dtb"]
            elif dev_path == "/dev/mtd1":
                data = ssh.entries["bootloader"]
            elif count == 12 and skip == 0:
                data = ssh.entries["prefix"]
            elif count == 1 and skip == 479:
                data = ssh.entries["hdr_a" if dev_path == "/dev/mtd6" else "hdr_b"]
            elif count == 1 and skip == 12:
                data = ssh.entries["khead"]
            else:
                raise AssertionError(f"Unexpected read {(dev_path, bs, count, skip)}")
            p = Path(local_out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            return len(data), hashlib.sha256(data).hexdigest(), zlib.crc32(data) & 0xffffffff
        ssh.download_dd_stream = _dl
        return ssh

    def test_factory_6b3_collect_probe_and_select_upload_pass(self):
        profile, entries, native = self._make_factory_6b3_fixture()
        ssh = self._fake_ssh(profile, entries, native)
        with tempfile.TemporaryDirectory() as td:
            res = collector.collect_stock_profile(ssh, Path(td))
            self.assertTrue(res.success, res.error)
            self.assertEqual(res.profile["recognized_profile_id"], "6B3")
            self.assertTrue(res.profile["stock_layout_verified"])
            self.assertEqual(res.profile["system"]["tmp_total_mib"], 220)
            self.assertIsNone(res.profile["system"]["tmp_free_mib"])
        probe = ssh.probe_device()
        self.assertEqual(probe.profile_id, "6B3")
        self.assertTrue(probe.a_header_valid)
        self.assertTrue(probe.can_flash_b, probe.block_reason)
        self.assertEqual(ssh.select_upload_root(probe, 60 * 1024**2), "/tmp")

    def test_mixed_6b3_header_geometry_still_rejected(self):
        profile, entries, native = self._make_factory_6b3_fixture()
        bad = bytearray(entries["hdr_a"])
        # Kernel > 0x520000 paired with OpenWrt rootfs_offset 0x6a0314 must fail closed
        struct.pack_into("<I", bad, 0x44, 0x6a0314)
        struct.pack_into("<I", bad, 0x40, 0x3540000)
        struct.pack_into("<I", bad, 0xa4, zlib.crc32(bad[:0xa4]) & 0xffffffff)
        struct.pack_into("<I", bad, 0x1fc, zlib.crc32(bad[:0x1fc]) & 0xffffffff)
        entries["hdr_a"] = bytes(bad)
        ssh = self._fake_ssh(profile, entries, native)
        probe = ssh.probe_device()
        self.assertFalse(probe.a_header_valid)
        self.assertFalse(probe.can_flash_b)


class RealZipTests(OfflineTest):
    @classmethod
    def setUpClass(cls):
        if not ZIP_PATH:
            raise unittest.SkipTest("Set SR7410_STOCK_ZIP or --stock-zip for real sample tests")
        p = Path(ZIP_PATH)
        cls.zip_bytes = p.read_bytes()
        with zipfile.ZipFile(p) as z:
            cls.entries = {n:z.read(n) for n in z.namelist()}
        cls.profile = json.loads(cls.entries["profile.json"])

    def fake(self, native=None):
        return FakeSSH(json.loads(json.dumps(self.profile)), dict(self.entries), native)

    def test_zip_digest_and_raw_evidence(self):
        self.assertEqual(hashlib.sha256(self.zip_bytes).hexdigest(), ZIP_SHA256)
        data = self.entries["prefixes/slotA_prefix_0x180000_955e3c9c.bin"]
        self.assertEqual(zlib.crc32(data) & 0xffffffff, 0x955e3c9c)
        self.assertEqual(hashlib.sha256(data).hexdigest(), collector.STOCK_8B4_PREFIX_SHA256)
        for slot, base in (("A",0x800000), ("B",0x5800000)):
            h = collector.analyze_header_bytes(self.entries[f"headers/slot{slot}_header_off_0x04020000.bin"],
                                               slot, "/dev/mtd6" if slot == "A" else "/dev/mtd7", 0x4020000, base)
            self.assertTrue(collector.header_matches_layout(h, LAYOUT))
            self.assertEqual(h.phy_addr, LAYOUT.a_hdr_phy if slot == "A" else LAYOUT.b_hdr_phy)
            self.assertEqual(h.kernel_offset, 0x180334)
            self.assertEqual(h.kernel_len, 0x5568e0)

    def test_real_versionstates_and_mount_evidence(self):
        vs = collector.parse_versionstates(self.profile["raw_texts"]["versionstates"])
        self.assertEqual(collector.resolve_header_offsets(vs), (0x4020000,0x4020000,"A"))
        sizes = collector.tmpfs_mount_sizes(self.profile["raw_texts"]["mem_and_df"])
        self.assertEqual(sizes["/tmp"], 20*1024**2)
        self.assertEqual(sizes["/var"], 85*1024**2)
        self.assertEqual(sizes["/DPITMP"], 60*1024**2)

    def test_full_collection_zip_zero_nand_commands(self):
        fake = self.fake()
        with tempfile.TemporaryDirectory() as td:
            result = collector.collect_stock_profile(fake, Path(td))
            self.assertTrue(result.success, result.error)
            self.assertEqual(result.profile["recognized_profile_id"], "8B4")
            self.assertEqual(result.profile["system"]["tmp_total_mib"], 20)
            self.assertIsNone(result.profile["system"]["tmp_free_mib"])
            self.assertFalse(result.profile["compatibility_vs_6b3"]["tmp_ge_80mib"])
            self.assertIn("未知", result.report_md)
            with zipfile.ZipFile(result.zip_path) as z:
                self.assertEqual(z.read("headers/slotB_header_off_0x04020000.bin"), self.entries["headers/slotB_header_off_0x04020000.bin"])
                self.assertIn("REPORT.md", z.namelist())
        self.assertFalse(fake.uploads)
        self.assertTrue(all(dev in ("/dev/mtd6","/dev/mtd7","/dev/mtd1","/sys/firmware/fdt") for dev, *_ in fake.reads))
        self.assertTrue(all("flash_erase /" not in cmd and "reboot" not in cmd for cmd in fake.commands))

    def test_collection_missing_metadata_stops_before_reading(self):
        fake = self.fake(); fake.profile["raw_texts"]["versionstates"] = ""
        with tempfile.TemporaryDirectory() as td:
            result = collector.collect_stock_profile(fake, Path(td))
            self.assertFalse(result.success)
            self.assertIn("禁止默认", result.error)
            self.assertFalse(fake.reads)

    def test_collection_short_prefix_and_bad_partition_block(self):
        for variant in ("short", "mtd"):
            fake = self.fake()
            if variant == "short":
                fake.entries["prefixes/slotA_prefix_0x180000_955e3c9c.bin"] = b"bad"
            else:
                fake.profile["mtd_partitions"][7]["size"] = 0x4000000
            with tempfile.TemporaryDirectory() as td:
                self.assertFalse(collector.collect_stock_profile(fake, Path(td)).success)

    def test_corrupt_header_not_recognized(self):
        fake = self.fake()
        name = "headers/slotA_header_off_0x04020000.bin"
        h = bytearray(fake.entries[name]);h[100] ^= 1;fake.entries[name] = bytes(h)
        with tempfile.TemporaryDirectory() as td:
            result = collector.collect_stock_profile(fake, Path(td))
            self.assertTrue(result.success, result.error)
            self.assertFalse(result.profile["stock_layout_verified"])
            self.assertEqual(result.profile["recognized_profile_id"], "")

    def test_old_native_identifies_8b4_but_blocks_write(self):
        fake = self.fake(native_data(profile=""))
        result = fake.probe_device()
        self.assertEqual(result.profile_id, "8B4")
        self.assertEqual(result.off_header, 0x4020000)
        self.assertTrue(result.a_header_valid)
        self.assertEqual(result.b_prefix_sha256, collector.STOCK_8B4_PREFIX_SHA256)
        self.assertFalse(result.can_flash_b)
        self.assertIn("native/assets", result.block_reason)

    def test_new_native_and_engine_agree(self):
        fake = self.fake()
        with mock.patch.dict(flasher.STOCK_PROFILES, {"8B4": LAYOUT}):
            result = fake.probe_device()
        self.assertEqual(result.profile_id, "8B4")
        self.assertTrue(result.can_flash_b, result.block_reason)
        self.assertEqual(result.tmp_free_mib, 19)
        self.assertEqual(result.best_work_dir, "/var")

    def test_running_b_slot_blocked(self):
        fake = self.fake(native_data(slot="B"))
        text = fake.profile["raw_texts"]["versionstates"]
        text = text.replace("curverBootStartPhyAddr: 0x00800000", "curverBootStartPhyAddr: 0x05800000")
        text = text.replace("currentverphyaddr: 0x00980000", "currentverphyaddr: 0x05980000")
        text = text.replace("curverheaderaddr: 0x04820000", "curverheaderaddr: 0x09820000")
        text = text.replace("backverheaderaddr: 0x09820000", "backverheaderaddr: 0x04820000")
        text = text.replace("backverphyaddr: 0x05980000", "backverphyaddr: 0x00980000")
        fake.profile["raw_texts"]["versionstates"] = text
        result = fake.probe_device()
        self.assertEqual(result.os_mode, "stock_b")
        self.assertFalse(result.can_flash_b)

    def test_bad_blocks_and_header_failure_block(self):
        for variant in ("bad", "header"):
            fake = self.fake()
            if variant == "bad":
                fake.native["mtd7_bad_blocks"] = 1
            else:
                n = "headers/slotA_header_off_0x04020000.bin"
                h = bytearray(fake.entries[n]);h[100] ^= 1;fake.entries[n] = bytes(h)
            with mock.patch.dict(flasher.STOCK_PROFILES, {"8B4": LAYOUT}):
                result = fake.probe_device()
            self.assertFalse(result.can_flash_b)

    def test_upload_capacity_20m_tmp_selects_var_without_remount(self):
        fake = self.fake()
        self.assertEqual(fake.select_upload_root(ready_probe(), 63*1024**2), "/var")
        self.assertFalse(fake.uploads)
        self.assertTrue(all("mount -" not in cmd and "flash " not in cmd for cmd in fake.commands))

    def test_capacity_boundary_insufficient_unknown_and_changed_gate(self):
        fake = self.fake(native_data(tmp=0,var=20,best_free=20))
        self.assertEqual(fake.select_upload_root(ready_probe(), 16*1024**2), "/var")
        with self.assertRaises(RuntimeError):
            fake.select_upload_root(ready_probe(),16*1024**2+1)
        for native in (native_data(tmp=-1,var=-1,best_free=-1), native_data(profile=""),
                       native_data(best="/usercfg", tmp=0,var=0,best_free=500)):
            with self.assertRaises(RuntimeError):
                self.fake(native).select_upload_root(ready_probe(), 1)
        self.assertFalse(fake.uploads)

    def test_capacity_requires_real_writable_ram_mount(self):
        fake=self.fake();fake.profile["raw_texts"]["mem_and_df"]="/dev/mtdblock4 on /var type jffs2 (rw)"
        with self.assertRaisesRegex(RuntimeError,"RAM tmpfs"):
            fake.select_upload_root(ready_probe(),1)
        fake=self.fake();fake.profile["raw_texts"]["mem_and_df"]="tmpfs on /var type tmpfs (ro,size=87040k)"
        with self.assertRaisesRegex(RuntimeError,"RAM tmpfs"):
            fake.select_upload_root(ready_probe(),1)

    def test_native_prefix_or_header_changed_after_probe_blocks_upload(self):
        for key,value in (("a_header_valid",False),("b_prefix_crc32","a8c44231"),("mtd7_bad_blocks",False)):
            fake=self.fake();fake.native[key]=value
            with self.assertRaisesRegex(RuntimeError,"门禁发生变化"):
                fake.select_upload_root(ready_probe(),1)
            self.assertFalse(fake.uploads)

    def test_web_resource_exact_bytes_and_corrupt_detection(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(flasher, "__file__", str(Path(td)/"ssh_flasher.py")):
            assets = Path(td)/"assets";assets.mkdir()
            p = assets/"UBOOT-B-PREFIX-WEB-8B4.bin"
            p.write_bytes(self.entries["prefixes/slotA_prefix_0x180000_955e3c9c.bin"])
            self.assertTrue(flasher.get_embedded_web_uboot_path("8B4").samefile(p))
            p.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                flasher.get_embedded_web_uboot_path("8B4")

    def test_real_embedded_web_8b4_asset_valid(self):
        p = flasher.get_embedded_web_uboot_path("8B4")
        data = p.read_bytes()
        self.assertEqual(len(data), 0x180000)
        self.assertEqual(zlib.crc32(data) & 0xffffffff, 0x955e3c9c)
        self.assertNotEqual(hashlib.sha256(data).hexdigest(), collector.STOCK_8B4_PREFIX_SHA256)
        win = data[0xe0000:0x100000]
        self.assertIn(b"sr7410_boot", win)
        self.assertIn(b"SR7410 U-Boot Web Recovery", win)
        self.assertIn(b"V1.0.0.8B4.8000", win)
        self.assertTrue(gui.web_uboot_ready(ready_probe()))
        self.assertTrue(gui.web_uboot_ready(ready_probe(), dry_run=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stock-zip", default=ZIP_PATH)
    args, remaining = parser.parse_known_args()
    ZIP_PATH = args.stock_zip
    if not ZIP_PATH or not Path(ZIP_PATH).is_file():
        parser.error("--stock-zip must name the real 8B4 collection ZIP")
    unittest.main(argv=[sys.argv[0], *remaining], verbosity=2)
