# AI 额度 Windows 版

下载并解压 [Windows x64 发行包](https://github.com/SamChowRock/anticx/releases/download/v1.1.0/AIQuotaMeter-win-x64.zip) 后启动 `AIQuotaMeter.exe`（或在仓库根目录运行 `.\Install.ps1` 一键安装），点击任务栏右下角的三色托盘图标。三个色条依次对应 Codex、Antigravity 和 Gemini。将鼠标悬停在图标上可查看各自最低剩余百分比及活跃接力状态。点开面板可切换「自动编排」总开关、监控后台接力进度、查看额度窗口与本地重置时间，并统一配置默认模型与推理档位。额度每 5 分钟自动检查一次，也可点击「刷新」或按 `Ctrl+R`。

## 连接额度来源

| 应用 | 初次使用 |
| --- | --- |
| Codex | 安装 Windows 本机 Codex CLI 并用 ChatGPT 账号登录。工具通过 App Server 查询账号额度和模型。 |
| Gemini | 在 Gemini 桌面版或 Chrome、Edge 中打开已登录的「用量限制」页面。工具尝试通过 Windows UI Automation 自动读取页面；若客户端未暴露可读文本，复制含 5 小时和每周读数的内容后点击「读取剪贴板」。 |
| Antigravity | 安装 Windows 版 Antigravity CLI，运行 `agy login` 后刷新。工具通过 `agy usage --json` 读取各模型组的剩余量和重置时间。 |

Gemini 页面和剪贴板读数按窗口独立缓存。读数到重置时间即失效，无法识别重置时间时最多保留 5 小时或 7 天。部分刷新不会延长另一窗口的有效期。托盘每 3 秒及打开面板时检查过期状态。

## 自动编排开关与后台接力监控

- **自动编排开关**：位于托盘面板顶部（及右键菜单），状态保存在 `%LOCALAPPDATA%\AI Quota Meter\auto-orchestration`（`on`/`off`，默认关闭）。仅开启时才允许 AntiCX 技能、`takeover.py`、`Start-Antigravity.ps1` 与 `bridge.mjs` 执行跨 Agent 协作与接力。
- **后台接力实时状态与气泡通知**：工具每 3 秒轻量检查 `%LOCALAPPDATA%\AI Quota Meter\active-takeovers.json` 与进程存活状态：
  - 有活跃接力时托盘悬停文本自动前置 `⇄ ·` 指示符，面板顶部展示 **「后台接力」** 状态卡片（仓库与分支、交接方向、`运行中…` / `增量续跑中…` / `回退新会话…` / `已完成` / `已取消` / `失败` / `已中断` 及「清除已完成」按钮）；
  - 后台接力完成或异常退出时，自动弹出 Windows 系统托盘气泡通知。

## 默认模型、推理档位与 AgentBridge MCP

- **Codex**：选中后通过 App Server 更新用户级配置中的模型和推理档位，供新会话与接力默认沿用。
- **Gemini**：保存在 `%LOCALAPPDATA%\AI Quota Meter\gemini-model`。
  - 直接将 MCP 配置指向 `AgentBridge\bridge.mjs`，即可零依赖独立使用 `get_checkpoint`、`update_checkpoint`、`read_handoff_transcript`、`prepare_review_pack` 四个免污染上下文与结构化盲审工具；
  - 若本机已安装 Node AgentBridge MCP，运行 `AgentBridge\Connect-Codex.ps1` 并重启一次客户端，即可自动合并 `ask_agy`、`ask_codex` 等跨端工具并实时读取托盘模型选择。
- **Antigravity**：保存在 `%LOCALAPPDATA%\AI Quota Meter\antigravity-model`，供 `takeover.py --target agy` 与 `AgentBridge\Start-Antigravity.ps1` 实时读取（单次显式传入 `--model` 或 `--effort` 优先）。

## 从源码构建与自检

在 Windows 安装 .NET 10 SDK。从本目录运行 `Checks` 验证解析器、偏好开关与后台接力死进程收敛逻辑，再运行 `Publish.ps1` 生成 x64 自包含程序（输出到 `..\build\windows\win-x64`，ARM64 可加 `-Runtime win-arm64`）。`-Package` 同时写出安装 ZIP。也可在仓库根目录运行 `.\Install.ps1 -Rebuild` 直接生成并安装当前源码。

```powershell
dotnet run --project .\Checks\Quota.Checks.csproj
.\Publish.ps1 -Package
```

- [Windows 系统托盘](https://learn.microsoft.com/en-us/dotnet/desktop/winforms/controls/notifyicon-component-overview-windows-forms)
- [Codex App Server](https://learn.chatgpt.com/docs/app-server)
- [Gemini 用量限制](https://support.google.com/gemini/answer/16275805)
- [Antigravity CLI 额度和模型](https://antigravity.google/docs/cli/reference/)
