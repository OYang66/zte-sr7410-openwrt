# ZTE EasyMesh 深度优化与修复说明（V5R20）

本文档汇总中兴 SR7410（BE7200 Pro+）在 ImmortalWrt 25.12.1 下的 ZTE EasyMesh 全链路修复与增强内容（已全部脱敏，不含任何个人设备 MAC、SSID、密码或主机指纹）。

## 1. 中文 UTF-8 SSID 全链路兼容

- 新增 [utf8-text](../files/usr/libexec/zte-mesh/utf8-text)、[utf8-text.h](../src/mesh-utf8/utf8-text.h) 与 [runtime-utf8.patch](../src/mesh-utf8/runtime-utf8.patch)。
- 严格校验合法 UTF-8 字节流（1–31 字节 SSID、1–8 字节后缀），拒绝非法/截断/过长编码及控制字符；`agent_sync_format()` 同步拒绝空 SSID，保持密码 ASCII 策略。
- 配套 ARM32 `db-engine-probe` 经 ABI 审核与 strip 后集成至 `files/usr/lib/zte-mesh/root/bin/db-engine-probe`。

## 2. 实际型号展示与从节点 LAN 指示灯修复

- LuCI「网络 → ZTE EasyMesh」优先展示本机或已核实的实际型号，协议兼容名（`ZXSLC SR1010`）单独标注，避免误导。
- [sr7410-status-led](../files/usr/sbin/sr7410-status-led) 在 `slave` 桥接从角色下自动切换为 LAN 上联外网探测，消除从节点无 WAN 口导致的红灯误报；改用 `flock` 防重入锁并优化轮询间隔（1s / 2s）。

## 3. 子路由指示灯远程开关全链路修复

- 新增 [agent-led.c](../src/mesh-led/agent-led.c)、[led-control-io.h](../src/mesh-led/led-control-io.h) 与 [led-control-format.h](../src/mesh-led/led-control-format.h)，改造 [ledgpio.c](../src/ledgpio/ledgpio.c) 支持递增序号原子临时文件写入、硬件 GPIO 回读一致后再发布观测状态。
- [luci.zte-mesh](../files/usr/libexec/rpcd/luci.zte-mesh) 与 [zte-mesh.js](../files/www/luci-static/resources/view/network/zte-mesh.js) 严格区分“指令已下发”与新鲜（≤10 秒）“子端回读上报”，规范化 `-0` 结果并安全保留非 ASCII 同步消息。

## 4. 有线回程组网要点

- 主路由：`role=main`、`mesh_v2=1`、`bridge=br-lan`、`backhaul=off`，保留本机现有两频 Wi-Fi 名称、密码与每机独立无线 MAC。
- 子路由：`role=slave`、`mesh_v2=1`、`bridge=br-lan`、`backhaul=off`，将上联口并入 `br-lan` 桥接、LAN 设为 DHCP 客户端并停用独立 WAN/DHCP 服务，实现二层透明有线回程。
