# AI 额度 Windows 版

解压 Windows x64 发行包后，启动 `AIQuotaMeter.exe`，再点任务栏右下角的三色图标。三个色条依次对应 Codex、Gemini 和 Antigravity。鼠标悬停可以看各自的最低剩余百分比。点开面板可以查看额度窗口、模型组和本地时间的重置时间。工具每五分钟检查一次，也可以点「刷新」。

## 连接额度来源

| 应用 | 初次使用 |
| --- | --- |
| Codex | 安装 Windows 本机 Codex CLI 并用 ChatGPT 账号登录。工具使用 App Server 查询账号额度和模型。 |
| Gemini | 在 Gemini 桌面版或 Chrome、Edge 中打开已登录的「用量限制」页面。工具尝试通过 Windows UI Automation 读取打开的页面。若客户端没有提供可读文本，在用量页复制含 5 小时和每周读数的内容，然后点「读取剪贴板」。 |
| Antigravity | 安装 Windows 版 Antigravity CLI，运行 `agy login` 后刷新。工具通过 `agy usage --json` 读取各模型组的剩余量和重置时间。 |

Gemini 聊天额度来自用量限制页。Gemini 的协作模型目录来自 Antigravity CLI 的 `agy models`，需要单独登录该 CLI。页面关闭后，面板会注明最后一次成功读取的时间。

## 默认模型和推理档位

- **Codex** 选中后，工具通过 App Server 更新用户级配置中的模型和推理档位。新会话使用它们作为默认值。
- **Gemini** 的选择用于 Codex 发起的 Gemini 委派。Windows 端需要已有本地 Node AgentBridge MCP。运行 `AgentBridge\Connect-Codex.ps1` 并重新打开 Codex 一次，后续调用会实时读取托盘选择。单次调用显式传入的型号优先。脚本会保留 AgentBridge 已有的环境配置和权限。
- **Antigravity** 的选择用于通过 `AgentBridge\Start-Antigravity.ps1` 发起的 CLI 任务。在项目目录中使用此脚本替代 `agy`，它会带上所选型号和档位；显式指定 `--model` 或 `--effort` 时使用本次参数。

三个选择器均按账号实际返回的型号列出支持的档位。Gemini 和 Antigravity 的选择独立保存在 `%LOCALAPPDATA%\AI Quota Meter`。

## 从源码构建

在 Windows 安装 .NET 10 SDK。从本目录运行 `Publish.ps1` 生成 x64 自包含程序，输出到 `..\build\windows\win-x64`。ARM64 可用 `Publish.ps1 -Runtime win-arm64`。成品包含 .NET 运行时。

```powershell
dotnet run --project .\Checks\Quota.Checks.csproj
.\Publish.ps1
```

- [Windows 系统托盘](https://learn.microsoft.com/en-us/dotnet/desktop/winforms/controls/notifyicon-component-overview-windows-forms)
- [Codex App Server](https://learn.chatgpt.com/docs/app-server)
- [Gemini 用量限制](https://support.google.com/gemini/answer/16275805)
- [Antigravity CLI 额度和模型](https://antigravity.google/docs/cli/reference/)
