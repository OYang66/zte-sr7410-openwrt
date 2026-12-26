# 中兴 SR7410（BE7200 Pro+）多版本原厂固件信息采集与提交教程

> 本教程覆盖原厂 `6B3`、`7B4` 与 `V1.0.0.8B4.8000` 的布局识别和信息采集。
> **8B4 本轮是离线识别/采集/GUI 适配，不是可刷写发布。** engine、原生 C/ARM64 二进制和内置资源需维护者统一更新并验证；任何一项未就绪即拦截刷写，禁止用 6B3/7B4 替代。
> 采集不擦写 NAND。缺少 `dd` 时会上传小型 ARM64 `dump` 辅助程序到 RAM 并执行只读系统调用；因此“设备文件零写入、完全不占 /tmp”并非准确描述。

---

## 一、为什么不同原厂版本不能直接混刷？

不同版本共用 80 MiB A/B 物理槽，但槽内 Header 和 Overlay 会移动：

| 项目 | 6B3 | 7B4 | 8B4（真实采集包核对） |
| :--- | :--- | :--- | :--- |
| 完整原厂版本 | `V1.0.0.6B3.8000` | `V1.0.0.7B4.8000` | `V1.0.0.8B4.8000` |
| 1.5 MiB 前缀 CRC32 | `c605f32e` | `a8c44231` | `955e3c9c` |
| Kernel 分件起点 / 长度 | `0x180000 / 0x520000` | `0x180000 / 0x560000` | `0x180000 / 0x560000` |
| RootFS 分件起点 / 最大长度 | `0x6a0000 / 0x3540000` | `0x6e0000 / 0x3840000` | `0x6e0000 / 0x3940000` |
| 槽内 Header | `0x3be0000` | `0x3f20000` | `0x4020000` |
| 槽内 Overlay 起点 / 长度 | `0x3c00000 / 0x1400000` | `0x3f40000 / 0x10c0000` | `0x4040000 / 0xfc0000` |
| A / B 物理 Header | `0x43e0000 / 0x93e0000` | `0x4720000 / 0x9720000` | `0x4820000 / 0x9820000` |

8B4 证据来自 `SR7410_StockCollect_V1.0.0.8B4.8000_20261220_001234.zip`：

- ZIP SHA256：`d41a5c95e3945cbdb2bea9a69f743e41df329e3ed3a50ecc151982715354f0a1`。
- A/B 原厂前缀相同，SHA256：`78a726c652d244f720059a6ce1957c80a0b61c17ea57e743e0bfe9e1a3496ff6`。
- A/B Header 均为 `ZXSLC SR7410`，内层/外层 CRC 正确；实际 Kernel 数据 `offset=0x180334, len=0x5568e0`，RootFS 数据 `offset=0x6e0314, len=0x3940000`。这些封装内的数据偏移**不是**分件刷写起点。
- `versionstates` 的 Header 地址是实证定位依据；其中旧 `curverjffs/backverjffs` 值不拿来推导新 Overlay。
- `/tmp` 挂载上限为 20 MiB，`/var` 85 MiB，`/DPITMP` 60 MiB。采集包缺少有效 `df` 输出，**可用空间未知**，旧 profile 的 `0 MiB` 不代表实测零空间。

采集器要求明确、对齐、位于正确 A/B 槽的两份 Header 地址；缺字段、冲突、越界即停止该采集，不默认读 6B3 地址，也不复制另一槽的偏移。新版本只有完整版本号、前缀 CRC 和实测 Header 地址相符才绑定 Profile。


---

## 二、安全与隐私承诺（采集前必读）

- **NAND 只读**：系统查询、`dd` 或原生 `dump` 输出直接回传电脑，原始分区不修改。缺少 `dd` 时，辅助程序仅写入 RAM 暂存目录；上传时有哈希工具则核验哈希，没有则完整回读并在电脑计算 SHA256，文件大小相等不作为完整性证明。
- **自动脱敏，绝不采集个人隐私分区**：
  - **绝不读取** `tags`（含设备 SN / MAC）、`wifi`（含射频校准 / MAC）、`usercfg` / `defcfg`（含宽带 PPPoE 账号密码、Wi-Fi 密码、管理员密码）。
  - 仅采集用于编译适配固件所需的公共结构数据：系统版本、`/proc/mtd`、`/proc/cmdline`、`versionstates`、内存与挂载信息、A/B 槽 128 KiB 校验头、1.5 MiB U-Boot 前缀、128 KiB 内核头部魔数样本、设备树 `/sys/firmware/fdt` 与 `bootloader` 样本。

---

## 三、下载与运行采集工具（两种方式任选）

### 前置条件
1. 路由器已开启原厂 Root SSH（开启方法可参考开源项目 [OwnDing/zte-sr7410](https://github.com/OwnDing/zte-sr7410) 等）；
2. 电脑通过网线连接到路由器 LAN 口，并确认知道路由器 IP（如 `192.168.5.1`、`192.168.1.1` 或 `192.168.11.1`）与 SSH 账号密码。

### 方式 A：直接下载 Windows 独立版（推荐，免装 Python）
1. 前往本仓库 **[GitHub Releases](https://github.com/OYang66/zte-sr7410-openwrt/releases)** 下载最新版 **`SR7410-SSH-Flasher.exe`**（确认窗口标题为 **`v1.1`** 或更高版本）；
2. 双击运行 `SR7410-SSH-Flasher.exe` 即可。

### 方式 B：从 Git 源码直接运行（适合开发者或抢先测试）
```powershell
git clone https://github.com/OYang66/zte-sr7410-openwrt.git
cd zte-sr7410-openwrt\tools\sr7410-ssh-flasher
pip install customtkinter paramiko
python main.py
```

---

## 四、四步完成一键采集与导出

1. **连接路由器 SSH**
   - 在软件左侧 **① SSH 路由器连接** 填入路由器 IP、端口（默认 `22`）、用户（默认 `root`）与密码（或私钥）。
   - 点击 **「连接并安全体检」**。
   - > 💡 **正常现象提示**：如果布局、原生探针或匹配资源未就绪（包括本轮 8B4），左侧体检状态会显示红色 **「● 门禁拦截」**（保护您不误刷）。**请勿断开 SSH 连接**，此时 SSH 通道已建立，可直接采集！

2. **切换到「原厂版本采集」标签页**
   - 点击右侧工作区顶部的 **「原厂版本采集」** 标签。
   - 在 **设备备注** 中建议填上您原厂后台看到的软件版本与 Boot 版本（例如：`V1.0.0.8B4.8000 / Boot V1.1.1`）。
   - 保持 4 个默认采集复选框全部勾选（打包后总大小仅约 `0.5 ~ 1.2 MiB`，非常小巧）：
     - ☑ 包含 A/B 槽 U-Boot 前缀（1.5 MiB，A/B 一致时自动去重）
     - ☑ 包含原厂内核头部样本（128 KiB，用于核对加密封装魔数）
     - ☑ 包含原厂设备树 `/sys/firmware/fdt`（约 40~64 KiB）
     - ☑ 包含 Bootloader 样本（`mtd0`/`mtd1`，1 MiB，不含个人隐私）

3. **点击「开始只读采集并导出适配 ZIP 包」**
   - 等待约 5 ~ 15 秒，进度条到达 `100%` 后，下方 **「3. 采集报告预览（REPORT.md）」** 会自动显示本机布局识别、Header 校验和空间证据；与 6B3 的对照仅供参考，不作为默认布局。

4. **获取并提交适配包**
   - 点击 **「打开导出目录」**，会自动定位到生成的压缩包：  
     `collections\SR7410_StockCollect_<原厂版本号>_<时间戳>.zip`
   - 点击 **「复制报告摘要」** 可一键复制 `REPORT.md` 文本内容。

---

## 五、如何提交给维护者进行固件适配

请任选以下方式提交：

1. **GitHub Issue 提交（推荐，便于追踪进度）**
   - 打开本仓库 **[Issues → New Issue](https://github.com/OYang66/zte-sr7410-openwrt/issues/new)**；
   - 标题格式建议：`[原厂版本适配] V1.0.0.8B4.8000 (Boot V1.1.1) 采集包`；
   - 正文直接粘贴软件中点击 **「复制报告摘要」** 得到的 Markdown 内容；
   - 将生成的 `SR7410_StockCollect_*.zip` 文件直接拖入 Issue 编辑框作为附件上传并提交。
2. **直接发送给维护者**
   - 直接将 `SR7410_StockCollect_*.zip` 发送给项目维护者即可。

---

## 六、采集包 `.zip` 内部文件清单（透明可审计）

您在发送前可以随时解压检查压缩包内的每一个文件：

| 压缩包内路径 | 说明 |
| :--- | :--- |
| `REPORT.md` | 人类可读的完整差异分析报告（系统版本、分块 CRC32、Header 解析、`/proc/mtd`、内存与挂载点） |
| `profile.json` | 结构化 JSON 档案，供自动化脚本生成对应版本的 DTB 与校验头配置 |
| `headers/slotA_header_off_*.bin` | 128 KiB 原厂 A 槽校验头（按 `versionstates` 自动定位块号） |
| `headers/slotB_header_off_*.bin` | 128 KiB 原厂 B 槽校验头 |
| `prefixes/slotA_prefix_0x180000_*.bin` | 1.5 MiB 原厂 U-Boot 前缀（若 B 槽与 A 槽不同，也会附带 `slotB_prefix_*.bin`） |
| `samples/slotA_kernel_head_128k.bin` | 128 KiB 原厂内核起始块样本，用于核对封装魔数与校验机制 |
| `dtb/live_fdt.dtb` | 原厂运行态设备树（若内核开启 `/sys/firmware/fdt`） |
| `bootloader/bootloader.bin` | 原厂 `bootloader` 分区（用于核对 SPL 寻址 Header 的偏移逻辑） |

---

## 七、8B4 刷写前的硬门禁与 /tmp 上传策略

1. **识别与写入分开**：GUI 显示 8B4 及 `0x4020000` Header，并不启用刷写。engine 必须包含完整一致的 8B4 参数，实际运行的原生探针也必须返回同版本、同 Header 地址；旧 native 的默认 6B3 Header 结论被丢弃。
2. **缺资源立即阻止**：目录没有精确 `profile_id=8B4` 固件时，清空此前 6B3/7B4 选择；手动/整槽镜像仍需 Header 校验为 8B4。Web U-Boot 只查找 `UBOOT-B-PREFIX-WEB-8B4.bin` 并检查长度/CRC，缺失或异常时按钮禁用，后端同样拦截。
3. **实际字节容量门禁**：上传前计算所选模式的 Kernel、RootFS、Header 和刷写器字节总量，加 **4 MiB 余量**；确认 `/tmp`、`/var`、`/DPITMP` 实际挂载为可写 RAM tmpfs，再重新查询可用容量。缺少 `df` 时使用已校验原生探针的 `statfs` 数值。挂载 `size=` 只显示上限，不能用作可用空间。
4. **20 MiB /tmp 不改挂载**：大分件自动选择容量充足的 `/var` 或 `/DPITMP`；不足、未知、槽位/前缀门禁变化则在上传镜像前终止。不扩容 tmpfs，不改用直写 NAND，不借用 `/usercfg`、`/defcfg` 等持久分区。
5. **保留原子写入流程**：全部分件上传、完整性验证完成后才交给原生 Header-Last 实现。本轮没有更改 engine/native、没有构建镜像，也没有设备刷写/冷启动验收；更新这些组件后仍需独立的集成验收。

离线回归（在仓库根目录，无设备网络访问）：

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python tools/sr7410-ssh-flasher/tests/test_stock_8b4.py --stock-zip '[采集包绝对路径]'
```

测试使用真实 ZIP 的 prefix/header/profile 和模拟 SSH，不写 NAND。原厂包只含 Kernel 头部样本，不含完整 Kernel/RootFS，故不能单靠该 ZIP 证明完整镜像可启动。
