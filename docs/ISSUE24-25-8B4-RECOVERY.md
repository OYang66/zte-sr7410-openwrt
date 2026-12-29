# Issue 24 / 25：8B4 原厂恢复网络根因定位与实机修复验收报告

## 当前状态（2026-12-29 · 已实机根治并全链路通过）

- [Issue 24](https://github.com/OYang66/zte-sr7410-openwrt/issues/24)：测试者提供 `V1.0.0.8B4.8000` 新采集包（`ZIP SHA256: 77d9e18f56272afd389d24ce7815311d76006e4302e422916540ad4075a0cff0`，原厂 A 前缀 CRC32 `955e3c9c`、SHA256 `78a726c6...`）。
- [Issue 25](https://github.com/OYang66/zte-sr7410-openwrt/issues/25)：此前实机进入恢复模式后出现 DHCP/ARP/HTTP 不可达或 `POST /upload` 校验卡死，并在早期 `V5R34` 测试中暴露出 `8B4` `mtd7`（`rootfs_data` `16515072` 字节）未在预启动挂载脚本白名单内的问题。
- **现已定位并修复全部根因，`8B4` Web U-Boot 安装与 `V5R34`（`#2262`）单文件固件刷机链已全面解除门禁并完成真机串口/网络端到端验收。**

## 根因分析与对应修复

1. **IDM RX/TX DMA 缓存一致性与接收边界越界**（`uboot/src/web_recovery/web_main.c`）
   - 原因：ZX279133 IDM 网口 DMA 写入描述符及数据缓冲区位于 non-coherent DDR，缺少 D-cache invalidate / clean-invalidation 同步与 DRAM 物理地址越界检查，导致实机冷启下 DHCP/ARP/HTTP RX 报文丢帧或状态异常。
   - 修复：在 `web_main.c` 新增 `dcache_inval`、`dcache_clean_inval`、`web_idm_pre_init`、`web_idm_post_init`、`web_idm_poll_rx` 及 ARM64 `web_packet_hook` DRAM 范围检查与缓冲失效。
2. **ARM64 GCC 破坏 U-Boot 全局指针寄存器 `x18`（导致 `POST /upload` 在 `[WEB-VAL] 1/3 sha256...` 静默挂死）**
   - 原因：U-Boot `gd_t *gd` 固定占用 `x18`；早期未使用 `-ffixed-x18` 编译，GCC 13.3.0 在 `sha256_transform` 中复用 `w18`/`x18` 写入轮常量 `0x510e527f`，随后调用原生 U-Boot 接口（`get_timer`/`puts`/`eth_send`/`eth_halt`）即触发异常挂死。
   - 修复：在 [build.sh](../uboot/src/web_recovery/build.sh) 中统一强制 `-ffixed-x18 -mgeneral-regs-only`，并在 `web_main.c` 的 `nat()` 中保存与恢复 `g_gd`；同时在 [web_flash.c](../uboot/src/web_recovery/web_flash.c) 引入 256 项 IEEE 802.3 CRC32 查表加速并输出 `[WEB-VAL] 1/3..3/3` / `[WEB-FLASH] 1/5..5/5` 阶段日志。
   - 验证产出的 `UBOOT-B-PREFIX-WEB-8B4.bin`：大小 `1,572,864` 字节、GF(2) 尾部补偿 CRC32 `0x955e3c9c`、SHA256 `27a2d02a2881b422a8873899c0afe1ae9e57190ef85cf02567a6e9e762d4d272`。
3. **`8B4` Reset 按键时序差异（~12–15 秒红白交替闪烁）**
   - 实机观察：`8B4` 通电按住 Reset 后约 1~2 秒先由红转白，需**继续按住至第 12~15 秒出现红白交替闪烁后松手**，才能进入 Web U-Boot（`[SR7410] Reset held -> Entering Web Recovery`）；若仅转白即松手会回退原厂 A 槽。
4. **`8B4` B 槽 `/overlay` 预启动挂载放行（`16515072` 字节）**
   - 原因：[80_mount_root](../files/lib/preinit/80_mount_root) `sr7410_bdata_admit()` 仅列出了 `6B3`（`20971520`）与 `7B4`（`17563648`），导致 `8B4` `mtd7` `rootfs_data`（`0x00fc0000` = `16515072` 字节）启动后落回只读状态。
   - 修复：在 `80_mount_root` 中加入 `16515072` 并重新生成 `B-root-V5R34.bin` 与全套 `SR7410-WEB-*-V5R34.bin`。

## 实机验收记录（`V1.0.0.8B4.8000` 真机串口 + 网络）

1. 按住 Reset 约 12~15 秒出现红白交替闪烁松开 → `192.168.5.1` Web 后台启动并由内置 DHCP 分配 `192.168.5.2/24`（MAC `00:29:47:00:00:32`，`ping <1ms 0% loss`，`GET /` 返回 `HTTP 200 OK`）。
2. 上传 `SR7410-WEB-8B4-V5R34.bin`（`59,637,840` 字节，23.55s，`HTTP 200 OK`），串口依次输出 `[WEB-VAL] 1/3..3/3 OK` 与 `[WEB-FLASH] 1/5..5/5 Commit B-header (Header-Last)` 并自动重启。
3. 冷启动进入 `Linux ImmortalWrt 6.18.38+ #2262 SMP aarch64`（`V5R34`）：`/dev/mtdblock7` 自动以 `jffs2 (rw)` 挂载于 `/overlay`、`dropbear` SSH（`ssh root@192.168.5.1`）与 `uhttpd`（`HTTP 200 OK`）正常、双频 Wi-Fi 7（`SR7410-5G` / `SR7410-2.4G`）就绪、`zx279133-woe` 自动开启 `mode=3`、`sda` USB 识别及 `sr7410-switch-stock --check-json` 通过。
4. 源码门禁解除：[web_qualification.h](../tools/sr7410-ssh-flasher/native/web_qualification.h)、[ssh_flasher.py](../tools/sr7410-ssh-flasher/ssh_flasher.py)、[firmware_engine.py](../tools/sr7410-ssh-flasher/firmware_engine.py) 与 [app_gui.py](../tools/sr7410-ssh-flasher/app_gui.py) 均已放行 `8B4` 并重新编译发布 `SR7410-SSH-Flasher.exe`。
