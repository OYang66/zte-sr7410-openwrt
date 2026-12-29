# 原厂 V1.0.0.8B4.8000 适配与实机验收记录

本文记录针对中兴 BE7200 Pro+（SR7410）原厂软件版本 **`V1.0.0.8B4.8000`** 的分区对齐、`UBOOT-B-PREFIX-WEB-8B4.bin` 不死 Web U-Boot 修复与 **`V5R34`（Kernel `#2262`）** 实机冷启动全链路验收结果，产出的镜像已正式并入 `final-release/v5r34-public`（产出 `SR7410-WEB-8B4-V5R34.bin` 与 `SR7410-SSH-Flasher.exe`）。

## 实机与回归验收状态（2026-12-29）

已完成真实 `V1.0.0.8B4.8000` 物理机（`LAN2` + `COM6` USB-TTL）上的 Web U-Boot 刷入、Reset 冷启动进恢复页面（按住 ~12~15s 红白交替闪烁）、DHCP/ARP/HTTP/POST `/upload` 刷写 `SR7410-WEB-8B4-V5R34.bin`、B 槽 `#2262` 自动挂载读写 `/overlay`、SSH/LuCI/USB/双频 Wi-Fi 7 与 `zx279133-woe` `mode=3` 全套硬件验收；详尽排障与修复见 [ISSUE24-25-8B4-RECOVERY.md](ISSUE24-25-8B4-RECOVERY.md)。

## 已核实的原厂差异

| 项目 | 8B4 |
|---|---|
| U-Boot 前缀 CRC32 | `955e3c9c` |
| 原厂前缀 SHA256 | `78a726c652d244f720059a6ce1957c80a0b61c17ea57e743e0bfe9e1a3496ff6` |
| 修复版不死 Web U-Boot SHA256 | `27a2d02a2881b422a8873899c0afe1ae9e57190ef85cf02567a6e9e762d4d272` |
| kernel / root 起点（槽内） | `0x00180000` / `0x006e0000` |
| kernel 槽长度 / root 最大长度 | `0x00560000` / `0x03940000` |
| Header（槽内 / A物理 / B物理） | `0x04020000` / `0x04820000` / `0x09820000` |
| overlay（槽内起点 / 长度） | `0x04040000` / `0x00fc0000`（`16,515,072` 字节） |
| 原厂 /tmp 容量 | 20 MiB，不能据内存总量推定上传空间足够 |

采集 ZIP SHA256：`d41a5c95e3945cbdb2bea9a69f743e41df329e3ed3a50ecc151982715354f0a1`（另附 Issue 24 采集包 `77d9e18f56272afd389d24ce7815311d76006e4302e422916540ad4075a0cff0`）。
采集包的原厂 Header 内外 CRC32 通过，A/B 前缀完全一致，均不含完整原厂 Kernel/RootFS。

## 实现要点

1. Python 引擎和 native 共享相同 `6B3 / 7B4 / 8B4` 几何；未知 profile 不回退 6B3。
2. Header 版本、kernel 偏移/长度/对齐、root 边界和内外 CRC32 同时校验；FIT 解析有界并检查两个内部 SHA256。
3. 修复地址优先级缺陷：boot 地址、当前镜像地址、Header 地址出现 A/B 冲突时停止。写入前验证原厂 A 头并拒绝序列号回绕。
4. 上传只使用实测容量充足的 RAM tmpfs，按实际文件字节数加 4 MiB 余量；不扩容、不直接流式写 NAND。
5. DTB 只调整 B `kernel2` / `b_header` / `rootfs_data`（`0x00fc0000`）布局，A 和其他工厂分区仍只读，CPU/PCIe/射频/校准/时钟属性不改。
6. [80_mount_root](../files/lib/preinit/80_mount_root) 新增放行 `16515072` 字节的 `8B4` `mtd7` `rootfs_data`；内核模块保持统一 `#2262` 构建（`vermagic=6.18.38+ SMP mod_unload aarch64`）。
7. `SR7410-SSH-Flasher.exe` 内置并独立打包实机验收版 `UBOOT-B-PREFIX-WEB-8B4.bin`（`SHA256=27a2d02a2881b422a8873899c0afe1ae9e57190ef85cf02567a6e9e762d4d272`，GF(2) 尾部补偿使 CRC32 保持 `0x955e3c9c`），严禁借用 `6B3`/`7B4`；Web U-Boot 源码通过 [build.sh](../uboot/src/web_recovery/build.sh) 统一强制 `-ffixed-x18 -mgeneral-regs-only` 并启用 IDM RX/TX DMA 缓存同步。

## 回归验证方法

```powershell
python -m unittest discover -s tools/sr7410-ssh-flasher/tests -p test_stock_8b4.py -v
python -m unittest discover -s tests -p test_stock_8b4_engine.py -v
python -m unittest discover -s tests -p test_fit_validation.py -v
python -m unittest discover -s tests -p test_webflash_8b4.py -v
```

`tests/test_issue24_25_recovery.py` 应在 Linux（如 `SR7410-Builder` 虚拟机，带 GCC + ASan/UBSan）中运行：
```bash
python3 -m unittest tests/test_issue24_25_recovery.py -v
```
