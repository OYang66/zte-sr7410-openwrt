# SR7410 ImmortalWrt 25.12.1 优化修复演进记录（V5 → V5R36 / Kernel #2263）

本文档记录中兴 SR7410（BE7200 Pro+ / ZX279133）在 ImmortalWrt 25.12.1 / Linux 6.18.38+ 上的最终优化与修复脉络，当前最新构建版为 **Kernel `#2263`（保留 `z6b=1` 修复同频客户端互访 + V5R34 全特性）+ RootFS `V5R36`**。

---

## V5R36 / Kernel #2263 兼容原厂 6B3 布局、IRQ/DNS 稳定性与 Clash 内存优化（2027-01-02）

- **🧩 修复 [Issue #27](https://github.com/OYang66/zte-sr7410-openwrt/issues/27) 原厂 `V1.0.0.6B3.8000` 出厂 A/B 槽布局误拦**：
  - 核查采集包 `SR7410_StockCollect_V1.0.0.6B3.8000_20261231_161304.zip` 确认原厂 `6B3`（`build 20250527230034`）U-Boot 前缀（`c605f32e` / `a6292edd...`）及 `1 GiB DDR` 与基线一致，仅出厂槽位布局为 `kernel=0x560000` / `rootfs=+0x6e0314` / `len=0x3500000`；与 OpenWrt B 槽紧凑布局（`0x520000 / +0x6a0314 / 0x3540000`）存在差异，此前被 [stock_collector.py](../tools/sr7410-ssh-flasher/stock_collector.py)、[sr7410_flash_b.c](../tools/sr7410-ssh-flasher/native/sr7410_flash_b.c) 与 [sr7410_webflash.c](../src/webflash/sr7410_webflash.c) 拦截。
  - 更新三处逻辑将「设备已有原厂槽位 Header 校验」与「待写入 B 槽固件包校验」解耦，补充 Issue #27 离线与实包回归测试，重编 `sr7410_flash_b`、`sr7410-webflash` 及 `SR7410-SSH-Flasher.exe`。
- **⚡ 无线中断与网络/内存体验优化**：
  - 合入 [PR #30](https://github.com/OYang66/zte-sr7410-openwrt/pull/30) 在 `sr7410-woe` 异步加载 `ath12k` 后重申 `sr7410-irq-balance` 将 5G Wi-Fi IRQ 固定到 CPU1，并新增 `98-sr7410-irq-balance` net hotplug 兜底；
  - 修复 `adblock-fast` 生成的 `dnsmasq` 服务器列表在 IPv6 启用下的地址族参数，避免刷屏与超时；
  - 完善 OpenClash `SR7410_Optimize` 与 `openclash_custom_overwrite.sh`（Apple App Store CDN 直连规则、`fake-ip-filter`、`nameserver-policy` 与动态 WAN IPv4 DNS 跟随），并配置 Clash Go 运行时 `GOGC=35`、`GOMEMLIMIT=72MiB`（`geodata_loader='memconservative'`）释放约 40 MB 常驻内存；
  - 复用已实机验收的 `#2263` 统一内核重打包输出 `6B3 / 7B4 / 8B4` 全系列 `V5R36` 固件与 [MANIFEST-V5R36-2263.json](../MANIFEST-V5R36-2263.json)（`header_serial=42`）。

---

## V5R35 / Kernel #2263 保留 `z6b=1` 上行硬卸载修复 Wi-Fi 客户端同频互访（2026-12-31）

- **🔍 根因定位（[Issue #26](https://github.com/OYang66/zte-sr7410-openwrt/issues/26)）**：
  - 通过在 `SR7410` 实机临时验证 `ath12k` `WMI_VDEV_PARAM_INTRA_BSS_FWD=1`（`QCN9274` AP 固件仍将 STA→STA 帧经 `REO -> WOE NP1 -> SE` 送上交换引擎），排除 `ath12k` 单侧转发假说；进一步反汇编原厂驱动 `wltbl.ko`（`set_staid_v2_table` / `setIso_staid_table`）与 `dcdp.ko`（`wlan_offload_add_sta_entry`），确认 `SE SDT 0x6b` (`WifiStaidV2Table`) `rsp6b[7]` 实际位定义为 `BIT(7)=hit`、**`BIT(6)=isolation` (`staIsolation`)**、`BIT(5)=mode`、`BIT(4)=a4_conn`、`BIT(3)=mlo`。
  - 原 `#2262` 内核中 [zx279133-woe.c](../kernel-sources/drivers/net/ethernet/zte/zx279133-woe.c) 默认设置 `woe->sta_rsp6b_flags = 0x40;`，导致 5G 与 2.4G 所有已认证 STA 的硬件流表均带 `BIT(6)` 隔离位，触发 `SE` 引擎丢弃同频/同 PPU 客户端互访包（ARP / ICMP / mDNS / TCP）。
- **⚡ 进阶无损修复（保留 `z6b=1`、`np1_trap=0`）**：
  - 将 [zx279133-woe.c](../kernel-sources/drivers/net/ethernet/zte/zx279133-woe.c) 中 `woe->sta_rsp6b_flags` 默认值修改为 **`0x00`**（保留 `woe->rx_z6b_enable = woe_ul_offload` 即 `z6b=1` 满血上行硬卸载，不退回 `np1_trap=1` 软件路径），新增 ASan/UBSan 回归测试 [test_issue26_intrabss.py](../tests/test_issue26_intrabss.py) 与构建清单 [v5r35-2263/SOURCE.json](../kernel-build/v5r35-2263/SOURCE.json)。
  - 实机验证：`rsp6b=0x00` 且 `ul_offload: en=1 np1_trap=0 z6b=1` 下，**5G↔5G、2.4G↔2.4G、5G↔2.4G、Wi-Fi↔有线** 均实现 ARP (`rc=0`)、ICMP (`rc=0`) 与 mDNS 正常互通，且 `np1_ok` 增量为 `+0`、`rls_rec` 持续增长（确认零硬件加速回退），同时 `hairpin_mode=0`（OpenWrt `isolate='1'`）仍可正常阻断同 AP 互访。
- **📦 版本、实机验收与校验产物**：内核升级为 **`#2263`**，RootFS 升级为 **`V5R35`**（`v5r35-2263-full`、`header_serial=41`），同步生成并校验通过 `6B3 / 7B4 / 8B4` 全系列 FIT / Kernel / RootFS / Header / Web 镜像及 [MANIFEST-V5R35-2263.json](../MANIFEST-V5R35-2263.json)；并已在 `8B4` 实机完成保配置升级验收（冷启即生效 `rsp6b=0x00`、`z6b=1`、`mode 3`，`5G↔5G`、`2.4G↔2.4G`、`2.4G mDNS`、`5G↔2.4G`、OpenClash/光猫/PPPoE 原有配置完整保留）。

---

## V5R34 / Kernel #2262 8B4 不死 Web U-Boot 修复与三版本实机发布（2026-12-29）

- **🔧 根治 `V1.0.0.8B4.8000` Web U-Boot Issue 24 / 25 全链路故障**：
  - 在 [web_main.c](../uboot/src/web_recovery/web_main.c) 新增 IDM RX/TX DMA 与 DRAM 接收缓冲区的 D-cache invalidation / clean-invalidation 同步与物理内存边界保护，解决 `8B4` 下 ARP/DHCP/HTTP 与大包接收缓存一致性异常；
  - 新增统一编译脚本 [build.sh](../uboot/src/web_recovery/build.sh) 强制启用 `-ffixed-x18 -mgeneral-regs-only`，并在 `nat()` 中保存恢复 U-Boot 全局指针 `x18`，彻底消除 GCC 将 `x18` 分配给 `sha256_transform` 导致的 `POST /upload` 校验假死；在 [web_flash.c](../uboot/src/web_recovery/web_flash.c) 增加 CRC32 查表加速与分阶段校验串口回显。
- **🩹 修复 `8B4` B 槽 `/overlay` 预启动挂载拒绝**：
  - 更新 [80_mount_root](../files/lib/preinit/80_mount_root) `sr7410_bdata_admit()` 尺寸白名单新增 `16515072`（`0x00fc0000`，对应 `8B4` `mtd7` `rootfs_data`），修复实机冷启动后 `/` 只读与 `dropbear`/Wi-Fi 持久化失败问题，并同步重打包 `6B3 / 7B4 / 8B4` 三版 `V5R34` 固件。
- **✅ 真机 `V1.0.0.8B4.8000` 全链路实机验收通过**：
  - 按住 Reset 约 12~15 秒（红白交替闪烁）成功进入 `192.168.5.1` Web U-Boot，DHCP 分配 `192.168.5.2`，`POST /upload` 上传 `SR7410-WEB-8B4-V5R34.bin`（`59,637,840` 字节，23.55s `HTTP 200 OK`）原子写盘并自动冷启进入 `Linux ImmortalWrt 6.18.38+ #2262`，自动挂载读写 `/dev/mtdblock7` 至 `/overlay`、SSH (`dropbear`)、LuCI (`uhttpd`)、USB (`sda`)、双频 Wi-Fi 7 (`SR7410-5G` / `SR7410-2.4G`)、`zx279133-woe` `mode 3` 与 `sr7410-switch-stock --check-json` 均通过实测；解除 [web_qualification.h](../tools/sr7410-ssh-flasher/native/web_qualification.h)、[ssh_flasher.py](../tools/sr7410-ssh-flasher/ssh_flasher.py) 及 GUI 中的 `8B4` 安装门禁并重编 `SR7410-SSH-Flasher.exe`。
- **⚡ 统一 `#2262` 内核与 PR #19-#22 合入**：
  - 合入 `zx279133-woe` `wiphy_lock` 下直接比对 `wiphy_dev` 与 `wifi_dev`（修复 WOE 自动绑定与热插拔重绑）、`ath12k` `fw_stats` 退避及 `STA vdev_id`（`PR #21`）、NPU RLS/ZCAM 与 BSS 清理修复（`PR #22`）及原生 `33 dBm` `reg.c`。

---

## V5R33 / Kernel #2261 高并发实时连接页 `rpcd` 停服修复与同步加固（2026-12-27）

- **🩹 修复 P2P 万级连接下打开 LuCI「实时连接」页触发 `rpcd` crash loop 停服**：
  - 针对 [issue #17 新反馈](https://github.com/OYang66/zte-sr7410-openwrt/issues/17#issuecomment-8100307452)，新增有界连接表采样模块 [sr7410_conntrack.uc](../files/usr/share/ucode/luci/sr7410_conntrack.uc)：单次最多返回 `256` 条、扫描上限 `2048` 行、单次处理时间预算 `200 ms`、条目 JSON 预算 `96 KiB`、`10s` 内共享缓存、读取异常清空结果并关闭句柄，且不再回退执行无界 `conntrack -L` 全量 dump（完整说明见 [RPCD-CONNTRACK-FIX.md](RPCD-CONNTRACK-FIX.md)）；
  - 更新 [connections.js](../files/www/luci-static/resources/view/status/connections.js) 将轮询由 `3s` 放宽至 `10s`，隐藏标签页自动暂停，增加 `try/finally` 单请求互斥锁并显示全表追踪总数与采样提示；
  - 修复 [luci](../files/usr/share/rpcd/ucode/luci) `getRealtimeStats` 中 `luci-bwc` 管道 `fd.close()` 缺失问题；
  - [rpcd](../files/etc/init.d/rpcd) 配置 `respawn 3600 10 0` 退避兜底，并新增 [S11sr7410-rpcd-assets](../files/etc/init.d/sr7410-rpcd-assets) / [sr7410-rpcd-sync](../files/usr/libexec/sr7410-rpcd-sync) 与 `S12sr7410-rom-sync` 联动原子刷新受管 RPC/前端文件（保留用户密码、UCI 网络与会话配置）。
- **📦 升级区分与校验**：内核沿用已统一的 `#2261`（零内核/ABI 变更），版本号升至 **`V5R33`**（`v5r33-2261-full`、`header_serial=38`），已刷 `V5R32` 及更早版本用户可在后台 **系统 → 备份与升级** 直接在线检测到新版。（高并发 P2P 长期实机复测仍待实际设备验收。）

---

## V5R32 / Kernel #2261 IPv6 多表与 ABI 修复、8B4 不死 Web U-Boot 及网络稳定性收敛（2026-12-26）

- **🔧 Issue #17 IPv6 分片崩溃根因修复与多路由表支持（`#2261`）**：
  - 针对 [issue #17](https://github.com/OYang66/zte-sr7410-openwrt/issues/17) 排查并确认 `V5R31` 中 `nf_defrag_ipv6.ko` 与 `Image` 的 `inet6_dev.stats.ipv6` 结构体偏移错配（`928/0x3a0` vs `944/0x3b0`），基于完整 [sr7410-kernel-2261.config](../configs/sr7410-kernel-2261.config) 统一重编 `Image`、全部 201 个树内 `.ko` 模块（补齐此前缺失的 52 个模块）及外部模块（`nft_fullcone`、`sr7410_bfw`、`sr7410_uboot_env` + 33 dBm `ath12k` 变体），离线偏移探针验证全部对齐至 `944`。
  - 正式开启 **`CONFIG_IPV6_MULTIPLE_TABLES=y`**、**`CONFIG_IPV6_SUBTREES=y`**、**`CONFIG_NF_TABLES_INET=y`**，内建 `fib6_rules_init / fib6_rule_lookup`，支持 `ip -6 rule`、多 WAN IPv6 分流及 `llGNework / Open-Box sing-box` IPv6 TUN 规则，同时恢复 `dhcp` 中 IPv6 `dhcpv6 / ra / ndp` `relay`。（真机双 WAN IPv6 P2P 压测与 TUN 插件全流程待实机反馈复测。）
- **🛡️ 原厂 `V1.0.0.8B4.8000` 专属不死 Web U-Boot 与三版本统一打包**：
  - 逆向校验 `8B4` 原厂 BL2 (`bootloader.bin`) 与 U-Boot 函数偏移，新增 `TARGET_8B4` 构建出 **`UBOOT-B-PREFIX-WEB-8B4.bin`**（1.5 MiB，GF(2) 尾部补偿使 CRC32 保持 `0x955e3c9c`，SHA-256 `159fcc3e...`）。
  - 更新 `sr7410-webflash`、`sr7410_flash_b`、`SR7410-SSH-Flasher.exe` 及 V5R32 发布包，正式输出 `SR7410-WEB-8B4-V5R32.bin` 与 80 MiB `B-FINAL-V5R32-8B4.raw`；离线二进制与仿真测试全部通过，**真实 `8B4` 物理机冷启动与 Reset 恢复页待实体机首测验收**。
- **🌐 20 小时运行复盘与网络/无线/电视流媒体优化**：
  - 优化 `adblock-fast` 与 `OpenClash` 白名单/规则（修正部分网站/论坛触发人机验证与掉登录、移动端 GitHub 图片/资源加载、`muse.ai` 与腾讯视频缓冲卡顿）；
  - 双频 Wi-Fi 默认设 `wpa_group_rekey '0'` 防组密钥重协商抖动，版本升至 **`V5R32`**（`v5r32-2261-full`、`header_serial=37`）。

---

## V5R31 / Kernel #2260 WOE 高吞吐缓冲池扩容与 NAPI 稳定性补强（2026-12-24）

- **⚙️ WOE 高吞吐缓冲与批量回收优化（`r38`）**：
  - 将 `zx279133-woe` 发送缓冲池 `woe_tx_bufs` 与默认 `woe_tx_budget` 从 `1024` 扩容至 **`4096`**（每频段 8 MiB），降低高并发 Wi-Fi 下行时的描述符/缓冲饥饿；
  - `ath12k` TCL0 发送环扩容至 **`8192`**，并收紧 `HAL_WBM2SW_RELEASE` 环 0 中断聚合阈值（`intr_batch_cntr_thres_entries = 128`、`intr_timer_thres_us = 500`）；
  - 新增并导出内核批量回收接口 `zx279133_woe_tx_reclaim_batch()`，`ath12k_dp_tx_completion_handler` 环 0 攒批（最多 128 个缓冲）单次加锁/单次 MMIO 归还，跳过逐包写入 `tx_status[]`；
  - `zx279133_qmg_prepare()` 对齐原厂 `QMG/RED` 水位（`QMG_WOE_RED_WATERMARK = 0x3e00`、`QMG_WATERMARK = 0x4bb8 | 0x4fa0` 等），压测期间 RED 队列实现 0 丢包；`sysctl` `net.core.netdev_budget` 保持 `600`。
- **🩹 修复 `zx279133_woe_rls_poll` NAPI 完成返回值竞态警告（`r39`）**：
  - 修复此前当 `more == false` 且 `total >= budget` 时 `napi_complete_done` 与函数返回值不一致导致的 `lan1: Budget exhausted after napi rescheduled` 及 `list_add double add` 内核警告，统一使用 `work_done = min_t(int, total, budget > 0 ? budget - 1 : 0)` 完成摘链并返回。
- **📦 升级区分与版本标识**：版本号升至 **`V5R31`**（Release 标签 `v5r31-2260-full`、`header_serial=36`），所有 `V5R30` 及更早版本用户可通过后台 **系统 → 备份与升级** 在线检测到新版本。

---

## V5R30 / Kernel #2260 Wi-Fi 上下行硬件加速、OpenClash 防死循环自救与全链路调优

- **🚀 Wi-Fi 上下行双向硬件加速（Track 2 WOE + `ath12k` + ZTE NPU）**：
  - 在 Kernel `#2260` 中打通 `ZX279133` WOE/NPU 与高通 `ath12k`（`QCN9274`）双向直通路径：下行 `WOE TX`（修复原厂 SDT `0x65/0x68/0x6b/0x6e` AP `mode=0` 与 `np2_tx` 回退直发）+ 上行 `z6b=1` IDM RLS 硬卸载，由 `S96sr7410-woe` 在网络与 `eth0`/PPU 初始化完成后自动激活 `mode 3`，并提供 `/usr/sbin/sr7410-woe-lab`（支持 `status / enable / disable / off`）。
  - 在 ~49k pps 无线硬件加速转发期间 CPU 空闲率仍高达 `93.3%`，Wi-Fi 6/7 高速测速实测多轮稳定 `1433 ~ 1523.28 Mbps`；同步保留并完善 `33 dBm` 监管上限解锁（2.4G `30 dBm` / 5G `29 dBm`）及安全回退开关。
- **🛡️ OpenClash 高负载防重启死循环保护与概览提速**：
  - 新增 `/usr/sbin/sr7410-openclash-guard`（`S18`/`K01`）与 `sr7410-feature-guard` 协同，Non-TUN（Fake-IP / Redirect / TProxy）模式下直连流量可安全保留 NPU/WOE 硬件加速；`openclash_watchdog.sh` 在可用内存低于 80 MiB 时抑制峰值线程并发；`uhttpd` `max_requests` 提升至 `50`，显著加快 LuCI 概览页首次并发加载。
- **🛒 软件包市场 + USB 存储 / Extroot 扩容 / `nlbwmon` / 升级防回退与内核调优**：
  - 集成 **LuCI 软件包市场（`luci-app-package-manager` + 中文包）** 与洁净 APK 软件源，插件按需在线安装；保留并打通 **USB 3.0 双模式 Extroot 扩容**，插盘即可扩展安装空间安装海量第三方插件；补全 `usb-storage.ko`、`uas.ko`、`crc16.ko`、`mbcache.ko`、`jbd2.ko`、`ext4.ko`（与 `#2260` ABI 对齐）及 `05-sr7410-usb-ext4` 自动加载，并从 `modules.builtin` 清理重名内置条目以消除 `modprobe` 重复告警；恢复 `/etc/rc.d/S60nlbwmon` 解决带宽监控空白报错。
  - 新增 `/lib/upgrade/sr7410-cpu.sh` 升级前清理钩子，防止 `sysupgrade` 保留配置升级后误触发 `sr7410-cpu` `unclean_restart` 降回 `1.0 GHz`；DTB 增补 `78°C passive` / `92°C hot` 温控降频保护；`sr7410-irq-balance` 将 `zx279133-idm-rls` 绑定 CPU0；`sysctl` `net.core.netdev_budget` 调整为 `400`（`V5R31` 中恢复 `600`）。

---

## V5R29 修复在线升级后版本号与系统组件被旧 Overlay / USB Extroot 遮蔽问题（2026-12-20）

- **修复升级后「当前版本」仍显示旧版本（如 `V5R17`）问题**：
  - [sr7410-ota](../files/usr/sbin/sr7410-ota) 的 `current_version_json()` 优先读取只读 ROM 中的 `/rom/etc/sr7410-version`，不再被历史 `/overlay` 或 USB Extroot（`/dev/sda1`）中残留的旧 `/etc/sr7410-version` 误导；
  - 新增 [sr7410-rom-sync](../files/etc/init.d/sr7410-rom-sync)（`START=12`）：当检测到 `/rom` 固件指纹变更时，自动将 `/etc/sr7410-version`、`sr7410-ota`、`sr7410-webflash`、`sr7410-switch-stock`、`platform.sh`、`sr7410_system`、`sr7410-wifi-txpower` 等系统受管文件从 `/rom` 同步刷新至运行层（全程不动用户配置、密码、OpenClash 配置及在线热补丁）。
- **完整包含 V5R28 Wi-Fi 功率上限解锁（5G 29 dBm / 2.4G 30 dBm）、无损切回原厂保留不死 U-Boot 与保留配置升级修复**。

---

## V5R28 全面解锁 Wi-Fi 发射功率上限（5G 29 dBm / 2.4G 30 dBm）、无损切回原厂与保留配置升级（2026-12-20）

- **🔥 解锁 Wi-Fi 2.4G / 5G 发射功率上限（监管上限 `33 dBm`，大幅提升穿墙与远距吞吐）**：
  - 在不改动原厂 `Image` 与 `/rom/lib/modules/6.18.38+/ath12k.ko`（保持 `preinit` 完整性校验）的前提下，新增 [build_ath12k_33dbm.py](../scripts/build_ath12k_33dbm.py) 生成 `ath12k-2258-33dbm.ko`（在 `ath12k_reg_build_regd()` 处仅精准修改 4 字节将 CN 区域监管功率上限解锁至 **`33 dBm` / `2000 mW`**），并由 [sr7410-wifi-txpower](../files/etc/init.d/sr7410-wifi-txpower)（`START=08`）在 `S10boot` 加载驱动前完成哈希校验并安全 `mount --bind` 生效（支持 `/etc/init.d/sr7410-wifi-txpower disable && reboot` 一键回退原厂功耗限制）；
  - 实机开启后（受硬件校准表与板级安全限幅保护）：**2.4GHz（CH1 `EHT20`）实际发射功率从 `20.00 dBm` 提升至 `30.00 dBm`（`1000 mW`）**，**5GHz（CH36 `EHT160`）实际发射功率提升至 `29.00 dBm`（`~794 mW`）**，全部 CN 可用信道监管上限统一开放至 `33.0 dBm`；配合 `1.4 GHz` 与双核基线，Wi-Fi 6 160MHz 终端外网实测突破至 **`1405.23 Mbps`**（Ping `10 ms`）。
- **承接并整合 V5R27 无损切回原厂（保留不死 Web U-Boot）、保留配置升级修复与 5GHz 防负优化红线**：
  - 支持 `sr7410_uboot_env.ko` + `sr7410-switch-stock` 无损切回原厂 A 槽（保留不死 Web U-Boot），修复 `libfstools` `fstools-shared-overlay` 下保留配置升级暂存逻辑，并固化 `1405 Mbps` 5GHz 高吞吐防回退基线。

---

## V5R27 无损切回原厂（保留不死 U-Boot）、保留配置升级修复与 5GHz 高吞吐防回退红线（2026-12-20）

- **支持「切回原厂 A 槽并保留不死 Web U-Boot」无损双系统切换**：
  - 新增受保护内核围栏模块 [sr7410_uboot_env.c](../src/webflash/sr7410_uboot_env.c)（`sr7410_uboot_env.ko`）：仅在校验 `bootloader` 与 `b_header` 同一 SPI-NAND 主设备与擦除几何后，按需瞬态暴露 `[0x00080000, 0x000a0000)` 单个 128 KiB `u-boot-env` 分区，**SPL（`[0..0x40000)`）、保留保护块、射频校准及 B 槽 1.5 MiB 不死 Web U-Boot 前缀全程物理隔离**；
  - 扩展 [sr7410_webflash.c](../src/webflash/sr7410_webflash.c) 新增 `boot-target get / set <stock|openwrt>`（IEEE CRC32 校验、回读比对与失败自动回滚）；
  - 重构 [sr7410-switch-stock](../files/usr/sbin/sr7410-switch-stock)、[sr7410_system](../files/usr/share/rpcd/ucode/sr7410_system) 与 LuCI 页面 [switch-stock.js](../files/www/luci-static/resources/view/system/switch-stock.js)：默认提供「切回原厂（保留不死 Web U-Boot · 推荐）」，通过写入 `sr7410_boot=stock` 直接进入原厂 A 槽且不擦除 `b_header`（通电按住 Reset 键仍可进入 `http://192.168.5.1/` 切回 ImmortalWrt）；同时独立保留「彻底卸载不死 Web U-Boot（擦除 `b_header` 恢复纯原厂）」危险入口。
- **修复「保留本机配置」固件升级（`libfstools` `fstools-shared-overlay` 兼容）与 OTA 刷写失败可观测性**：
  - 修复 [sr7410_webflash.c](../src/webflash/sr7410_webflash.c) `stage_overlay_dir()` 与 `mount_jffs2_rw()`：将备份 `sysupgrade.tgz` 暂存于 `.owrt/sysupgrade.tgz`（而非 `.owrt/upper/sysupgrade.tgz`），同步更新新 SquashFS 96 字节 `.owrt/.rom_id` 与 `.owrt/.fs_state -> 2`（防止首启触发 `zte-overlay-rescue` 清空 `.owrt` 或 `overlay_delete` 删掉白名单），清理残留 `etc/config/fstab` / `upper`，并对旧版默认初始化脚本写入 overlay whiteout；`mount_jffs2_rw()` 增加 `EBUSY` 场景 `MS_RDONLY -> MS_REMOUNT` 回退；
  - [platform.sh](../files/lib/upgrade/platform.sh) 在 RAMFS 中补全 `/dev/mtdblockN` 节点并在 `UPGRADE_BACKUP` 为空/缺失时中止刷写；[sr7410-extra](../files/lib/upgrade/keep.d/sr7410-extra) 补充保留 `/etc/sysupgrade.conf`；[sr7410-ota](../files/usr/sbin/sr7410-ota) 新增 `_worker_flash` 捕获 `sysupgrade` 进入 `stage2` 前的错误并写入状态文件。
- **5GHz Wi-Fi 1405 Mbps 黄金基线与防负优化红线归档**：
  - 新增 [WIFI-THROUGHPUT-GUARDRAILS.md](WIFI-THROUGHPUT-GUARDRAILS.md)，固化 `packet_steering='2'`、`steering_flows='2048'`、`sr7410-irq-balance` 双核隔离与默认 `mq + fq_codel 5ms` 基线，严防重复引入单核 RPS/IRQ/GRO 负优化。

---

## V5R26 CPU 五档超频合入验收、AdBlock Fast 与网络测速深度优化（2026-12-19）

- **CPU 五档超频控制 + 硬件看门狗护栏正式合入并完成实机完整验收**：
  - `V5R26` 内核保留原 Foresee `#2258` 稳定 Linux `Image`（零内核模块 ABI 改动），正式启用 [sr7410-overclock.dts](../dts/sr7410-overclock.dts) 设备树：**开机默认始终以安全的 `1.0 GHz` 启动**，启用硬件 `watchdog0`（30s 超时）并在 LuCI「系统 → CPU 超频」开放 `1.0 / 1.1 / 1.2 / 1.3 / 1.4 GHz` 按需选择（受 `/etc/sr7410-cpu/state` 异常重启自动回退保护；因主板 PWM `vcc0v8_a53` 上限为 `0.881 V` 及驱动 PLL 查表限制，最高支持 `1.4 GHz`，不支持 `2 GHz`）；
  - **7B4 实机实测数据**：`256 MiB` 单线程 SHA-256 由 `10.29 s`（`1.0 GHz`）缩短至 `7.39 s`（`1.4 GHz`，提速 `+39.2%`）；路由器本机全球网测下行由 `824.60 Mbps` 升至 **`1016.06 Mbps`**（峰值 `1060.89 Mbps`）；终端直测下行 **`1344.48 Mbps`**、延迟 `6 ms`；`1.4 GHz` 下连续 `66 s` 双核 100% 满载烤机无死机/重启，最高温 **`47.9 °C`**。
- **AdBlock Fast DNS 去广告 + OpenClash / Google Play / GitHub 链路优化**：
  - 新增并默认配置 [adblock-fast](../files/etc/config/adblock-fast)（`anti-AD` + `AdAway` + `Yoyo`，`compressed_cache=1` 不膨胀 `/overlay`，每日 `04:00` 自动更新，内置 Google Play CDN 与国内测速域名白名单）；
  - 新增 [SR7410_Optimize](../files/etc/openclash/overwrite/SR7410_Optimize)、[openclash_custom_overwrite.sh](../files/etc/openclash/custom/openclash_custom_overwrite.sh) 与 [99-z-sr7410-netopt-v26](../files/etc/uci-defaults/99-z-sr7410-netopt-v26)，修复 UTF-8 策略组名兼容、自动将国内测速域名直连分流、优化 Google Play 与移动端 GitHub 访问链路。
- **测速提示完善、Wi-Fi 160MHz 默认与服务异步状态确认修复**：
  - [sr7410-speedtest.js](../files/www/luci-static/resources/view/network/sr7410-speedtest.js) 增加「路由器本机 CPU 收发不走 NPU 硬件卸载」的明确提示；`taier-speedtest` 增加调度入口 `https://down.cnspeedtest.cn:8043` 与响应校验；
  - `files/etc/config/wireless` 5G 默认改为 `channel '36'` / `EHT160` 并为双频设置 `wpa_group_rekey '86400'`；[sr7410-irq-balance](../files/etc/init.d/sr7410-irq-balance) 优化 `zx279133-idm-local` 亲和力；[sr7410_extra](../files/usr/share/rpcd/ucode/sr7410_extra) 修复 Homebox/iperf3 服务状态异步收敛。
- **⚠️ 插件使用提示**：去广告（AdBlock Fast）、OpenClash 以及其他自行安装的插件均可能占用额外 CPU/内存或介入 DNS/转发路径，**可能影响网速上限、网络延迟或部分站点/应用稳定性**，请根据个人需要自行判断取舍。

---

## 超频内核设备树与 RAM 测试 FIT（2026-12-19，早期离线阶段存档）

- 新增 `sr7410-overclock.dts`，恢复 1.1～1.4 GHz 工作点与历史电压参数，保持 1.0 GHz 默认/挂起频率，启用 watchdog0、30 秒超时；稳定版设备树不变。
- 已核实时钟驱动原有高频 PLL 支持与实机 userspace 默认 governor；保留原 #2258 Image，生成两机型 RAM-test FIT，只替换设备树及 FDT SHA256，不改变无线/NPU/USB 模块 ABI。
- 17 项内核/DTB/FIT 测试、真实产物属性/哈希校验通过；原有 74 项 DTC 警告未增加。未重启、未刷入、未实机超频，不提供可直接 Web 升级的固件；详见 [CPU-OVERCLOCK-KERNEL.md](CPU-OVERCLOCK-KERNEL.md)。

---

## CPU 五档控制与异常重启回退（2026-12-19，本地热更新）

- 新增「系统 → CPU 超频」页面、独立只读/写 ACL 和 `luci.sr7410-cpu` 原生 RPC，可显示 1.0、1.1、1.2、1.3、1.4 GHz 五档并读回实际频率。
- 先以 1.0 GHz 启动；高频前原子落盘异常标记并 sync。异常重启后保存并回退 1.0 GHz，不循环重试；正常关机先降频，再清除标记并保留选择。写入/恢复失败不报告成功。
- 当前实机仅有最高 1.0 GHz 工作点且硬件看门狗离线，后台禁止启用 1.1～1.4 GHz。已热安装并验证真实 RPC，但未刷入新内核、未实机超频或制造卡死重启。
- 14 项 CPU UI、59 项计数运行时断言、19 项原生 RPC 断言通过；浏览器预览被平台服务错误阻断。完整机制、证据与局限见 [CPU-OVERCLOCK.md](CPU-OVERCLOCK.md)。本项不改变最新公开完整固件 V5R25 的版本号。

---

## V5R25 OTA 取消下载彻底终止进程与锁释放修复（2026-12-16）

- **修复取消下载后残留进程继续占用锁、阻塞本地上传固件问题**：[sr7410-ota](../files/usr/sbin/sr7410-ota) 的 `cmd_cancel()` 改用先置 `cancel.flag` 再在杀父进程前递归枚举整棵进程树及所有持有 `work.lock` / `firmware.bin*` 文件描述符的进程，依次 `TERM → 等待 → KILL` 彻底清理，并确认 `work.lock` 真正解锁后才重置 `idle` 状态与返回成功。
- **前端取消状态反馈与上传前门禁拦截**：[flash.js](../files/www/luci-static/resources/view/system/flash.js) 点击「取消下载」时禁用按钮并校验后端返回结果，点击「本地上传刷写固件…」时若存在进行中的下载或校验任务会在上传前立即拦截提示，避免耗时上传后报错；同步新增 [test_ota_cancel.sh](../tests/test_ota_cancel.sh) 与 [test_flash_ui.cjs](../tests/test_flash_ui.cjs) 回归用例。

---

## V5R24 Ksmbd Samba 共享配置与 Netlink ABI 彻底修复（2026-12-16）

- **修复 LuCI 写入 ksmbd 共享配置未生效问题**：[sr7410_extra](../files/usr/share/rpcd/ucode/sr7410_extra) 将共享节类型由 `sambashare` 更正为 `/etc/init.d/ksmbd` 识别的 `share`，补齐 `writeable`、`browseable=yes`、`force_root=1` 及 `ksmbd.@globals[0].allow_guest_ipc=1`，并同步扩展 [test_usb_rpc.sh](../tests/test_usb_rpc.sh) 校验。
- **修复 `ksmbd.ko` 与 `#2258` 内核 `sk_buff` 偏移错位导致的 SMB3 登录超时问题**：关闭与 `#2258` 实机内核不一致的 `CONFIG_IPV6_SIT` / `CONFIG_IPV6_NDISC_NODETYPE`，对齐 `struct sk_buff` 的 `tail`（`180`）与 `end`（`184`）偏移并重编 `ksmbd.ko`，解决内核 `genlmsg_end()` 将 `nlmsg_len` 误算为 `320` 导致用户态 `ksmbd.mountd` 丢弃登录请求、Windows 客户端超时报系统错误 `86` 的问题；已在 Windows 11 实机免密挂载并验证 `\\192.168.5.1\SR7410-USB` 读写删全流程通过。

---

## V5R23 OpenClash 自启修复、Overlay 防回滚与 USB 状态超时放宽（2026-12-16）

- **OpenClash 开机自启与启停体验修复**：[openclash.lua](../files/usr/lib/lua/luci/controller/openclash.lua) 在页面点击启动/重启时同步确保 `S99openclash` 自启链接并异步启动防止 XHR 阻塞超时；[99-sr7410-openclash-wan](../files/etc/hotplug.d/iface/99-sr7410-openclash-wan) 与 [99-sr7410-opt-defaults](../files/etc/uci-defaults/99-sr7410-opt-defaults) 在 `enable='1'` 时同步自启并确保 `clash` 未运行时直接拉起。
- **叠加更新防回滚保护**：[sr7410-nat](../files/etc/init.d/sr7410-nat)、[sr7410-usb](../files/etc/init.d/sr7410-usb) 与 [apply_overlay.sh](../scripts/apply_overlay.sh) 增加 `/etc/sr7410-overlay-stamp` `/rom` 指纹校验，避免在线热叠加配合 USB Extroot 重启后将新版扩展回滚为旧 `/rom` 文件导致 `fw4` 规则异常。
- **USB 扩容前端状态轮询超时放宽**：[sr7410-usb-share.js](../files/www/luci-static/resources/view/services/sr7410-usb-share.js) 将 `readUsbStatus` 超时由 `8000ms` 放宽至 `20000ms`，避免慢速 USB 2.0 U 盘分区格式化期间误报超时。

---

## V5R22 Ksmbd Samba 运行库补齐与 LuCI 双模式 USB 扩容（2026-12-15）

- **修复 Ksmbd（Samba 文件共享）无法启动监听 445 端口问题**：补齐 `ksmbd.tools` / `ksmbd.mountd` 所需的 `libnl-3.so.200`（`libnl-core200`）与 `libnl-genl-3.so.200`（`libnl-genl200`），解决挂载硬盘后 Samba 服务无法运行与共享失败问题。
- **新增 LuCI 后台「USB 系统空间扩容（Extroot · 双模式可选）」**：
  - 集成 `sfdisk`、`mke2fs`（`mkfs.ext4`）、`e2fsck` 与 `mkfs.exfat`；
  - 支持 **模式一（清空整盘按指定 GiB 拆分为 `ext4` 扩容 + 剩余空间 `exFAT` 共享）** 与 **模式二（仅格式化指定独立分区为 `ext4` 扩容，保留同盘其他分区）**，外加 **一键关闭扩容（退回机内闪存）**；
  - 在 `sr7410-usb` 中同步将 `fstab` 写入内置 `mtd7` `rootfs_data`（解决 SR7410 `.owrt` 共享覆写与 `/sbin/block extroot` 早期查找路径差异），并受单实例 `flock` 与二次风险确认门禁保护。

---

## V5R21 OpenClash 与移动硬盘稳定性专项修复（2026-12-15）

- **OpenClash `/overlay` 写满、关闭死锁与断网恢复修复**：
  - 修复 [openclash](../files/etc/init.d/openclash) `start_run_core()` 及覆写脚本对 ROM 等价文件执行 `chown`/`chmod` 引发 OverlayFS Copy-Up，避免 `clash_meta`（`13.38 MB`）被复制进 `/overlay` 写爆闪存；
  - 修复 `start_fail()` 重入 `procd_lock` 死锁与 `redirect_dns=0` 时跳过清理 `dhcp.@dnsmasq[0]` 的漏洞，并在 [openclash.lua](../files/usr/lib/lua/luci/controller/openclash.lua) 中将关闭动作改为无阻塞终止与 DNS/fw4 规则强制还原，防止点击关闭后整机断网。
- **USB 机械移动硬盘唤醒超时与 NTFS/exFAT 挂载增强**：
  - [sr7410-usb](../files/usr/sbin/sr7410-usb) 将 `blkid -p` 探测超时从 `5s` 放宽至 `15s`、`mount`/`umount` 超时从 `15s` 放宽至 `30s`，解决 500GB 机械硬盘休眠起转耗时较长被误判超时导致未能进入挂载流程的问题；
  - 为 `ntfs3`、`exfat` 与 `vfat` 统一传入 `-o iocharset=utf8` 确保中文文件名兼容；当 `ntfs3` 挂载失败时读取 `dmesg` 内核真实拒绝原因，若存在 Windows 脏标记直接提示执行 `chkdsk /f`。

---

## V5R20 综合优化修复与后台在线更新（2026-12-14）

- **路由器后台安全刷写固件 + 不死 U-Boot 内核硬围栏 + GitHub 在线更新**：
  - 新增内核硬围栏模块 [sr7410_bfw.c](../src/webflash/sr7410_bfw.c)（`sr7410_bfw.ko`，`6.18.38+` / `0x2c0` 全 ABI 对齐），平时不加载，仅在 OpenWrt 原生 RAMFS `stage2` 刷写瞬间动态注册从 `0x05980000` 起始的 `b_firmware` 分区，在内核层物理隔离 `mtd0..mtd4`（原厂引导/ART/A 槽）与前 1.5 MiB 不死 Web U-Boot（`0x05800000..0x05980000`）；
  - 新增静态 ARM64 校验与原子刷写工具 [sr7410_webflash.c](../src/webflash/sr7410_webflash.c)（`sr7410-webflash`），支持 `SR74WEB1` 单文件包全量 SHA-256 / IEEE CRC32 / 6B3-7B4 机型交叉校验、坏块扫描、Header-Last 原子事务、写后回读校验、U-Boot 前缀零漂移复核，并强制拒绝在运行中的 SquashFS 上直接刷写；
  - 接入 OpenWrt 原生 [platform.sh](../files/lib/upgrade/platform.sh)、[sr7410-extra](../files/lib/upgrade/keep.d/sr7410-extra) 与受保护的 [99zz-sr7410-optimized-defaults](../files/etc/uci-defaults/99zz-sr7410-optimized-defaults)（保留本机配置升级时自动清理旧 Overlay 残余并屏蔽旧 ROM 默认覆写脚本，确保网口/WAN/PPPoE/Wi-Fi/Mesh/OpenClash/NAT/密码 100% 保留）；
  - 新增 GitHub Releases 在线检测与异步下载校验控制器 [sr7410-ota](../files/usr/sbin/sr7410-ota) 并直接整合进系统原生「系统 → 备份与升级」页面 [flash.js](../files/www/luci-static/resources/view/system/flash.js)（避免重复页面），默认对接 `OYang66/zte-sr7410-openwrt`（支持自定义仓库与加速镜像前缀），自动匹配本机 `6B3`/`7B4` 固件包并常驻展示「保留本机配置」选项。
- **外挂内核模块全结构体 ABI 对齐修复（彻底解决 U 盘挂载触发内核 Oops 重启）**：
  - 通过反汇编 `#2258` 实机 `Image` 与比对 `/sys/kernel/slab/*/object_size`，补齐缺失的 `MEMCG` / `BLK_CGROUP` / `CGROUP_WRITEBACK`、`CFS_BANDWIDTH` / `CGROUP_SCHED` / `CPUSETS` / `CGROUP_PIDS` / `CGROUP_RDMA` / `CGROUP_BPF`、`KVM` / `PREEMPT_NOTIFIERS` / `SCHED_DEBUG` / `TASKS_TRACE_RCU`、`IO_URING` / `FANOTIFY` / `MPTCP` / `SKB_EXTENSIONS` 与 `NODES_SHIFT=1` / `SLAB_FREELIST_HARDENED=n`，验证 26/26 核心结构体尺寸与偏移（含 `inode=600`、`bio=112`、`task_struct=3904`、`cred=1704`、`stack_canary=1240`）100% 字节级一致后重编全部外挂 `.ko`，彻底修复 FAT32 挂载触发 `fat_init_fs_context` Oops 重启问题；已在实机完成 `mount -> 中文目录查看 -> umount -> remount` 全闭环验证（零 Oops、零重启）。
- **Wi-Fi 智能信道体检与同频抗干扰优化（整合进「网络 → Wi-Fi 高级特性」）**：
  - 新增后端引擎 [sr7410-wifi-opt](../files/usr/sbin/sr7410-wifi-opt)，扩展 [sr7410_wifi_adv](../files/usr/share/rpcd/ucode/sr7410_wifi_adv) RPC 与 [wifi-advanced.js](../files/www/luci-static/resources/view/network/wifi-advanced.js) 界面：实时展示 2.4G/5G 空口占用率、底噪、功率上限、BSS Color 与客户端信号；一键扫描周边同频/邻频邻居 AP（含中文 SSID 解码与同 SSID 兄弟路由识别）并对候选信道评分；
  - 2.4G 在 `1 / 6 / 11` 互不重叠信道间避让拥堵并保持智能家居兼容；5G 支持「极速 160MHz + 前导码打孔」与「强穿墙高功率 80MHz（高频 149~161，法规上限 33 dBm，免 DFS）」策略切换；同频宽切换优先采用 802.11h CSA 无感切信道，支持每日低峰定时自动巡检（含 4 小时冷却防抖动保护）。
- **ZTE Mesh 深度优化**：中文 UTF-8 SSID 全链路兼容、实际型号核实展示、从节点 LAN 状态灯修复及子路由指示灯远程开关全链路修复，详见 [MESH-OPTIMIZATION.md](MESH-OPTIMIZATION.md)。
- **Fullcone NAT 与 USB 管理全链路加固**：
  - `sr7410-fullcone-apply` 改用有界阻塞锁避免静默跳过，`fw4 check` 失败时回滚配置；`check_zone_network()` 放行 `wan` 区域内显式配置 `defaultroute='0'` 且无默认路由的辅助管理接口（如光猫管理口 `modem`），避免误判为多 WAN；
  - `sr7410-usb` 显式传递 `vfat -o iocharset=utf8`、增强跨 shell 僵尸子进程检查并使用 `readlink -f` 兼容 OpenWrt `/var -> /tmp` 软链；`sr7410_extra` 补充 `procd` 异步收敛等待与 DHCP 子路由 `ubus` 动态 `lan_ip` 回退；`sr7410-usb-share.js` 刷新后同步回显开关与 LAN 地址；
  - `sr7410-status-led` 改用 `flock` 防重入锁并优化轮询间隔；`luci.zte-mesh` 规范化 `-0` 并保留非 ASCII 同步消息；同步完善 `apply_overlay.sh`、`repack_optimized_rootfs.sh`、`package_stable_firmware.py` 门禁。

---

## USB 管理路径修复（2026-12-13，本地源码候选）

- 新增 `sr7410-usb` 管理 helper；状态只读 sysfs/mountinfo/tmpfs 缓存，未知文件系统设备不再丢失，取消自动 `blkid/df`。
- 显式识别/挂载/卸载返回任务编号，由后台 worker 执行；全局文件锁、设备身份绑定及后置挂载表确认，期限超时报告未知并保留锁直到底层进程真正退出，不强杀、不盲目重试、不强制/懒卸载。
- 前端区分接受与完成，阻止重复提交和旧状态覆盖；Samba/FTP 传播命令、配置写入及辅助进程检查错误，安全引用共享参数，局部 UCI 失败回滚自身节；不把进程存在宣称为共享访问已验收。
- 登记 S18 ROM 恢复与新版本化 uci-defaults；保留配置只刷新项目管理文件，不启动磁盘探测。已有 V5R19 镜像未修改，本轮未重包新镜像。
- 测试和局限见 [USB-MANAGEMENT-FIX.md](USB-MANAGEMENT-FIX.md)。管理路径修复不证明测试者硬盘死机或 Windows USB 网卡消失已解决；未部署、重启、刷机或上传 Git。

---

## V5R19-NAT-Fix：Fullcone 启动与真实状态（2026-12-13，本地待验收）

- S18 在 firewall 前刷新项目管理的旧 Overlay 程序，备份并移走可识别的旧持久 Fullcone include；新增版本化首次启动入口。
- 标准 fw4 事务先完成，script include 再校验并原子应用 IPv4 UDP Fullcone；失败仅清理自己的规则，保留标准 NAT，回退失败明确报错。
- 入站规则在标准端口转发之后，出站在 masquerade 之前；采用实际主 WAN L3 设备，不固定地址。WAN 就绪/更新通过原生 firewall hotplug 重试。
- Fullcone IPv4 UDP 不进入流表，TCP/IPv6 保留既有软/硬 offload 与 feature-guard/TurboACC 策略；关闭 Fullcone 恢复原 TCP/UDP 规则。
- fw4 核心 nft 加载失败立即返回错误，不再被后续 include 掩盖；RPC/UI 反馈实际状态和错误，阻止重复保存，不把模块加载当作 NAT1 已验收。
- 具体测试、构建与限制见 [OPTIMIZATION-V5R19-NAT.md](OPTIMIZATION-V5R19-NAT.md)。未启用实机 Fullcone、重启、刷写或上传 Git；不是测试者冷启动故障已经彻底解决的结论。

---

## V5R18-Stable 自动配置与多设备稳定性（2026-12-13，本地未发布）

- 保留 2026-12-13 Foresee 修复版配套内核，只重包用户态 RootFS，不回退到旧 V5R17 内核。
- 持续固化双核 RPS/RFS（`packet_steering=2`、`steering_flows=2048`）和 nlbwmon 2 MiB 缓冲；新增版本化首次启动入口，避免保留 Overlay 时旧脚本 whiteout 导致迁移跳过，保留已有 globals/ULA 与拨号参数。不是新的显著提速结论。
- 修复 OpenClash WAN guard/reload/restart 失败仍写已同步标记；未就绪时保留重试机会，正常退出和受处理信号清理锁。
- 删除公共 DNS 模板固定的 `sr7410.lan` IP 与 LAN DHCP 选项 3/6，WAN 自动接受上游 DNS；`sr7410.lan` 使用 dnsmasq `interface_name` 跟随实际 LAN 地址。首次启动仅迁移已知旧模板项，保留其他自定义配置。
- 新模板及首次启动优化脚本不再无条件强制 LAN DHCP，以免在桥接场景与现有服务器竞争。
- 新增开机前无线 MAC 准备：按本机永久有线 MAC 与 radio 编号派生本地管理单播地址；无永久地址时使用本机持久随机种子。公共模板只使用 `macaddr=random` 作为初始化失败兜底，成功后撤销默认 AP 覆盖并使用稳定派生基准；每次开机重新核对，复制保留配置不会继续沿用其他设备的基准。
- 原生 UCI/ash/wdev 回归 22/22，既有页面 27/27、服务 33/33 通过。固件校验及未覆盖边界记录在 [OPTIMIZATION-V5R18.md](OPTIMIZATION-V5R18.md)；没有实机刷入、冷启动或多机无线共存验收。

---

## V5R17 后台性能与稳定性全面优化（2026-12-11）

- **后台与前端响应提速**：首页硬件诊断延后加载并增加 3 秒短缓存（`sr7410_hw` RPC `397 ms → 13 ms`）；USB 状态查询仅探测实际 `/dev/sd*` 设备，不再全盘扫描内部闪存（`1570 ms → 47 ms`）。
- **单线/多线多拨（`syncdial`）与负载均衡（`mwan3`）彻底完善**：
  - 修复并发重拨无效问题，点击「重新拨号」或首次启用并发时自动对主 `wan` 与所有 `vwan*` 执行同步 `ifdown` + 并发 `ifup`，同时到达 `syncppp` / `shellsync` 屏障；
  - 将主 `wan` 纳入 `mwan3` `sd_balanced` 策略，置顶 443 HTTPS 粘性规则与 `sd_v6_default` IPv6 路由规则，新增 `syncdial_managed=1` 托管隔离与关停全量清理；
  - `sr7410-feature-guard` 与 `turboacc` 统一策略并在关闭多拨/SQM/TUN 冲突后自动按用户 `turboacc` 配置恢复软/硬流表卸载。
- **守护与并发任务加固**：`sr7410-wan-speedtest` 增加 `flock` 独占锁与 120s 超时清理；`sr7410-wifi-watchdog` 提前 `dfs.cac_active` 检查；`done` 冷启动校准仅回滚 `rxantenna` 并保留未提交配置；`firmware_engine.py` 缺少 crypto 依赖或 FIT hash 节点时严格拒绝通过。

---

## V5R16 全功能移植 + 全球网测 + 7 项巡检修复（2026-12-10）

- **100% 保留稳定原版 `#2258` 内核与 192 个无线/NPU/2.5G 驱动模块**，新增编译 11 个与 `#2258` 精确 `0x2c0` `struct module` ABI 对齐的通用外挂内核模块（`nft_fullcone.ko`、`ksmbd.ko`、`fat`/`vfat`/`exfat`/`ntfs3.ko`、`nls_utf8`/`cp936`/`cp437`/`iso8859-1`/`ucs2_utils.ko`），开机自动加载零报错。
- **完整移植中兴原厂 `V1.0.0.7B4.8000` 四大核心功能模块（独立中文 LuCI 页面）**：
  - **网络 → Wi-Fi 高级特性**：支持 `MU-MIMO` 与 Wi-Fi 7 EHT **前导码打孔（Preamble Puncturing）** 一键开关与实时状态回显。
  - **网络 → NAT / 组播 / IPTV**：基于 `nft_fullcone.ko` 实现 **端口受限 / 全锥型 NAT** 一键切换；集成 IPv4 IGMP 侦听/代理（`igmpproxy`）、IPv6 MLD 代理（`omcproxy`）与 IPTV 独立网口/VLAN 透明桥接。
  - **服务 → USB 与文件共享**：支持 USB 3.0 移动硬盘/U 盘（`ext4`/`FAT32`/`exFAT`/`NTFS3` + 中文文件名）一键挂载与安全弹出，内置内核态 **Samba（`ksmbd`）** 与 **FTP（`vsftpd`）** 文件共享。
  - **网络 → 满速测速 (Homebox)**：集成 **Homebox v0.2.0**（`:3300` 局域网满速测速）、**中国信通院 · 全球网测（`taier-speedtest`）**（自动识别出口省市与三大运营商、择优最近节点 8 线程直测宽带）以及 **iperf3** 服务端。
- **2.4G 智能家居兼容性修复**：默认 2.4G（`radio1`）开启 `legacy_rates='1'`（恢复 802.11b 基础速率）、`disassoc_low_ack='0'` 与 `psk2`（`ieee80211w='0'`），彻底解决老旧 2.4G IoT 设备连不上的问题。
- **合入 7 项实机巡检稳定性修复**：修复 `genwancfg` 禁用态误重载、修复 `sr7410-wifi-watchdog` 主动停用无线误重启、修复 `zte-mesh` `search` 守护 `respawn 240 5 5`、固化 `network.globals` RPS/RFS 与 `nlbwmon` 2 MiB 缓冲、恢复 ROM 内 17 个缺失的 `tc` / `iptables` / `ip6tables` 软链、恢复 `nf_conntrack_tcp_timeout_established=7440`，并为 `dhcp.lan.force` 增加桥接模式防护。
- **彻底隐私脱敏审计**：已核验 SquashFS 与 Git 仓库均无个人 Wi-Fi/宽带/SSH 密钥与 OpenClash 个人订阅配置。

---

## V5R15 公开最终优化版 + 免拆机 SSH 刷机工具（2026-12-07）

- **打包面向社区的公开脱敏最终版固件（`Kernel #2258 / V5R15`）**：
  - 完整固化 2026-12-05 ~ 12-07 全部实机优化（`kernel.printk=3 4 1 3` 消除串口软中断阻塞、`dnsmasq rebind_protection=0`、`nlbwmon` 2 MiB 缓冲、`sr7410-wifi-watchdog` 射频自愈守护与 DFS CAC 保护、全接口双核 RPS/RFS、双频 `disassoc_low_ack=0`、OpenClash 非 TUN 模式 NPU 兼容与 WAN 启动联动、SyncDial 多拨修复、LuCI/CLI 一键切回原厂 A 槽）。
  - 执行彻底的公开脱敏与零全局可写文件门禁：清除 `/etc/dropbear/authorized_keys` 及预生成主机密钥、清除个人 OpenClash 订阅与个人 Wi-Fi/宽带/MAC 信息、`80MiB` 整槽镜像 Overlay 全区填充纯 `0xFF`、核验默认后台密码为公开文档密码 `Sr7410#Owrt2026`。
  - 同步归档 `MANIFEST-V5R15-2258.json` 并在 GitHub Release `v5r15-2258` 发布一站式整合包与独立分区镜像。
- **新增免拆机 Windows SSH 图形刷机工具（`tools/sr7410-ssh-flasher/`）**：
  - 内置 49 KiB 全静态 ARM64 Linux MTD 刷写器（`sr7410_flash_b`），纯 SSH 通道流式传输与校验，零 SFTP / 零 `nandwrite` 依赖；
  - 完整实现 6 重硬件安全门禁、刷前只读关键分区流式备份、本地 Header/Kernel/RootFS 数学级 CRC32 交叉校验、`Header-Last` 原子刷写、`dwVersionSerialNumber` 自动递增、Dry-Run 干跑预演与双系统一键切换；
  - 新增图文刷机教程 [`docs/SSH-FLASHER-GUIDE.md`](SSH-FLASHER-GUIDE.md) 及实机界面截图 `docs/images/10~13-*.png`。

---

## V5R13 增量优化（2026-12-05 ~ 12-10 · 永久固件优化迁移、防断流修复、无线自愈守护与低延迟调优）

- **新增固件级首次启动优化固化脚本 `99-sr7410-opt-defaults`**（`files/etc/uci-defaults/99-sr7410-opt-defaults`、`scripts/apply_overlay.sh`）：
  - 确保全新刷机或保留配置升级（keep-settings）后首次开机自动落地并持久化全部核心优化：开启 TurboACC BBR + 软/硬流表卸载、持久化 `network.globals` 双核 `packet_steering='2'` / `steering_flows='2048'`、`nlbwmon` 2 MiB Netlink 缓冲、`dnsmasq` `rebind_protection='0'` 与 `dhcp.lan.force='1'`、双频 `disassoc_low_ack='0'`、刷新 `/rom` 中最新优化脚本与 `sr7410-wifi-watchdog` 自启，并在无多拨接口启用时自动禁用空跑的 `mwan3`（全程不触碰任何用户个人凭据与网络配置）。

- **修复多终端高并发视频与测速时偶发卡顿/闪断**（`files/etc/sysctl.d/99-sr7410-opt.conf`、`files/etc/config/dhcp`、`files/etc/config/nlbwmon`、`files/etc/config/wireless`）：
  - **消除串口 `printk` 同步阻塞软中断**：将 `kernel.printk` 设为 `3 4 1 3`（仅 `KERN_ERR` 及以上严重错误同步输出至 115200 串口），避免 5G 多用户 MU-MIMO/OFDMA 触发 `ath12k` `HTT PPDU STATS`（`KERN_WARNING`）高频刷串口、每条硬阻塞内核 ~8.8 ms 导致的周期性软中断卡顿与视频断流。
  - **关闭 `dnsmasq` DNS 重绑定误拦截**：在 `config dnsmasq` 中设置 `option rebind_protection '0'`，解决在 OpenClash `fake-ip` 及国内视频/CDN 调度场景下 `dnsmasq` 误判 `possible DNS-rebind attack detected` 并丢弃 `info6.video.qq.com` 等域名解析导致的电视/手机断流问题。
  - **持久化扩容 `nlbwmon` Netlink 缓冲**：新增默认配置 `files/etc/config/nlbwmon`，将 `netlink_buffer_size` 由 `512 KiB` 提升至 `2 MiB`（`2097152`），彻底消除高并发下 `Netlink receive failure: Out of memory / No buffer space available` 告警。
  - **5G 高并发防误踢**：确保 5G 接口 `default_radio0` 与仓库模板一致启用 `disassoc_low_ack='0'`，防止多终端同时满速测速时因瞬时 ACK 丢包触发误踢闪断。

- **新增 Wi-Fi 射频假死自愈守护 `sr7410-wifi-watchdog`**（`files/usr/sbin/sr7410-wifi-watchdog`、`files/etc/init.d/sr7410-wifi-watchdog`、`scripts/apply_overlay.sh`）：
  - 针对跨 PHY 国家码更新或配置重载后偶发 `phy0-ap0` 内核态 `link down` / 丢失信道、而 `netifd`/`hostapd` 仍报 `ENABLED` 并持续输出 `Failed to set beacon parameters` 的状态脱节问题，新增 `procd` 托管的 30 秒周期巡检守护进程。
  - 精确区分 **丢失信道**（连续 2 周期 / 60 秒自动 `wifi down/up` 自愈）与 **60 秒 DFS CAC 静默检测**（已分配信道但 `operstate` 暂为 `down` 时等待 4 周期 / 120 秒，避免打断正常 CAC）。
  - 在无线接口重建或晚于 `packet_steering` 启动后，自动维持 `phy0-ap0` / `phy1-ap0` 的 `rps_cpus=3` 与 `rps_flow_cnt=2048`。
  - 已纳入 `scripts/apply_overlay.sh` 的 `0755` 权限、`S99sr7410-wifi-watchdog` 开机自启软链与 `sh -n` 语法门禁。
- **修复 `sysctl` 优化中断与低延迟 TCP 参数增强**（`files/etc/sysctl.d/99-sr7410-opt.conf`）：
  - 移除在 Linux `6.18.38+` 内核触发 `Invalid argument` 并导致后续所有参数加载中断的 `net.core.netdev_budget_usecs=4000`，同时移除将 `nf_conntrack_max` 从 `65536` 改小的 `32768` 覆盖项，确保 `net.core.rps_sock_flow_entries=32768`、`tcp_fastopen=3`、`tcp_mtu_probing=1` 及连接跟踪超时优化开机零报错生效。
  - 新增 `net.ipv4.tcp_slow_start_after_idle=0`（消除长连接空闲后的慢启动延迟）与 `net.ipv4.tcp_notsent_lowat=131072`（配合 BBR 抑制发送端 Bufferbloat 排队延迟）。
- **开启全接口双核 RPS + RFS 流亲和调度**（`files/etc/config/network`、`files/etc/hotplug.d/iface/95-sr7410-pppoe-rps`）：
  - 将 `network.globals.steering_flows` 与 `95-sr7410-pppoe-rps` 中的 `rps_flow_cnt` 由 `128` 提升至 `2048`，并覆盖 `eth0`、`lan1`、`lan-cpu0~2`、`phy0-ap0`、`phy1-ap0`、`pppoe-wan` 全量接口，消除 `eth0` 软硬中断同核拥堵与 RX 丢包。
- **更新主路由千兆直连无线测速实拍**（`README.md`、`docs/images/09-speedtest-wifi6-160mhz.jpg`）：
  - 实测 5GHz 信道 36 `EHT160`（PCIe Gen3 `8.0 GT/s`，底噪 `-98 dBm`）+ NPU 硬件流表卸载下，Wi-Fi 6 终端直连 1000M 宽带跑出 **下行 `1128.11 Mbps` / 上行 `68.66 Mbps` / Ping `8 ms`**。

## V5R12 ~ V5R13（2026-12-04 · 新增一键切回原厂系统 & LuCI 修复）

- **新增「切回原厂 A 系统」双系统切换功能（DTS + Preinit + CLI + LuCI 全链路）**：
  - **设备树精确分区切分**（`dts/sr7410-persistent-bdata.dts`）：将原厂只读配置区 `usercfg` + `defcfg` 合并为 `oem_cfg`（`mtd3`, `0x400000`, `4 MiB`, `read-only`）；原厂 A 槽 `kernel1`（`mtd4`, `[0x800000, 0x5800000)`）与 B 槽镜像区 `kernel2`（`mtd5`, `[0x5800000, 0x93e0000)`）全程只读保护；单独划出 B 槽尾部 128 KiB 启动校验头为可写分区 `b_header`（`mtd6`, `[0x93e0000, 0x9400000)`），同时保持 `mtd7` (`rootfs_data`, 20 MiB) 与 `mtd8` (`rootfs`, `root=/dev/mtdblock8`) 分区编号不变。
  - **Preinit 分区准入护栏更新**（`files/lib/preinit/80_mount_root`）：`sr7410_bdata_admit()` 保持全部 9 个 MTD 分区严格检验，仅放行 `mtd6`（`b_header`, 128 KiB, 可写）与 `mtd7`（`rootfs_data`, 20 MiB, 可写），其余 7 个分区（含原厂 A 槽 `mtd4`）强制验证只读。
  - **CLI 切换工具**（`files/usr/sbin/sr7410-switch-stock`）：支持 `--check`（核验 `b_header` 128 KiB 几何大小/可写位与原厂 `kernel1` 存在性，只读不写入）、无参交互模式（要求输入 `STOCK` 二次确认）与 `--confirm`（仅擦除 `b_header`、`sync` 后重启自动引导至原厂 A 系统）。
  - **LuCI 网页界面与 RPC**（`files/usr/share/rpcd/ucode/sr7410_system`、`files/usr/share/rpcd/acl.d/luci-app-sr7410-system.json`、`files/usr/share/luci/menu.d/luci-app-sr7410-system.json`、`files/www/luci-static/resources/view/system/switch-stock.js`）：新增 **系统 → 切回原厂系统** 页面，展示实时就绪状态与二次确认弹窗，免拆机免串口一键切回原厂 A 系统。
- **修复 LuCI「不检查直接应用（apply_unchecked）」响应状态码**（`files/usr/share/ucode/luci/controller/admin/uci.uc`）：
  - 在 `action_apply_unchecked()` 成功且无 ubus 错误时返回 `STATUS_NO_DATA`（HTTP `204`），修复前端在无异常返回 HTTP `200` 时的错误处理问题。
- **叠加门禁与构建清单更新**：
  - 同步更新 `scripts/apply_overlay.sh`（为 `sr7410-switch-stock`、`80_mount_root`、`sr7410_system`、`uci.uc`、`switch-stock.js` 及菜单/ACL 配置施加权限与语法门禁，并预置 `etc/rc.d/S99syncdial -> ../init.d/syncdial` 以确保 `ucitrack` 开机自动注册多拨重载触发器），并归档 `MANIFEST-V5R13-2258.json` 与实机 LuCI 截图 `docs/images/06-switch-stock-luci.png`。
- **默认 DHCP 抗干扰修复**（`files/etc/config/dhcp`）：
  - 在 `config dhcp 'lan'` 中启用 `option force '1'`，避免 `br-lan` 存在 `zmesh0` 或上游同网段广播时 `dnsmasq` 拒绝提供 DHCPv4 地址。
- **PPPoE `wan_6` 死循环占满 CPU 修复**（`files/lib/netifd/proto/ppp.sh`）：
  - 移除 `ipv6=auto` 时自动设置 `autoipv6=1`（防止 `ppp6-up` 动态新建 `wan_6` 并在 `dhcpv6.sh` 中陷入 `ubus error: Invalid argument` 死循环），统一复用静态 `wan6` 接口。
- **OpenClash 代理设置优化与流表兼容**（`files/etc/init.d/sr7410-feature-guard`）：
  - 在 OpenClash 启用时自动关闭 `flow_offloading_hw`（保留软件流表卸载，TUN 模式全关）防止 NPU 硬件流表绕过 OpenClash 规则；并在 `ipv6_enable != 1` 时自动启用 `filter_aaaa_dns='1'`、`china_ip_route='1'`、`enable_meta_sniffer='1'`、`router_self_proxy='1'` 防止 IPv6 绕过代理。
  - 新增 `files/etc/hotplug.d/iface/99-sr7410-openclash-wan`，在开机 WAN（PPPoE/DHCP）首次 `ifup` 后自动等待 `fw4` 重载完毕并同步重载/拉起 OpenClash，解决重启后 OpenClash 早于 WAN 启动导致需手动重启才通网的时序竞争。

## V5R11 / V5R10 增量修复（2026-12-03 ~ 12-04 · SyncDial 服务触发修复）

- **修复 SyncDial LuCI 保存应用与开机自启触发失效**（`files/etc/init.d/syncdial`、`files/usr/share/ucitrack/luci-app-syncdial.json`）：
  - 将 `/etc/init.d/syncdial` 从无常驻进程的 `USE_PROCD=1` 写法改为标准 `rc.common`（`START=99`），显式实现 `boot()` / `start()` / `reload()` / `restart()` 调用 `/bin/genwancfg`，避免 `procd` 一次性脚本无实例导致 `reload` 触发失效。
  - 新增 `/usr/share/ucitrack/luci-app-syncdial.json`（绑定 `config: "syncdial"` → `init: "syncdial"`），确保在 LuCI「多线多拨」页面点击“保存并应用”时由 `ucitrack` 自动重载 `syncdial` 服务并生成 `vwan*` / `mwan3` 配置。
  - 同步更新 `scripts/apply_overlay.sh`，为 `luci-app-syncdial.json` 施加 `0644` 权限并对 `etc/init.d/syncdial` 执行 `sh -n` 语法校验。

## V5R10（2026-12-02）

- **LuCI 硬件概览无线频段识别修复**（`files/usr/share/rpcd/ucode/sr7410_hw`）：
  - 不再硬编码 `phy0` / `phy1` 与 5GHz/2.4GHz 的对应关系，改为按实际工作频率 `freq_mhz >= 5000` 动态判定频段，彻底避免 PCIe 枚举顺序变化导致概览页 2.4G/5G 标识错位。
- **清理冗余默认接口**（`/etc/config/network`、`/etc/config/firewall`）：
  - 移除 `/rom` 默认配置中遗留的无用 `wwan` 接口与防火墙区域引用，使初次启动及恢复出厂后的网络接口视图完全干净。
- **零编译警告 / 零全局可写文件门禁**：
  - 全 RootFS 校验 `0` 个 `o+w` 全局可写文件，确保 `rpcd` / `ucode.so` 稳定加载所有 LuCI 模块。

## V5R9（2026-12-02）

- **SyncDial 多线多拨与 MWAN3 负载均衡深度修复**（`files/bin/genwancfg`、SyncDial LuCI/Init/Hotplug）：
  - 将 `mwan3` 策略与默认规则命名规范化为 `sd_balanced` 与 `sd_default_v4`（避免与默认规则名冲突，关闭时同时清理新旧残留）。
  - 仅接管生成的 `vwan*` 虚拟接口，**完整保留物理主 WAN 租约与连接**；设置 `keepalive='0 0'` 避免误杀主 WAN `pppd`。
  - 重写 `01-dialcheck` / `01-mvifcreate`，将重连交由 `netifd` 管理，移除旧脚本中粗暴的全局 `killall pppd`。
  - 通过 `ubus call network reload` 热重载接口，实机通过多线多拨 + `mwan3` 在线验收。

## V5R8 / Kernel #2258（2026-12-01 · 重大内核架构升级）

- **原生双 2.5G 网口映射与机身丝印 100% 对齐**：
  - `eth0`（XMAC0 / PPU 5）= 机身丝印 **WAN (2.5G)**
  - `lan1`（XMAC1 / PPU 6）= 机身丝印 **LAN1 (2.5G)**
  - `lan-cpu0`（SMAC2 / PPU 3）= 机身丝印 **LAN2 (1G)**
  - `lan-cpu2`（SMAC1 / PPU 2）= 机身丝印 **LAN3 (1G)**
  - `lan-cpu1`（SMAC0 / PPU 1）= 机身丝印 **LAN4 (1G)**
  - 同步提供一次性迁移脚本 `98-sr7410-ppu5-eth0-migrate` 与 `99-z-sr7410-physical-ports`，自动升级旧版配置。
- **ZX279133 原生 NPU 硬件流表卸载全面突破**（`zx279133.h` / `zx279133-main.c` / `zx279133-lan-conduit.c` / `zx279133-np.c` / `zx279133-idm.c` / `zx279133-offload.c`）：
  - 实现 OEM 风格的 **动态 PPU5/PPU6 WAN/LAN 角色切换**，配合 `/usr/libexec/zx279133-wan-ports` 自动将防火墙 WAN 区域物理口同步至 `/sys/devices/platform/soc/19000000.ethernet/wan_ports`。
  - 支持 **单 WAN / 双 WAN、IPoE 与 PPPoE（PPPoE Push/Pop + Session ID 硬件改写）原生硬件卸载**，经实机双向数据完整性校验与 PPPoE 下载实测（硬件流表命中且 `zx279133-wanid` 硬件计数器递增）。
  - 保持 `Module.symvers` ABI 100% 不变，ZTE 驱动编译 `0` warnings。
- **智能加速冲突守护**（`sr7410-feature-guard`）：
  - 每次网络/防火墙/插件变更时自动刷新 `wan_ports`；检测到 SQM / QoS / EQoS / mwan3 或 OpenClash TUN 模式时自动关闭流表卸载防止绕过策略；OpenClash Redirect/TProxy 模式与软/硬卸载安全共存。

## V5R7（2026-12-01）

- **LuCI 首页硬件与卸载监控卡片**（`15_sr7410_hw.js` + `sr7410_hw` + `luci-mod-status-index-sr7410.json` + `/sbin/tempinfo`）：
  - 实时展示 ZX279133 SoC 温度、CPU 实时频率/调速器、双频 Wi-Fi 信道/频宽/功率/底噪/RX 链/在线终端数、五口网口速率、NPU 硬件卸载流数与流量、软件卸载流数与 BBR/RPS 状态。
- **CPU 1.4GHz 性能调优与网络栈参数优化**：
  - `sr7410-cpufreq` 解锁 `1.0–1.4 GHz` `performance` 调度；
  - `99-sr7410-opt.conf` 优化 `rmem_max/wmem_max=4MB`、`nf_conntrack_max=32768`、`tcp_fastopen=3`、`tcp_mtu_probing=1`、`rps_sock_flow_entries=32768`；
  - `95-sr7410-pppoe-rps` 在接口 UP 时自动为 `pppoe-wan`、`lan1`、`eth0`、`phy0-ap0`、`phy1-ap0` 开启双核 RPS (`0x3`) 与 RFS (`128`)。

## V5 ~ V5R6 / Kernel #2256（2026-11-30 ~ 2026-12-01）

- **PCIe 冷启动稳定性修复**（`zx279133-pcie-shared.c` / `pcie-zx279133.c`）：
  - 规范 PERST# 拉低保持 `20ms` 及释放后 `T_PVPERL >= 100ms`；
  - Gen3 链路建立后增加 `>=100ms` 稳定等待 + 最多 2 次有界冷启动端点重扫（`pci_rescan_bus`），解决冷启动偶发 5GHz PCIe0 枚举失败问题；
  - 调优 PCIe `MPS=256 / MRRS=512`。
- **Wi-Fi 7 `ath12k` 深度优化**（`core.c` / `core.h` / `mac.c` / `wmi.c` / `pci.c` / `hal.h`）：
  - 新增 `sr7410_mem_mode=1`（OEM 512M 内存档位），**节省约 80–110 MiB 无线内存开销**；
  - 修复 2.4GHz 稀疏 RX 天线掩码（`rxantenna=6`，即物理链 1+2）在 HT / VHT / HE MCS 协商中的上游缺陷与掩码移位笔误；
  - 在 `/etc/init.d/done` 中加入开机 2.4GHz QCN6224 冷启动 RX 校准脉冲（RAM 临时 `0x2 -> 0x6`，零闪存写入），彻底解决冷启后 2.4G 吞吐异常；
  - 修复待启动 AP 的 DFS 上下文误报 `WARN_ON`；增加 `bss_survey` 连续超时熔断锁存（消除 3 秒 wiphy 锁卡顿与刷屏日志）；
  - 按 PCI 域拆分双核初始 IRQ 亲和性（5GHz → CPU1，2.4GHz → CPU0），调优 DP 中断定时阈值降低空闲唤醒。
- **双系统安全与基础设施**：
  - `sr7410-persistent-bdata.dts` 锁定 A 槽 `mtd5` (`[0x800000, 0x5800000)`) 及基础引导/校准分区为 `read-only`，仅 B 尾 `mtd7`（20 MiB）作为 `rootfs_data` 可写；
  - `80_mount_root` 在 preinit 阶段强制检验 MTD 布局，不匹配则拒绝挂载；
  - `90-sr7410-qualified-wifi` 绑定校验 `/rom` 中的 `ath12k.ko`，防止旧 overlay 驱动覆盖新内核模块；
  - 集成原厂双色 LED GPIO-v2 守护（`ledgpio.c` / `sr7410-status-led`）、ZTE EasyMesh（`zte-mesh` LuCI 与服务）及 rpcd 权限清理。
