"""Check throughput defaults without changing a router or importing project code."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "files"


def section(text, kind, name):
    match = re.search(r"(?m)^config " + kind + r" '" + name + r"'\s*\n(.*?)(?=^config |\Z)", text, re.S | re.M)
    if match is None:
        raise AssertionError(f"Missing {kind} {name}")
    return match[1]


class ThroughputDefaults(unittest.TestCase):
    def test_fresh_5g_profile_has_160mhz_channel_block(self):
        text = (FILES / "etc/config/wireless").read_text(encoding="utf-8")
        radio = section(text, "wifi-device", "radio0")
        self.assertIn("option band '5g'", radio)
        self.assertIn("option channel '36'", radio)
        self.assertIn("option htmode 'EHT160'", radio)
        self.assertIn("option country 'CN'", radio)

    def test_2g_iot_profile_remains_20mhz(self):
        text = (FILES / "etc/config/wireless").read_text(encoding="utf-8")
        radio = section(text, "wifi-device", "radio1")
        iface = section(text, "wifi-iface", "default_radio1")
        self.assertIn("option htmode 'EHT20'", radio)
        self.assertIn("option legacy_rates '1'", radio)
        self.assertIn("option encryption 'psk2'", iface)
        self.assertIn("option ieee80211w '0'", iface)

    def test_stable_cpu_frequency_not_raised(self):
        text = (FILES / "etc/init.d/sr7410-cpufreq").read_text(encoding="utf-8")
        self.assertIn("/usr/sbin/sr7410-cpu boot", text)
        self.assertNotIn("1400000", text)
        helper = (FILES / "usr/sbin/sr7410-cpu").read_text(encoding="utf-8")
        boot = helper.split("boot_clock() {", 1)[1].split("stop_clock() {", 1)[0]
        self.assertLess(boot.index("apply_clock 1000000"), boot.index('select_clock "$desired"'))
        dts = (ROOT / "dts/sr7410-persistent-bdata.dts").read_text(encoding="utf-8")
        self.assertNotIn("0x53724e00", dts)

    def test_warning_distinguishes_measurement_paths(self):
        text = (FILES / "www/luci-static/resources/view/network/sr7410-speedtest.js").read_text(encoding="utf-8")
        for term in ("CPU 采样", "NPU 硬件卸载", "相同终端", "160MHz", "2.5G", "1100 Mbps", "千兆网卡"):
            self.assertIn(term, text)
        self.assertNotIn("CPU 已跑满", text)


if __name__ == "__main__":
    unittest.main()
