# V5R19-NAT-Fix：Fullcone 启动安全与真实反馈

日期：2026-12-13。本地待验收版本，不上传 Git，不自动刷机。

## 问题边界

测试者报告：选择 Fullcone/NAT1、保存后重启，Wi-Fi 可访问内网但无法访问公网，软件流表似乎未生效。旧代码可确认存在四个缺陷：当前模块的 Fullcone 表达式不支持 `inet` 表（实机 `nft -c` 拒绝，而独立 `ip` 表通过）；把 Fullcone 持久文件直接注入 fw4 核心事务；吞掉模块与 firewall reload 的错误；RPC 和页面无条件提示成功。这些缺陷与报告相符，但尚未证明是该测试者冷启动故障的唯一根因。

## 本轮实现

1. 新增 S18 NAT 启动入口，在 S19 firewall 前刷新项目管理的旧 Overlay 程序。将可识别的旧 `95-sr7410-fullcone.nft` 备份到 `/etc/sr7410-nat-backup/*.nft.disabled` 并移出自动包含目录。自定义/符号链接内容、未提交 firewall 改动、被占用的 UCI section 不自动覆盖。
2. 使用 `firewall.sr7410_nat_restore` 的 fw4-compatible script include。标准 fw4 事务先完成，再单独应用 Fullcone；helper 不递归调用 firewall reload。WAN ifup/ifupdate 通过原生 `20-firewall` reload 重新运行 include，WAN 尚未就绪时保留待重试状态。
3. Fullcone 改用带所有权标记的独立 `table ip sr7410_fullcone`，不再把表达式放进 `inet fw4`。候选先 `nft -c`，再以单一 nft 事务替换自己的 IPv4 表。WAN UDP DNAT accept 由 fw4 模板生成在用户规则及 chain-append include 之后，不把宽泛 accept 插到链首绕过访问控制。每次 fw4 核心重载原子清理这张托管表，之后 include 再恢复；fw4 stop 同样原子删除核心表与托管表；关闭模式、接口变化或应用失败不会遗留绕过防火墙生命周期的规则。失败只清理自己的规则，保留标准 masquerade 与完整核心防火墙；清理失败明确报告错误，不声称回退成功。非本项目标记的同名表不删除。
4. 入站 Fullcone 位于 fw4 DNAT 之后（priority -99），出站位于标准 masquerade 之前（priority 99）。仅匹配当前主 WAN 的 L3 设备与 IPv4 UDP；不固定 WAN IP、LAN 地址或物理端口，不覆盖静态端口转发；发现自定义 SNAT 时保留标准规则并报告未启用 Fullcone。入站仅允许已 DNAT 的 UDP，不放开普通 WAN 入站。
5. fw4 解析 `sr7410_fullcone`。选择 Fullcone 时 flow offload 规则包含 TCP 与 IPv6 UDP，只有 IPv4 UDP 留在常规 NAT 路径；关闭后恢复原 TCP/UDP 规则。保持软件/硬件 offload 配置值，仍由既有 feature-guard/TurboACC 冲突策略控制，不强行开启或一刀切关闭所有加速。
6. 修复 fw4 命令的 start/reload：核心 nft 管道失败立即返回非零，不再继续执行 include 掩盖失败。保存先校验整个标准规则集；失败保留当前内核规则，并返回真实错误。
7. RPC 分开反馈保存选择、模块、实际规则、标准 NAT、软件/硬件流表、最近错误。页面校验 `ok === true`，显示后端/传输错误、阻止重复提交、重新读取运行状态，不再把模块已加载称为 NAT1 就绪，不强制刷新整个页面。
8. 新版本化 `99-z-sr7410-nat-v19` 首次启动入口避免保留 Overlay 的旧 uci-defaults whiteout 跳过迁移。保留 V5R18 的自动 DNS/DHCP 与每机无线 MAC 改进。

## 限制

- 当前实现针对无 masquerade 来源/目标范围限制、无自定义 SNAT 的单一主 `wan`、IPv4 UDP。存在多个活跃 IPv4 WAN 时明确回退，避免只覆盖一个出口却声称全路由器已生效。TCP 与 IPv6 保留标准 NAT/路由策略；不是所有协议的端到端 NAT1 保证。上级路由器、运营商 NAT、代理路由和对端测试条件仍可能限制结果。
- 修改 NAT 类型不需要为保存而重启，但现存 conntrack 映射可能继续使用旧类型；应新建连接进行类型测试。本轮不清空 conntrack，也不自动断网。
- 模块候选源码来自构建虚拟机的 `nft-fullcone/src/nft_ext_fullcone.c`，validate 限定 NAT prerouting/postrouting；它不是当前已安装二进制的独立来源证明。实际内核规则语法以原生 `nft -c` 结果为准。
- 回归与规则校验不是完整冷启动、真实 Fullcone UDP 收发或性能验收。未在主路由器启用 Fullcone、重启或刷写。
- USB 硬盘死机与 Windows USB 网卡消失没有在本轮修改；此前 USB 排查资料继续适用。

## 已完成验证

- 原生 NAT shell 回归 33/33，真实 ucode RPC 回归 7/7，NAT Node UI 回归 9/9；既有 UI 27/27、服务 33/33、自动配置/MAC 22/22、FIT 9/9 通过。
- 实机旧 `inet fw4` 写法被内核拒绝；新独立 IPv4 Fullcone 候选 `nft -c` 通过。开/关两态完整 fw4 及托管表原子清理规则均通过原生渲染和内核校验；含 UDP REJECT 与端口转发的夹具确认拒绝规则位于 Fullcone accept 前。
- 当前 nft 与 `nft_fullcone.ko` 文件 SHA-256 与 Foresee 基准一致。所有隔离测试/校验后实机配置、规则定义和启动 ID 未变；当前标准 NAT、硬件流表及公网探测正常。
- 浏览器预览工具多次因平台安全分类服务暂时不可用而无法启动；没有用其他服务器启动方式绕过。Node 已覆盖实际页面代码，但本轮没有浏览器截图证明。

## 测试与构建

测试源：`test_nat_runtime.sh`、`test_nat_rpc.sh`、`test_nat_ui.cjs`。前两者在原生 OpenWrt 运行，命令/配置/模块路径均隔离；页面测试在 Node 中执行实际视图代码。`nat_preview_server.cjs` 只使用本地模拟 RPC，不连接真实路由器。

构建使用 2026-12-13 Foresee 修复版 RootFS/配套 6B3、7B4 kernel；不替换内核。新版本 `V5R19-NAT-Fix`、Header serial 17；共享 RootFS 容量继续按较小的 6B3 限制。最终校验与未完成验收见本地交付目录的 REPORT 和 manifest。
