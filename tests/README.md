# 优化源码回归测试说明

本目录包含面向实际源码（而非仅字符串检查）的自动化回归测试套件，涵盖 LuCI UI、RPC、运行时脚本、C 编解码与固件打包校验。

## Issue 24 / 25：8B4 恢复网络与安装围栏

- `test_issue24_25_recovery.py`：Python 源码门禁（AST执行，不运行Tk窗口）、完整native C假MTD路径、真实ARP/DHCP/HTTP协议帧与收发glue、只读新原厂ZIP的Header/前缀核验。
- `fixtures/issue25_native_harness.c`：重定向所有设备/内核路径，验证8B4正式安装在可写打开之前被拒绝、干跑无擦写。
- `fixtures/issue25_web_network_harness.c`：实际协议源码及收发观察，native callback由桩替代；不模拟PHY、交换机或冷启动。
- 见 [调查与验收边界](../docs/ISSUE24-25-8B4-RECOVERY.md)。

## Issue 23 无线接口与参数回归

- `test_issue23_wifi.py`：编译并执行实际源码提取的功率、flowblock 和 WOE 绑定 C 函数；Linux 上可设置 `SR7410_TEST_SANITIZE=1` 启用 ASan/UBSan。覆盖 20 轮双频接口重建、物理设备/命名空间/AP 门禁、显式解绑、引用清理、功率单位与失败重试，并执行真实参数同步脚本。
- `fixtures/issue23_kernel_stubs.h`：最小主机控制流桩，不是内核锁或 QCN9274 固件仿真；不代替完整 ARM64 Image/modules 构建和实机验证。
- `scripts/prepare_wifi_issue23_kernel.py` 与源摘要一致性门禁保证新源码实际进入独立构建，历史 Issue 17 重现入口不变。
- 参见 [修复和发布边界](../docs/WIFI-ISSUE23-FIX.md)。

## 实时连接页 / rpcd 新反馈回归

- `test_conntrack_runtime.py`：需 ucode，执行真实有界模块、真实大表文件、缓存/扫描/时间/回复边界、OFFLOAD/IPv6与完整RPC管道关闭；缺ucode时明确跳过，不作为通过。
- `test_rpcd_assets.py`：原子同步、权限修复、用户凭据/网络保留、S11顺序和rpcd参数/退避。
- `test_connections_ui.cjs`：10秒轮询、隐藏暂停、单请求锁、失败/空回复释放及256条显示上限。
- `connections_preview_server.cjs`：真实页面/SVG与本地模拟RPC；不连接路由器。

## 1. LuCI 前端 UI 回归测试（Node 内置测试框架）

运行全部前端单元测试：

```bash
node --test tests/test_*.cjs
```

- `test_cpu_ui.cjs`（14 项）：CPU 五档选择、硬件条件门禁、风险确认、真实状态刷新、防重入与只读 ACL。
- `test_mesh_ui.cjs`（60 项）：ZTE EasyMesh 中文 SSID、实际型号展示、陈旧/离线节点门禁、子路由指示灯状态新鲜度与真实经过时间验证。
- `test_ui_optimization.cjs`（27 项）：Wi-Fi 高级特性、满速测速、首页硬件诊断延后加载与 Mesh 降级回归。
- `test_usb_ui.cjs`（21 项）：USB 设备列表、任务提交/轮询/超时锁、Samba/FTP 错误传播与动态 LAN 地址回显。
- `test_nat_ui.cjs`（9 项）：全锥 NAT 真实状态反馈、失败回退显示、防重复提交与状态刷新。
- `test_flash_ui.cjs`（1 项）：合并后的「系统 → 备份与升级」页面渲染、默认保留本机配置勾选、GitHub 在线检测与原生备份区完整保留回归。

## 2. 后端运行时 / RPC / C 编解码测试

- `test_cpu_kernel.py`（17 项）：高频工作点、电压/安全启动频率、硬件看门狗、非 CPU 属性与分区不变、FIT 内核数据保留及 FDT SHA256 更新。
- `test_cpu_runtime.sh`、`test_cpu_rpc.sh`：CPU 标记落盘先于升频、四档异常启动回退、正常停止保留选择、恢复失败不撤标、硬件看门狗/持久存储门禁、原生 RPC 白名单。需 Linux/OpenWrt 的 flock/jsonfilter/ucode；参数分别为 helper 文件路径、源码 files 目录。测试只操作临时文件，不访问真实 CPU sysfs。
- `test_mesh_runtime.py`、`test_mesh_rpc.py`、`test_status_led.py`、`test_mesh_utf8.py`：Mesh 初始化/回程/中文校验/RPC 与从节点 LAN 状态灯回归。
- `test_nat_runtime.sh`、`test_nat_rpc.sh`：Fullcone NAT 启动隔离、多 WAN 拦截、光猫管理口（`defaultroute='0'`）放行、fw4 管道错误传播与有界锁回归。
- `test_usb_runtime.sh`、`test_usb_rpc.sh`、`test_usb_bootstrap.sh`：USB 挂载/卸载锁（含 `/var -> /tmp` 软链规范化）、`vfat` UTF-8 选项、共享服务配置与 S18 恢复迁移回归。
- `test_runtime_defaults.sh`：V5R18 自动 DNS/DHCP 与每机派生无线 MAC 回归。
- `test_service_optimization.py` & `test_fit_validation.py`：服务守护、多拨与 AES-FIT 加密结构校验回归。
- `mesh_led_codec.c`、`mesh_led_agent_fixture.c`、`mesh_led_gpio_fixture.c`、`mesh_utf8_codec.c`：C 语言编解码与 GPIO/Agent 桩回归夹具。

## 3. IPv6 分片 ABI 与构建门禁

- `test_ipv6_abi.py`：错误 `inet6_dev`/`net_device`/per-net MIB 偏移、单个计数路径错配、IPv6 多表配置缺失、未知内核/模块拒绝、离线替换失败保留旧文件与幂等性。
- `scripts/ipv6_abi.py`：从真实 Kbuild 编译命令和生成头导出偏移，检查真实 AArch64 模块反汇编；不能用单元测试或 vermagic 替代实机载荷验收。
- 参见 [issue 17 修复与验收边界](../docs/IPV6-ISSUE17-FIX.md)。

## 4. 本地预览与打包校验

- `cpu_preview_server.cjs`：CPU 页面真实代码与模拟 RPC，包含当前硬件条件、保护就绪、异常回退、写入失败与未知状态。
- `nat_preview_server.cjs` / `usb_preview_server.cjs`：纯本地模拟 RPC 预览页，不连接真实路由器。
- `scripts/apply_overlay.sh` & `scripts/repack_optimized_rootfs.sh`：RootFS 叠加权限/语法门禁、隐私脱敏断言与 ELF/`vermagic` 校验。
