# AI 额度（AI Quota Meter）

跨平台菜单栏 / 系统托盘工具：实时查看 **Codex**、**Antigravity** 和 **Gemini** 的额度与重置时间，统一配置三端默认模型与推理档位，管理「自动编排」总开关，并实时监控 `takeover.py` 后台跨 Agent 接力进度与系统通知。

| 目录 | 内容 |
| --- | --- |
| [macos](macos/README.md) | macOS 菜单栏应用源码（SwiftUI）、构建脚本与 `AgentBridge/bridge.mjs`（支持独立上下文 MCP 与上游桥接合并） |
| [windows](windows/README.md) | Windows 系统托盘应用源码（.NET 10 / WinForms）、自检程序、发布脚本与 `AgentBridge/bridge.mjs` |
| `build/` | 本机构建输出，包括已签名的 `AI 额度.app` |
| [GitHub Releases](https://github.com/SamChowRock/anticx/releases) | [macOS 13+ Apple Silicon](https://github.com/SamChowRock/anticx/releases/download/v1.1.0/AIQuotaMeter-macos-arm64.zip) · [Windows x64 自包含发行包](https://github.com/SamChowRock/anticx/releases/download/v1.1.0/AIQuotaMeter-win-x64.zip) |
| [docs/handoff](docs/handoff/) | [macOS](docs/handoff/macos.md) 和 [Windows](docs/handoff/windows.md) 早期平台交接记录 |

macOS 构建入口为 `zsh macos/build.sh`（或顶层 `zsh quota-meter/build.sh`）；Windows 构建入口为 `.\windows\Publish.ps1`。
