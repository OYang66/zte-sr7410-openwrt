# 支持超频的实验内核启动包（2026-12-19）

## 完成范围

已新增 [sr7410-overclock.dts](../dts/sr7410-overclock.dts)，加入 1.1、1.2、1.3、1.4 GHz CPU 工作点，保持 1.0 GHz 启动/挂起频率，并启用硬件 watchdog0、超时 30 秒。稳定版设备树未修改。

已构建 6B3 / 7B4 两个实验 RAM-test FIT 内核包及对应 DTB。**尚未切换实机内核、未实机超频、未刷写闪存或重启路由器。当前后台仍运行原来的 1.0 GHz 内核。**

本轮修改的是内核启动包中的设备树，而不是重新编译 Linux Image。内核 CPU 时钟驱动本来就支持这些频率，`cpufreq-dt` 从 DTB 读取工作点；新增 OPP 即可让内核识别高频，没有必要改写已经存在的 PLL 寄存器参数。本轮保留原稳定内核程序字节，避免无线、NPU、USB 等模块 ABI 漂移。

这些包是 **未加密的 RAM 启动测试 FIT**，不是原厂 B 槽格式，不是 Web 升级固件，不可直接在后台上传刷机或作为 MTD 数据写入。没有加入自动刷机脚本，也没有修改最新公开完整固件 V5R25。

## 驱动与安全默认核实

已读取编译机内核源码 `e1efdeed1398eeb9e6b950a757ae9d6f7293736d` 的 CPU 时钟和硬件看门狗驱动，以及现有构建配置：

- `drivers/clk/clk-zx279133.c`：CPU 时钟为 PLL 的 1/2；PLL 已有 2.2、2.4、2.6、2.8 GHz 参数，分别对应 1.1～1.4 GHz。`CONFIG_ZTE_ZX279133_CPUFREQ_PROBE=y` 允许 CPU mux 向 PLL 传递调频请求。
- `drivers/watchdog/zx279133_wdt.c`：使用 32768 Hz 时钟、32 分频，具备硬件喂狗、超时和复位输出校验。原板级节点被禁用，本轮只启用 watchdog0，watchdog1 继续禁用。
- 同时在原稳定 Image 中找到连续的 1.8～2.8 GHz PLL 参数表及硬件 watchdog 标识，确认不是只检查了后来编译树的驱动；构建脚本锁定该 Image 的 SHA256，拒绝未知内核。
- 实机 `/sys/module/cpufreq/parameters/default_governor` 读回 `userspace`。这是内核开机默认策略，不是 S97 后显示的 `performance` 策略；它不会在后台回退脚本运行前自行追求最高 OPP。
- 实机没有 `/proc/config.gz`，已明确记录，不把当前编译树的 `.config` 当成实机内核配置全文。默认 governor 由实际 sysfs 另行证实。

[配置片段](../configs/sr7410-overclock-kernel.config) 固化 CPUFREQ_DT、userspace 默认、CPU PLL 调频、PWM 调压和硬件看门狗要求。`WATCHDOG_OPEN_TIMEOUT=0` 允许内核在用户态接管前持续维护已经启动的看门狗；超频只在 procd 接管且持久标记已保存之后应用。

## 高频参数

沿用项目历史设备树的电压参数，没有超出原 PWM 调压表：

| CPU 频率 | 电压 |
| --- | --- |
| 1.0 GHz | 858000 µV，原设置不变 |
| 1.1 GHz | 865000 µV |
| 1.2 GHz | 873000 µV |
| 1.3 GHz | 873000 µV |
| 1.4 GHz | 881000 µV |

`assigned-clock-rates=1000000000` 将 CPU 默认时钟保持为 1.0 GHz，1.0 GHz OPP 另标记为挂起工作点。高频未标记为 turbo 隐藏档，因此可由现有 [CPU 控制后端](../files/usr/sbin/sr7410-cpu) 从实际 `scaling_available_frequencies` 识别。

后台仍保留硬件看门狗/持久存储门禁：若 watchdog 驱动未就绪、procd 未接管、目标频率不可用或标记保存失败，拒绝升频。原有异常重启后保存并回退 1.0 GHz 的逻辑不变。

## 构建过程与验证

1. [build_overclock_fits.py](../scripts/build_overclock_fits.py) 校验 `final-release/v5r17-foresee-fix` 原始 6B3/7B4 校验头、加密内核载荷 CRC32 和 FIT 内部 SHA256，再提取原 FIT / DTB / Image。
2. [compile_overclock_dtbs.sh](../scripts/compile_overclock_dtbs.sh) 将各自原 DTB 转为 DTS，仅叠加超频、1.0 GHz 默认时钟和 watchdog0 设置。没有用通用旧设备树替换原设备树。
3. 验证 DTB 中所有非超频属性逐字节不变，包含内存、保留内存、无线/PCIe、NPU、CPU 供电、RootFS 参数、闪存分区与只读保护。
4. 重建 FIT 只替换 DTB 与其 SHA256，保留原内核压缩数据、kernel SHA256、加载/入口地址及配置引用。两个 Image 的 SHA256 均为 `f3c782e420c901e637898af5ec15309c3156b6635a47deb2e04f261433121e08`。
5. 输出 FIT 为 5363248 字节，小于最小 0x520000 内核区间；这是尺寸验证，不意味着它已经是可写入 B 槽的格式。

验证结果：

- 17 项新增内核/DTB/FIT 单元测试通过，覆盖未知内核、错误频率/电压、危险启动时钟、错误看门狗状态、第二看门狗误启、内存/分区/根文件系统参数漂移及 FIT 哈希。
- 两机型真实 DTB 通过完整属性白名单校验；两个 FIT 的 kernel/FDT SHA256 与属性回读均通过。
- 设备树原有 74 项编译警告仍为 74 项，无新增警告；这些旧警告主要来自反编译树的数字 phandle 与既有节点布局，未宣称零警告。
- 现有 CPU 前端 14 项、稳定默认 4 项通过；脚本语法与 `git diff --check` 通过。上一阶段的 59 项隔离运行断言与 19 项原生 RPC 断言证据仍适用，后端未修改。
- Kernel/DTB 改动不能由浏览器预览验证，因此本轮不启动与此无关的预览服务。

## 产物与限制

产物及校验清单位于工作目录 `performance-20261219/cpu-kernel/ram-test-final/`，实验打包说明随包提供。两机型 RAM FIT 内容相同，因为这套配套基线的 Image 与 DTB 相同；**原厂 B 槽封装和校验头仍区分机型，不可由此推断可跨机型刷机。**

历史记录已经有某些芯片在 1.4 GHz 下约 42～46 秒崩溃/重启的案例。加入 OPP 不等于通过稳定性认证；看门狗驱动编译存在、节点启用也不等于本机复位线路已完成实测。

实机 RAM 启动、每档稳定性/温度/电压、硬件看门狗自动复位，以及高频异常重启后自动恢复 1.0 GHz，均尚未验收。没有凭离线编译宣称自动回退的实机闭环已经完成。执行 RAM 启动会重启并中断网络，不能作为本次源码修改的无提示附带操作。

现有内核、网络、无线、OpenClash 配置未改动，原 CPU 控制后台仍保持安全状态；未提交、未推送 Git。

> **2026-12-19 V5R26 后续更新**：上述基于同一 `#2258` Image 与 `sr7410-overclock.dtb` 封装的内核已正式合入 **V5R26** 发行版并在 `7B4` 实机完成开机默认 `1.0 GHz` 启动、`watchdog0`（30s）激活、1.1~1.4 GHz 逐档切换、`1.4 GHz` 66s 双核满载与 `1016 Mbps` 本机测速验证，详见 [CPU-OVERCLOCK.md](CPU-OVERCLOCK.md)。
