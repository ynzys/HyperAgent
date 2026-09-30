# S6-3 发行测量基线

- 测量时间：`2026-09-30T04:41:39.978598+00:00`
- 测量工具 commit：`fb43f80986dd86d55dc2a54d837abfc255e103aa`
- 构建 commit：`68c7126`
- 版本 / target：`0.2.46 / x86_64-pc-windows-msvc`
- 平台：`Windows-11-10.0.26200-SP0`

## 产物大小

| 路径 | 文件数 | 大小 | SHA-256 |
|---|---:|---:|---|
| `frontend\dist` | 4 | 1.0 MiB | `目录汇总` |
| `frontend\src-tauri\binaries\hydroagent-runtime-x86_64-pc-windows-msvc.exe` | 1 | 65.1 MiB | `d1ada5312ee3689cd9c568dd4f44bca319280ab93441f059e71abacf9fe4be06` |
| `frontend\src-tauri\target\x86_64-pc-windows-msvc\release\bundle\msi\HydroAgent_0.2.46_x64_en-US.msi` | 1 | 69.4 MiB | `e7694aaea0567210b1118420c53550f9211bc60a49bba7735c5466ad7291ebbb` |
| `frontend\src-tauri\target\x86_64-pc-windows-msvc\release\bundle\nsis\HydroAgent_0.2.46_x64-setup.exe` | 1 | 66.61 MiB | `f5475189ba8a28e8a7906719b5c7c6c77ecc4e3ac327c201d6d24dabc51b72d2` |

## 运行时测量

- 首次健康就绪：`6769 ms`
- channel 首次连接：`6341 ms`
- 采样进程工作集：`336900096 bytes`
- 运行数据目录增长：`4120 bytes`
- 日志目录增长：`0 bytes`

Channel 状态：
- `98522dc6838b22b9fb43a8aa`：running
- `ab45b257cd01a3bc5a0d6e17`：running

## 依赖与许可证证据

- 构建虚拟环境发行包：`119` 个（用于说明构建环境）。
- PyInstaller 分析中记录的归档文件：`17410` 个。
- 从归档源路径推断的 bundled distributions：`103` 个。
- 归档中实际记录的许可证/版权/NOTICE 文件：`45` 个。
- 归档文件证据和构建环境元数据只说明当前构建内容，发布前仍需按各依赖许可证完成审阅。

目录大小是测量期间的净变化；负值表示启动清理了已有运行时数据。

## 运行场景矩阵

| 场景 | 健康 | 冷启动 | 首个 channel | channel 数 | 工作集 | 清理 |
|---|---|---:|---:|---:|---:|---|
| `configured` | 通过 | 6769 ms | 6341 ms | 2 | 336900096 bytes | 通过 |
| `empty` | 通过 | 3747.0 ms | — ms | 0 | 138711040 bytes | 通过 |
