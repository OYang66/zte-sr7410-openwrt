# SR7410 5GHz 高吞吐与双向 Wi-Fi 硬件加速基线（V5R31 / Kernel #2260）

本文记录 **ZTE SR7410（ZX279133 双核 A53 + 双 QCN9274 Wi-Fi 7）** 在 ImmortalWrt 25.12.1（Kernel `#2260` / `V5R31`）下的双向 Wi-Fi WOE/NPU 硬件卸载、Wi-Fi 发射功率解锁方案、穿墙实测规律，以及已实证会导致吞吐大幅回退的“负优化”陷阱，供后续固件维护与性能调优作为回归红线遵守。

## 一、已实证的高吞吐黄金基线（双向 WOE + 33 dBm 功率解锁 + 1.4 GHz + 160 MHz）

在以下配置组合下，Wi-Fi 实测可稳定达到 **1433 ~ 1523.28 Mbps**，同时在 ~49k pps 硬件卸载转发期间路由器 CPU 空闲率维持 **93%+**，有线 NPU 硬件转发保持线速满载：

0. **双向 Wi-Fi WOE 硬件卸载 + 发射功率上限解锁（`S96sr7410-woe` + `S08sr7410-wifi-txpower`）**
   - `S96sr7410-woe` 在 `eth0`/PPU/IDM 就绪且 `95-done` 校准完成后激活双向硬卸载模式（`mode 3`：`WOE TX` 下行硬件发射 + `z6b=1` 上行 IDM RLS 硬件接管），Non-TUN OpenClash 模式下与 NPU 流表共存，TUN/SQM 时自动回退；可通过 `sr7410-woe-lab status/enable/disable` 随时调控。
   - 在保留 `/rom/lib/modules/6.18.38+/ath12k.ko` 满足 `90-sr7410-qualified-wifi` 完整性校验的同时，`S08sr7410-wifi-txpower` 按 SHA-256 校验并 `mount --bind` 解除 CN `reg_power` 至 **`33 dBm` 监管上限**的 `ath12k-2258-33dbm.ko`。
   - 实际受无线硬件校准表（`board-2.bin`）限幅保护：**2.4GHz（`EHT20`）由 `20.00 dBm` 提升至 `30.00 dBm`（`1000 mW`）**，**5GHz（CH36 `EHT160`）提升至 `29.00 dBm`（`~794 mW`）**。
   - **穿墙与终端回程规律（三堵混凝土墙同位置实测）**：路由器提功率可增强信号覆盖，但远距真实速率受终端天线效率与上行回传能力限制——同一路由器隔三堵混凝土墙实测：**华为设备可稳定 ~600 Mbps，一加设备稳定 ~300 Mbps，苹果设备约 ~100 Mbps**。如需回退原厂功率限制可执行 `/etc/init.d/sr7410-wifi-txpower disable && reboot`。

1. **包转向与流表（`/etc/config/network`）**
   - `network.globals.packet_steering='2'`
   - `network.globals.steering_flows='2048'`
   - 配合 `/etc/hotplug.d/iface/95-sr7410-pppoe-rps`，确保 `eth0`、`pppoe-wan`、`phy0-ap0`、`phy1-ap0` 的 `rps_cpus=3`、`rps_flow_cnt=2048`。
2. **双核 IRQ 隔离（`/etc/init.d/sr7410-irq-balance`）**
   - `0000:01:00.0`（5 GHz QCN9274）全部 MSI IRQ → **CPU1（`mask=2`）**
   - `0001:01:00.0`（2.4 GHz QCN9274）、`19000000.ethernet`（`eth0`）、`zx279133-idm-local`、`zx279133-idm-rls` → **CPU0（`mask=1`）**
3. **内核网络参数（`/etc/sysctl.d/99-sr7410-opt.conf`）**
   - `net.core.rps_sock_flow_entries=32768`
   - `net.core.netdev_budget=400`
   - `net.core.netdev_max_backlog=4096`
   - `net.core.rmem_max=4194304`、`net.core.wmem_max=4194304`
   - `net.core.dev_weight=64`
4. **队列规则（`eth0`）**
   - 保留内核默认 `mq` + `fq_codel target 5ms interval 100ms ecn`（与 `lan1` 默认一致）。
5. **卸载开关（`/etc/config/firewall` + `turboacc`）**
   - `flow_offloading='1'`、`flow_offloading_hw='1'`、`sr7410_fullcone='0'`。

## 二、已实证的负优化清单（严禁回退或重复引入）

| 负优化做法 | 实测后果 | 根因说明 |
|---|---|---|
| 将 `packet_steering` 设为 `'0'`（关闭 RPS） | 5GHz 160MHz 吞吐从 `1300–1405M` 暴跌至 `~1000M`（-250~350 Mbps） | NPU 仅卸载有线口，Wi-Fi 走 `eth0` ingress 软件快路径；关闭 RPS 后 WAN 收包 + 流表 + `ath12k_dp_tx` 全挤在 CPU0，900M 即打满 98% `sirq`，同时 OpenWrt `packet-steering.uc 0` 会在网络/防火墙重载时反覆把 sysfs `rps_cpus` 刷回 `0` |
| 拆分 5GHz（`0000:01:00.0`）MSI IRQ 到 CPU0 + 强行 `eth0 rps_cpus=2` | 5GHz 吞吐再降 `~70–100 Mbps`（跌至 `945–973M`） | 100% 报文经单核 IPI 串行队列转发，且破坏 5G 驱动同核局部性；若叠加 `packet_steering='0'` 覆写更会直接堆爆 CPU0 |
| 关闭 RFS（`net.core.rps_sock_flow_entries=0`） | 破坏 `steering_flows='2048'`，高并发多流性能下降 | 与 `packet_steering='2'` 配套的流表亲和失效 |
| 将 `eth0` `fq_codel` 激进收紧到 `target 2ms interval 40ms` | 1300M+ 突发流量下过早触发 ECN/流控降速 | 对 2.5G WAN 突发吞吐过于敏感；默认 `target 5ms interval 100ms` 延迟与峰值最平衡 |
| 开启 `ethtool -K eth0 rx-gro-list on` | 满载延迟显著恶化（实测飙至 `62 ms`） | GRO list 聚合增大转发抖动 |
| 额外为 `pppoe-wan` 新建软件 flowtable（绕过 `eth0` ingress） | 吞吐下降、CPU 负载升高 | 破坏 `eth0` ingress `nf_flow_offload` 直接转发路径 |

## 三、性能验证方法论要求

1. **禁止只看本机测速判断上限**：路由器后台“全球网测”为本机用户态 TCP，无法走 NPU / 流表卸载（1.4 GHz 约 `750 Mbps` 属正常现象），不能用来衡量 Wi-Fi/有线转发能力。
2. **禁止仅用低规格网卡的 CPU 占比推算上限**：Wi-Fi 5（1733 Mbps）客户端自身空口瓶颈在 `~900–1000 Mbps`，某些负优化（如 `eth0 rps=2`）会让 CPU 占用看起来更低，实则是吞吐被 IPI 串行化压低所致。**所有 Wi-Fi 转发调优必须以 Wi-Fi 6/7 160MHz 实机终端（2401/2882 Mbps）的实测带宽 + 满载延迟为最终验收标准。**
3. **变更前校验基线摘要**：涉及 `network` / `sr7410-irq-balance` / `sysctl` 改动时，需验证 `eth0`、`pppoe-wan`、`phy0-ap0` 的 `rps_cpus=3`、`rps_flow_cnt=2048` 以及 `0000:01:00.0` 全核 1、`eth0/idm/2.4G` 全核 0 未被意外改写。
