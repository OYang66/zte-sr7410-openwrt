"""Verify SR7410 V5R26+ adblock-fast, OpenClash, and Wi-Fi optimization integration."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
FILES = REPO / "files"


def find_bash_or_sh():
    for candidate in (
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\sh.exe",
        shutil.which("bash"),
        shutil.which("sh"),
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


class TestNetoptV26(unittest.TestCase):
    def test_adblock_fast_assets_and_privacy(self):
        required = [
            "etc/config/adblock-fast",
            "etc/init.d/adblock-fast",
            "etc/uci-defaults/40_luci-adblock-fast",
            "etc/uci-defaults/90-adblock-fast",
            "etc/uci-defaults/95_adblock-fast-api",
            "etc/uci-defaults/luci-i18n-adblock-fast-zh-cn",
            "etc/uci-defaults/99-z-sr7410-netopt-v26",
            "lib/adblock-fast/adblock-fast.uc",
            "lib/adblock-fast/cli.uc",
            "usr/bin/resolveip",
            "usr/lib/lua/luci/i18n/adblock-fast.zh-cn.lmo",
            "usr/share/luci/menu.d/luci-app-adblock-fast.json",
            "usr/share/rpcd/acl.d/adblock-fast-api.json",
            "usr/share/rpcd/acl.d/luci-app-adblock-fast.json",
            "usr/share/rpcd/ucode/luci.adblock-fast",
            "www/luci-static/resources/adblock-fast/status.js",
            "www/luci-static/resources/view/adblock-fast/overview.js",
            "www/luci-static/resources/view/status/include/70_adblock-fast.js",
        ]
        for rel in required:
            self.assertTrue((FILES / rel).is_file(), f"Missing {rel}")

        elf = (FILES / "usr/bin/resolveip").read_bytes()[:5]
        self.assertEqual(elf, b"\x7fELF\x02", "resolveip must be ELF64 aarch64")

        cfg = (FILES / "etc/config/adblock-fast").read_text(encoding="utf-8")
        self.assertIn("option enabled '1'", cfg)
        self.assertIn("option compressed_cache '1'", cfg)
        self.assertIn("option rpcd_token ''", cfg)
        self.assertNotRegex(cfg, r"option rpcd_token '[A-Za-z0-9]+'")
        for domain in (
            "cdn.jsdelivr.net",
            "gvt1.com",
            "gvt2.com",
            "gvt3.com",
            "gvt1-cn.com",
            "xn--ngstr-lra8j.com",
            "clientservices.googleapis.com",
            "play.googleapis.com",
            "android.clients.google.com",
            "mtalk.google.com",
            "dl.google.com",
            "cnspeedtest.com",
            "cnspeedtest.cn",
            "duoweisoft.com",
            "chinataier.cn",
            "caict.ac.cn",
            "speedtest.cn",
            "amap-aos-info-nogw.amap.com",
            "amdcopen.m.taobao.com",
            "cdn.ynuf.aliapp.org",
            "acjs.aliyun.com",
            "hm.baidu.com",
            "collector.github.com",
            "collector.githubapp.com",
            "mcgi.v.qq.com",
            "aiseet.aa.atianqi.com",
            "gvideo.qpic.cn",
            "video.dispatch.tc.qq.com",
            "vlive.qqvideo.tc.qq.com",
            "apd-pcdnwxlogin.teg.tencent-cloud.net",
            "wspeed.qq.com",
        ):
            self.assertIn(f"list allowed_domain '{domain}'", cfg)
        self.assertIn("list force_dns_port '53'", cfg)
        self.assertNotIn("list force_dns_port '853'", cfg)
        self.assertIn("anti-ad-domains.txt", cfg)

    def test_openclash_and_wireless_configs(self):
        opt = FILES / "etc/openclash/overwrite/SR7410_Optimize"
        self.assertTrue(opt.is_file())
        text = opt.read_text(encoding="utf-8")
        self.assertNotIn("\r", text)
        self.assertIn("[YAML]", text)
        self.assertIn("+fake-ip-filter:", text)
        self.assertIn("'+.cnspeedtest.com'", text)
        self.assertIn("'*.pool.ntp.org'", text)
        self.assertIn("'ntp.ubuntu.com'", text)
        self.assertIn("nameserver:", text)
        self.assertIn("fallback:", text)
        self.assertIn("fallback-filter:", text)
        self.assertIn("'+.gvt2.com':", text)
        self.assertIn("'+.cnspeedtest.com':", text)
        for apple_dom in (
            "iosapps.itunes.apple.com",
            "osxapps.itunes.apple.com",
            "updates.cdn-apple.com",
            "swcdn.apple.com",
            "+.apps.apple.com",
            "+.mzstatic.com",
            "+.aaplimg.com",
            "+.cdn-apple.com",
            "+.phobos.apple.com",
        ):
            self.assertIn(f"'{apple_dom}'", text)
            self.assertIn(f"'{apple_dom}':", text)
        self.assertIn("#RULES", text)
        self.assertNotIn("节点选择", text, "Public overwrite must not hardcode private group names")

        wireless = (FILES / "files/../files/etc/config/wireless").resolve()
        wtext = (FILES / "etc/config/wireless").read_text(encoding="utf-8")
        self.assertEqual(wtext.count("option wpa_group_rekey '0'"), 2)
        self.assertIn("option ssid 'SR7410-5G'", wtext)
        self.assertIn("option ssid 'SR7410-2.4G'", wtext)
        for line in wtext.splitlines():
            if "macaddr" in line:
                self.assertEqual(line.strip(), "option macaddr 'random'")

        pkg_cfg = (REPO / "configs/sr7410-packages.config").read_text(encoding="utf-8")
        for pkg in ("adblock-fast", "luci-app-adblock-fast", "luci-i18n-adblock-fast-zh-cn", "resolveip"):
            self.assertIn(f"CONFIG_PACKAGE_{pkg}=y", pkg_cfg)

        overlay_sh = (REPO / "scripts/apply_overlay.sh").read_text(encoding="utf-8")
        self.assertIn("etc/init.d/homebox", overlay_sh)
        speed_js = (FILES / "www/luci-static/resources/view/network/sr7410-speedtest.js").read_text(encoding="utf-8")
        self.assertIn("NPU 硬件卸载", speed_js)

    def test_shell_scripts_syntax_and_lf(self):
        shell = find_bash_or_sh()
        if not shell:
            self.skipTest("No sh/bash available on host")
        scripts = [
            FILES / "etc/uci-defaults/99-z-sr7410-netopt-v26",
            FILES / "etc/openclash/custom/openclash_custom_overwrite.sh",
            FILES / "etc/init.d/openclash",
            FILES / "etc/init.d/adblock-fast",
            REPO / "scripts/apply_overlay.sh",
        ]
        for s in scripts:
            raw = s.read_bytes()
            self.assertNotIn(b"\r", raw, f"CRLF found in {s}")
            res = subprocess.run([shell, "-n", str(s)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Syntax error in {s}: {res.stderr}")

    def test_custom_overwrite_behavior(self):
        shell = find_bash_or_sh()
        if not shell:
            self.skipTest("No sh/bash available on host")

        hook_src = (FILES / "etc/openclash/custom/openclash_custom_overwrite.sh").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "usr/share/openclash").mkdir(parents=True)
            (root / "lib").mkdir(parents=True)
            (root / "tmp").mkdir(parents=True)
            (root / "bin").mkdir(parents=True)

            calls_log = root / "tmp/calls.json"
            (root / "usr/share/openclash/ruby.sh").write_text(
                'ruby_arr_head_add_file() { printf "%s|%s|%s|%s\\n" "$1" "$2" "$3" "$4" >> "tmp/ruby_calls.txt"; cp "$3" "tmp/captured_rules.yaml"; }\n'
                'ruby_merge_hash() { printf "merge|%s|%s|%s\\n" "$1" "$2" "$3" > "tmp/captured_policy.txt"; }\n',
                encoding="utf-8",
                newline="\n",
            )
            (root / "usr/share/openclash/log.sh").write_text("LOG_TIP() { :; }\n", encoding="utf-8", newline="\n")
            (root / "lib/functions.sh").write_text(":\n", encoding="utf-8", newline="\n")
            uci_mock = root / "bin/uci"
            uci_mock.write_text(
                '#!/bin/sh\ncase "$*" in *openclash.sr7410_optimize.enable*) echo 1; exit 0;; esac\nexit 1\n',
                encoding="utf-8",
                newline="\n",
            )
            uci_mock.chmod(0o755)

            # Use relative sandbox paths so Git Bash on Windows does not split C: on PATH.
            sandbox_hook = hook_src
            for prefix in ("/usr/share/openclash/", "/lib/functions.sh", "/tmp/"):
                sandbox_hook = sandbox_hook.replace(prefix, prefix.lstrip("/"))
            hook_path = root / "hook.sh"
            hook_path.write_text(sandbox_hook, encoding="utf-8", newline="\n")

            cfg_proxy = root / "proxy.yaml"
            cfg_proxy.write_text("rules:\n  - GEOIP,CN,DIRECT\n  - 'MATCH,🚀 节点选择'\n", encoding="utf-8", newline="\n")
            env = os.environ.copy()
            env["PATH"] = f"./bin:{env.get('PATH', '')}"
            res = subprocess.run([shell, "hook.sh", "proxy.yaml"], cwd=root, env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            captured = (root / "tmp/captured_rules.yaml").read_text(encoding="utf-8")
            self.assertIn("DOMAIN-SUFFIX,cnspeedtest.com,DIRECT", captured)
            self.assertIn("DOMAIN-SUFFIX,duoweisoft.com,DIRECT", captured)
            self.assertIn("DOMAIN-SUFFIX,right.com.cn,DIRECT", captured)
            self.assertIn("DOMAIN-SUFFIX,pool.ntp.org,DIRECT", captured)
            self.assertIn("DOMAIN,ntp.ubuntu.com,DIRECT", captured)
            self.assertIn("DOMAIN-SUFFIX,apps.apple.com,DIRECT", captured)
            self.assertIn("DOMAIN-SUFFIX,itunes.apple.com,DIRECT", captured)
            self.assertIn("DOMAIN-SUFFIX,mzstatic.com,DIRECT", captured)
            self.assertIn("DOMAIN,swcdn.apple.com,DIRECT", captured)
            self.assertIn("DOMAIN-SUFFIX,gvt2.com,🚀 节点选择", captured)
            self.assertIn("DOMAIN-SUFFIX,chatgpt.com,🚀 节点选择", captured)

            # Ensure MATCH,DIRECT still prepends speedtest DIRECT rules but skips proxy-group rules
            (root / "tmp/ruby_calls.txt").unlink()
            (root / "tmp/captured_rules.yaml").unlink()
            cfg_direct = root / "direct.yaml"
            cfg_direct.write_text("rules:\n  - MATCH,DIRECT\n", encoding="utf-8", newline="\n")
            res2 = subprocess.run([shell, "hook.sh", "direct.yaml"], cwd=root, env=env, capture_output=True, text=True)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            captured_direct = (root / "tmp/captured_rules.yaml").read_text(encoding="utf-8")
            self.assertIn("DOMAIN-SUFFIX,cnspeedtest.com,DIRECT", captured_direct)
            self.assertNotIn("DOMAIN-SUFFIX,gvt2.com", captured_direct)

            # Verify WAN ISP IPv4 DNS localization for Apple CDN skips public overseas & IPv6 DNS
            (root / "tmp/resolv.conf.d").mkdir(parents=True, exist_ok=True)
            (root / "tmp/resolv.conf.d/resolv.conf.auto").write_text(
                "# Interface wan\nnameserver 8.8.8.8\nnameserver 119.6.6.6\nnameserver 2408:8001:7000::\n",
                encoding="utf-8",
                newline="\n",
            )
            res3 = subprocess.run([shell, "hook.sh", "proxy.yaml"], cwd=root, env=env, capture_output=True, text=True)
            self.assertEqual(res3.returncode, 0, res3.stderr)
            policy = (root / "tmp/captured_policy.txt").read_text(encoding="utf-8")
            self.assertIn("['dns']['nameserver-policy']", policy)
            self.assertIn("'iosapps.itunes.apple.com'=>['119.6.6.6']", policy)
            self.assertIn("'+.mzstatic.com'=>['119.6.6.6']", policy)
            self.assertNotIn("8.8.8.8", policy)
            self.assertNotIn("2408:", policy)

    def test_adblock_fast_force_dns_respects_ipv6_enabled(self):
        uc = (FILES / "lib/adblock-fast/adblock-fast.uc")
        self.assertTrue(uc.is_file())
        raw = uc.read_bytes()
        self.assertNotIn(b"\r", raw)
        text = raw.decode("utf-8")
        m = re.search(r"result\.firewall\s*=\s*\[\];\s*if\s*\(cfg\.force_dns\)\s*\{(.*?)\n\t\}", text, flags=re.S)
        self.assertIsNotNone(m)
        block = m.group(1)
        self.assertNotIn("family: 'any'", block)
        self.assertEqual(block.count("family: (cfg.ipv6_enabled ? 'any' : 'ipv4')"), 2)
        rom_sync = (FILES / "etc/init.d/sr7410-rom-sync").read_text(encoding="utf-8")
        self.assertIn("lib/adblock-fast/adblock-fast.uc", rom_sync)
        self.assertIn("etc/openclash/overwrite/SR7410_Optimize", rom_sync)
        self.assertIn("etc/openclash/custom/openclash_custom_overwrite.sh", rom_sync)
        self.assertIn("etc/init.d/openclash", rom_sync)

    def test_openclash_memory_limits_and_geodata_loader(self):
        oc_init = (FILES / "etc/init.d/openclash").read_text(encoding="utf-8")
        self.assertIn('GOGC="${SR7410_CLASH_GOGC:-35}"', oc_init)
        self.assertIn('GOMEMLIMIT="${SR7410_CLASH_GOMEMLIMIT:-72MiB}"', oc_init)
        uci_opt = (FILES / "etc/uci-defaults/99-z-sr7410-netopt-v26").read_text(encoding="utf-8")
        self.assertIn("openclash.config.geodata_loader='memconservative'", uci_opt)


if __name__ == "__main__":
    unittest.main()
