# 优化源码回归测试

这些测试针对实际源码，不是只检查字符串是否出现。

- `test_ui_optimization.cjs`：Node 内置测试框架和 VM，27 项 Wi-Fi/测速/首页/Mesh 回归；没有外部依赖，不访问路由器。
- `test_service_optimization.py`：Python 标准库与 Bash，33 项启动/守护/多 WAN/清理回归。所有运行路径重写到临时目录，命令使用桩；Windows 上完整运行约八分钟。
- `test_fit_validation.py`：需要 Python `cryptography`，9 项 AES/FIT 正负测试。缺少依赖会失败，不会静默跳过。
- `verify_optimized_firmware.py`：需要 Python `cryptography`，输入含配套三个分段和 SR74WEB1 文件的目录，只读校验 7B4 几何、CRC32、加密 FIT SHA-256 和 Web 载荷。

2026-12-11 本轮结果：页面 27/27、服务 33/33、FIT 9/9 通过；另外在路由器原生解释器中完成编译检查、USB 查询范围及模拟测速独占锁测试。设备上的真实测速未启动，未做重启或刷机试验。

构建脚本 `scripts/repack_optimized_rootfs.sh` 必须在 Linux 中以具有 rootfs 文件所有权操作权限的身份运行，传入已核验的 #2258 基准 RootFS 和不存在的新工作目录。它不会操作路由器，也不包含刷写命令。
