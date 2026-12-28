# SR7410 原厂 8B4 适配与验收记录

## 状态

**2026-12-28 更新：实机恢复网络验收未通过。** [Issue 24](https://github.com/OYang66/zte-sr7410-openwrt/issues/24) 提供新采集包，[Issue 25](https://github.com/OYang66/zte-sr7410-openwrt/issues/25) 报告恢复模式 DHCP 不分配、静态 IP 下 ARP Incomplete、HTTP 超时。当前不能视为“只待首次测试”；应暂停 8B4 Web 安装，保留识别/采集/只读干跑。新源码增加写入围栏和诊断，尚未重打包或发布，故障根因与修复实机验收仍未完成。详见 [本轮调查](ISSUE24-25-8B4-RECOVERY.md)。

以下为原离线发布记录，不代表已通过实机验收：

基于 **V5R33 / Kernel `#2261`**，已完成原厂 `V1.0.0.8B4.8000` 的全套适配与 `UBOOT-B-PREFIX-WEB-8B4.bin` 不死 Web U-Boot 构建，并已并入 `final-release/v5r33-public`（产出 `SR7410-WEB-8B4-V5R33.bin` 与 `SR7410-SSH-Flasher.exe`）。
当前已完成离线二进制、CRC32/SHA-256、SquashFS 双向解包与全部仿真单元测试；未连接实体设备执行 UART、NAND 写入或重启操作，**`8B4` 真实物理机冷启动与按住 Reset 键进入 `192.168.5.1` Web 恢复页面仍待实机首次验收**。

## 已核实的原厂差异

| 项目 | 8B4 |
|---|---|
| U-Boot 前缀 CRC32 | `955e3c9c` |
| 前缀 SHA256 | `78a726c652d244f720059a6ce1957c80a0b61c17ea57e743e0bfe9e1a3496ff6` |
| kernel / root 起点（槽内） | `0x00180000` / `0x006e0000` |
| kernel 槽长度 / root 最大长度 | `0x00560000` / `0x03940000` |
| Header（槽内 / A物理 / B物理） | `0x04020000` / `0x04820000` / `0x09820000` |
| overlay（槽内起点 / 长度） | `0x04040000` / `0x00fc0000` |
| 原厂 /tmp 容量 | 20 MiB，不能据内存总量推定上传空间足够 |

采集 ZIP SHA256：`d41a5c95e3945cbdb2bea9a69f743e41df329e3ed3a50ecc151982715354f0a1`。
采集包的原厂 Header 内外 CRC32 通过，A/B 前缀完全一致。它不包含完整原厂 Kernel/RootFS。

## 实现

1. Python 引擎和 native 共享相同 8B4 几何；未知 profile 不回退 6B3。
2. Header 版本、kernel 偏移/长度/对齐、root 边界和内外 CRC32 同时校验；FIT 解析有界并检查两个内部 SHA256。
3. 修复旧 native 的地址优先级缺陷：boot 地址、当前镜像地址、Header 地址出现 A/B 冲突时停止。写入前验证原厂 A 头并拒绝序列号回绕。
4. 上传只使用实测容量充足的 RAM tmpfs，按实际文件字节数加 4 MiB 余量；不扩容、不直接流式写 NAND。
5. DTB 只调整 B kernel2/b_header/rootfs_data 的布局，A 和其他工厂分区仍只读，CPU/PCIe/射频/校准/时钟属性不改。
6. 内核程序不改；RootFS 仅更新 webflash、OTA 与两份围栏模块。模块 vermagic 仍为 `6.18.38+ SMP mod_unload aarch64`。
7. GUI 默认 Dry-Run；内嵌并随 `SR7410-SSH-Flasher.spec` 独立打包 `UBOOT-B-PREFIX-WEB-8B4.bin`（`SHA256=159fcc3e7392df4b85e19d006270fc1020613187a9484db163b023e5efc55583`，GF(2) 尾部补偿使 CRC32 保持 `0x955e3c9c`），严禁借用 `6B3`/`7B4`；`sr7410_flash_b` 与 `sr7410-webflash` 统一校验 `[0x0e0000..0x100000)` 恢复标记并继续拒绝原厂 `8B4` 前缀（`78a726c6...`）。

## 验证方法

```powershell
$env:SR7410_STOCK_ZIP = '[采集包绝对路径]'
python -m unittest discover -s tools/sr7410-ssh-flasher/tests -p test_stock_8b4.py -v
python -m unittest discover -s tests -p test_stock_8b4_engine.py -v
python -m unittest discover -s tests -p test_fit_validation.py -v
python -m unittest discover -s tests -p test_webflash_8b4.py -v
```

`test_engine.py` 另作兼容性脚本运行，不能以 unittest discovery 的零测试输出当作通过。
完整 Linux 运行时回归应在隔离构建环境执行，Windows 缺少 dash/sh 的失败不能当作产品结论。

离线镜像构建入口：`scripts/adapt_stock_8b4.py`。脚本固定核实采集包与 V5R31 输入摘要；更新 RootFS 时必须提供四文件差异、解包回检和 ABI 验证的 `ROOTFS-UPDATE.json`。

## 尚未完成的实机资格

- 真实 `8B4` 设备已反馈 Reset 恢复模式网络不可达（Issue 25）；须先定位并修复，再进行冷启动与恢复页验收，不能以离线反汇编/CRC/仿真替代。
- 新镜像真实 `8B4` 启动、overlay 挂载、双频连接/DHCP/双向载荷、热/冷启动和故障回退。
- 新硬件批次的 SPI-NAND/ECC 和供电时序验收。

项目作者本轮未连接实机；已收到测试者的恢复网络失败反馈。上述资格不能标记通过，也不能再表述为“尚无实机反馈”。
