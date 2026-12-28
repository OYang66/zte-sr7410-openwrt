# 中兴 SR7410（问天 BE7200 Pro+）ImmortalWrt 25.12.1 满血开源固件（V5R33 · Kernel #2261）

[![Device](https://img.shields.io/badge/Device-ZTE%20SR7410%20(BE7200%20Pro%2B)-blue)](#核心亮点与实测表现)
[![OS](https://img.shields.io/badge/ImmortalWrt-25.12.1%20%7C%20Linux%206.18.38%2B%20(%232261)-brightgreen)](#核心亮点与实测表现)
[![Release](https://img.shields.io/badge/Release-Web%20U--Boot%20%2B%20V5R33-success)](https://github.com/OYang66/zte-sr7410-openwrt/releases)
[![License](https://img.shields.io/badge/License-GPL--2.0--only-orange)](LICENSE)

面向 **中兴问天 BE7200 Pro+（`ZTE SR7410` / SoC `ZX279133` + 双 `QCN9274` Wi-Fi 7）** 的开源高能效固件：**B 槽不死 Web U-Boot（A 槽只读永久兜底）+ Wi-Fi 上下行硬件加速 + 2.5G/千兆全有线 NPU 硬件加速 + Wi-Fi 功率上限解锁 + 1.4 GHz 安全超频 + 极简图文刷机**。

> **适配版本**：已适配原厂 **`V1.0.0.6B3.8000`**、**`V1.0.0.7B4.8000`** 与 **`V1.0.0.8B4.8000`**（内置 **华邦 Winbond** 与混用 **江波龙 Foresee `F35SQB002G`** SPI-NAND 驱动），**严格防跨版本错刷**；所有个人密码、MAC、射频校准及宽带信息已完全脱敏。
> 其中 **`8B4` 专属不死 Web U-Boot（`UBOOT-B-PREFIX-WEB-8B4.bin`）、`SR7410-WEB-8B4-V5R33.bin` 与 80 MiB 整槽镜像已完成逆向偏移校验、CRC32/SHA-256 校验、SquashFS 双向解包及全套仿真单元测试，尚未完成真实 `8B4` 物理机冷启动与 Reset 恢复页验收**，见 [8B4 适配与验收记录](docs/STOCK-8B4-ADAPTATION.md)。

> **8B4 实机验收失败反馈（Issue 24 / 25）**：新采集包的原厂前缀与旧样本一致，但测试者报告恢复模式 DHCP/ARP/HTTP 均不可达。**暂停 8B4 Web U-Boot 安装，不应再以它作为可靠兜底继续刷机**；旧版 EXE 尚未获得本轮源码围栏，勿继续点击其 8B4 安装按钮。仅保留识别、采集和只读干跑。详见 [调查与边界](docs/ISSUE24-25-8B4-RECOVERY.md)。

> **Issue 23 无线新反馈**：已提供 [AP 重建 / 功率状态 / modprobe 参数源码修复与验证边界](docs/WIFI-ISSUE23-FIX.md)。已发布 V5R33 下载包尚不含此修复；诊断构建不能单独替换现有 Image 或模块。33 dBm 是监管上限，不代表实际 RF 输出保证。

> **Issue #17 IPv6 与 `rpcd / 实时连接页` 修复状态（`V5R33 · #2261`）**：针对 [issue 17](https://github.com/OYang66/zte-sr7410-openwrt/issues/17) 报告的 IPv6 分片超时崩溃、`ip -6 rule` / `llGNework` / `sing-box` IPv6 TUN 报错，以及后续在高并发 P2P 时打开「实时连接」页导致的 `rpcd` crash loop 停服问题：**`V5R32` 已通过 `#2261` 统一重编 204 模块 ABI 并开启 `IPV6_MULTIPLE_TABLES` + `IPV6_SUBTREES`；`V5R33` 进一步合入 [实时连接页有界采样 / 10s 轮询 / rpcd 退避自愈修复](docs/RPCD-CONNTRACK-FIX.md)**（实机高并发 P2P 长期压测与 `8B4` 硬件验收待实机反馈复测）。详见 [IPv6 修复记录](docs/IPV6-ISSUE17-FIX.md)。

---

## 核心亮点与实测表现

### 1. Wi-Fi 上下行双向硬件加速（WOE + NPU Direct Offload）

* **技术打通**：深度打通 `ZX279133` NPU/WOE 引擎与高通 `ath12k`（`QCN9274`）驱动，开机由 `S96sr7410-woe` 自动拉起 **双向硬卸载模式（`mode 3`）**：
  * **下行硬件直通（WOE TX）**：外网/LAN → NPU → Wi-Fi 直接空口发射，绕开 CPU 协议栈。
  * **上行硬件卸载（Uplink `z6b=1` + IDM RLS）**：Wi-Fi 接收帧打标直入 NPU 流表加速转发。
* **实测表现**：无线高吞吐测速多轮稳定 **1433 ~ 1523.28 Mbps**；在 ~49k pps 无线硬件加速转发期间，路由器 **CPU 空闲率仍高达 `93.3%`**（不再被 Wi-Fi 跑满单核）。可用 `sr7410-woe-lab status / disable / enable` 随时查看或启停。

| Turbo ACC + ZTE NPU 硬件加速 | Wi-Fi 测速实拍（最高 1523.28 Mbps） |
| :---: | :---: |
| ![Turbo ACC NPU 硬件加速开关](docs/images/23-v5r30-turboacc-woe.png) | <img src="docs/images/24-v5r30-wifi-1523mbps.jpg" alt="Wi-Fi 测速 1523.28 Mbps" width="420" /> |

---

### 2. Wi-Fi 功率上限解锁与穿墙实测（理性看信号与速率）

* **功率解锁**：在 `ath12k` 驱动解除 CN 区域 `33 dBm` 监管封顶（保留硬件校准安全限幅，支持 `/etc/init.d/sr7410-wifi-txpower disable && reboot` 一键还原）：
  * **2.4GHz（`EHT20`）**：`20 dBm` → **`30 dBm`（`1000 mW`）**，并开启 `legacy_rates=1` 全兼容智能家居/IoT。
  * **5GHz（CH36 `EHT160`）**：实效提升至 **`29 dBm`（`~794 mW`）**；支持 **80MHz 强穿墙高功率（CH149~161）** 与 **160MHz 极速（CH36~48）** 在后台智能体检一键切换。
* **⚠️ 实测科普：信号更强 ≠ 所有设备都能跑满速**
  路由器增大发射功率可以显著改善远距离覆盖与抗衰减，但**穿墙后的实际网速强烈依赖手机/网卡自身的回程发射功率、天线效率与 MIMO 能力**（路由器喊得再响，终端“回传”不到路由器依然跑不高）。

| 🧱 隔三堵混凝土墙实测环境 · 同位置设备速率对比 | 实测稳定下行速率 | 典型原因 |
| :--- | :---: | :--- |
| **华为手机/终端** | **~600 Mbps** | 射频前端与回程链路能力强，能有效维持高阶调制 |
| **一加手机/终端** | **~300 Mbps** | 中等回程发射与天线增益 |
| **苹果 iPhone** | **~100 Mbps** | 偏保守的上行发射功率与天线策略，远距回传衰减快 |

| Wi-Fi 智能信道体检与穿墙/极速切换 | 双频 Wi-Fi 7 在线状态（5G EHT160 + 2.4G IoT） |
| :---: | :---: |
| ![Wi-Fi 智能信道体检](docs/images/21-v5r26-wifi-smart-channel.png) | ![双频 Wi-Fi 7 多终端并发](docs/images/03-wifi7-dualband-stations.png) |

---

### 3. 全接口 2.5G / 千兆有线硬件加速（ZTE NPU Flow Offload）

* **动态双 2.5G + 三千兆硬卸载**：支持单 WAN、双 WAN、IPoE 与 **PPPoE（硬件 Session ID 改写）** 全有线 NPU 硬件流表转发；接口名与背面丝印严格对应（`eth0` = 2.5G WAN / `lan1` = 2.5G LAN1 / `lan-cpu0~2` = LAN2~4）。
* **智能防冲突守护（`sr7410-feature-guard`）**：支持 SQM/QoS 限速时自动避让；在 **OpenClash Non-TUN（Fake-IP / Redirect / TProxy）模式** 下，直连（Direct）流量与 NPU/WOE 硬件加速安全共存，仅 TUN 模式自动回退。

![系统概览与 NPU 硬件加速监控](docs/images/01-overview-hw-npu.png)

---

### 4. CPU 五档安全超频（最高 1.4 GHz + 30s 硬件看门狗）

* **安全至上**：默认稳频 **`1.0 GHz` 启动**，确认 `watchdog0`（30s）与存储就绪后才在 **系统 → CPU 超频** 按需升频（`1.0 / 1.1 / 1.2 / 1.3 / 1.4 GHz`）；新增 `78°C` 温控降频、异常断电自动回退 `1.0 GHz` 保护及 `sysupgrade` 升级防误触发钩子（受主板 `0.881V` 核心供电上限限制，最高安全边界为 `1.4 GHz`）。
* **性能收益**：CPU 单核加解密与哈希算力提升 **+39.2%**，OpenClash 分流、本机测速（由 824M 升至 **1016+ Mbps**）与 Samba 传输明显更轻快，满载温控稳定在 **34~48°C**。

| CPU 五档安全超频与状态监控 | 1.4 GHz 本机全球网测突破千兆 |
| :---: | :---: |
| ![CPU 超频设置界面](docs/images/19-v5r26-cpu-overclock.png) | ![1.4 GHz 本机全球网测突破千兆](docs/images/22-v5r26-speedtest-overclock.png) |

---

### 5. 软件包市场、USB 扩容装插件与实用组件

* **🛒 内置软件包市场 + USB 系统扩容（插件按需扩展不受限）**：
  * **软件包市场（系统 → 软件包）**：内置 ImmortalWrt 新一代 **APK 中文包管理器**（`luci-app-package-manager`），已清理失效本地源报错，可按需在线搜索、安装与管理海量第三方插件。
  * **USB 3.0 扩容（Extroot 双模式一键扩容）**：机身自带约 `20 MiB` 可用闪存，在 **服务 → USB 3.0 存储与文件共享** 插入 U 盘/移动硬盘即可**一键双模式扩容**（自动分区 `ext4` 系统扩展空间 + 剩余空间 `exFAT` 共享，支持一键退回闪存），配合大容量外置空间即可随心安装更多插件，同时搭配 `usb-storage / uas / ext4 / exfat / ntfs3 / vfat` 驱动、`ksmbd` SMB3、`vsftpd` 与 `nlbwmon` 实时带宽统计。
* **🛡️ OpenClash + 防崩溃重启自救（`sr7410-openclash-guard`）**：引入双阶段启动记账与内存安全门限（可用内存低于 80 MiB 抑制峰值并发），即使高负载意外重启也能自动清理残留劫持并恢复上网，拒绝重启死循环；同时内置策略与测速直连优化。
* **🧹 AdBlock Fast DNS 去广告**：默认集成约 `10.5 万+` 压缩规则（每日 `04:00` 更新、不占 `/overlay` 空间），内置 Google Play 与测速站防误杀白名单。
* **🚀 满速测速中心 + Wi-Fi 7 / 游戏 / 组网套件**：集成 **Homebox** 内网极速测速 + **信通院全球网测（`taier-speedtest`）** + `iperf3`；支持 **MU-MIMO / Wi-Fi 7 前导码打孔**、**Full-Cone 全锥型 NAT**、**IGMP/IPTV**、**多线多拨（SyncDial）** 与 **ZTE EasyMesh 中文组网**。
* **⚙️ 底层低延迟与稳定性打磨（`V5R31` → `V5R33`）**：
  * `V5R33` 合入高并发「实时连接」页有界 conntrack 快照（≤256 条 / 200 ms 上限 / 10s 缓存）、10s 互斥轮询、`luci-bwc` 管道关闭、`rpcd` 退避恢复与 `S11` 原子同步，修复万级并发连接下 LuCI 停服问题。
  * 承接 `V5R32`（Kernel `#2261` 统一 204 模块 ABI、`IPV6_MULTIPLE_TABLES/SUBTREES`、`tun.ko`、`adblock-fast` / `OpenClash` 白名单优化、`wpa_group_rekey=0` 与 IPv6 `relay`）与 `V5R31`（`4096` WOE TX 缓冲池、`8192` TCL0 发送环、`zx279133_woe_tx_reclaim_batch()`、NAPI RLS 修复、`BBR` + `fq_codel`、双核 IRQ/RPS/RFS 隔离与 `sr7410-rom-sync`）。

> 💡 **插件性能提示**：去广告（AdBlock Fast）与代理分流（OpenClash）会介入 DNS 或占用额外 CPU/内存，可能轻微影响极限外网测速或个别网站兼容性；**如需压测 NPU 硬件加速极限速率，建议先关闭代理/去广告插件对比测试。**

| Wi-Fi 7 高级特性 | 全锥型 NAT / 组播 / IPTV | USB / Samba / FTP 共享 | 满速测速与 AdBlock Fast |
| :---: | :---: | :---: | :---: |
| ![Wi-Fi高级特性](docs/images/14-v5r16-wifi-adv.png) | ![NAT组播IPTV](docs/images/15-v5r16-nat-multicast-iptv.png) | ![USB与文件共享](docs/images/16-v5r16-usb-samba-ftp.png) | ![AdBlock Fast](docs/images/20-v5r26-adblock-fast.png) |

---

## 快速选型与极简两步刷机

### 下载对应固件（[前往 GitHub Releases](https://github.com/OYang66/zte-sr7410-openwrt/releases)）

| 你的路由器原厂版本 | 下载 Web 固件文件 | 配套刷机工具 | 升级说明 |
| :--- | :--- | :--- | :--- |
| **`V1.0.0.7B4.8000`** | `SR7410-WEB-7B4-V5R33.bin` | `SR7410-SSH-Flasher.exe` | 7B4 专用，严禁跨刷 6B3 / 8B4 |
| **`V1.0.0.6B3.8000`** | `SR7410-WEB-6B3-V5R33.bin` | `SR7410-SSH-Flasher.exe` | 6B3 专用，严禁跨刷 7B4 / 8B4 |
| **`V1.0.0.8B4.8000`** | `SR7410-WEB-8B4-V5R33.bin` | `SR7410-SSH-Flasher.exe` | 历史8B4离线产物；恢复网络验收失败，暂停Web安装，勿作可靠兜底 |

> 已刷旧版（V5R17+）的用户可直接在路由器后台 **「系统 → 备份与升级」** 检测并一键在线升级（或本地上传对应 `.bin`）。

### 免拆机 2 步刷入（强烈推荐先装不死 Web U-Boot）

> 🛡️ **安全架构**：刷写设计仅操作 B 槽并采用 Header-Last 提交，保留原厂 A 槽回退条件；各版本前缀严禁混用。**8B4 已报告 Reset 恢复网络失败，暂停安装，不能当作可靠救援兜底**；该设计不能保证任意闪存批次、掉电或错误操作下“绝不变砖”。

1. **原厂 SSH 刷入不死 Web U-Boot（5~10 秒）**
   先开启原厂 SSH（方法参考 [OwnDing/zte-sr7410](https://github.com/OwnDing/zte-sr7410)），电脑网线接路由器 **`LAN2` 口**，运行 **`SR7410-SSH-Flasher.exe`**（已内置 `6B3 / 7B4 / 8B4` 不死 Web U-Boot）点击 **「一键刷入不死 Web U-Boot」**。
2. **进不死 Web 后台刷入 `V5R33` 固件**
   网线插 **`LAN2`** → 路由器断电 → **按住 Reset 键上电至红白灯交替闪烁松开** → 浏览器无痕模式访问 **`http://192.168.5.1/`**（若打不开可拔插一下 LAN2 网线重新触发 DHCP）→ 上传对应的 `SR7410-WEB-*-V5R33.bin` → **等待 2~3 分钟首次初始化完成**。

> ⚡ **首次刷机必看提醒**：Web 刷机后为热重启，首次等待 2~3 分钟进入系统后，**建议拔掉电源静置 5 秒再冷启动通电一次**，确保 5G PCIe Wi-Fi 7 芯片 100% 满血激活！  
> 🔄 **随时无损回原厂**：可在 LuCI **「系统 → 切回原厂系统」** 一键切回 A 槽原厂系统且保留不死 Web U-Boot，按住 Reset 仍可随时回到 ImmortalWrt。

| SSH 图形刷机工具主界面 | 不死 Web U-Boot 救援后台 | LuCI 一键无损切回原厂 |
| :---: | :---: | :---: |
| ![SSH 刷机工具](docs/images/10-ssh-flasher-main.png) | ![不死 Web U-Boot 界面](docs/images/10-web-uboot-recovery.png) | ![LuCI 一键切回原厂](docs/images/06-switch-stock-luci.png) |

---

## 默认信息与物理网口映射

| 配置项 | 默认值 | 网口映射（丝印 ↔ 内核名 / 硬件引擎） |
| :--- | :--- | :--- |
| **管理后台 / 域名** | `http://192.168.5.1` / `http://sr7410.lan` | **WAN (2.5G)**：`eth0`（XMAC0 / PPU5） |
| **账号 / 默认密码** | `root` / `Sr7410#Owrt2026`（请尽快修改） | **LAN1 (2.5G)**：`lan1`（XMAC1 / PPU6） |
| **默认 Wi-Fi / 密码** | `SR7410-5G` & `SR7410-2.4G` / `Sr7410#2026` | **LAN2 / 3 / 4 (1G)**：`lan-cpu0` / `lan-cpu2` / `lan-cpu1` |
| **默认 WAN / 主题** | DHCP（可切 PPPoE）/ 简体中文 Argon | USB 3.0：`xhci`（支持 `ext4` / `exFAT` / `NTFS3` / `FAT32`） |

---

## 教程索引 · 源码结构 · 编译与致谢

- **详细分册教程**：
  - **[不死 Web U-Boot 完整图文教程](docs/WEB-UBOOT-GUIDE.md)** ｜ **[免拆机 SSH 刷机工具教程](docs/SSH-FLASHER-GUIDE.md)**
  - **[拆机 TTL 串口 / 救砖手册](docs/FLASHING-GUIDE.md)** ｜ **[U-Boot TFTP RAM 救援指南](docs/UBOOT-TFTP-GUIDE.md)** ｜ **[其他原厂版本采集教程](docs/STOCK-COLLECT-GUIDE.md)**
  - **[Wi-Fi 高吞吐防负优化基线](docs/WIFI-THROUGHPUT-GUARDRAILS.md)** ｜ **[IPv6 Issue #17 修复与源码](docs/IPV6-ISSUE17-FIX.md)** ｜ **[rpcd 实时连接页修复](docs/RPCD-CONNTRACK-FIX.md)**
  - **[8B4 适配记录](docs/STOCK-8B4-ADAPTATION.md)** ｜ **[完整版本更新日志（V5 → V5R33）](docs/CHANGELOG.md)** ｜ **[V5R33 校验清单](MANIFEST-V5R33-2261.json)**
- **仓库核心目录**：
  - `configs/` & `kernel-build/`：`#2261` 精确内核配置（`sr7410-kernel-2261.config`）与完整可复现内核补丁包
  - `kernel-sources/`：ZX279133 NPU/WOE 驱动、`ath12k` 双向卸载与 33dBm 解锁、`pcie-zx279133`、`foresee` SPI-NAND 及微码源码
  - `dts/`：B 槽隔离只读保护设备树与 `1.0–1.4 GHz` 温控超频设备树（`sr7410-overclock.dts`）
  - `files/` & `scripts/`：用户态服务、LuCI 监控与一键 RootFS 叠加打包工具（`apply_overlay.sh`、`repack_optimized_rootfs.sh`、`package_stable_firmware.py`、`adapt_stock_8b4.py`）
  - `uboot/` & `tools/`：`6B3 / 7B4 / 8B4` 不死 Web U-Boot、C 源码、`SR7410-SSH-Flasher` 与 `taier-speedtest` 源码
  - `tests/`：全链路自动化回归测试套件

- **致谢与免责**：基于 [ImmortalWrt 25.12.1](https://github.com/immortalwrt/immortalwrt)、[cnjn/linux-mainline-zte-zxslc-sr1010](https://github.com/cnjn/linux-mainline-zte-zxslc-sr1010)、[OwnDing/zte-sr7410](https://github.com/OwnDing/zte-sr7410)、[cnjn/zte-mesh](https://github.com/cnjn/zte-mesh) 构建；刷机涉及底层 SPI-NAND 读写，请严格遵守不碰 A 槽与先装不死 U-Boot 的规范，操作风险自担。
