# Issue 17：IPv6 分片超时与多路由表修复

[问题原文](https://github.com/OYang66/zte-sr7410-openwrt/issues/17)；报告版本 V5R31 / 7B4 / Linux 6.18.38+ #2260。

> 这里是源码与离线构建修复记录，不是新正式固件发布。没有执行路由器刷写、重启或卸载模块；双 WAN PPPoE / IPv6 P2P 实机复现与长时间验收尚未完成。不要把旧 V5R31 包或 8B4 离线候选误认为已包含此修复。

## 1. 已确认的二进制缺陷

V5R31 发布 Image SHA256：

`dca46f4b8100916c7d4f62060a02f77c39d9e6540cfde5b64fb7a5bed06781d3`

该 Image 与构建机保留的 Image 逐字节一致。对应 `vmlinux` 的 `ipv6_add_dev` 将 `idev->stats.ipv6` 存放在 **944 / 0x3b0**；内建 `ip6_frag_expire` 同样从该位置读取。发布的 `nf_defrag_ipv6.ko` 却从 **928 / 0x3a0** 读取。模块 `nf_ct_frag6_expire + 0xbc` 随后对错误指针执行 per-CPU 统计访问，和 issue 中的故障 PC 一致。

这证实了模块/内核的结构布局错配，不只是统计计数器为 NULL。实际生成头的偏移探针进一步确认：**928 / 0x3a0 是 `inet6_dev.cnf.sysctl_header`**，而不是 `stats.ipv6`。旧模块将这个普通控制结构指针当作 per-CPU MIB 指针，叠加 CPU 偏移后访问非法地址；因此不需要假设 `inet6_dev` 已被释放就能解释该故障路径。`vermagic` 相同、符号都能解析仍不足以保证结构 ABI 一致。没有完整寄存器转储，不能把每一例静默卡死都归结为这一点；该缺陷本身必须修复。

上游 `ip6frag_expire_frag_queue` 已持有 RCU 读锁与分片队列锁。本次没有添加猜测性的引用/锁补丁，没有改变队列清理、ICMP 超时回复或 60 秒超时，也没有默认丢弃合法 IPv6 分片。

## 2. 两条不能混用的修复路径

### 既有 #2260：精确限定的模块修复

[模块](../hotfixes/ipv6-2260/nf_defrag_ipv6.ko) SHA256：

`5064155bff2ad8a3f5975fab6441fd2486f35a6846da6aae3318f898235c172e`

它使用与 #2260 相同的生成配置/结构布局重新编译，不开启新的策略路由，也不改变内核 Image。[#2260 重建配置](../configs/sr7410-kernel-2260-reconstructed.config) 来自该 Image 对应保留构建的 `auto.conf`；规范化后所有选项值无差异，SHA256 `8929716de4f8ac27095ff1d8b49fe73927b14afb1c57fb79ba12b6e4d1df9c47`。这是显式标记的重建版本，不是冒充原始历史 `.config` 文件。模块位于独立的 `hotfixes/`，**不会被普通 `files/` 叠加无条件写入其他内核**。

[离线应用脚本](../scripts/apply_ipv6_hotfix.py) 只操作已解包的 RootFS，强制校验上述 Image SHA、旧模块 SHA 与修复模块 SHA，拒绝系统根目录、符号链接与未知模块。写入采用临时文件、fsync 与原子替换；失败保留原模块。它不连接路由器、不写 MTD，不是热卸载/替换正在使用的 netfilter 模块的脚本。

### 下一内核 #2261：Image 与模块统一重建

[配置片段](../configs/sr7410-ipv6.config) 同时开启：

```
CONFIG_IPV6=y
CONFIG_IPV6_MULTIPLE_TABLES=y
CONFIG_IPV6_SUBTREES=y
CONFIG_NF_DEFRAG_IPV6=m
CONFIG_IKCONFIG=y
CONFIG_IKCONFIG_PROC=y
```

旧本地硬件构建器曾主动关闭 `IPV6_MULTIPLE_TABLES`，连带关闭 `SUBTREES`；已修正，并要求构建 Image 与全部模块、保存最终配置、仅从本次 `modules.order` 收集模块。

[统一构建器](../scripts/build_ipv6_kernel.py) 用于**已经应用本项目硬件补丁的隔离内核树**，不是对任意上游树直接构建即可刷机的承诺。它执行完整的 `make Image modules`，不允许 warn-only modpost，检查最终配置没有被构建改写，确认内建 `fib6_rules_init` 和嵌入配置存在，并安装本次生成的模块。

[ABI 检查器](../scripts/ipv6_abi.py) 使用该构建的真实编译命令和生成头编译结构偏移探针，核对 expiry 两个统计计数路径的 `net_device.ip6_ptr`、`inet6_dev.stats.ipv6` 与 `net.mib.ipv6_statistics` 的有序访问。错误模块会被拒绝，不能靠相同 vermagic 放行。

**不能把 #2260 的单模块修复包混入新配置的 #2261 RootFS。** 所有外部模块（包括 Fullcone 与刷写围栏）也必须针对最终生成头和 `Module.symvers` 重编；构建器明确标记外部模块未完成、固件未打包和实机未验收，不自动发布。

[精确 #2261 配置](../configs/sr7410-kernel-2261.config) 是本次实际统一构建的最终配置，SHA256 `52384554458a09e0d1c2da9c9933918b5087a659757f5f062c179b20f771d996`，并与 Image 中解出的配置逐字节一致。它不是对缺失的历史 V5R31 `.config` 的冒充。

### 完整源码与重建入口

[源版本清单](../kernel-build/issue17-2261/SOURCE.json) 固定基线 commit `e1efdeed1398eeb9e6b950a757ae9d6f7293736d`；[源码补丁](../kernel-build/issue17-2261/kernel-source.patch) 与 [新增源码归档](../kernel-build/issue17-2261/additional-source.tar.gz) 覆盖实际构建的硬件源码。已验证从该基线重建的 57 个变更/新增文件与实际构建树逐字节一致。

[源码准备器](../scripts/prepare_ipv6_kernel.py) 接收一个包含该 commit 的本地内核仓库和一个尚不存在的目标目录，校验源码归档、配置与已公开的 NPU 微码指纹后建立新的本地共享 clone，应用源码、复制精确配置和 `mcode_intel.bin`，不改动输入 checkout。该微码原先是构建树的忽略文件，不能依赖旧构建机的残留；源码准备器与构建器均强制验证 SHA256 `7ec46f2ac2666aac9b2c8ed43778c95cdde59e3d774b7c020abda82f92c08ffa`。准备器保留 Git 版本上下文，使内核 release 后缀保持 `6.18.38+`；共享 clone 的基线仓库不能提前移除。

准备后，将新树路径和新的输出目录交给统一构建器。使用同版本 AArch64 GCC 13.3.0 工具链；输出包含 Image、压缩 Image、完整安装模块、最终配置、符号表和校验清单，但不是完整路由器固件包。

## 3. 验收与保留约束

- 保持 `packet_steering=2`、`steering_flows=2048`、5G MSI → CPU1、其他网络 IRQ → CPU0。
- 保持原有 sysctl 与默认 `mq + fq_codel target 5ms interval 100ms ecn`，不另建 PPPoE flowtable、不打开 `rx-gro-list`。
- 已有临时 `fragdrop` 会让分片不进入重组路径；若它仍开启，“没再崩溃”不能证明根因修复。测试环境需明确记录规则是否存在。
- 正式发布前必须在可救援的实机测试台验证：双 PPPoE IPv6、PD/源前缀默认路由、多表 `ip -6 rule`、分片完整/超时/重复/乱序、接口重拨/删除、长时间 P2P、IPv4/IPv6 转发、Wi-Fi 6/7 160MHz 吞吐和延迟、冷启动与失败回退。
- 8B4 原厂 A 槽和旧 Web U-Boot 围栏保持不变；8B4 Web U-Boot 未取得资格，仍不能使用 7B4 前缀冒充。
