# Issue 23：无线接口重建、功率恢复与模块参数

反馈：[OYang66/zte-sr7410-openwrt issue 23](https://github.com/OYang66/zte-sr7410-openwrt/issues/23)。基线为已发布 **V5R33 / Linux 6.18.38+ #2261**。

## 证据与结论

### 1. AP 重建失败：注册顺序依赖，不是已证实的锁死

`wifi down/up` 销毁、重建同名 AP 时，nftables flowtable 的按名 hook 可以保留。`NETDEV_REGISTER` 会同步调用 `ndo_setup_tc`，经 mac80211 / ath12k 到 `zx279133_woe_setup_tc()`。旧实现要求新 netdev 已绑定 WOE；但 sysfs 绑定只能在接口创建之后完成，因此返回 `-EOPNOTSUPP`。nftables 转为 `NOTIFY_BAD`，接口注册回滚为 `-EPERM`。

这条源码路径可以解释测试者的 `Operation not permitted`，但没有在真实设备上抓取失败调用栈；不把它称为已复现的内核锁死，也不证明每次 `wifi reload` 都走接口销毁路径。

修复分两层：

- **flow block 注册与硬件可用性解耦**：ath12k 只允许 AP 进入直接注册路径；不再要求此时已完成 WOE bind。实际规则安装仍通过原有 live WOE / PPU 映射检查，不把未绑定 AP 直接当作可硬卸载。其他设备的 indirect callback 不放宽。
- **恢复原先选中的 AP**：首次显式绑定记录接口名；`NETDEV_UNREGISTER` 清除指针、失效 BSSID 映射并在锁外清理旧 PPU 流。之后 `NETDEV_UP` 只恢复**同名、同一物理 wiphy 父设备、同一网络命名空间的 AP**，不按变化的 phy 编号猜频段、不抢占另一 AP。显式 `unbind` 与 band detach 清除恢复意图。sysfs 与 notifier 的绑定/清理通过 RTNL 串行；新增 PPU flush 不在 `woe->lock` 内获取 `offload->lock`。

### 2. 发射功率：修复驱动状态与单位，不承诺 33 dBm 实效

`33 dBm` 是放宽后的监管上限，不是 RF 实测值，也不是每速率/每带宽都能达到的保证。CH36 / EHT160 下 29 dBm、2.4 GHz EHT20 下 30 dBm 是已有实测基线，不是对所有板卡/信道的硬件极限认证。保留板级校准、CTL、PSD、监管和固件保护；不改校准表、不放宽现有监管补丁。

旧 `ath12k_mac_txpower_recalc()` 在没有有效 vif 功率限制时直接返回，可能保留上一档 PDEV limit；同时将 dBm 请求与 service-ready / cached limit 混用后再乘 2。修复使用与初始化缓存、RRM 回复一致的 **FW 半 dBm 单位**：先转换请求再按 capability 限幅；无有效 vif 限制时恢复初始 capability 值。被限幅时记录日志；WMI 发送失败不更新缓存，可重试。

**尚不能证实“固件固定档最多接受 52 半 dBm”这一内部校验推测。** WMI 发送成功不等于固件应用成功；实际 fixed 档边界、auto 是否恢复 29 dBm、capability 的实机返回值仍需验证。也不声称 `iw fixed 3300` 一定能达到 33 dBm，或从异步 `BSS_CHANGED_TXPOWER` 回调保证向 `iw` 返回错误。

### 3. modprobe 参数：不能只增加 modprobe.d

V5R33 的 `/sbin/modprobe` 指向 `/sbin/kmodloader`。实际发布二进制及 OpenWrt ubox 源码表明其读取 **`/etc/modules.conf`**，不是 `/etc/modprobe.d/*.conf`。

- 新的 `etc/modprobe.d/sr7410-radio.conf` 作为受管参数源，并兼容使用标准 kmod 的环境。
- `usr/libexec/sr7410-radio-sync` 在 `/etc/modules.conf` 中原子刷新标记块，保留其他选项和 blacklist；拒绝意外符号链接和未闭合的受管块。
- `lib/preinit/89-sr7410-radio-params` 在 overlay pivot 后、S10 模块加载前运行 ROM helper，避免旧 Extroot 配置遮盖参数；S08 与 S12 同步路径也纳入这些资产。
- 与 `modules.d/50-sr7410-radio` 保持同一套 OEM 参数。`sr7410_woe_enable=1` 本身不切换 WOE 模式；仍须已有 engine mode、QCN9274 和有效硬件状态。不会无条件启用 mode 3。
- S96 不再只检查 engine mode；检查关键已加载参数。修复 `bind_now` 的子 shell 丢失 `prev_mask`，避免相同绑定状态重复触发 firewall reload。

受管 OEM 参数块用于修复本机固件 ABI 所需的默认选项；其他手动 ath12k options 与其重复时应由维护者核对，不能同时设置相反值。原有 blacklist 保留。不拦截通用 modprobe、不改账户或网络配置。

## 构建入口与发布边界

新增 `scripts/prepare_wifi_issue23_kernel.py` 在原 Issue 17 校验重建之后，按 `kernel-build/issue23-wifi/SOURCE.json` 验证基线与 3 个修改源文件，再应用修复。原 `kernel-build/issue17-2261` 补丁/源码归档不改动，历史复现入口不被悄悄覆盖。

离线已完整构建 Image + 201 个内建树模块，通过全树 modpost、最终 config / IKCONFIG 一致性、IPv6 模块与 builtin ABI 检查。构建保留两项已有编译 warning。这个产物是**诊断构建，不是可刷固件**：仍使用原 #2261 构建标识，不能替换旧版同名下载包、不能单独热换模块；3 个外部模块、发布版监管模块再构建、Image/模块校验摘要与下个版本标识的统一、FIT/DTB/加密事务、实机验收须在发布工程中一并完成。

测试执行实际源码提取的 C 函数（ASan/UBSan），覆盖双频多轮重建、同名不同物理设备/命名空间拒绝、显式解绑、flowblock 引用/清理、功率单位/恢复/失败重试；这不是无线固件模拟器，不证明真实并发锁行为。另验证真实同步 shell 与 V5R33 RootFS 的用户态目标路径、SquashFS 回检。不改变已发布 V5R33 的下载文件。

最终新增套件13/13通过，前端148/148；全量Linux Python269项中267通过、2项因可选历史生成器/原厂ZIP缺失跳过，无失败项。相关ucode/RPC回归使用发布版ARM64 ucode经QEMU执行。实际源码准备入口和apply_overlay打包验证通过。

## 必须完成的实机验收

1. 有线维护链路及可恢复测试设备上，分别测试纯 LuCI 保存应用、单射频和双频 down/up，多轮重复且保持两路 PPPoE。
2. 记录 AP 创建错误、WOE 当前绑定、HW_OFFLOAD 与 PPU 流恢复；确认 guest AP 不抢占主 AP。
3. 从有效 fixed 档回到 auto，记录 service-ready capability、WMI 实际值及固件实测 txpower；验证成功、限幅和失败路径。不能仅看 `iw reg get` 判定 RF 输出。
4. 按 Wi-Fi 6/7 160 MHz 终端实测速率和满载延迟验收，不改变 packet_steering/RFS、5G IRQ 隔离、原厂 sysctl 或 eth0 qdisc。

本轮不连接、刷写、重启或卸载路由器模块；不提交、推送、发布或关闭 issue。
