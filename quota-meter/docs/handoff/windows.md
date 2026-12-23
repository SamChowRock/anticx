# Windows 托盘版交接

- Windows 版源码位于 `quota-meter/windows`，macOS 版源码位于 `quota-meter/macos`。
- Codex 实现了托盘界面、Codex 与 Antigravity CLI 数据源、Gemini 用量页的 UI Automation 和剪贴板导入、模型目录及档位选择。短窗口刷新后 Codex 仍为任务写入方。本机 Antigravity CLI 未登录，本次没有 Google 委派。
- 使用经校验的微软 .NET SDK 10.0.405 交叉发布 Windows x64 自包含程序。发行包位于 `quota-meter/releases/AIQuotaMeter-win-x64.zip`，包含 `AIQuotaMeter.exe`、使用说明和 AgentBridge 脚本。后续本机构建输出到 `quota-meter/build/windows/`。
- 额度和重置时间解析、档位配对与独立偏好保存、真实 Codex App Server 额度及型号、AgentBridge 默认值实时读取和单次覆盖均通过检查。当前电脑是 macOS，Windows 托盘交互、Gemini UI Automation 以及登录后的 Google 数据仍待在目标 Windows 环境验收。
