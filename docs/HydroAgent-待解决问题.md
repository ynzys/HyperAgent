# HydroAgent 待解决问题

## 桌面端更新成功时仍显示安装错误提示

- **状态**：前端误报已修复，待跨平台发行构建验证
- **记录日期**：2026-11-27
- **现象**：macOS 和 Windows 桌面版更新下载完成后点击“重启以完成更新”，更新设置页会显示 `Unable to install the downloaded update`，但更新最终成功。用户确认该现象会稳定出现。
- **文案来源与原因**：提示来自 `frontend/src/useUpdateReadyReload.ts` 的兜底错误文案。更新时 Windows updater 启动安装器后结束旧进程，macOS updater 替换应用后由前端调用 Tauri `relaunch()` 请求退出。进程退出可能使等待中的 IPC Promise 被拒绝，旧逻辑将预期退出按安装失败显示。
- **修复**：`restart()` 在 IPC 拒绝后等待应用 `pagehide` 最多 1.5 秒。若应用正按更新流程退出，就不再报安装失败；若应用仍运行，则显示原始错误（包括 Tauri 返回的字符串）。
- **待验证**：在 Windows 与 macOS 发布构建中各完成一次更新，确认成功退出时不再闪现错误，真实安装失败仍显示具体错误。
