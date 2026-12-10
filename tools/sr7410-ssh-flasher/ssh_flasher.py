"""
SSH Connection Manager, SFTP-free Binary Transfer Engine & SR7410 Flash Orchestrator.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shlex
import socket
import sys
import tempfile
import time
import zlib
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import paramiko

from firmware_engine import (
    EB_SIZE,
    EXPECTED_PREFIX_CRC32,
    KNOWN_PREFIX_SHA256,
    LEN_PREFIX,
    OFF_HEADER,
    STOCK_PROFILES,
    FirmwareBundle,
    ValidationReport,
    materialize_bundle_parts,
    validate_bundle,
)

REMOTE_WORK_DIR = "/tmp/sr7410_flash"
REMOTE_BIN_PATH = f"{REMOTE_WORK_DIR}/sr7410_flash_b"

LogCb = Callable[[str, str], None]  # (level: INFO|PASS|WARN|ERROR|CMD, message)
ProgressCb = Callable[[str, float, str], None]  # (stage_key, fraction 0..1, detail)


@dataclasses.dataclass
class DeviceProbeResult:
    connected: bool = False
    os_mode: str = "unknown"  # "stock_a" | "stock_b" | "immortalwrt_b" | "unknown"
    os_summary: str = ""
    uname: str = ""
    arch: str = ""
    uid: int = -1
    proc_mtd: str = ""
    tmp_free_mib: int = 0
    best_work_dir: str = "/tmp"
    best_work_free_mib: int = 0
    soft_version: str = ""
    hard_version: str = ""
    profile_id: str = ""          # "6B3" | "7B4" | ""
    profile_label: str = ""
    off_header: int = OFF_HEADER
    active_slot: str = "unknown"
    cur_phy: str = ""
    cur_hdr: str = ""
    mtd7_geometry_ok: bool = False
    b_prefix_crc32: str = ""
    b_prefix_sha256: str = ""
    b_prefix_ok: bool = False
    mtd7_bad_blocks: int = -1
    first_bad_off: str = ""
    a_header_valid: bool = False
    a_serial: int = 0
    b_header_valid: bool = False
    b_serial: int = 0
    immortal_switch_ready: bool = False
    immortal_switch_msg: str = ""
    immortal_wifi_summary: str = ""
    can_flash_b: bool = False
    block_reason: str = ""
    raw_versionstates: str = ""


@dataclasses.dataclass
class FlashOptions:
    mode: str = "full"  # "full" | "rootfs_only" | "header_only"
    backup_before_flash: bool = True
    erase_overlay: bool = True
    dry_run: bool = False
    backup_root_dir: Optional[Path] = None


@dataclasses.dataclass
class FlashResult:
    success: bool
    dry_run: bool
    message: str
    backup_dir: Optional[Path] = None
    elapsed_sec: float = 0.0
    lines: list[str] = dataclasses.field(default_factory=list)


def get_embedded_flasher_path() -> Path:
    """Resolve bundled static ARM64 sr7410_flash_b binary (supports PyInstaller _MEIPASS)."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "assets" / "sr7410_flash_b")
    here = Path(__file__).resolve().parent
    candidates.append(here / "assets" / "sr7410_flash_b")
    candidates.append(Path.cwd() / "assets" / "sr7410_flash_b")
    for p in candidates:
        if p.is_file():
            return p
    raise FileNotFoundError("未找到内置 ARM64 静态刷写程序 assets/sr7410_flash_b")


def get_embedded_web_uboot_path(profile_id: str) -> Path:
    """Resolve bundled 1.5 MiB Web Recovery U-Boot prefix for 6B3 or 7B4."""
    fname = f"UBOOT-B-PREFIX-WEB-{profile_id.upper()}.bin"
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "assets" / fname)
    here = Path(__file__).resolve().parent
    candidates.append(here / "assets" / fname)
    candidates.append(Path.cwd() / "assets" / fname)
    for p in candidates:
        if p.is_file():
            return p
    raise FileNotFoundError(f"未找到内置 {profile_id} 不死 Web U-Boot 镜像: assets/{fname}")


class SR7410SSHClient:
    def __init__(self, log_cb: Optional[LogCb] = None):
        self.client: Optional[paramiko.SSHClient] = None
        self.host: str = ""
        self.port: int = 22
        self.username: str = "root"
        self._log_cb = log_cb
        self._last_connect_args: Optional[tuple] = None

    def log(self, level: str, msg: str) -> None:
        if self._log_cb:
            self._log_cb(level, msg)

    @property
    def is_connected(self) -> bool:
        if not self.client:
            return False
        tr = self.client.get_transport()
        return tr is not None and tr.is_active()

    def connect(
        self,
        host: str,
        port: int = 22,
        username: str = "root",
        password: Optional[str] = None,
        key_filename: Optional[str] = None,
        timeout: float = 12.0,
    ) -> None:
        self.disconnect()
        self.host = host.strip()
        self.port = int(port)
        self.username = username.strip()

        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs: dict = {
            "hostname": self.host,
            "port": self.port,
            "username": self.username,
            "timeout": timeout,
            "banner_timeout": timeout,
            "auth_timeout": timeout,
            "look_for_keys": False,
            "allow_agent": False,
        }
        if key_filename:
            kwargs["key_filename"] = key_filename
            if password:
                kwargs["passphrase"] = password
        else:
            kwargs["password"] = password or ""

        self.log("CMD", f"SSH 连接 {self.username}@{self.host}:{self.port} ...")
        try:
            c.connect(**kwargs)
        except paramiko.AuthenticationException:
            if key_filename:
                kwargs["disabled_algorithms"] = {"pubkeys": []}
                c.connect(**kwargs)
            else:
                raise
        tr = c.get_transport()
        if tr:
            tr.set_keepalive(10)
        self.client = c
        self._last_connect_args = (self.host, self.port, self.username, password, key_filename, timeout)
        self.log("PASS", f"SSH 连接成功 ({self.username}@{self.host}:{self.port})")

    def _reconnect_if_needed(self) -> bool:
        if self.is_connected:
            return True
        if not self._last_connect_args:
            return False
        host, port, username, password, key_filename, timeout = self._last_connect_args
        self.log("WARN", f"SSH 连接已断开，正在尝试自动重连 {username}@{host}:{port} ...")
        try:
            self.connect(host, port, username, password=password, key_filename=key_filename, timeout=timeout)
            return True
        except Exception as e:
            self.log("ERROR", f"自动重连失败: {type(e).__name__}: {e}")
            return False

    def disconnect(self) -> None:
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None
            self.log("INFO", "SSH 连接已断开")

    def exec_cmd(self, cmd: str, timeout: float = 30.0) -> tuple[int, str, str]:
        if not self.is_connected or not self.client:
            raise RuntimeError("SSH 未连接")
        _, stdout, stderr = self.client.exec_command(cmd, timeout=timeout)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        rc = stdout.channel.recv_exit_status()
        return rc, out, err

    def upload_file_stream(
        self,
        local_path: Path,
        remote_path: str,
        progress_cb: Optional[Callable[[int, int, float], None]] = None,
        max_retries: int = 3,
    ) -> str:
        """
        Stream a local binary file directly to router over SSH exec stdin ('cat > remote').
        Uses 16KiB chunks for Dropbear compatibility, drains remote stderr on failure,
        and automatically reconnects/retries on transient SSH channel EOF/reset.
        """
        if not self.is_connected or not self.client:
            raise RuntimeError("SSH 未连接")
        total = local_path.stat().st_size
        remote_dir = os.path.dirname(remote_path).replace("\\", "/")

        last_err: Optional[Exception] = None
        for attempt in range(1, max_retries + 1):
            if attempt > 1:
                self.log("WARN", f"正在重试上传 {os.path.basename(remote_path)} (第 {attempt}/{max_retries} 次)...")
                time.sleep(1.5)
                if not self._reconnect_if_needed():
                    raise RuntimeError(f"SSH 自动重连失败 (上次错误: {last_err})")

            rc, _, err = self.exec_cmd(f"mkdir -p {shlex.quote(remote_dir)}", timeout=15)
            if rc != 0:
                raise RuntimeError(f"创建远端目录失败: {err.strip()}")

            tr = self.client.get_transport() if self.client else None
            if not tr or not tr.is_active():
                last_err = RuntimeError("SSH 传输层未激活")
                continue

            chan = tr.open_session(timeout=20)
            chan.settimeout(45.0)
            chan.exec_command(f"cat > {shlex.quote(remote_path)}")

            h_sha = hashlib.sha256()
            h_md5 = hashlib.md5()
            sent = 0
            t0 = time.monotonic()
            last_report = t0
            err_bytes = b""

            try:
                with local_path.open("rb") as f:
                    while True:
                        chunk = f.read(16384)
                        if not chunk:
                            break
                        h_sha.update(chunk)
                        h_md5.update(chunk)
                        chan.sendall(chunk)
                        sent += len(chunk)
                        while chan.recv_stderr_ready():
                            err_bytes += chan.recv_stderr(4096)
                        now = time.monotonic()
                        if progress_cb and (now - last_report >= 0.12 or sent == total):
                            elapsed = max(now - t0, 0.001)
                            speed_mb = (sent / (1024 * 1024)) / elapsed
                            progress_cb(sent, total, speed_mb)
                            last_report = now

                chan.shutdown_write()
                wait_deadline = time.monotonic() + 30.0
                while not chan.exit_status_ready() and time.monotonic() < wait_deadline:
                    if chan.recv_stderr_ready():
                        err_bytes += chan.recv_stderr(4096)
                    time.sleep(0.02)
                while chan.recv_stderr_ready():
                    err_bytes += chan.recv_stderr(4096)
                rc = chan.recv_exit_status() if chan.exit_status_ready() else -1
                chan.close()
                if rc != 0:
                    err_txt = err_bytes.decode("utf-8", errors="replace").strip()
                    raise RuntimeError(
                        f"远端写入失败 ({remote_path}, rc={rc}, 已传 {sent}/{total} B): {err_txt or '无 stderr 输出'}"
                    )
            except Exception as e:
                try:
                    while chan.recv_stderr_ready():
                        err_bytes += chan.recv_stderr(4096)
                except Exception:
                    pass
                try:
                    chan.close()
                except Exception:
                    pass
                err_txt = err_bytes.decode("utf-8", errors="replace").strip()
                detail = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
                if err_txt:
                    detail += f" | 远端 stderr: {err_txt}"
                last_err = RuntimeError(
                    f"上传 {os.path.basename(remote_path)} 中断 (已传 {sent / (1024*1024):.2f}/{total / (1024*1024):.2f} MiB): {detail}"
                )
                # Do not retry if remote disk is full or read-only
                if any(k in err_txt.lower() for k in ("no space", "read-only", "permission denied")):
                    raise last_err
                if attempt < max_retries:
                    self.log("WARN", f"{last_err}，即将自动重试...")
                    continue
                raise last_err

            local_sha = h_sha.hexdigest()
            local_md5 = h_md5.hexdigest()

            rc, out, _ = self.exec_cmd(
                "PATH=/sbin:/usr/sbin:/bin:/usr/bin:$PATH; "
                f"if command -v sha256sum >/dev/null 2>&1; then echo SHA256 $(sha256sum {shlex.quote(remote_path)} | awk '{{print $1}}'); "
                f"elif command -v md5sum >/dev/null 2>&1; then echo MD5 $(md5sum {shlex.quote(remote_path)} | awk '{{print $1}}'); "
                f"else echo SIZE $(wc -c < {shlex.quote(remote_path)}); fi",
                timeout=60,
            )
            line = out.strip()
            if line.startswith("SHA256 "):
                remote_hash = line.split()[1].strip()
                if remote_hash.lower() != local_sha.lower():
                    last_err = RuntimeError(f"远端 SHA256 校验失败: local={local_sha[:16]} remote={remote_hash[:16]}")
                    if attempt < max_retries:
                        self.log("WARN", f"{last_err}，即将自动重试...")
                        continue
                    raise last_err
            elif line.startswith("MD5 "):
                remote_hash = line.split()[1].strip()
                if remote_hash.lower() != local_md5.lower():
                    last_err = RuntimeError(f"远端 MD5 校验失败: local={local_md5} remote={remote_hash}")
                    if attempt < max_retries:
                        self.log("WARN", f"{last_err}，即将自动重试...")
                        continue
                    raise last_err
            elif line.startswith("SIZE "):
                rsz = int(line.split()[1].strip())
                if rsz != total:
                    last_err = RuntimeError(f"远端文件大小不一致: local={total} remote={rsz}")
                    if attempt < max_retries:
                        self.log("WARN", f"{last_err}，即将自动重试...")
                        continue
                    raise last_err
            else:
                last_err = RuntimeError(f"远端文件校验命令异常: {line}")
                if attempt < max_retries:
                    self.log("WARN", f"{last_err}，即将自动重试...")
                    continue
                raise last_err

            return local_sha

        raise last_err or RuntimeError("上传文件失败")

    def ensure_remote_flasher(self) -> str:
        """Ensure the bundled 49KiB static ARM64 sr7410_flash_b binary is present & executable on router."""
        rc, _, _ = self.exec_cmd(f"[ -x {shlex.quote(REMOTE_BIN_PATH)} ]", timeout=10)
        if rc == 0:
            return REMOTE_BIN_PATH
        flasher_bin = get_embedded_flasher_path()
        self.upload_file_stream(flasher_bin, REMOTE_BIN_PATH)
        self.exec_cmd(f"chmod +x {shlex.quote(REMOTE_BIN_PATH)}", timeout=10)
        return REMOTE_BIN_PATH

    def _stream_cmd_to_file(self, cmd: str, local_out: Path) -> tuple[int, int, str, int, str]:
        """Run a remote command whose stdout is raw binary and stream directly to local_out."""
        if not self.is_connected or not self.client:
            raise RuntimeError("SSH 未连接")
        tr = self.client.get_transport()
        assert tr is not None
        chan = tr.open_session(timeout=30)
        chan.exec_command(cmd)

        local_out.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        crc = 0
        total = 0
        err_chunks: list[bytes] = []
        with local_out.open("wb") as f:
            while True:
                data = chan.recv(65536)
                if not data:
                    break
                f.write(data)
                h.update(data)
                crc = zlib.crc32(data, crc)
                total += len(data)
                while chan.recv_stderr_ready():
                    err_chunks.append(chan.recv_stderr(4096))
        while chan.recv_stderr_ready():
            err_chunks.append(chan.recv_stderr(4096))
        rc = chan.recv_exit_status()
        chan.close()
        err_txt = b"".join(err_chunks).decode("utf-8", errors="replace").strip()
        return rc, total, h.hexdigest(), crc & 0xFFFFFFFF, err_txt

    def download_dd_stream(
        self,
        dev_path: str,
        local_out: Path,
        bs: int = EB_SIZE,
        count: Optional[int] = None,
        skip: int = 0,
    ) -> tuple[int, str, int]:
        """
        Stream a read-only MTD partition/slice directly to local PC.
        Tries system `dd` / `busybox dd` first; if unavailable (e.g. rc=127 on stripped
        stock firmware like V1.0.0.7B4.8000), automatically falls back to our bundled
        static ARM64 `sr7410_flash_b dump` (direct read-only syscalls, zero BusyBox deps).
        """
        if not self.is_connected or not self.client:
            raise RuntimeError("SSH 未连接")

        dd_args = f"if={shlex.quote(dev_path)} bs={bs}"
        if skip > 0:
            dd_args += f" skip={skip}"
        if count is not None:
            dd_args += f" count={count}"

        # Try dd (with full standard PATH) or busybox dd first
        cmd_dd = (
            "PATH=/sbin:/usr/sbin:/bin:/usr/bin:$PATH; "
            f"if command -v dd >/dev/null 2>&1; then dd {dd_args} 2>/dev/null; "
            f"elif command -v busybox >/dev/null 2>&1; then busybox dd {dd_args} 2>/dev/null; "
            "else exit 127; fi"
        )
        rc, total, sha, crc, err_txt = self._stream_cmd_to_file(cmd_dd, local_out)
        if rc == 0 and total > 0:
            return total, sha, crc

        # Fallback: bundled static ARM64 sr7410_flash_b dump (zero dependency on router dd)
        offset_bytes = int(skip) * int(bs)
        length_bytes = (int(count) * int(bs)) if count is not None else 0
        self.log(
            "WARN",
            f"路由器缺少 dd 或读取异常 (rc={rc}, bytes={total})，自动切换内置静态 ARM64 读取器流式提取 {dev_path}...",
        )
        rbin = self.ensure_remote_flasher()
        cmd_dump = f"{shlex.quote(rbin)} dump {shlex.quote(dev_path)} {offset_bytes} {length_bytes}"
        rc2, total2, sha2, crc2, err2 = self._stream_cmd_to_file(cmd_dump, local_out)
        if rc2 != 0 or total2 == 0:
            detail = err2 or err_txt
            raise RuntimeError(
                f"读取 {dev_path} 失败 (dd rc={rc}, dump rc={rc2}, bytes={total2}"
                + (f", err={detail}" if detail else "")
                + ")"
            )
        return total2, sha2, crc2

    def probe_device(self) -> DeviceProbeResult:
        res = DeviceProbeResult(connected=self.is_connected)
        if not self.is_connected:
            res.block_reason = "SSH 未连接"
            return res

        self.log("INFO", "开始路由器环境与分区安全体检...")
        rc, out, _ = self.exec_cmd(
            "echo '===UID==='; id -u; "
            "echo '===ARCH==='; uname -m; "
            "echo '===UNAME==='; uname -a; "
            "echo '===MTD==='; cat /proc/mtd 2>/dev/null; "
            "echo '===OPENWRT==='; cat /etc/openwrt_release 2>/dev/null; "
            "echo '===SOFTVER==='; cat /proc/zte/verinfo/softVersion 2>/dev/null; "
            "echo '===HARDVER==='; cat /proc/zte/verinfo/hardVersion 2>/dev/null; "
            "echo '===VERSTATES==='; cat /proc/zte/verinfo/versionstates 2>/dev/null; "
            "echo '===DFTMP==='; df -k /tmp 2>/dev/null | tail -n 1",
            timeout=20,
        )

        sections: dict[str, str] = {}
        cur_sec = ""
        for line in out.splitlines():
            m = re.match(r"^===([A-Z0-9_]+)===$", line.strip())
            if m:
                cur_sec = m.group(1)
                sections[cur_sec] = ""
            elif cur_sec:
                sections[cur_sec] += line + "\n"

        try:
            res.uid = int(sections.get("UID", "-1").strip().splitlines()[0])
        except Exception:
            res.uid = -1
        res.arch = sections.get("ARCH", "").strip()
        res.uname = sections.get("UNAME", "").strip()
        res.proc_mtd = sections.get("MTD", "").strip()
        res.soft_version = sections.get("SOFTVER", "").strip()
        res.hard_version = sections.get("HARDVER", "").strip()
        res.raw_versionstates = sections.get("VERSTATES", "").strip()

        df_line = sections.get("DFTMP", "").strip()
        df_parts = df_line.split()
        if len(df_parts) >= 4 and df_parts[3].isdigit():
            res.tmp_free_mib = int(df_parts[3]) // 1024

        openwrt_rel = sections.get("OPENWRT", "")

        # Detect ImmortalWrt B-slot
        if "ImmortalWrt" in openwrt_rel or '"b_header"' in res.proc_mtd:
            res.os_mode = "immortalwrt_b"
            res.active_slot = "B"
            m_desc = re.search(r"DISTRIB_DESCRIPTION='([^']+)'", openwrt_rel)
            desc = m_desc.group(1) if m_desc else "ImmortalWrt (SR7410 B 槽)"
            kver = res.uname.split()[2] if len(res.uname.split()) >= 3 else ""
            res.os_summary = f"{desc} | {kver}".strip(" |")
            _, sw_out, sw_err = self.exec_cmd("/usr/sbin/sr7410-switch-stock --check 2>&1", timeout=10)
            res.immortal_switch_msg = (sw_out + sw_err).strip()
            res.immortal_switch_ready = "OK:" in res.immortal_switch_msg
            _, wifi_out, _ = self.exec_cmd("iwinfo 2>/dev/null | grep -E 'ESSID|Channel|Bit Rate' | head -n 6", timeout=10)
            res.immortal_wifi_summary = wifi_out.strip()
            res.can_flash_b = False
            res.block_reason = (
                "当前运行在 ImmortalWrt B 槽，内核已将 mtd5 (kernel2) 设为只读保护，严禁原地覆盖。"
                "请先点击左侧「切回原厂 A 槽」，进入原厂系统后再连接 SSH 刷入新版 B 槽固件。"
            )
            self.log("WARN", f"检测到 {res.os_summary}（运行在 B 槽，不可原地刷写 B 槽）")
            return res

        has_stock_mtd = (
            'mtd6: 05000000 00020000 "kernel1"' in res.proc_mtd
            and 'mtd7: 05000000 00020000 "kernel2"' in res.proc_mtd
        )
        if res.uid != 0:
            res.os_mode = "unknown"
            res.os_summary = f"非 Root 用户 (uid={res.uid})"
            res.block_reason = f"当前 SSH 用户非 root (uid={res.uid})，无法访问 /dev/mtd7"
            self.log("ERROR", res.block_reason)
            return res

        if "aarch64" not in res.arch:
            res.os_mode = "unknown"
            res.os_summary = f"非 ARM64 架构 ({res.arch})"
            res.block_reason = f"目标设备架构为 {res.arch}，不是 ZTE SR7410 (aarch64)"
            self.log("ERROR", res.block_reason)
            return res

        if not has_stock_mtd:
            res.os_mode = "unknown"
            res.os_summary = "未识别的 MTD 分区布局"
            res.block_reason = "设备 /proc/mtd 不符合 SR7410 原厂 V1.0.0.6B3.8000 (mtd6=kernel1, mtd7=kernel2 80MiB) 布局！"
            self.log("ERROR", res.block_reason)
            return res

        try:
            flasher_bin = get_embedded_flasher_path()
            self.log("INFO", "部署内置 ARM64 静态刷写探针到 /tmp/sr7410_flash/sr7410_flash_b ...")
            self.upload_file_stream(flasher_bin, REMOTE_BIN_PATH)
            self.exec_cmd(f"chmod +x {shlex.quote(REMOTE_BIN_PATH)}", timeout=10)
            rc, pout, perr = self.exec_cmd(f"{shlex.quote(REMOTE_BIN_PATH)} probe", timeout=30)
            if rc != 0:
                raise RuntimeError(f"探针执行失败 (rc={rc}): {perr.strip()}")
            pdata = json.loads(pout.strip().splitlines()[-1])
        except Exception as e:
            res.os_mode = "unknown"
            res.os_summary = "原厂探针运行异常"
            res.block_reason = f"部署/执行原生 MTD 探针失败: {e}"
            self.log("ERROR", res.block_reason)
            return res

        res.soft_version = pdata.get("soft_version", "") or res.soft_version
        res.hard_version = pdata.get("hard_version", "") or res.hard_version
        pid = pdata.get("profile_id", "")
        res.profile_id = pid if pid in STOCK_PROFILES else ""
        res.profile_label = pdata.get("profile_label", "") or (STOCK_PROFILES[res.profile_id].label if res.profile_id else "")
        try:
            oh = int(pdata.get("off_header", "0"), 0)
            if oh > 0:
                res.off_header = oh
        except Exception:
            pass
        res.active_slot = pdata.get("active_slot", "unknown")
        res.cur_phy = pdata.get("cur_phy", "")
        res.cur_hdr = pdata.get("cur_hdr", "")
        res.mtd7_geometry_ok = bool(pdata.get("mtd7_geometry_ok", False))
        res.b_prefix_crc32 = pdata.get("b_prefix_crc32", "")
        res.b_prefix_ok = bool(pdata.get("b_prefix_ok", False))
        res.mtd7_bad_blocks = int(pdata.get("mtd7_bad_blocks", -1))
        res.first_bad_off = pdata.get("first_bad_off", "")
        res.a_header_valid = bool(pdata.get("a_header_valid", False))
        res.a_serial = int(pdata.get("a_serial", 0))
        res.b_header_valid = bool(pdata.get("b_header_valid", False))
        res.b_serial = int(pdata.get("b_serial", 0))
        if "tmp_free_mib" in pdata:
            res.tmp_free_mib = int(pdata.get("tmp_free_mib", 0))
        res.best_work_dir = pdata.get("best_work_dir", "/tmp") or "/tmp"
        res.best_work_free_mib = int(pdata.get("best_work_free_mib", res.tmp_free_mib))

        _, psha_out, _ = self.exec_cmd(
            "PATH=/sbin:/usr/sbin:/bin:/usr/bin:$PATH; "
            f"{shlex.quote(REMOTE_BIN_PATH)} dump /dev/mtd7 0 1572864 2>/dev/null | sha256sum 2>/dev/null | awk '{{print $1}}'",
            timeout=20,
        )
        res.b_prefix_sha256 = psha_out.strip()

        if res.active_slot == "B" or pdata.get("active_slot_b"):
            res.os_mode = "stock_b"
            res.os_summary = f"原厂系统 {res.soft_version}（当前运行在 B 槽！）"
            res.can_flash_b = False
            res.block_reason = "当前运行在原厂 B 槽 (0x05800000)，严禁原地擦写 /dev/mtd7！请先切回 A 槽重启后再刷写。"
            self.log("WARN", res.block_reason)
            return res

        if res.active_slot != "A":
            res.os_mode = "unknown"
            res.os_summary = f"原厂系统 {res.soft_version}（无法确认当前启动槽位）"
            res.can_flash_b = False
            res.block_reason = f"无法确认当前处于 A 槽 (cur_phy={res.cur_phy}, cur_hdr={res.cur_hdr})，为安全起见禁止写入。"
            self.log("ERROR", res.block_reason)
            return res

        res.os_mode = "stock_a"
        res.os_summary = f"原厂系统 {res.soft_version or res.profile_label or 'SR7410'} · A 槽运行中"

        if not res.mtd7_geometry_ok:
            res.block_reason = "mtd7 几何参数异常 (期望 80MiB / 128KiB 擦除块)"
        elif not res.b_prefix_ok or not res.profile_id:
            res.block_reason = (
                f"B 槽 U-Boot 前缀 CRC32={res.b_prefix_crc32} 或校验头地址 ({res.cur_hdr}) "
                f"不在已适配列表 (6B3: c605f32e / 7B4: a8c44231) 中！"
            )
        elif res.mtd7_bad_blocks != 0:
            res.block_reason = f"/dev/mtd7 检测到 {res.mtd7_bad_blocks} 个坏块 (首个 {res.first_bad_off})，保守安全中止！"
        elif res.best_work_free_mib < 55:
            res.block_reason = f"可用临时内存空间不足 ({res.best_work_dir}: {res.best_work_free_mib} MiB < 55 MiB)"
        else:
            res.can_flash_b = True

        if res.can_flash_b:
            prefix_label = KNOWN_PREFIX_SHA256.get(res.b_prefix_sha256, f"CRC32={res.b_prefix_crc32}")
            self.log(
                "PASS",
                f"安全体检全部通过！{res.os_summary} | Profile: {res.profile_id} | B 前缀: {prefix_label} | "
                f"坏块: 0 | A 序号: {res.a_serial} | 暂存区: {res.best_work_dir} ({res.best_work_free_mib} MiB)",
            )
        else:
            self.log("ERROR", f"安全门禁拦截: {res.block_reason}")
        return res

    def backup_critical_partitions(
        self,
        probe: DeviceProbeResult,
        backup_root: Path,
        progress_cb: Optional[ProgressCb] = None,
    ) -> Path:
        """Read-only backup of calibration, tags, B prefix, and B header to local Windows disk."""
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_host = re.sub(r"[^0-9A-Za-z._-]", "_", self.host)
        out_dir = backup_root / f"sr7410_{safe_host}_{ts}"
        out_dir.mkdir(parents=True, exist_ok=True)

        if probe.os_mode == "immortalwrt_b":
            items = [
                ("mtd1-tags.bin", "/dev/mtd1", None, 0),
                ("mtd2-wifi.bin", "/dev/mtd2", None, 0),
                ("orig-b-prefix.bin", "/dev/mtd5", 12, 0),
                ("orig-b-header.bin", "/dev/mtd6", 1, 0),
            ]
        else:
            hdr_block = max(0, (probe.off_header or OFF_HEADER) // EB_SIZE)
            items = [
                ("mtd2-tags.bin", "/dev/mtd2", None, 0),
                ("mtd3-wifi.bin", "/dev/mtd3", None, 0),
                ("orig-b-prefix.bin", "/dev/mtd7", 12, 0),
                ("orig-b-header.bin", "/dev/mtd7", 1, hdr_block),
            ]

        manifest = {
            "host": self.host,
            "timestamp": ts,
            "os_mode": probe.os_mode,
            "files": {},
        }
        self.log("INFO", f"开始备份只读关键分区到本地: {out_dir}")
        for idx, (fname, dev, count, skip) in enumerate(items):
            if progress_cb:
                progress_cb("backup", idx / len(items), f"正在备份 {fname} ({dev})...")
            local_file = out_dir / fname
            sz, sha, crc = self.download_dd_stream(dev, local_file, bs=EB_SIZE, count=count, skip=skip)
            manifest["files"][fname] = {"device": dev, "bytes": sz, "sha256": sha, "crc32": f"{crc:08x}"}
            self.log("PASS", f"已备份 {fname} ({sz:,} B, SHA256={sha[:16]}...)")

        (out_dir / "BACKUP-MANIFEST.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if progress_cb:
            progress_cb("backup", 1.0, f"关键分区备份完成 ({len(items)} 项)")
        return out_dir

    def switch_immortalwrt_to_stock(self) -> tuple[bool, str]:
        self.log("CMD", "执行 /usr/sbin/sr7410-switch-stock --confirm (擦除 128KiB b_header 并重启回原厂 A 槽)...")
        try:
            rc, out, err = self.exec_cmd("/usr/sbin/sr7410-switch-stock --confirm", timeout=20)
            msg = (out + "\n" + err).strip()
            if rc == 0:
                self.log("PASS", "已擦除 B 槽校验头并触发重启，约 60 秒后路由器将启动进入原厂 A 系统！")
                return True, msg or "已触发切回原厂 A 系统重启"
            self.log("ERROR", f"切回失败 (rc={rc}): {msg}")
            return False, msg
        except (socket.timeout, EOFError, paramiko.SSHException) as e:
            self.log("WARN", f"SSH 在重启阶段断开 ({e})，通常说明设备已开始重启进入原厂 A 系统")
            return True, "设备已触发重启并断开 SSH，请等待约 60 秒进入原厂系统"

    def switch_stock_b_to_a(self) -> tuple[bool, str]:
        self.log("CMD", "执行原厂切槽命令 fw_flashing switch ...")
        rc, out, err = self.exec_cmd("fw_flashing switch 2>&1", timeout=20)
        msg = (out + "\n" + err).strip()
        if rc == 0:
            self.log("PASS", f"原厂切槽命令返回成功: {msg}。请手动重启路由器进入 A 槽后再刷写。")
            return True, msg
        self.log("ERROR", f"fw_flashing switch 失败 (rc={rc}): {msg}")
        return False, msg

    def execute_flash(
        self,
        bundle: FirmwareBundle,
        probe: DeviceProbeResult,
        opts: FlashOptions,
        progress_cb: Optional[ProgressCb] = None,
    ) -> FlashResult:
        t_start = time.monotonic()
        need_kernel = opts.mode == "full"
        need_rootfs = opts.mode in ("full", "rootfs_only")

        if not self.is_connected:
            return FlashResult(False, opts.dry_run, "SSH 未连接")
        if not probe.can_flash_b:
            return FlashResult(False, opts.dry_run, f"安全门禁阻止刷写: {probe.block_reason}")

        if progress_cb:
            progress_cb("verify_local", 0.1, "正在执行本地固件 CRC32/SHA256 交叉校验...")
        report: ValidationReport = validate_bundle(
            bundle, require_kernel=need_kernel, require_rootfs=need_rootfs
        )
        if not report.ok:
            msg = "本地固件校验失败: " + "; ".join(report.errors)
            self.log("ERROR", msg)
            return FlashResult(False, opts.dry_run, msg)
        if report.header_info and probe.profile_id and report.header_info.profile_id != probe.profile_id:
            msg = (
                f"固件与路由器原厂版本不匹配！路由器为 {probe.profile_id} ({probe.profile_label})，"
                f"但所选固件为 {report.header_info.profile_id or '未知'} ({report.header_info.profile_label})，严禁交叉刷写！"
            )
            self.log("ERROR", msg)
            return FlashResult(False, opts.dry_run, msg)
        self.log("PASS", f"本地固件交叉校验通过 ({bundle.version_tag} · Profile={probe.profile_id})")
        if progress_cb:
            progress_cb("verify_local", 1.0, "本地固件校验通过")

        backup_dir: Optional[Path] = None
        if opts.backup_before_flash:
            broot = opts.backup_root_dir or (Path.cwd() / "backups")
            try:
                backup_dir = self.backup_critical_partitions(probe, broot, progress_cb=progress_cb)
            except Exception as e:
                msg = f"刷前关键分区备份失败，为保护设备已中止刷写: {e}"
                self.log("ERROR", msg)
                return FlashResult(False, opts.dry_run, msg)

        with tempfile.TemporaryDirectory(prefix="sr7410_slice_") as tmp_local:
            k_local, r_local, h_local = materialize_bundle_parts(
                bundle,
                Path(tmp_local),
                need_kernel=need_kernel,
                need_rootfs=need_rootfs,
                progress_cb=lambda m: self.log("INFO", m),
            )

            stage_dir = f"{(probe.best_work_dir or '/tmp').rstrip('/')}/sr7410_flash"
            stage_bin = f"{stage_dir}/sr7410_flash_b"
            upload_plan: list[tuple[str, Path, str]] = [
                ("sr7410_flash_b", get_embedded_flasher_path(), stage_bin),
                ("B-header-LAST.bin", h_local, f"{stage_dir}/B-header-LAST.bin"),
            ]
            if need_kernel and k_local:
                upload_plan.append(("B-kernel.bin", k_local, f"{stage_dir}/B-kernel.bin"))
            if need_rootfs and r_local:
                upload_plan.append(("B-root.bin", r_local, f"{stage_dir}/B-root.bin"))

            total_upload = sum(p.stat().st_size for _, p, _ in upload_plan)
            uploaded_so_far = 0

            try:
                for label, lpath, rpath in upload_plan:
                    fsize = lpath.stat().st_size
                    self.log("INFO", f"正在上传 {label} ({fsize / (1024*1024):.2f} MiB) -> {rpath} ...")

                    def _on_chunk(sent: int, _ftot: int, speed: float, base=uploaded_so_far, lbl=label) -> None:
                        if progress_cb and total_upload > 0:
                            frac = min(1.0, (base + sent) / total_upload)
                            progress_cb("upload", frac, f"上传 {lbl} · {speed:.1f} MB/s")

                    sha = self.upload_file_stream(lpath, rpath, progress_cb=_on_chunk)
                    uploaded_so_far += fsize
                    self.log("PASS", f"{label} 上传并校验通过 (SHA256={sha[:16]}...)")

                self.exec_cmd(f"chmod +x {shlex.quote(stage_bin)}", timeout=10)
            except Exception as e:
                detail = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
                msg = f"上传阶段失败 (未触碰闪存): {detail}"
                self.log("ERROR", msg)
                return FlashResult(False, opts.dry_run, msg, backup_dir=backup_dir)

        if opts.mode == "header_only":
            cmd_parts = [stage_bin, "activate-header", "--header", f"{stage_dir}/B-header-LAST.bin"]
        else:
            cmd_parts = [
                stage_bin,
                "flash",
                "--header",
                f"{stage_dir}/B-header-LAST.bin",
                "--root",
                f"{stage_dir}/B-root.bin",
            ]
            if need_kernel:
                cmd_parts.extend(["--kernel", f"{stage_dir}/B-kernel.bin"])
            else:
                cmd_parts.append("--skip-kernel")
            if not opts.erase_overlay:
                cmd_parts.append("--keep-overlay")
        if opts.dry_run:
            cmd_parts.append("--dry-run")

        full_cmd = " ".join(shlex.quote(p) for p in cmd_parts) + " 2>&1"
        self.log("CMD", f"执行原生原子刷写器: {full_cmd}")

        lines: list[str] = []
        tr = self.client.get_transport() if self.client else None
        if not tr:
            return FlashResult(False, opts.dry_run, "SSH 传输层异常断开", backup_dir=backup_dir)

        chan = tr.open_session(timeout=30)
        chan.exec_command(full_cmd)

        stage_labels = {
            "gate": ("flash", "安全门禁校验"),
            "invalidate_header": ("flash", "擦除旧 B 槽校验头 (防砖起点)"),
            "kernel_erase": ("flash", "擦除 B 槽内核区 (+0x180000)"),
            "kernel_write": ("flash", "写入 B 槽内核 (+0x180000)"),
            "kernel_verify": ("flash", "回读校验内核 CRC32"),
            "rootfs_erase": ("flash", "擦除 B 槽 RootFS 全区 (+0x6a0000)"),
            "rootfs_write": ("flash", "写入 B 槽 RootFS (+0x6a0000)"),
            "rootfs_verify": ("flash", "回读校验 RootFS CRC32"),
            "overlay_erase": ("flash", "擦空持久化 Overlay (+0x3c00000)"),
            "verify_existing": ("flash", "校验现有 B 槽镜像完整性"),
            "commit_header": ("commit", "原子提交 B 槽校验头 (+0x3be0000)"),
        }

        buf = ""
        try:
            while True:
                if chan.recv_ready():
                    chunk = chan.recv(4096).decode("utf-8", errors="replace")
                    buf += chunk
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        line = line.strip()
                        if not line:
                            continue
                        lines.append(line)
                        if line.startswith("PROGRESS|"):
                            parts = line.split("|", 4)
                            if len(parts) >= 4:
                                stg, d_s, t_s = parts[1], parts[2], parts[3]
                                done_i, tot_i = int(d_s or 0), max(int(t_s or 1), 1)
                                frac = min(1.0, done_i / tot_i)
                                ui_stage, cn_label = stage_labels.get(stg, ("flash", stg))
                                if progress_cb:
                                    progress_cb(ui_stage, frac, f"{cn_label} ({done_i}/{tot_i})")
                        elif line.startswith(("PASS:", "GATE_PASS:", "FLASH_COMPLETE:", "DRYRUN_OK:")):
                            self.log("PASS", line)
                        elif line.startswith(("ERROR:", "ABORT:")):
                            self.log("ERROR", line)
                        else:
                            self.log("INFO", line)
                elif chan.exit_status_ready():
                    break
                else:
                    time.sleep(0.05)
            while chan.recv_ready():
                buf += chan.recv(4096).decode("utf-8", errors="replace")
            for rem_line in buf.splitlines():
                rem_line = rem_line.strip()
                if rem_line and not rem_line.startswith("PROGRESS|"):
                    lines.append(rem_line)
                    lvl = "ERROR" if rem_line.startswith(("ERROR:", "ABORT:")) else "INFO"
                    self.log(lvl, rem_line)
            rc = chan.recv_exit_status()
        finally:
            chan.close()

        try:
            self.exec_cmd(f"rm -rf {shlex.quote(stage_dir)}", timeout=15)
        except Exception:
            pass

        elapsed = time.monotonic() - t_start
        if rc == 0:
            if progress_cb:
                progress_cb("done", 1.0, "全部完成")
            msg = (
                f"干跑预演全部通过（耗时 {elapsed:.1f}s，未写入闪存）"
                if opts.dry_run
                else f"B 槽固件原子刷写与全段回读校验全部 PASS（耗时 {elapsed:.1f}s）！请拔掉路由器电源 8~10 秒后重新通电冷启动。"
            )
            return FlashResult(True, opts.dry_run, msg, backup_dir=backup_dir, elapsed_sec=elapsed, lines=lines)

        err_tail = next((x for x in reversed(lines) if x.startswith(("ABORT:", "ERROR:"))), f"刷写器返回错误码 {rc}")
        return FlashResult(False, opts.dry_run, err_tail, backup_dir=backup_dir, elapsed_sec=elapsed, lines=lines)

    def install_web_uboot(
        self,
        probe: DeviceProbeResult,
        dry_run: bool = False,
        backup_root_dir: Optional[Path] = None,
        progress_cb: Optional[ProgressCb] = None,
    ) -> FlashResult:
        """
        Atomically install the 1.5 MiB Web Recovery U-Boot prefix into B-slot [0..0x180000).
        Auto-selects 6B3 (c605f32e) or 7B4 (a8c44231) matching probe.profile_id.
        Header-Last atomic: power loss at ANY millisecond falls back cleanly to Stock A-slot!
        """
        t_start = time.monotonic()
        if not probe.can_flash_b or not probe.profile_id:
            return FlashResult(False, dry_run, f"安全门禁拦截: {probe.block_reason}")

        try:
            prefix_local = get_embedded_web_uboot_path(probe.profile_id)
            flasher_bin = get_embedded_flasher_path()
        except Exception as e:
            return FlashResult(False, dry_run, str(e))

        prof = STOCK_PROFILES.get(probe.profile_id)
        if not prof:
            return FlashResult(False, dry_run, f"不支持的 Profile: {probe.profile_id}")

        pdata = prefix_local.read_bytes()
        pcrc = zlib.crc32(pdata) & 0xFFFFFFFF
        if len(pdata) != LEN_PREFIX or pcrc != prof.expected_prefix_crc32:
            return FlashResult(
                False, dry_run,
                f"内置 Web U-Boot 镜像 CRC32 异常 (got={pcrc:08x}, want={prof.expected_prefix_crc32:08x})"
            )
        self.log("PASS", f"内置 {probe.profile_id} 不死 Web U-Boot 校验通过 (CRC32={pcrc:08x}, 1.5 MiB)")

        backup_dir: Optional[Path] = None
        if backup_root_dir:
            try:
                backup_dir = self.backup_critical_partitions(probe, backup_root_dir, progress_cb=progress_cb)
            except Exception as e:
                msg = f"关键分区备份失败，已中止刷写: {e}"
                self.log("ERROR", msg)
                return FlashResult(False, dry_run, msg)

        stage_root = probe.best_work_dir or "/tmp"
        stage_dir = f"{stage_root.rstrip('/')}/sr7410_webuboot"
        stage_bin = f"{stage_dir}/sr7410_flash_b"
        stage_pfx = f"{stage_dir}/UBOOT-B-PREFIX-WEB.bin"

        try:
            self.exec_cmd(f"rm -rf {shlex.quote(stage_dir)} && mkdir -p {shlex.quote(stage_dir)}", timeout=15)
            self.log("INFO", f"正在上传静态刷写器 -> {stage_bin} ...")
            self.upload_file_stream(flasher_bin, stage_bin)
            self.exec_cmd(f"chmod +x {shlex.quote(stage_bin)}", timeout=10)
            self.log("INFO", f"正在上传 {prefix_local.name} (1.50 MiB) -> {stage_pfx} ...")

            def _on_chunk(sent: int, ftot: int, speed: float) -> None:
                if progress_cb and ftot > 0:
                    progress_cb("upload", min(1.0, sent / ftot), f"上传 Web U-Boot · {speed:.1f} MB/s")

            sha = self.upload_file_stream(prefix_local, stage_pfx, progress_cb=_on_chunk)
            self.log("PASS", f"{prefix_local.name} 上传并校验通过 (SHA256={sha[:16]}...)")
        except Exception as e:
            detail = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
            msg = f"上传阶段失败 (未触碰闪存): {detail}"
            self.log("ERROR", msg)
            return FlashResult(False, dry_run, msg, backup_dir=backup_dir)

        cmd_parts = [stage_bin, "install-web-uboot", "--prefix", stage_pfx]
        if dry_run:
            cmd_parts.append("--dry-run")
        full_cmd = " ".join(shlex.quote(p) for p in cmd_parts) + " 2>&1"
        self.log("CMD", f"执行原子刷入不死 Web U-Boot: {full_cmd}")

        tr = self.client.get_transport() if self.client else None
        if not tr:
            return FlashResult(False, dry_run, "SSH 传输层异常断开", backup_dir=backup_dir)

        chan = tr.open_session(timeout=30)
        chan.exec_command(full_cmd)
        stage_labels = {
            "gate": ("flash", "安全门禁校验"),
            "invalidate_header": ("flash", "擦除旧 B 槽校验头 (防砖起点)"),
            "uboot_write": ("flash", "写入 Web U-Boot 变更块 (384 KiB)"),
            "uboot_verify": ("flash", "整块回读校验 1.5 MiB CRC32"),
            "commit_header": ("commit", "原子提交 B 槽校验头"),
        }
        lines: list[str] = []
        buf = ""
        try:
            while True:
                if chan.recv_ready():
                    buf += chan.recv(4096).decode("utf-8", errors="replace")
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        line = line.strip()
                        if not line:
                            continue
                        lines.append(line)
                        if line.startswith("PROGRESS|"):
                            parts = line.split("|", 4)
                            if len(parts) >= 4:
                                stg, d_s, t_s = parts[1], parts[2], parts[3]
                                done_i, tot_i = int(d_s or 0), max(int(t_s or 1), 1)
                                ui_stage, cn_label = stage_labels.get(stg, ("flash", stg))
                                if progress_cb:
                                    progress_cb(ui_stage, min(1.0, done_i / tot_i), f"{cn_label} ({done_i}/{tot_i})")
                        elif line.startswith(("PASS:", "DONE:")):
                            self.log("PASS", line)
                        elif line.startswith(("ERROR:", "ABORT:")):
                            self.log("ERROR", line)
                        else:
                            self.log("INFO", line)
                elif chan.exit_status_ready():
                    break
                else:
                    time.sleep(0.05)
            while chan.recv_ready():
                buf += chan.recv(4096).decode("utf-8", errors="replace")
            for rem in buf.splitlines():
                rem = rem.strip()
                if rem and not rem.startswith("PROGRESS|"):
                    lines.append(rem)
                    self.log("ERROR" if rem.startswith(("ERROR:", "ABORT:")) else "INFO", rem)
            rc = chan.recv_exit_status()
        finally:
            chan.close()

        try:
            self.exec_cmd(f"rm -rf {shlex.quote(stage_dir)}", timeout=15)
        except Exception:
            pass

        elapsed = time.monotonic() - t_start
        if rc == 0:
            if progress_cb:
                progress_cb("done", 1.0, "不死 Web U-Boot 安装完成")
            msg = (
                f"干跑预演全部通过（耗时 {elapsed:.1f}s，未写入闪存）"
                if dry_run
                else f"不死 Web U-Boot [{probe.profile_id}] 刷入成功（耗时 {elapsed:.1f}s）！\n"
                     "请拔掉路由器电源 -> 按住 Reset 键不放再插电 -> 看到亮白灯并红白交替闪烁后松手 -> "
                     "网线直连 LAN 口，浏览器打开 http://192.168.5.1/ 刷写固件或切换 A/B 双系统！"
            )
            self.log("PASS", msg)
            return FlashResult(True, dry_run, msg, backup_dir=backup_dir, elapsed_sec=elapsed, lines=lines)

        err_tail = next((ln for ln in reversed(lines) if ln.startswith(("ERROR:", "ABORT:"))), f"退出码 {rc}")
        msg = f"刷入不死 Web U-Boot 失败: {err_tail}（原厂 A 槽完好无损，断电重启自动回退原厂）"
        self.log("ERROR", msg)
        return FlashResult(False, dry_run, msg, backup_dir=backup_dir, elapsed_sec=elapsed, lines=lines)
