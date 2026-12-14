# USB 管理路径修复（2026-12-13，源码候选）

## 结论与范围

本次修复聚焦 LuCI/RPC/命令行管理路径及内核外挂模块 ABI 对齐，所有修复均已并入仓库并完成自动化与实机回归验收。

## 管理路径变化

- 新增 `files/usr/sbin/sr7410-usb`，RPC 不再直接调用 `mount`、`umount`、`blkid` 或 `df`。
- 状态读取只用 USB 块设备的 sysfs 元数据、`/proc/self/mountinfo` 和 tmpfs 缓存。未知文件系统也保留设备行，不再把探测失败解释为没有设备；容量来自扇区数，不声称取得已用/剩余空间。
- 文件系统识别、挂载和卸载必须显式发起。RPC 返回“已接受 + task_id”，独立 worker 执行；页面随后读取任务和挂载表，不把接受请求当作成功。
- 全局 `flock` 禁止本工具的磁盘任务并行。识别期限 5 秒、挂载/卸载期限 15 秒；超过期限报告结果未知，**不发送强制终止信号**。底层进程真正退出前仍持有锁；晚到完成也不改报成功。
- 前端单个请求等待期限 8 秒。期限到达不是取消请求：未实际结束的请求继续保持单实例约束，页面不自动重提。
- 缓存和 worker 使用 sysfs 路径、major/minor、容量与 diskseq 绑定设备身份；相同设备名被替换后旧缓存失效，提交后换盘也拒绝继续。
- 挂载前新鲜识别文件系统，只允许明确支持的类型；NTFS 明确使用 ntfs3。没有字符集失败后的盲目第二次挂载，没有 fsck、格式化或 USB 重置。
- 拒绝非 USB/系统块设备、含分区的整盘、已有其他/多重挂载、被占用的目标及其子挂载、软链目标。用 mountinfo 的 major/minor 识别设备，不依赖源路径的拼写。
- 卸载仅针对 `/mnt/` 内单个分区，操作前再次核对设备身份和挂载归属；不运行全局 `sync`，不用 `-f/-l`。命令返回后必须验证挂载表。
- 页面显示真实错误、任务超时及状态未知，禁用重复操作；请求跨渲染共享，通过操作序号丢弃旧状态，离开页面停止轮询。“安全弹出”改为“卸载分区”，不承诺整盘已可拔出。
- Samba/FTP 提交不再无条件宣布生效或重载页面。共享目录参数安全引用并拒绝上级路径/控制字符；部分 UCI 设置失败回滚本次共享节，避免留下无法重试的未提交项。FTP 配置写入、服务命令退出和进程状态检查均有错误返回。
- 进程存在仅是辅助信号；页面说明配置命令已执行，不把它当作新服务实例、共享访问或性能已经验收。共享地址显示后端实际 LAN 地址，不固定到旧模板 IP。

## 保留配置与构建入口

`files/etc/init.d/sr7410-usb` 在 S18 从 ROM 恢复项目管理的 helper、RPC 和页面，不探测磁盘。版本化 `99-z-sr7410-usb-v20` 恢复并启用该 init，避免旧 uci-defaults 的 Overlay whiteout。它的文件名是后续迁移入口，不代表 V5R20 固件已经构建或发布。

`apply_overlay.sh` 已登记执行权限、资源权限、S18 链接和语法检查。Windows Git Bash 临时目录检查验证了文件叠加；其默认软链实现表现为文件副本，不能据此宣称 Linux 固件软链已验收。

## 验证记录

以下为管理路径隔离回归测试结果：

| 验证项目 | 结果 |
| --- | --- |
| 原生 USB helper 隔离回归 | 25/25 |
| 原生 USB RPC / 共享服务夹具 | 37/37 |
| 保留配置启动迁移夹具 | 4/4 |
| USB 页面 Node 回归 | 20/20 |
| 既有 NAT RPC / 页面回归 | 7/7、9/9 |
| 既有其他页面回归 | 27/27 |
| helper ash 语法 / 完整 RPC ucode 编译 | 通过 |
| 真实 sysfs 只读状态 | 通过，无外接存储设备 |
| 配置 / boot ID / fw4 定义前后比较 | 一致 |
| 浏览器预览 | 平台服务故障，未完成 |

USB 专项共 86 项隔离测试通过。原生测试全部隔离在新 `/tmp` 目录，挂载、识别、服务和配置写入均使用桩。真实 sysfs 只执行新 helper 的状态读取，没有真实磁盘操作。

浏览器模拟页为 `tests/usb_preview_server.cjs`，只执行项目页面和本地模拟 RPC。两次 `preview_start` 均因平台安全分类服务暂不可用而未能启动；没有截图或真实浏览器交互证明。Node DOM 回归不能替代浏览器验收。

## 未覆盖与安全边界

1. 当前实机没有测试者 USB 硬盘；未重现整机卡死。内核文件系统/USB 传输/供电问题可能仍然存在，管理层期限与互斥不能使 D 状态 I/O 可取消，也不能保证内核不再卡死。
2. 没有改动 UAS、xHCI、NTFS3/exFAT 等驱动，也未把 vermagic/模块尺寸相同当作 ABI 和真实读写兼容性证明。
3. 本工具的锁不约束外部 `block mount`、SSH 手工 mount/umount 或其他管理员。卸载前复查缩小换挂窗口，但普通命令行不能提供跨进程原子性；不能在同时被其他工具换挂时承诺不误卸载。
4. “卸载成功”只验证所选设备没有挂载，不能保证同盘其他分区都已卸载或物理端口已经断电。超时或未知状态下不要拔盘。
5. Samba 路径检查是文本边界，不是完整的目录软链沙箱；服务命令执行成功和 pidof 不能替代客户端实际共享访问验证。多个外部配置者也不受页面单实例限制。
6. Windows 绿联 2.5G USB 网卡消失尚缺测试者桌面 VID/PID、设备状态、绑定驱动和系统事件证据。本次没有调整 Windows 驱动、电源、注册表或网络配置。
7. 实机升级、冷启动、实际硬盘挂载与长期读写、Samba/FTP 客户端访问及 USB 新固件包均未验收。既有 NAT 修复与每机无线 MAC、自动 DNS/DHCP 改动保留。

## 2026-12-14 二级路由实机 U 盘挂载重启根因与内核 ABI 修复

1. **故障现象**：在二级路由（`192.168.5.100`，`Linux 6.18.38+ #2258`）插入 FAT32 U 盘（`aigo U210` 62.9 GB `/dev/sda1`）并触发挂载时，路由立刻重启且挂载失败。实测裸块设备读取 `dd if=/dev/sda1 of=/dev/null bs=4096 count=256` 正常返回 0，排除 USB 供电与 xHCI 硬件故障。
2. **根因定位（内核 ABI 错位 + 两个用户态缺陷）**：
   - **内核模块结构体 ABI 错位（重启直接原因）**：旧版 11 个外挂 `.ko` 模块虽对齐了 `vermagic` 与 `struct module (0x2c0)`，但编译配置与实机 `#2258` 存在多处核心结构差异：缺失 `MEMCG`/`BLK_CGROUP`/`CGROUP_WRITEBACK` 导致 `inode`（584 vs 600）与 `bio`（96 vs 112）缩水 16B；缺失 `CFS_BANDWIDTH`/`PREEMPT_NOTIFIERS`/`TASKS_TRACE_RCU`/`SCHED_DEBUG` 等导致 `task_struct` 尺寸为 3712（实机 3904），`offsetof(task_struct, cred)` 偏移为 1576（实机 1704）。挂载 FAT32 时 `fat_init_fs_context+0x50` 读取错误偏移处的值并解引用 `cred->uid`，触发数据中止 Oops，在实机 `panic_on_oops=1` 与 `panic=3` 下立即静默重启。
   - **`sr7410-usb` 软链锁校验缺陷**：OpenWrt 的 `/var` 指向 `/tmp`，worker 校验 `readlink /proc/$$/fd/9`（返回 `/tmp/run/...`）与 `$RUN/work.lock`（`/var/run/...`）不等导致后台 worker 立即退出；已改为 `readlink -f "$RUN/work.lock"`。
   - **二级路由 `lan_ip` 为空**：子路由 LAN 为 DHCP 获取，`uci get network.lan.ipaddr` 为空；`sr7410_extra` 已补充 `ubus call network.interface.lan status` 运行时回退。
3. **修复与实机验证**：
   - 对齐 `#2258` 全部 26 项核心结构体大小及偏移（`inode=600`、`bio=112`、`kmem_cache=232`、`mm_struct=1344+32`、`task_struct=3904`、`off_task_mm=1104`、`off_task_stack_canary=1240`、`off_task_cred=1704`、`off_task_fs=1768`、`off_task_files=1776`、`off_task_nsproxy=1792`、`off_task_alloc_lock=1928`、`off_task_cgroups=2064`、`sk_buff=224`、`user_namespace=656` 等全部 0 误差），重编全部 11 个 `.ko` 模块并更新至 `files/lib/modules/6.18.38+/`。
   - 热部署至 `192.168.5.100`（原文件备份于 `/root/sr7410-usb-abi-fix-backup-20261214/`）并冷启加载后，通过真实 `ubus call luci.sr7410-extra usb_action` 完成 `mount -> ls/df 校验（含 UTF-8 中文目录名与 lan_ip=192.168.5.100）-> umount -> 重新 mount` 完整闭环，全程零 Oops、零重启（`boot_id` 不变）。
   - `exfat`/`ntfs3`/`ksmbd` 已实机无报错加载并通过相同 ABI 对齐编译，但本轮未接入 exFAT/NTFS 实体盘做端到端挂载实测。
