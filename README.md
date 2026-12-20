# 中兴 SR7410（BE7200 Pro+）ImmortalWrt 25.12.1 最终优化修复版

> **⭐ V5R29 综合更新（2026-12-20 · 解锁 Wi-Fi 功率上限 5G 29 dBm / 2.4G 30 dBm · 修复升级后版本/组件被旧 Overlay/Extroot 遮蔽 · 无损切回原厂）**
> - **🔥 重磅优化：全面解锁 Wi-Fi 2.4G / 5G 发射功率上限（监管上限 `33 dBm`，实测突破 `1405.23 Mbps`）**：内置经哈希校验的 `ath12k-2258-33dbm.ko` 与 `S08sr7410-wifi-txpower`（在 `ath12k_reg_build_regd()` 解锁 CN 区域 `reg_power` 至 `33 dBm`，实际受硬件校准表限幅保护）：**2.4GHz（EHT20）发射功率由 `20 dBm` 提升至 `30.00 dBm`（`1000 mW`）**，**5GHz 低频（CH36 `EHT160`）提升至 `29.00 dBm`（`~794 mW`）**，穿墙覆盖与远距速率显著增强；配合 `1.4 GHz` 与双核 RPS/IRQ 黄金基线，Wi-Fi 6 160MHz 实测高达 **`1405.23 Mbps`**（Ping `10 ms`，SoC 温度 `47.9 °C`），且支持一键禁用回退；详见 [docs/WIFI-THROUGHPUT-GUARDRAILS.md](docs/WIFI-THROUGHPUT-GUARDRAILS.md)。
> - **修复在线升级后版本号显示旧版本及 USB Extroot 遮蔽系统文件问题**：`sr7410-ota` 优先读取只读 `/rom/etc/sr7410-version`，并新增 `S12sr7410-rom-sync` 在新固件首次启动时自动将 `/etc/sr7410-version`、OTA、Webflash、RPCD/LuCI 与升级脚本从 `/rom` 同步刷新（不动用户配置），彻底解决开启 USB Extroot 或历史热补丁后升级仍显示旧版本号问题。
> - **支持「切回原厂 A 槽并保留不死 Web U-Boot」无损双系统切换**：新增受保护内核围栏模块 `sr7410_uboot_env.ko`（仅暴露 `[0x80000..0xa0000)` 单个 128 KiB `u-boot-env` 块，SPL 与不死 Web U-Boot 全程物理隔离）与 `sr7410-webflash boot-target`，在 LuCI「系统 → 切回原厂」默认通过写入 `sr7410_boot=stock` 切回原厂而不擦除 `b_header`（通电按住 Reset 键仍可进入 `http://192.168.5.1/` 切回 ImmortalWrt）；同时独立保留「彻底卸载不死 Web U-Boot」危险入口。
> - **修复「保留本机配置」固件升级与 OTA 刷写失败可观测性**：修复 `stage_overlay_dir()` 将 `sysupgrade.tgz` 暂存于 `.owrt/sysupgrade.tgz` 并同步更新 96 字节 `.owrt/.rom_id` 与 `.owrt/.fs_state -> 2`（兼容 `libfstools` `fstools-shared-overlay`），补全 RAMFS `/dev/mtdblockN` 与 `keep.d` `/etc/sysupgrade.conf`，新增 `sr7410-ota` `_worker_flash` 捕获 `stage2` 前异常。
> - **完整承接 V5R26 ~ V5R20 全部能力**：CPU 五档安全超频（默认 `1.0 GHz` 启动，支持 `1.1~1.4 GHz` + `watchdog0` 30s 与异常重启回退）、AdBlock Fast 去广告、OpenClash/全球网测/Wi-Fi 160MHz 与智能信道体检、OTA 取消锁清理、Ksmbd Samba（SMB3）、LuCI 双模式 USB Extroot 等，详见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

> ⚠️ **重要提示（关于去广告、OpenClash 等插件对网速与体验的影响）**：
> 本版固件内置 **AdBlock Fast（DNS 去广告）**、**OpenClash** 等增强组件；**去广告规则、代理分流（OpenClash）以及您日后自行安装的其他第三方插件，均会额外占用路由器 CPU/内存或介入 DNS 解析与流量转发链路，可能影响外网网速上限、网络延迟以及部分网站/App 的访问稳定性**（如规则误杀、DNS 延迟或性能分流开销）。**请结合自身宽带环境与实际需求自行判断是否启用**；如需验证 NPU 硬件加速的极限转发速率，建议先关闭去广告与代理插件后对比测试。

[![Target](https://img.shields.io/badge/Device-ZTE%20SR7410%20(BE7200%20Pro%2B)-blue)](#硬件规格与实测支持状态)
[![OS](https://img.shields.io/badge/ImmortalWrt-25.12.1%20%7C%20Linux%206.18.38%2B-brightgreen)](#v5r16-原厂高级功能移植与满速测速图文介绍)
[![Release](https://img.shields.io/badge/Release-Web%20U--Boot%20%2B%20V5R29-success)](https://github.com/OYang66/zte-sr7410-openwrt/releases)
[![License](https://img.shields.io/badge/License-GPL--2.0--only-orange)](LICENSE)

面向 **中兴问天 BE7200 Pro+（型号 `ZTE SR7410`，SoC `ZX279133`）** 的 **不死 Web 恢复 U-Boot（6B3 / 7B4 通用）** + **ImmortalWrt 25.12.1 / Linux 6.18.38+（Kernel `#2258` + RootFS `V5R29`）** + **LuCI 后台安全在线更新** + **Windows 图形化刷机工具 `SR7410-SSH-Flasher v1.3.0`** 完整开源仓库。

本仓库完整收录最新最终版的 **不死 Web 恢复 U-Boot（Reset 按键触发 + 内置 DHCP + 中文 Web 刷机/双系统无损切换）**、内核驱动修复、设备树（DTS）、系统守护脚本、LuCI 硬件监控面板、LuCI/CLI 一键切回原厂 A 系统功能、SyncDial 多线多拨修复、双系统防变砖准入机制、公共默认配置模板及 FIT 构建/校验工具，**已彻底清除所有个人私有信息（无个人 Wi-Fi 密码、无个人 SSH 密钥、无本机 MAC/射频校准及宽带凭据）**。

> ⭐ **原厂版本支持范围声明（6B3 & 7B4 双版本全面适配）**
> - 本项目现已全面支持以下两个原厂系统版本（`SR7410-SSH-Flasher v1.3.0` 与不死 Web U-Boot 均自动识别并**硬件级严禁跨版本错刷**）：
>   - **`V1.0.0.6B3.8000`**（Header `0x093e0000`，前缀 CRC32 `c605f32e`）
>   - **`V1.0.0.7B4.8000`**（Boot `V1.1.1`，Header `0x09720000`，前缀 CRC32 `a8c44231`，自动使用 `/var` 85 MiB 暂存区）
> - **SPI-NAND 闪存混用适配说明（重要）**：目前已知并实机适配的原厂 SPI-NAND 闪存（均为 `256 MiB / 块 128 KiB / 页 2048 / OOB 128`）包括：
>   1. **Winbond（华邦）SPI-NAND**（常规主批次，内核原生支持并实机通过）；
>   2. **Foresee（江波龙）SPI-NAND**（原厂混用批次，**`JEDEC ID：cd 52 52`**，已专门合入驱动补丁并实机通过）。
>   *(内核同时内置 Linux 6.18 主线常见 SPI-NAND 驱动：GigaDevice / Macronix / Micron / Toshiba / FMSH / XTX 等)*。⚠️ **注意：目前尚不清楚原厂是否还存在其他未收录进内核的 SPI-NAND 闪存混用；若您的设备为尚未适配的混用闪存批次，刷入后启动可能会卡红灯无法进入系统。只要提前刷入不死 Web U-Boot（原厂 A 槽全程物理隔离），遇到卡红灯绝不变砖，只需断电按住 Reset 键上电进入不死 Web U-Boot（`http://192.168.5.1/`）即可一键切换或恢复原厂系统！**
> - **强烈建议优先刷入不死 Web U-Boot**：安装过程只写 B 槽且采用 Header-Last 原子提交，**即使中途断电或失败，重启也能 100% 自动回退原厂 A 槽**；装好后无论以后刷坏任何固件或遇未适配闪存卡红灯，只需按住 Reset 键上电访问 `http://192.168.5.1/` 即可秒救！
> - **其他未列出的原厂版本请勿强刷！** 请使用 `SR7410-SSH-Flasher v1.3.0` 内置的 **「原厂版本采集」** 页面（100% 只读、零 `/tmp` 占用、绝不采集个人隐私分区）一键导出 `.zip` 适配包提交，详见 **[docs/STOCK-COLLECT-GUIDE.md](docs/STOCK-COLLECT-GUIDE.md)**。

---

## 目录

- [⭐ 首选推荐：一键刷入不死 Web U-Boot → 浏览器刷写固件（6B3 / 7B4 通用）](#-首选推荐一键刷入不死-web-u-boot--浏览器刷写固件6b3--7b4-通用)
- [⭐ V5R16 原厂高级功能移植与满速测速（图文介绍）](#v5r16-原厂高级功能移植与满速测速图文介绍)
- [实机运行截图](#实机运行截图)
- [无线测速对比（ImmortalWrt vs 原厂系统）](#无线测速对比immortalwrt-vs-原厂系统)
- [默认访问地址与密码（刷机后必看）](#默认访问地址与密码刷机后必看)
- [硬件规格与实测支持状态](#硬件规格与实测支持状态)
- [物理网口与系统接口映射](#物理网口与系统接口映射)
- [最新最终版核心优化与修复（V5R15 Rev4 / Kernel #2258）](#最新最终版核心优化与修复v5r15-rev4--kernel-2258)
- [传统拆机串口 / U-Boot 刷机步骤](#刷机到路由器的快速步骤)
- [增强版原厂 U-Boot（不死 Web 恢复 + TFTP RAM 救援）](#增强版原厂-u-boot新增-dhcp--arp--tftp-ram-救援功能)
- [自行编译与打包说明](#自行编译与打包说明)
- [仓库目录结构](#仓库目录结构)
- [校验清单与版本历史](#校验清单与版本历史)
- [致谢与声明](#致谢与声明)

---

## ⭐ 首选推荐：一键刷入不死 Web U-Boot → 浏览器刷写固件（6B3 / 7B4 通用）

> 🛡️ **免拆机、防变砖、永久兜底的最稳方案！** 只要先开启原厂系统 SSH（开启方法参考 **[OwnDing/zte-sr7410](https://github.com/OwnDing/zte-sr7410)** 等开源教程），即可用 **`SR7410-SSH-Flasher.exe v1.3.0`** 5 秒一键刷入不死 Web U-Boot；之后只需 **断电 → 按住 Reset 键上电看到红白灯交替闪烁松开 → 浏览器访问 `http://192.168.5.1/`**，即可直接上传单文件 `.bin` 刷写 ImmortalWrt 或无损切换原厂 A 槽！

### 不死 Web U-Boot 后台界面预览

![SR7410 不死 Web U-Boot 恢复后台界面](docs/images/10-web-uboot-recovery.png)

- **① 一键刷写 ImmortalWrt 固件**：上传对应的 `SR7410-WEB-6B3-V5R29.bin` 或 `SR7410-WEB-7B4-V5R29.bin`，U-Boot 自动校验 SHA256 / CRC32 / 版本匹配后以 **Header-Last 原子顺序**写入 B 槽并全段回读核验（2.6+ MiB/s，上传约 22 秒）。
- **② 切换启动原厂 A 槽（保留不死 Web U-Boot）**：方案一无损双系统切换，重启直接进原厂系统，但**按住 Reset 上电依然可以随时呼出不死 Web U-Boot**。
- **③ 彻底卸载恢复纯原厂**：随时一键清除 B 槽校验头，完全还原出厂状态。

### 下载地址与配套教程

- **📦 最新 V5R29 完整发布页（推荐 · 6B3 + 7B4 双版本）**：前往 **[GitHub Releases · v5r29-2258-full](https://github.com/OYang66/zte-sr7410-openwrt/releases/tag/v5r29-2258-full)** 下载（已刷 V5R17~V5R28 的路由器也可在 **「系统 → 备份与升级」** 直接一键在线检测更新）：
  - **`SR7410-WEB-7B4-V5R29.bin`**（原厂 `V1.0.0.7B4.8000` 专用 Web 单文件固件，支持后台直接刷写与不死 Web U-Boot 刷写）
  - **`SR7410-WEB-6B3-V5R29.bin`**（原厂 `V1.0.0.6B3.8000` 专用 Web 单文件固件，支持后台直接刷写与不死 Web U-Boot 刷写）
  - **`SR7410-SSH-Flasher.exe`**（v1.3.0 独立 Windows 图形化刷机工具，已内置 6B3 & 7B4 不死 Web U-Boot）
- **📖 不死 Web U-Boot 图文完整教程（必读）**：**[docs/WEB-UBOOT-GUIDE.md](docs/WEB-UBOOT-GUIDE.md)**
- **📖 免拆机 SSH 图形刷机工具详细说明**：**[docs/SSH-FLASHER-GUIDE.md](docs/SSH-FLASHER-GUIDE.md)**
- **🧪 其他原厂版本一键只读采集与适配提交教程**：**[docs/STOCK-COLLECT-GUIDE.md](docs/STOCK-COLLECT-GUIDE.md)**
- **🔧 刷机工具与不死 Web U-Boot 开源源码**：[`tools/sr7410-ssh-flasher/`](tools/sr7410-ssh-flasher/) ｜ [`uboot/src/web_recovery/`](uboot/src/web_recovery/) ｜ [`tools/taier-speedtest/`](tools/taier-speedtest/)
- **🔌 传统拆机 TTL 串口 / U-Boot 救砖教程**：[docs/FLASHING-GUIDE.md](docs/FLASHING-GUIDE.md)

### 极简两步刷机流程

1. **第一步（原厂 SSH 一键刷入不死 Web U-Boot）**：电脑网线**务必接路由器背面的 `LAN2` 口**，双击 **`SR7410-SSH-Flasher.exe v1.3.0`** 连接原厂 SSH 完成自动体检，点击顶部 **「一键刷入不死 Web U-Boot」**（5~10 秒完成，全程只操作 B 槽，失败自动回退原厂 A 槽）。
2. **第二步（按住 Reset 进 Web 后台刷 ImmortalWrt）**：确认电脑网线**接在路由器 `LAN2` 口** → 路由器断电 → 按住背面 **Reset** 键不放再插电 → 看到 **红白灯交替闪烁** 后松开 → 电脑有线自动获取 `192.168.5.2`（⚠️ **若红白灯已交替闪烁但打不开 `http://192.168.5.1/`，请确认网线插在 `LAN2` 口并将网线拔掉再重新插上**，强制网卡重新向 U-Boot DHCP 获取网络信息，避免旧网络缓存干扰） → **建议用浏览器无痕/隐私模式**打开 **`http://192.168.5.1/`**（避免之前缓存的 `192.168.5.1` 后台记录导致进不去） → 上传对应的 `SR7410-WEB-6B3-V5R29.bin` 或 `SR7410-WEB-7B4-V5R29.bin` → 提示刷写成功并自动重启后，**先耐心等待约 2 ~ 3 分钟让路由器自行完成首次初始化**。

> ⏳ **重要提醒①（防心急误断电）**：无论是 **刷机完成后自动重启**，还是 **切换/恢复原厂系统后自动重启**，请不要着急，**耐心等待约 2 ~ 3 分钟让路由器自行完成初始化启动**，切勿心急提前拔电或反复插拔重启！
>
> ⚡ **重要提醒②（刷写固件后强烈建议做一次断电冷启动，防止 5G Wi-Fi 未初始化）**：Web U-Boot 刷写完成后执行的是**软件重启（热复位）**，SR7410 的 5G 无线芯片（PCIe0 `QCN9274`）在热复位后偶发停留在未完全初始化状态（表现为后台 `radio0` 显示“设备未激活”或搜不到 5G 信号）。**首次等待 2~3 分钟启动完成后，强烈建议拔掉路由器电源线静置 3 ~ 5 秒再重新通电（冷启动）一次**，即可确保 5G 与 2.4G 双频 Wi-Fi 7 全部满血就绪！

![SR7410 SSH 图形刷机工具主界面](docs/images/10-ssh-flasher-main.png)

---

## V5R16 原厂高级功能移植与满速测速（图文介绍）

**V5R16** 在 100% 保留稳定实测的 **Kernel `#2258`** 及原版 192 个无线/NPU/2.5G 驱动模块的前提下，新增编译了 11 个与 `#2258` 精准 `0x2c0` ABI 对齐的内核外挂模块（`nft_fullcone.ko`、`ksmbd.ko`、`fat`/`vfat`/`exfat`/`ntfs3.ko`、`nls_utf8`/`cp936` 等），完整移植中兴原厂 `V1.0.0.7B4.8000` 核心功能，并同步合入 7 项实机巡检稳定性修复与 2.4G 智能家居深度兼容优化：

### 1. Wi-Fi 高级特性（MU-MIMO + Wi-Fi 7 Preamble Puncturing）
路径：**网络 → Wi-Fi 高级特性**
- **MU-MIMO**：一键开关多用户多输入多输出，提升多终端并发吞吐（保护 2.4G IoT 设备不受影响）。
- **Preamble Puncturing（前导码打孔）**：Wi-Fi 7 EHT 核心特性，当 160MHz 宽信道中部分子信道受干扰时自动打孔跳过，在高干扰环境下维持高速稳定连接，页面实时回显 `hostapd` 生效状态。

![Wi-Fi 高级特性界面预览](docs/images/14-v5r16-wifi-adv.png)

### 2. NAT 类型配置（全锥型 NAT）· 组播（IGMP / MLD）· IPTV 专线
路径：**网络 → NAT / 组播 / IPTV**
- **NAT 类型切换**：内置原生编译的 `nft_fullcone.ko` 内核模块，支持在 **端口受限 NAT** 与 **全锥型 NAT（Full-Cone）** 间一键切换，大幅改善主机游戏联机与 P2P 穿透。
- **组播管理**：支持 IPv4 **IGMP 侦听** / **IGMP 代理（`igmpproxy`）** 与 IPv6 **MLD 代理（`omcproxy`）** 独立开关。
- **IPTV 专线/VLAN 桥接**：可指定任意 LAN 口（如 `LAN4`）与 WAN 口或指定 VLAN ID 建立透明桥接，直通光猫 IPTV 机顶盒。

![NAT 组播 IPTV 界面预览](docs/images/15-v5r16-nat-multicast-iptv.png)

### 3. USB 3.0 存储管理 + Samba（ksmbd）+ FTP（vsftpd）文件共享
路径：**服务 → USB 与文件共享**
- **USB 存储管理**：提供 ext4 / FAT32 / exFAT / NTFS3 管理入口。新源码只读状态、不自动探测，显式挂载/卸载由互斥任务处理；“卸载分区”不等于整盘可安全拔出。当前实机未确认 UAS 可用，测试者硬盘尚未完成真实挂载/持续读写验收。
- **内核级 Samba（`ksmbd.ko`）**：共享地址跟随实际 LAN IP，支持只读/读写权限设置；命令与进程状态反馈不替代客户端访问验证。
- **FTP 服务（`vsftpd`）**：共享地址跟随实际 LAN IP，错误写入/服务命令不再假报成功；访问与吞吐仍须实际验收。

![USB 与文件共享界面预览](docs/images/16-v5r16-usb-samba-ftp.png)

### 4. 满速测速中心（Homebox 局域网 + 中国信通院 · 全球网测外网 + iperf3）
路径：**网络 → 满速测速 (Homebox)**
- **① 局域网满速测速（Homebox `:3300`）**：测试 **当前电脑/手机 ↔ 本台 SR7410** 的局域网极限吞吐，轻松验证 Wi-Fi 7 与 2.5G 有线口是否跑满。
- **② 外网宽带满速测速（中国信通院 · 全球网测 `taier-speedtest`）**：专为中国宽带环境打造，自动识别出口省份/城市/运营商（电信/联通/移动/广电），并发探测周边节点并自动选择延迟最低的本省空闲节点，8 线程本地直测（实测本地节点延迟 **4.4 ms**，千兆宽带直跑 **943.56 Mbps**），每秒实时刷新速率。
- **③ iperf3 服务端**：一键启停 `iperf3 -s`，方便专业多流压测。

![满速测速中心界面预览](docs/images/17-v5r16-speedtest-homebox-taier.png)

### 5. V5R26 新增功能实机图文介绍（CPU 超频、去广告、智能信道体检与 1.4 GHz 测速）

1. **CPU 五档超频控制与看门狗回退（默认安全 1.0 GHz 启动）**
   路径：**系统 → CPU 超频**
   - 开机始终先以 `1.0 GHz` 安全频率启动，只有硬件 `watchdog0`（30s）与持久存储检查就绪后才按需应用选择频率；异常死机或直接断电重启会自动解锁回退至 `1.0 GHz`，防止无限卡死。
   - **硬件上限说明**：主板 PWM 核心调压表 `vcc0v8_a53` 上限为 `0.881 V`、驱动 PLL 查表最高 `2.8 GHz / 2 = 1.4 GHz`，**因此软件与供电最高安全边界为 `1.4 GHz`，不支持超至 `2 GHz`**。

   ![系统 CPU 超频与启动保护界面](docs/images/19-v5r26-cpu-overclock.png)

2. **AdBlock Fast DNS 去广告与 Google Play / 测速兼容白名单**
   路径：**服务 → AdBlock Fast**
   - 采用 `dnsmasq.servers` 压缩缓存（不膨胀 `/overlay`），默认加载 `anti-AD`、`AdAway`、`Yoyo` 等规则（约 `10.5 万+` 拦截域名）并每日凌晨 `04:00` 自动更新；内置 Google Play 商店 CDN 与国内测速域名白名单，解决手机下载卡“等待中”问题。
   - **使用提示**：DNS 去广告、OpenClash 等插件都会对域名解析与流量转发带来额外干预，可能影响网速上限、时延或个别网站访问兼容性，请结合需要自行决定是否开启或调整规则。

   ![AdBlock Fast DNS 广告过滤界面](docs/images/20-v5r26-adblock-fast.png)

3. **Wi-Fi 智能信道体检与同频抗干扰优化**
   路径：**网络 → Wi-Fi 高级特性**
   - 新增周边 Wi-Fi 扫频与空口评分：2.4GHz 自动在 `1 / 6 / 11` 互不重叠信道避让拥堵并保持 IoT 兼容；5GHz 支持「极速 160MHz（CH 36~48 + 前导码打孔）」与「强穿墙高功率 80MHz（CH 149~161，33 dBm，免 DFS）」一键切换，同频宽优先使用 802.11h CSA 无感切换。

   ![Wi-Fi 高级特性与智能信道体检界面](docs/images/21-v5r26-wifi-smart-channel.png)

4. **路由器本机测速提示与 1.4 GHz 实测突破千兆**
   - 在 **网络 → 满速测速** 页面明确提示「本机测速由路由器 CPU 直接收发，不走 NPU 硬件卸载」；实测主频升至 `1.4 GHz` 后，路由器本机全球网测下行从 **`824.60 Mbps`** 提升至 **`1016.06 Mbps`**（峰值 `1060.89 Mbps`），无线/高速终端实测可达 **`1344.48 Mbps`**（时延 `6 ms`）。

   | 本机 1.4 GHz 全球网测 | 终端直连测速实拍（1344.48 Mbps · 已去隐私） |
   | :---: | :---: |
   | ![满速测速提示与 1.4 GHz 本地实测](docs/images/22-v5r26-speedtest-overclock.png) | <img src="docs/images/18-v5r26-speedtest-1344mbps.jpg" alt="终端测速实拍 1344.48 Mbps" width="280" /> |

### 6. V5R16 同步合入的 7 项实机巡检修复与 2.4G 智能家居兼容增强
- **2.4G 智能家居全面兼容**：默认 2.4G（`radio1`）开启 `legacy_rates='1'`（恢复 802.11b `1/2/5.5/11 Mbps` 基础速率）、`disassoc_low_ack='0'`（防休眠设备被误踢）、默认加密 `psk2`（`ieee80211w='0'`），彻底解决老旧 2.4G IoT/智能家居连不上的问题；5G 保持 Wi-Fi 7 `EHT80/160` + `sae-mixed`。
- **7 项底层稳定性巡检修复**：
  1. `/bin/genwancfg`：多拨禁用且无受管对象时走严格空操作，消除误重载网络/防火墙；
  2. `/usr/sbin/sr7410-wifi-watchdog`：新增 `autostart=false` 与启用接口检查，主动关闭无线不再误判故障重启；
  3. `/etc/init.d/zte-mesh`：`search` 发现守护改为 `respawn 240 5 5`，修复 300s 正常退出累计 6 次后停服的缺陷；
  4. `network.globals`：自动确保双核 RPS/RFS（`packet_steering='2'`、`steering_flows='2048'`）持久化；
  5. `nlbwmon`：确保 2 MiB Netlink 接收缓冲（`2097152`）；
  6. 恢复 ROM 内 17 个缺失命令软链（`/sbin/tc` 及 16 个 `iptables*`/`ip6tables*`）；
  7. `nf_conntrack_tcp_timeout_established` 恢复为标准 `7440` 秒，避免长连接闲置过早断连，并为 `dhcp.lan.force` 增加桥接模式（`ignore=1`）防护。

---

## 实机运行截图

以下为中兴 SR7410 实机刷入 **ImmortalWrt 25.12.1 + Kernel `#2258` / RootFS `V5R13`** 后的运行实拍：

### 1. 系统概览与硬件芯片 / NPU 流表加速监控
实时展示 ZX279133 双核主频（`1.40 GHz`）与温度（`41.5 °C`）、双 `QCN6224` Wi-Fi 7 无线与 512M 低内存档位、双 2.5G + 千兆网口、以及 **ZX279133 原生 NPU 硬件流表卸载实时命中状态**。

![系统概览与硬件芯片及NPU加速状态](docs/images/01-overview-hw-npu.png)

### 2. 内存占用、持久化存储、五口物理丝印状态与 IPv4/IPv6 双栈
启用 `ath12k` 512M 内存档位后系统可用内存充裕（`550+ MiB / 947 MiB` 可用）；五口状态与机身物理丝印（`WAN 2.5G` / `LAN1 2.5G` / `LAN2~LAN4`）完全一致，IPv4 与 IPv6 双栈正常工作。

![内存存储五口状态与双栈网络](docs/images/02-memory-ports-network.png)

### 3. 双频 Wi-Fi 7（5GHz EHT160 + 2.4GHz EHT20）多终端稳定并发
双频 Wi-Fi 7 稳定运行，5GHz 无线高速连接且 2.4GHz 多台 IoT/智能家居终端同时稳定在线。

![双频Wi-Fi7无线状态与已连接终端](docs/images/03-wifi7-dualband-stations.png)

### 4. Turbo ACC 网络加速（ZTE NPU 硬加速开关）与特色功能菜单
支持在 LuCI 中一键配置软件 Flow Offload、**ZTE NPU 硬件加速** 与 BBR，并内置中兴组网（ZTE EasyMesh）、多线多拨（SyncDial）、MultiWAN 管理器、SQM/QoS 等完整功能。

![TurboACC网络加速与特色功能菜单](docs/images/04-turboacc-npu-menu.png)

### 5. 双系统切换 — LuCI 网页一键切回原厂 A 系统
新增 **系统 → 切回原厂系统** 页面，实时检测 `b_header`（128 KiB）分区可写就绪状态；免拆机免串口，二次确认后自动擦除 B 槽校验头并安全重启回原厂 A 槽系统。

![LuCI网页一键切回原厂A系统](docs/images/06-switch-stock-luci.png)

---

## 无线测速对比（ImmortalWrt vs 原厂系统）

### 最新实测：主路由千兆宽带直连（5GHz EHT160 + Wi-Fi 6 终端）

经完成 **5GHz PCIe Gen3 满速链路 + 信道 36 `EHT160`（160MHz 频宽）+ 全接口双核 RPS/RFS + 低延迟 TCP/BBR 调优 + ZX279133 NPU 硬件流表卸载** 后，使用 **Wi-Fi 6** 终端直连 SR7410（作为主路由 2.5G WAN 口 PPPoE 拨号接入 1000M 宽带）实测无线速率直接突破千兆：

| 测速项目 | 实测结果 | 测试条件说明 |
| --- | --- | --- |
| **下行速率** | **`1128.11 Mbps`** | 1000M 宽带无线跑满并突破千兆，全程速率曲线平稳 |
| **上行速率** | **`68.66 Mbps`** | 跑满宽带签约上行带宽 |
| **Ping 时延** | **`8 ms`** | 成都联通测速节点，低抖动低延迟 |
| **无线配置** | `5GHz 信道 36 / EHT160 (160MHz)` | 国家码 `CN`，底噪 `-98 dBm`，PCIe Gen3 x1 (`8.0 GT/s`)，Wi-Fi 6 终端测速 |

<p align="center">
  <img src="docs/images/09-speedtest-wifi6-160mhz.jpg" alt="Wi-Fi 6 终端 5GHz EHT160 实测 1128.11 Mbps" width="380" />
</p>

### 早期对比：二级路由环境（ImmortalWrt vs 原厂系统）

**实测结论**：经实机对比测试，**ImmortalWrt 与原厂系统无线网速无区别**（本次测试中 ImmortalWrt 的平均速率与最低速率波动更小、表现平稳）。

**测试环境说明**：
- **测试终端**：`iPhone 14 Pro Max`（由于目前家中只有两台 iPhone 14 系列设备、暂无 Wi-Fi 7 终端，本次仅实测 **Wi-Fi 6** 速率）；
- **组网条件**：在上级路由（**京东云雅典娜**）负责宽带拨号的二级路由环境下完成对比测试（调试期间仅有一条宽带，无法两台路由器同时拨号）；
- **测速工具**：宽带测速宝。

| 对比系统 | 最高速率 | 平均速率 | 最低速率 |
| --- | --- | --- | --- |
| **ImmortalWrt 系统（B 槽）** | `700.92 Mb/s` | `694.65 Mb/s` | `686.48 Mb/s` |
| **原厂系统（A 槽）** | `724.34 Mb/s` | `651.69 Mb/s` | `622.10 Mb/s` |

| ImmortalWrt 系统测速 | 原厂系统测速 |
| :---: | :---: |
| ![ImmortalWrt系统测速](docs/images/07-speedtest-immortalwrt.png) | ![原厂系统测速](docs/images/08-speedtest-stock.png) |

---

## 默认访问地址与密码（刷机后必看）

使用本仓库 `files/etc/config/` 公共默认配置构建并刷入后，首次开机的默认登录与无线连接信息如下：

| 项目 | 默认值 | 说明 |
| --- | --- | --- |
| **后台管理地址** | `http://192.168.5.1` | 同时支持本地域名 `http://sr7410.lan` |
| **LAN 子网 / DHCP** | `192.168.5.0/24` | DHCP 分配范围 `192.168.5.100 ~ 192.168.5.199` |
| **管理用户名** | `root` | Web (LuCI) 与 SSH 通用 |
| **默认登录密码** | `Sr7410#Owrt2026` | 首次登录后请立即在 **系统 → 管理权** 或 `passwd` 修改 |
| **SSH 登录** | `ssh root@192.168.5.1` | 端口 `22`，登录后可在 `/etc/dropbear/authorized_keys` 添加公钥 |
| **默认 5GHz Wi-Fi 名称** | `SR7410-5G` | 信道 `36`，频宽 `EHT160`（160MHz，支持切 `EHT80`），国家码 `CN` |
| **默认 2.4GHz Wi-Fi 名称** | `SR7410-2.4G` | 信道 `6`，频宽 `EHT20`，RX 天线链 `0x6`（开机自动校准） |
| **默认无线密码** | `Sr7410#2026` | WPA2/WPA3 混合加密（`sae-mixed`），双频一致，建议首次登录后修改 |
| **默认 WAN 口模式** | `DHCP`（位于 `eth0` / 丝印 2.5G WAN） | 拨号上网请在 **网络 → 接口 → WAN** 切换为 PPPoE |
| **Web 界面与主题** | 简体中文 / `Argon` 主题 | 内置 `apk` 包管理器（ImmortalWrt 25.12 新一代包管理） |

> 🔒 **安全提醒**：
> - 请在首次进入后台后第一时间修改 `root` 登录密码与双频 Wi-Fi 名称/密码。
> - 默认无线配置模板（`files/etc/config/wireless`）未硬编码任何 MAC 地址，系统将自动读取本机 `tags` 分区/射频校准信息。

---

## 硬件规格与实测支持状态

| 硬件模块 | 规格参数 | 本版支持与实测状态 |
| --- | --- | --- |
| **处理器 (SoC)** | ZTE ZX279133，双核 ARM Cortex-A53 | ✅ 原厂默认稳频 `1.0 GHz`（Rev4 消除体质挑片导致的 42s 超频重启），内置 PVT 温度传感器 |
| **运行内存 (RAM)** | 1024 MiB DDR4 (2133 Mbps) | ✅ 启用 `ath12k` 512M 内存档位，节省 ~80–110 MiB 无线内存 |
| **闪存 (Flash)** | 256 MiB SPI-NAND（擦除块 128 KiB，页 2048，OOB 128） | ✅ 目前已知并实机适配：**① Winbond（华邦）SPI-NAND**、**② 原厂混用 Foresee（江波龙）SPI-NAND（`JEDEC ID：cd 52 52`）**；**双系统 A 槽只读保护 + B 槽持久化**（⚠️ 尚不清楚是否存在其他未适配闪存混用，未适配批次可能卡红灯，可通过不死 Web U-Boot 恢复原厂） |
| **2.5G 网口 ×2** | 双 `RTL8221B-VB-CG` 2.5G PHY（XMAC0 / XMAC1） | ✅ 2.5Gbps 满速协商 + 原生动态 PPU5/PPU6 NPU 硬件卸载 |
| **千兆网口 ×3** | 三口原生集成 GEPHY（SMAC0 / SMAC1 / SMAC2） | ✅ 全部正常桥接至 `br-lan`，支持 NPU 硬件流表转发 |
| **双频 Wi-Fi 7** | 双 PCIe Gen3 x1 `QCN9274 / QCN6224` (`pci17cb,1109`) | ✅ `ath12k` 双频 2.4G + 5G EHT80/160 实机冷启动与收发载荷通过 |
| **硬件加速 (NPU)** | ZX279133 NPPT / PPU（微码 `0x10001.0x1`） | ✅ 支持单/双 WAN、IPoE 与 PPPoE（含 Session ID 硬件改写）硬件流表卸载 |
| **USB 3.0** | `zx279133-xhci` (`15010000`) | ✅ DTS 已启用 |
| **状态指示灯** | 原厂双色 LED（红 `GPIO27` / 白 `GPIO17`，低电平有效） | ✅ GPIO-v2 单主控守护（开机闪烁 / 联网常白 / 断网红灯） |

---

## 物理网口与系统接口映射

Kernel `#2258` 已将内核网络设备命名与路由器背面物理丝印 **100% 严格对齐**：

| 机身丝印 | 物理规格 | 内核接口名 | 硬件 MAC / NPU 引擎 | 默认角色 |
| --- | --- | --- | --- | --- |
| **WAN** | 2.5G | `eth0` | XMAC0 / PPU 5 (`14f01000.mdio:01`) | WAN（支持 DHCP / PPPoE / NPU 硬件卸载） |
| **LAN1** | 2.5G | `lan1` | XMAC1 / PPU 6 (`14f02000.mdio:01`) | LAN (`br-lan`)，支持动态切为第二 WAN |
| **LAN2** | 1G | `lan-cpu0` | SMAC2 / PPU 3 (`14f01000.mdio:0c`) | LAN (`br-lan`) |
| **LAN3** | 1G | `lan-cpu2` | SMAC1 / PPU 2 (`14f01000.mdio:0b`) | LAN (`br-lan`) |
| **LAN4** | 1G | `lan-cpu1` | SMAC0 / PPU 1 (`14f01000.mdio:0a`) | LAN (`br-lan`) |

---

## 最新最终版核心优化与修复（V5R15 Rev4 / Kernel #2258）

### 1. 原生 ZX279133 NPU 硬件流表卸载（支持单/双 WAN 与 PPPoE）
- 深度改造 `zx279133-np.c`、`zx279133-idm.c`、`zx279133-offload.c`、`zx279133-main.c`：
  - 实现 **动态 PPU5/PPU6 WAN/LAN 角色切换**，通过 `/usr/libexec/zx279133-wan-ports` 自动扫描防火墙 `wan`/伪装区域并写入 `wan_ports` sysfs，无缝支持单 WAN、双 WAN 或自定义 WAN 口切换；
  - 完整实现 **PPPoE 硬件 Push/Pop 与 Session ID 改写**，打通有线宽带 PPPoE 场景下的 NPU 硬件加速；
  - `sr7410-feature-guard` 自动检测 SQM / QoS / EQoS / `mwan3` 及 OpenClash TUN 模式，冲突时自动退避避免绕过限速或分流规则；OpenClash Redirect/TProxy 模式与流量卸载可安全共存。

### 2. PCIe 与 Wi-Fi 7 (`ath12k`) 冷启动稳定性与内存深度优化
- **PCIe 冷启动修复**（`zx279133-pcie-shared.c`、`pcie-zx279133.c`）：规范 `PERST#` 20ms 复位保持与释放后 `>=100ms` `T_PVPERL` 延时，Gen3 链路建立后增加 `>=100ms` 稳定等待 + 最多 2 次有界冷启重扫，彻底解决断电重启偶发 5GHz PCIe0 掉卡；同时调优 `MPS=256 / MRRS=512`。
- **内存占用锐减 ~80–110 MiB**（`ath12k/core.c` + `50-sr7410-radio`）：新增 `sr7410_mem_mode=1` 启用 OEM 512M 内存档位，避免桌面级默认缓冲吃空路由器内存。
- **2.4GHz 吞吐与校准修复**（`ath12k/mac.c` + `/etc/init.d/done`）：修复稀疏 RX 掩码（`rxantenna=6`，物理链 1+2）在 HT/VHT/HE 协商中的上游 Bug；开机通过 RAM 临时 UCI delta 执行一次性 `0x2 → 0x6` 冷启校准（零闪存写入），确保 2.4GHz 断电重启后持续满血。
- **消除卡顿与刷屏日志**（`ath12k/mac.c`、`wmi.c`、`pci.c`、`hal.h`）：修复 DFS 上下文误报 `WARN_ON`；为 `bss_survey` 超时加入熔断锁存（消除 3 秒 wiphy 锁死与周期性刷屏）；双频 IRQ 默认拆绑至不同 CPU 核心（5GHz → CPU1，2.4GHz → CPU0）并调优 DP 中断聚合定时器。

### 3. 系统调度、网络栈与双核负载均衡
- **原厂默认稳频 1.0 GHz（Rev4 关键修复）**：全系 6B3 / 7B4 设备树与 `sr7410-cpufreq` 恢复与原厂完全一致的 `1.0 GHz` 稳定主频，彻底消除部分芯片体质在 1.4 GHz 下约 42~46 秒触发内核崩溃重启的问题；同时修复 7B4 的 `preinit` 挂载门禁（原生兼容 16.75 MiB `rootfs_data` 与 `mtdblock9`）。
- **双核中断与软中断分流**：`sr7410-irq-balance` 将 5G/IDM 绑 CPU1、2.4G/ETH 绑 CPU0；`95-sr7410-pppoe-rps` 在接口 UP 时自动对 `pppoe-wan`、`lan1`、`eth0`、`phy0-ap0`、`phy1-ap0` 启用双核 RPS/RFS；`99-sr7410-opt.conf` 优化 4MB socket 缓冲、`nf_conntrack_max=32768`、TCP FastOpen 及 MTU 探测。

### 4. 多线多拨（SyncDial + MWAN3）无损修复
- 重构 `/bin/genwancfg` 与 SyncDial LuCI/Init/Hotplug：仅接管 `vwan*` 虚拟接口，**不再破坏物理主 WAN 连接或全局强杀 `pppd`**；规范 `mwan3` 策略名 `sd_balanced` 与规则 `sd_default_v4`，支持 DHCP 与 PPPoE 上联多拨。
- 补齐 `/usr/share/ucitrack/luci-app-syncdial.json` 并将 `/etc/init.d/syncdial` 切换为标准 `rc.common`（`START=99`，含 `boot/start/reload/restart`），修复 LuCI「保存并应用」与开机自启无法可靠触发 `/bin/genwancfg` 的问题。

### 5. LuCI 专属硬件监控、状态灯与 ZTE EasyMesh
- **LuCI 概览实时监控卡片**（`15_sr7410_hw.js` + `sr7410_hw`）：一目了然查看 SoC 温度、CPU 频率、双频 Wi-Fi（V5R10 按实际 `freq_mhz >= 5000` 精准判定频段）、五口速率、NPU 硬件卸载与软件流表状态。
- **原厂双色 LED 守护**（`src/ledgpio/ledgpio.c` + `sr7410-status-led`）：按联网健康状态自动切换白灯/红灯/闪烁。
- **ZTE EasyMesh 集成**（`zte-mesh` LuCI 界面与服务）、LuCI `uci.uc` `apply_unchecked` HTTP `204` 状态码修复及 `rpcd` 零全局可写文件安全门禁。

### 6. 双系统防变砖设计与一键切回原厂 A 系统（A 槽永久只读保护）
- **精确分区只读隔离（V5R12+ / V5R13 DTB）**：设备树 `dts/sr7410-persistent-bdata.dts` 将原厂 A 槽 `mtd4` (`kernel1`, `[0x800000, 0x5800000)`)、B 槽镜像区 `mtd5` (`kernel2`, `[0x5800000, 0x93e0000)`) 以及 `bootloader`/`tags`/`wifi`/`oem_cfg`（合并原 `usercfg` + `defcfg`）全部声明为 `read-only`；仅暴露 B 槽末尾 128 KiB 校验头 `mtd6` (`b_header`, `[0x93e0000, 0x9400000)`) 与 20 MiB `mtd7` (`rootfs_data`) 为可写，同时保持 `mtd7`/`mtd8` (`root=/dev/mtdblock8`) 编号完全兼容；
- **启动早期 MTD 准入护栏**：`files/lib/preinit/80_mount_root` 在 preinit 阶段强制核验全部 9 个 MTD 分区名称、几何大小与可写位，仅放行 `mtd6`（`b_header`, 128 KiB）与 `mtd7`（`rootfs_data`, 20 MiB）可写，其余分区必须只读；
- **Web / SSH 一键切回原厂 A 系统**：
  - **LuCI 网页**：进入 **系统 → 切回原厂系统**（`switch-stock.js` + `luci.sr7410-system` ucode RPC + 菜单/ACL），实时校验 `b_header` 128 KiB 可写状态与原厂 `kernel1` 存在性，二次确认后仅擦除 128 KiB `b_header` 并自动重启引导至原厂 A 系统；
  - **SSH 命令行**：运行 `/usr/sbin/sr7410-switch-stock --check` 可只读体检；运行 `sr7410-switch-stock`（交互输入 `STOCK` 确认）或 `sr7410-switch-stock --confirm` 即可安全切回原厂系统；
  - **切回后如何再次回到 ImmortalWrt**：原厂 A 槽与 B 槽内核/RootFS 均完整保留，只需串口进入 U-Boot 写回对应的 128 KiB `B-header-LAST-*.bin` 到 `0x93e0000` 即可恢复 B 槽启动；
- **驱动一致性门禁**：`files/lib/preinit/90-sr7410-qualified-wifi` 强校验 `#2258` 内核与 `/rom` 中 `ath12k.ko` 的 SHA256 一致性，防止旧 overlay 文件污染驱动。

---

## 刷机到路由器的快速步骤

> 📖 **完整图文级命令、分区表、坏块检查、升级与救砖指南请参阅：[docs/FLASHING-GUIDE.md](docs/FLASHING-GUIDE.md)**

### 核心原则（安全红线）
- **只刷 B 槽**（`0x5980000` 内核、`0x5ea0000` RootFS、`0x93e0000` 校验头），**绝对不要动原厂 A 槽 `[0x800000, 0x5800000)` 及 B 槽前置 U-Boot `[0x5800000, 0x5980000)`**！
- **先擦校验头 → 写内核并回读校验 → 写 RootFS 并回读校验 → 最后写校验头**（Header-Last 原子提交，中途断电自动回退原厂 A 系统）。

### 简明操作流程

1. **串口接线（不接 VCC！）**：路由器断电，按主板 TTL 针脚顺序连接 USB-TTL（波特率 `115200 8N1` 无流控）：
   - **TTL 接线顺序（`pin1` 是 `VCC`）**：**黄：`VCC`（实际使用切勿连接，悬空）** / **橙：`TXD`（接模块 `RXD`）** / **绿：`RXD`（接模块 `TXD`）** / **蓝：`GND`（接模块 `GND`）**。
   - 电脑网线连路由器 LAN2，电脑静态 IP 设为 `192.168.5.126/24` 并启动 TFTP 服务（如 Tftpd64），放入 `B-kernel-2258-V5R13.bin`、`B-root-2258-V5R13.bin`、`B-header-LAST-2258-V5R13.bin`。

   ![SR7410 主板 TTL 接线顺序（黄:VCC / 橙:TXD / 绿:RXD / 蓝:GND，pin1 是 VCC）](docs/images/05-ttl-pinout.jpg)
2. **进入 U-Boot**：路由器上电，看到 `*** Press 1 means entering boot mode***` 时立刻按 `1`；若提示 `Please:`，输入控制台口令 **`5cE080@fyBD`** 回车，进入 `=> ` 提示符。
3. **TFTP 下载到 RAM 并核对 CRC32**：
   ```text
   setenv ipaddr 192.168.5.1
   setenv serverip 192.168.5.126
   setenv tftpblocksize 1024
   tftpboot 0x87000000 B-header-LAST-2258-V5R13.bin
   crc32 0x87000000 0x20000
   tftpboot 0x87100000 B-kernel-2258-V5R13.bin
   crc32 0x87100000 0x520000
   tftpboot 0x89000000 B-root-2258-V5R13.bin
   crc32 0x89000000 0x2920000
   ```
   *(若自行编译，请将 `0x2920000` 替换为自己 `B-root` 文件按 `0x20000` 对齐的实际十六进制长度。)*
4. **原子化写入并回读核验**（所有 CRC32 均需与本地文件完全一致）：
   ```text
   nand erase 0x93e0000 0x20000

   nand erase 0x5980000 0x520000
   nand write 0x87100000 0x5980000 0x520000
   nand read 0x80000000 0x5980000 0x520000
   crc32 0x80000000 0x520000

   nand erase 0x5ea0000 0x3540000
   nand write 0x89000000 0x5ea0000 0x2920000
   nand read 0x80000000 0x5ea0000 0x2920000
   crc32 0x80000000 0x2920000

   # 首次全新安装可取消下一行注释以清空旧 B 槽用户区；后续升级请勿执行！
   # nand erase 0x9400000 0x1400000

   nand write 0x87000000 0x93e0000 0x20000
   nand read 0x80000000 0x93e0000 0x20000
   crc32 0x80000000 0x20000
   ```
5. **断电冷启动**：拔掉串口 TX/RX，断开电源线等待 **8~10 秒** 后重新通电。等待约 1 分钟，访问 `http://192.168.5.1`（账号 `root`，密码 `Sr7410#Owrt2026`）。
6. **随时切回原厂 A 系统**：
   - **免串口一键切回（推荐）**：进入 LuCI **系统 → 切回原厂系统** 点击切回并确认，或在 SSH 执行 `sr7410-switch-stock`（输入 `STOCK` 确认）；
   - **串口 U-Boot 切回**：串口进入 U-Boot 执行 `nand erase 0x93e0000 0x20000 && reset` 即可秒回原厂系统。

---

## 增强版原厂 U-Boot（新增 DHCP / ARP / TFTP RAM 救援功能）

本仓库同时提供经实机冷启动验收通过的 **原厂 U-Boot B 槽增强前缀** [`uboot/UBOOT-B-PREFIX-QUALIFIED.bin`](uboot/UBOOT-B-PREFIX-QUALIFIED.bin)（1.5 MiB，SHA256 `103359735caa8fb63e5c3bf74d6de402116c9baf70685fdb836a7467d47d6e69`，CRC32 `c605f32e`），并附完整 C 源码（[`uboot/src/`](uboot/src/)）与差异清单（[`uboot/DIFF.json`](uboot/DIFF.json)）。

> 📖 **完整刷写步骤、3 块 CRC32 校验值、`netdebug ramrescue` 使用教程与排错指南见：[docs/UBOOT-TFTP-GUIDE.md](docs/UBOOT-TFTP-GUIDE.md)**

### 核心亮点
- **原厂底座 + 零侵入**：仅修改原厂 `V1.0.0.6B3.8000`（`U-Boot 2021.01 (May 27 2025 - 22:22:05 +0800)`）B 槽前缀中的 **3 个 128 KiB 块**（`0x5800000` / `0x58e0000` / `0x5960000`），整块 CRC32 仍为 `c605f32e`（原厂 B 槽校验头无需重算）；正常开机不启动网络、不写 NAND、不改 `bootcmd`。
- **一键拉起 DHCP + ARP + TFTP RAM 救援**：在 U-Boot 控制台设置安全参数并运行 `netdebug ramrescue`，即可自动给直连 LAN2 的电脑分配 `192.168.77.2/24`（服务端 `192.168.77.1`），直接接收 TFTP PUT 上传至 RAM `0x90000000`（最大 `64 MiB`，实测 7.85 MiB 约 7.16 秒），自动完成 SHA256 与 FIT 格式核验。
- **简明用法**：
  ```text
  # 1) U-Boot 控制台（仅当前会话生效，切勿 saveenv）
  setenv rampeer <直连电脑网卡MAC>
  setenv ramsha <待传FIT文件的64位小写SHA256>
  setenv ramguard 15
  netdebug ramrescue

  # 2) 电脑（直连 LAN2、DHCP 自动获取到 192.168.77.2）通过 TFTP PUT 上传（文件名固定 kernel.itb）
  tftp -i 192.168.77.1 PUT your-ram-image.fit kernel.itb

  # 3) U-Boot 输出 RAM SHA256/FORMAT OK 后，先校验子镜像哈希再手动启动
  bootm start 0x90000000
  bootm 0x90000000
  ```
- **安全红线**：**严禁刷入 A 槽 `[0x800000, 0x5800000)` 或一级引导 `mtd0` (`0x0`)**；刷前务必确认当前 B 前缀 CRC32 为 `c605f32e`（原厂 `V1.0.0.6B3.8000`，其他版本严禁刷写），并严格遵循先擦 `0x93e0000` 校验头 → 写 3 个块并逐块回读校验 → 恢复校验头的原子顺序。

---

## 自行编译与打包说明

1. **基础源码基底**：
   - OpenWrt / ImmortalWrt：`ImmortalWrt 25.12.1`（基线提交 `1b50aaf`）
   - Linux 内核基底：`6.18.38+` + 上游 `cnjn/linux-mainline-zte-zxslc-sr1010`（ZX279133 主线移植）
2. **叠加本仓库内核驱动与设备树**：
   - 将 `kernel-sources/drivers/` 与 `kernel-sources/firmware/` 覆盖至内核源码树对应目录；
   - 使用 `dts/sr7410-persistent-bdata.dts` 编译板级 DTB（如需 RAM 临时只读测试使用 `dts/sr7410-qualified-ram.dts`）；
   - 编译 `Image` 与全部内核模块（保持 `Module.symvers` ABI 一致，ZTE 驱动 0 warnings）。
3. **编译 LED 守护程序**：
   ```bash
   aarch64-openwrt-linux-musl-gcc -O2 -Wall -Wextra -s src/ledgpio/ledgpio.c -o sr7410-ledgpio
   ```
   将产物放入 RootFS 的 `/usr/sbin/sr7410-ledgpio`。
4. **叠加本仓库用户态优化文件并校验权限**：
   ```bash
   sh scripts/apply_overlay.sh /path/to/your/rootfs
   ```
   *(如需使用 ZTE EasyMesh 运行时，可配合上游 [cnjn/zte-mesh](https://github.com/cnjn/zte-mesh) 构建运行时组件放入 `/usr/libexec/zte-mesh/`。)*
5. **打包 FIT 与验证**：
   - 使用 `scripts/mkfit_lzma.py` 构建 LZMA 压缩的 FIT 镜像；
   - 使用 `scripts/validate_fit.py` 执行严格 FDT/FIT 结构校验；
   - 使用 `mksquashfs`（`-comp xz -b 131072 -all-time 0 -mkfs-time 0 -no-xattrs -nopad`）打包 RootFS，再按原厂 B 槽格式计算内核/RootFS CRC32 生成 B 槽校验头即可。

---

## 仓库目录结构

```text
.
├── README.md                          # 项目总览、默认地址密码、优化亮点与快速刷机指南
├── LICENSE                            # GPL-2.0-only 开源协议
├── MANIFEST-V5R15-2258.json           # #2258 6B3 历史基线构建摘要与分区校验清单
├── MANIFEST-V5R15-2258-7B4.json       # #2258 7B4 历史基线构建摘要与分区校验清单
├── configs/
│   └── sr7410-packages.config         # 中文语言包与推荐功能包配置
├── dts/
│   ├── sr7410-persistent-bdata.dts    # 正式 B 槽持久化设备树（A 槽只读锁死 + 128KiB 可写 b_header）
│   ├── sr7410-qualified-ram.dts       # RAM 测试专用设备树（全闪存只读）
│   └── sr7410.dts                     # 基础板级设备树
├── kernel-sources/
│   ├── drivers/
│   │   ├── net/ethernet/zte/          # #2258 ZX279133 驱动（动态 PPU5/PPU6 + PPPoE NPU 硬卸载）
│   │   ├── net/wireless/ath/ath12k/   # #2258 ath12k Wi-Fi 7 驱动（512M 内存优化 + 2.4G 稀疏链修复）
│   │   ├── pci/controller/dwc/        # #2258 PCIe 冷启动时序 + 重扫 + MPS=256 修复
│   │   └── phy/zte/                   # PON/UNI SerDes PHY 驱动
│   └── firmware/zte/zx279133/
│       └── mcode_intel.bin            # ZX279133 PPU 微码
├── files/                             # V5R20 完整用户态优化叠加层（已脱敏，含公共默认配置）
│   ├── bin/genwancfg                  # 修复版 SyncDial 多线多拨配置生成器
│   ├── etc/                           # board.json、公共默认 UCI、init.d、sysctl、hotplug、uci-defaults、sr7410-version
│   ├── lib/
│   │   ├── preinit/                   # MTD 分区严格准入（放行 mtd6 b_header + mtd7 rootfs_data）+ ath12k 绑定护栏
│   │   └── upgrade/                   # SR7410 原生 sysupgrade 平台脚本（RAMFS stage2 + 内核围栏）与保留配置清单
│   ├── sbin/                          # fw4 包装器、tempinfo SoC 温度采集
│   ├── usr/                           # sr7410-webflash、sr7410-ota、sr7410-usb、sr7410-fullcone-apply、sr7410-switch-stock、ZTE EasyMesh、LuCI RPC
│   └── www/                           # LuCI 首页硬件监控卡片、整合版「备份与升级」页面、NAT/IPTV、USB 共享与 EasyMesh 页面
├── uboot/
│   ├── UBOOT-B-PREFIX-WEB-6B3.bin     # 6B3 不死 Web 恢复 U-Boot 前缀 (1.5 MiB, CRC32=c605f32e)
│   ├── UBOOT-B-PREFIX-WEB-7B4.bin     # 7B4 不死 Web 恢复 U-Boot 前缀 (1.5 MiB, CRC32=a8c44231)
│   ├── UBOOT-B-PREFIX-QUALIFIED.bin   # 早期 TFTP RAM 救援 U-Boot 前缀 (6B3)
│   ├── DIFF.json                      # 原厂 U-Boot B 前缀差异清单
│   └── src/                           # 不死 Web 恢复 U-Boot (`web_recovery/`) 与 TFTP 救援 C 源码
├── tools/
│   ├── sr7410-ssh-flasher/            # Windows 图形化刷机工具 v1.3.0（一键刷入不死 Web U-Boot + SSH 刷写 + 版本采集）
│   └── taier-speedtest/               # 中国信通院·全球网测 Go 源码
├── src/
│   ├── ledgpio/ledgpio.c              # SR7410 双色 LED GPIO-v2 守护源码
│   ├── mesh-led/                      # ZTE EasyMesh 子路由指示灯远程开关源码
│   ├── mesh-utf8/                     # ZTE EasyMesh 中文 UTF-8 SSID 校验与运行时补丁源码
│   └── webflash/                      # 内核硬围栏模块 (`sr7410_bfw.c`) 与静态原子刷写引擎 (`sr7410_webflash.c`)
├── scripts/
│   ├── apply_overlay.sh               # RootFS 叠加与权限/语法自动门禁脚本
│   ├── repack_optimized_rootfs.sh     # RootFS 重包与隐私/权限/ELF 校验脚本
│   ├── package_stable_firmware.py     # 6B3/7B4 单文件 SR74WEB1 固件打包与交叉校验器
│   ├── patch_mesh_utf8.py             # EasyMesh UTF-8 补丁应用脚本
│   ├── flash_b_slot_reference.sh      # U-Boot 刷写 B 槽参考命令清单
│   ├── mkfit_lzma.py                  # 纯 Python FIT 镜像构建器
│   └── validate_fit.py                # 严格只读 FIT/FDT 校验门禁
├── tests/                             # 全链路自动化回归测试套件（UI / RPC / Runtime / FIT / C 夹具）
└── docs/
    ├── WEB-UBOOT-GUIDE.md             # ⭐ 不死 Web U-Boot 刷机、Reset 救砖与双系统切换完整图文教程
    ├── SSH-FLASHER-GUIDE.md           # 免拆机 SSH 图形刷机工具教程
    ├── STOCK-COLLECT-GUIDE.md         # 多版本原厂固件只读适配采集教程
    ├── MESH-OPTIMIZATION.md           # ZTE EasyMesh 中文/型号/灯控优化说明
    ├── USB-MANAGEMENT-FIX.md          # USB 管理与内核模块 ABI 修复说明
    ├── OPTIMIZATION-V5R19-NAT.md      # Fullcone NAT 启动隔离与状态校验说明
    ├── OPTIMIZATION-V5R18.md          # 自动 DNS/DHCP 与每机无线 MAC 说明
    ├── FLASHING-GUIDE.md              # 传统 TTL 串口刷机、首次配置与救砖手册
    ├── UBOOT-TFTP-GUIDE.md            # 串口 TFTP RAM 救援使用教程
    ├── CHANGELOG.md                   # V5 → V5R20 完整变更记录
    └── images/                        # 不死 Web U-Boot 界面截图、LuCI 截图、测速对比图与 TTL 接线图
```

---

## 校验清单与版本历史

- 最新公开发布页见 **[GitHub Releases · v5r29-2258-full](https://github.com/OYang66/zte-sr7410-openwrt/releases/tag/v5r29-2258-full)**（含 `SR7410-WEB-6B3-V5R29.bin` / `SR7410-WEB-7B4-V5R29.bin` + 不死 Web U-Boot 6B3/7B4 + `SR7410-SSH-Flasher v1.3.0`，支持路由器后台「系统 → 备份与升级」直接检测在线更新）；校验清单见 [`MANIFEST-V5R29-2258.json`](MANIFEST-V5R29-2258.json)（历史清单保留于 [`MANIFEST-V5R28-2258.json`](MANIFEST-V5R28-2258.json)、[`MANIFEST-V5R27-2258.json`](MANIFEST-V5R27-2258.json)、[`MANIFEST-V5R26-2258.json`](MANIFEST-V5R26-2258.json)、[`MANIFEST-V5R25-2258.json`](MANIFEST-V5R25-2258.json)、[`MANIFEST-V5R24-2258.json`](MANIFEST-V5R24-2258.json)、[`MANIFEST-V5R23-2258.json`](MANIFEST-V5R23-2258.json)、[`MANIFEST-V5R22-2258.json`](MANIFEST-V5R22-2258.json)、[`MANIFEST-V5R21-2258.json`](MANIFEST-V5R21-2258.json)、[`MANIFEST-V5R20-2258.json`](MANIFEST-V5R20-2258.json)、[`MANIFEST-V5R15-2258.json`](MANIFEST-V5R15-2258.json) 与 [`MANIFEST-V5R15-2258-7B4.json`](MANIFEST-V5R15-2258-7B4.json)）。
- 详细演进与修复说明见 [`docs/CHANGELOG.md`](docs/CHANGELOG.md)。

---

## 致谢与声明

- 感谢 [ImmortalWrt](https://github.com/immortalwrt/immortalwrt) 与 [OpenWrt](https://github.com/openwrt/openwrt) 社区提供基础框架；
- 感谢 [cnjn/linux-mainline-zte-zxslc-sr1010](https://github.com/cnjn/linux-mainline-zte-zxslc-sr1010) 提供的 ZX279133 主线内核移植基础；
- 感谢 [OwnDing/zte-sr7410](https://github.com/OwnDing/zte-sr7410) 等开源社区项目提供的原厂 SSH 开启参考方案；
- 感谢 [cnjn/zte-mesh](https://github.com/cnjn/zte-mesh) 提供的 ZTE EasyMesh 开源参考；
- 参考了 [woodnaonly/zx279133-ponwrt-build](https://github.com/woodnaonly/zx279133-ponwrt-build) 与 [GaoYuCan/sr7100-openwrt](https://github.com/GaoYuCan/sr7100-openwrt) 的 ZX279133 平台适配经验。

**免责声明**：刷机操作涉及底层 SPI-NAND 读写，存在硬件与数据风险。请务必严格遵守“严禁写入 A 槽、先备份校准数据、严禁串口接 VCC、严格核对 CRC32”的原则；自行操作造成的任何设备损坏或数据丢失需由操作者自行承担。
