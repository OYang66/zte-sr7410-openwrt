# 中兴 SR7410（BE7200 Pro+）多版本原厂固件信息采集与提交教程

> 本教程面向使用 **非 `V1.0.0.6B3.8000` 原厂系统版本**（例如 `V1.0.0.7B4.8000` / Boot `V1.1.1` 或其他更新/更早原厂版本）的社区用户与测试者。  
> 使用本仓库工具 **`SR7410-SSH-Flasher` v1.1+** 内置的 **「原厂版本采集」** 页面，可以 **100% 只读、零写入、自动脱敏** 地一键采集本机原厂系统布局与校验头信息并导出单个 `.zip` 适配包，提交给维护者后即可编译整合对应原厂版本的专属刷机固件。

---

## 一、为什么不同原厂版本不能直接混刷？

以社区已实测的 **`V1.0.0.7B4.8000`**（Boot `V1.1.1`）与已适配的 **`V1.0.0.6B3.8000`** 对比为例，中兴在不同原厂版本间会调整底层分区布局与引导参数：

| 差异项 | `V1.0.0.6B3.8000`（已适配） | `V1.0.0.7B4.8000`（待适配） |
| :--- | :--- | :--- |
| A / B 槽 Header 偏移 | `+0x03be0000`（物理 `0x043e0000` / `0x093e0000`） | `+0x03f20000`（物理 `0x04720000` / `0x09720000`，后移 `+3.25 MiB`） |
| U-Boot 前缀 CRC32（1.5 MiB） | `c605f32e` | `a8c44231` |
| `versionstates` 字段 | `currentverphyaddr = 0x00800000` | 新增 `curverBootStartPhyAddr = 0x00800000`，`currentverphyaddr = 0x00980000` |
| 原厂 `/tmp` 大小 | `>= 80 MiB` | `20 MiB` tmpfs（需流式写入适配） |

因此，**直接强刷不匹配版本的固件会导致无法启动或覆盖校验头**。刷机工具会自动触发安全门禁拦截，但仍支持您通过 **「原厂版本采集」** 一键提交环境信息以完成适配。

---

## 二、安全与隐私承诺（采集前必读）

- **100% 纯只读操作**：全程仅通过 SSH 执行只读查询命令与 `dd` 流式拉取到本地电脑，**绝不写入任何闪存块**，**绝不修改路由器上的任何文件**，也**不占用路由器 `/tmp` 空间**（哪怕 `/tmp` 仅 20 MiB 也可正常采集）。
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
   - > 💡 **正常现象提示**：如果您的路由器不是 `V1.0.0.6B3.8000`，左侧体检状态会显示红色 **「● 门禁拦截」**（保护您不误刷）。**请勿断开 SSH 连接**，此时 SSH 通道已建立，可直接采集！

2. **切换到「原厂版本采集」标签页**
   - 点击右侧工作区顶部的 **「原厂版本采集」** 标签。
   - 在 **设备备注** 中建议填上您原厂后台看到的软件版本与 Boot 版本（例如：`V1.0.0.7B4.8000 / Boot V1.1.1`）。
   - 保持 4 个默认采集复选框全部勾选（打包后总大小仅约 `0.5 ~ 1.2 MiB`，非常小巧）：
     - ☑ 包含 A/B 槽 U-Boot 前缀（1.5 MiB，A/B 一致时自动去重）
     - ☑ 包含原厂内核头部样本（128 KiB，用于核对加密封装魔数）
     - ☑ 包含原厂设备树 `/sys/firmware/fdt`（约 40~64 KiB）
     - ☑ 包含 Bootloader 样本（`mtd0`/`mtd1`，1 MiB，不含个人隐私）

3. **点击「开始只读采集并导出适配 ZIP 包」**
   - 等待约 5 ~ 15 秒，进度条到达 `100%` 后，下方 **「3. 采集报告预览（REPORT.md）」** 会自动显示本机与 `V1.0.0.6B3.8000` 的全部差异分析结果。

4. **获取并提交适配包**
   - 点击 **「打开导出目录」**，会自动定位到生成的压缩包：  
     `collections\SR7410_StockCollect_<原厂版本号>_<时间戳>.zip`
   - 点击 **「复制报告摘要」** 可一键复制 `REPORT.md` 文本内容。

---

## 五、如何提交给维护者进行固件适配

请任选以下方式提交：

1. **GitHub Issue 提交（推荐，便于追踪进度）**
   - 打开本仓库 **[Issues → New Issue](https://github.com/OYang66/zte-sr7410-openwrt/issues/new)**；
   - 标题格式建议：`[原厂版本适配] V1.0.0.7B4.8000 (Boot V1.1.1) 采集包`；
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
