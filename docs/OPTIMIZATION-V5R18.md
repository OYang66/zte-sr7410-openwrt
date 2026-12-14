# V5R18-Stable 优化记录（2026-12-13，本地未发布）

## 交付范围

将实机稳定化检查中验证过的用户态优化固化到源码与两版固件，并修正公共 DNS/DHCP 和无线 MAC 默认策略。以 2026-12-13 的 `v5r17-foresee-fix` 为基线，保留各版配套内核，不使用更早的公开版内核替换。

没有执行 Git 提交、推送、发布、固件刷写、路由器重启或主网络/无线重载。生成的 Web 包包含 kernel/root/header，不能把“本轮只修改用户态源码”理解为“刷入 Web 包只写 RootFS”。

## 1. 稳定性优化固化

- `network.globals.packet_steering=2`、`steering_flows=2048`，配合原生 packet-steering 和无线守护补齐双核 RPS/RFS。
- nlbwmon Netlink 缓冲维持 `2097152`（2 MiB）。
- 既有 `nf_conntrack_tcp_timeout_established=7440`、多拨受管对象清理、Mesh 重试与无线 CAC 保护保留。
- 新增版本化 `99-z-sr7410-stability-v18` 入口，不依赖旧同名首次启动脚本重新运行；为保留配置补齐 RPS/RFS 与统计缓冲，并从 ROM 刷新 OpenClash hook，然后准备本机无线 MAC。保留既有 globals/ULA、LAN/WAN 地址、协议与拨号凭据，有 pending 时拒绝混合提交，失败可重试。
- `99-sr7410-opt-defaults` 的 ROM 维护脚本刷新也增加新的 OpenClash WAN hook；新入口处理保留 Overlay 时旧首次脚本 whiteout 的情况。

这些配置已有实机读回和轻载验证，不是新的“公网提速”证据。此前同一路由器实测约 942/63 Mbps，与修改前日志基本相当。

## 2. DNS 与 LAN DHCP 不再写死地址

### 新模板

删除：

```text
list address '/sr7410.lan/192.168.5.1'
list dhcp_option '3,192.168.5.1'
list dhcp_option '6,192.168.5.1'
option force '1'
```

改为：

- WAN DHCP 默认 `peerdns=1`，接受上游分配的 DNS。
- dnsmasq `noresolv=0`，读取 netifd 维护的自动 resolver 文件，WAN 更新时不需要脚本持续写入固定 DNS IP。
- LAN DHCP 的网关和 DNS 使用 dnsmasq 默认值，即**本机实际 LAN 地址**。
- LAN DHCP 配置加入 `list interface_name 'sr7410.lan'`，dnsmasq 根据运行中的 LAN 接口生成地址映射，而不是固定到某个 IP。
- 新模板和首次启动优化脚本不再主动启用 `dhcp.lan.force`。

**二级路由不能直接把 WAN 网关当作 LAN 客户端网关。** 例如 WAN 在 `192.168.5.0/24`、LAN 在 `192.168.123.0/24` 时，LAN 客户端应使用本机 LAN 地址作为网关及本地 DNS，再由本机通过 WAN 访问上游。

本次去掉的是截图所示 DHCP 选项 3/6 与 DNS 地址映射，不是让 LAN 管理网段随 WAN 地址漂移。出厂管理地址仍为 `192.168.5.1`；保留配置升级维持用户当前 LAN 地址。用户主动设置的其他上游 DNS、静态映射、租约、网关和 DHCP 选项不被统一删除。

### 保留配置迁移

新增 `99-z-sr7410-auto-dns-dhcp`：

- 只删除旧模板的准确地址映射，以及 LAN 普通/强制 DHCP 列表中的准确旧选项 3/6。
- 旧固定域名映射被移除时，为 LAN 添加动态 `sr7410.lan` 名称；已有同名 interface_name 不重复追加。
- 保留其他 DNS 映射、上游、DHCP 选项、ignore/桥接标志与用户已有 force 设置。
- 有 pending DHCP 配置时拒绝混合提交；自身操作或 commit 失败时撤销自己的 pending 并返回失败，允许下次初始化重试。
- 没有变化不提交、不重载服务。

## 3. 无线 MAC 去公共固定化

源模板原来没有字面量 MAC，但这套无线固件/驱动返回通用 `00:03:7f…` 基准。单纯删除 UCI `macaddr` 仍可能让多台设备获得相同 BSSID。

新增 `/usr/sbin/sr7410-wifi-mac-auto`、`/etc/init.d/sr7410-wifi-mac` 与首次启动入口：

1. 优先读取 `ethtool -P eth0` 的本机永久 MAC，拒绝零地址、广播/组播及已知通用无线地址。
2. 按 `sr7410-wifi-v1 / 本机种子 / radio0或radio1` 做 SHA-256 派生，并设置为本地管理单播 MAC。
3. 两个 radio 的 `macaddr_base` 使用不同派生地址；每次开机在 netifd 创建无线接口之前重新核对。
4. 清除默认 AP 的 `macaddr` 覆盖和已知通用地址；保留其他自定义 BSS 的非通用 MAC、SSID、密码、信道、带宽、加密及天线配置。
5. 永久 MAC 可读时，即使复制另一台路由器的旧配置，也会按本机重新计算基准。
6. 永久地址暂不可用时，在本机 Overlay 生成 600 权限的持久随机种子；种子不进入公共固件。
7. 公共 AP 模板使用 `macaddr=random` 作为初始化失败兜底；准备成功后删除该覆盖，使用稳定的本机派生地址。

这里不写无线校准分区，也不把任何一台实机的 MAC 烧进所有固件。派生基于设备唯一地址，不能理解成“每次重载都随机换 MAC”。随机兜底路径和完全复制包含随机种子的整个 Overlay，仍有不同于正常永久 MAC 路径的边界。

修复针对重复 BSSID 风险，不代表消除了同信道干扰，也没有完成两台真实设备同时运行的无线共存验收。

## 4. OpenClash WAN hook BUG 修复

旧 hook 无条件吞掉 guard/reload/restart 失败并写入 boot-synced 标记，可能导致后续 ifup 不再重试。

新逻辑延迟后重新检查启用状态；失败或 include 尚未就绪时不写成功标记；成功后才创建标记，正常结束和受处理信号清理锁。保留异步、接口过滤、互斥及成功后的空操作。

本轮未启用实机代理，主动代理流量及其 DNS/卸载组合未验收。

## 5. 测试与固件门禁

- 原生 OpenWrt UCI/ash/wdev 配置回归 **22/22**。所有配置、变更和 override 目录指向新临时目录，没有在实机主配置上执行迁移或 MAC 准备脚本。
- 覆盖新模板、旧列表迁移、幂等性、保留自定义/桥接设置、pending 拒绝、失败提交重试、两台模拟设备和两个 radio 的 MAC 区分、复制配置重算、持久随机种子、无效种子拒绝与随机兜底。
- 独立的回环临时 dnsmasq 验证 `sr7410.lan` 解析到实机当前 LAN 地址；不重载主 DNS，不启用测试 DHCP。
- 既有 Node 页面回归 **27/27**、服务隔离回归 **33/33**。
- FIT 正负回归 **9/9**；OpenClash hook 与此前通过 **12/12** 隔离测试的已部署版本逐字节一致。
- 重包检查公开配置、凭据边界、权限、ath12k 摘要和 xz/512 KiB 格式；共享 RootFS 限制为不超过 6B3 的 `0x3540000`。
- 两版独立计算完整 RootFS 区间 CRC32，重算 header 校验与版本序号；校验加密 FIT 内部摘要，以及 Web 长度、偏移、分段内容和载荷 SHA-256。
- 最终候选的关键源码/RootFS 文件摘要、产物大小与 SHA-256 以交付目录 `MANIFEST.json` 为准。

## 6. 未覆盖范围

没有实机刷入和冷启动、24 小时压力、Wi-Fi 满载、双设备共存、主动 OpenClash、多 WAN/SQM 或所有协议 NPU 验收。此前实机 JFFS2 启动 CRC 告警不能仅凭生成新固件宣称已经修复。

旧公开发布版文档与恢复 U-Boot 使用的固定管理地址仍是其历史/救援协议的一部分，本轮没有更改 U-Boot DHCP、救援 IP、分区布局或原厂 A 系统。
