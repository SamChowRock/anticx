# AntiCX Antigravity Plugin

将 **AntiCX**（**「AI 额度」（AI Quota Meter）** + Codex ↔ Antigravity 对称协作、结构化独立盲审、免污染上下文共享与 `<= 10%` 低额度双向接力）打包为即装即用的 **Antigravity Plugin**。

启用后对主 Agent 说“列出协作任务，展开查看实时执行过程”。接入新版 MCP 桥接且宿主支持 MCP Apps 时，可逐项展开查看。纯文本会话可跟随命令输出。[查看协作任务指南](../../docs/tasks.md)

## 插件包含内容

| 路径 | 作用 |
| --- | --- |
| `plugin.json` | Antigravity 插件清单（`name: anticx`、`displayName: AntiCX`、图标与快捷提示词） |
| `assets/logo.svg` | 插件图标（128×128 矢量图，明暗主题均清晰） |
| `rules/AGENTS.md` | 插件启用时自动生效的协作规则（严格遵循「AI 额度 → 自动编排」总开关，关闭时无视其他 Agent） |
| `skills/anticx/SKILL.md` | AntiCX 主协调技能：动态模型与档位读取、`.anticx/` Checkpoint 账本、结构化盲审、额度检查与 Session Delta 双向接力 |
| `skills/anticx/scripts/check_quota_meter.py` | 只读环境自检脚本：检查「AI 额度」安装状态、自动编排开关与 CLI 路径，未安装时给出安装引导 |
| `skills/anticx/scripts/tasks.py` | 在主会话中发起只读复核、查询进度、追问、取消和回放任务 |
| `skills/anticx/scripts/task-view.html` | 内嵌的只读任务时间线，与 `tasks.py` 放在同一目录 |
| `agents/anticx-observer.md` | Antigravity 原生任务观察员。按要求在子会话里跟踪已授权的任务，不重复派发 |
| `skills/anticx/scripts/takeover.py` | 跨平台双向接力与上下文脚本：支持 `--target agy\|codex`、`.anticx/` 自动脱敏打包、`checkpoint` / `transcript` / `review-pack` / `history` / `pack` 子命令、Session Delta `resume` 与菜单栏进度通知联动 |
| `skills/anticx/scripts/Start-Antigravity.ps1` | Windows PowerShell Antigravity 接力启动脚本 |
| `mcp_config.example.json` | 可选的 MCP 桥接配置示例（直接指向 `bridge.mjs` 即可零依赖使用 4 个上下文与盲审工具；安装 `@rodolfonobrega/agentbridge` 后自动合并 `ask_codex` / `ask_agy` 等工具） |

## 安装方式

### 方式一：安装到全局插件目录（推荐，所有工作区生效）

- **macOS / Linux**：
  ```sh
  zsh antigravity-plugin/install.sh
  ```
  （或在仓库根目录运行 `zsh install.sh` 一键同步脚本并安装桌面端与双端插件。）

- **Windows (PowerShell)**：
  ```powershell
  .\Install.ps1
  ```
  或手动复制整个 `anticx/` 目录到 `"$env:USERPROFILE\.gemini\config\plugins\anticx"`。

### 方式二：作为工作区插件（仅当前项目生效）

将 `antigravity-plugin/anticx/` 复制到目标仓库的 `.agents/plugins/anticx/` 目录即可与团队共享。

## 使用前提

1. 运行 **「AI 额度」（AI Quota Meter）**（见仓库根目录 [README.md](../../README.md)），并按需登录 `codex` 与 `agy`。
2. 在「AI 额度」面板顶部开启 **「自动编排」** 开关（默认关闭；关闭时本插件所有工具自动静默，不触发跨 Agent 调用）。
3. 在 Antigravity 的 **Customizations / Plugins** 页面可随时一键开启、关闭或卸载本插件。

## 可选：启用 MCP 上下文与桥接工具

本插件在无 MCP 模式下即可通过内置 `takeover.py` 与无头 `codex exec` / `agy` 完整工作。如需挂载 MCP 工具：

1. 将 `mcp_config.example.json` 重命名为 `mcp_config.json`，并把其中的路径替换为本机 `bridge.mjs` 绝对路径，即可**零依赖**启用 `get_checkpoint`、`update_checkpoint`、`read_handoff_transcript`、`prepare_review_pack` 四个上下文共识、脱敏回溯与结构化盲审工具。
2. 如需同时使用 `ask_codex`、`ask_agy`、`check_quota` 等跨端派发工具，在 `bridge.mjs` 所在目录安装 `@rodolfonobrega/agentbridge` 即可自动合并暴露。
3. 示例中默认使用 `anticx-mcp` 作为 Server 名称，避免与全局 `~/.gemini/config/mcp_config.json` 中的同名服务冲突。
