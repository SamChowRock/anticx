# AntiCX Antigravity Plugin

将 **AntiCX**（**「AI 额度」（AI Quota Meter）** + Codex ↔ Antigravity 对称协作、只读交叉复核与 `<= 10%` 低额度双向接力）打包为一个即装即用的 **Antigravity Plugin**。

## 插件包含内容

| 路径 | 作用 |
| --- | --- |
| `plugin.json` | Antigravity 插件清单（`name: anticx`、`displayName: AntiCX`、图标与快捷提示词） |
| `assets/logo.svg` | 插件图标（128×128 矢量图，明暗主题均清晰） |
| `rules/AGENTS.md` | 插件启用时自动生效的协作规则（默认遵循「AI 额度 → 自动编排」总开关，关闭时无视其他 Agent） |
| `skills/anticx/SKILL.md` | AntiCX 主协调技能：动态模型与档位读取、额度检查、只读协作、浏览器验收与低额度双向接力 |
| `skills/anticx/scripts/check_quota_meter.py` | 只读环境自检脚本：检查「AI 额度」安装状态、自动编排开关与 CLI 路径，未安装时给出安装引导 |
| `skills/anticx/scripts/takeover.py` | 跨平台双向独立进程接力脚本（支持 `--target agy` 与 `--target codex`、worktree `.lock` 互斥） |
| `skills/anticx/scripts/Start-Antigravity.ps1` | Windows PowerShell Antigravity 接力启动脚本 |
| `mcp_config.example.json` | 可选的 MCP 桥接配置示例（启用前需先安装 `@rodolfonobrega/agentbridge`） |

## 安装方式

### 方式一：安装到全局插件目录（推荐，所有工作区生效）

- **macOS / Linux**：
  ```sh
  zsh antigravity-plugin/install.sh
  ```
  或手动复制整个 `anticx/` 目录到 `~/.gemini/config/plugins/anticx/`。

- **Windows (PowerShell)**：
  ```powershell
  Copy-Item -Recurse -Force .\antigravity-plugin\anticx "$env:USERPROFILE\.gemini\config\plugins\anticx"
  ```

### 方式二：作为工作区插件（仅当前项目生效）

将 `antigravity-plugin/anticx/` 复制到目标仓库的 `.agents/plugins/anticx/` 目录并提交到版本库即可与团队共享。

## 使用前提

1. 运行 **「AI 额度」（AI Quota Meter）**（见仓库根目录 [README.md](../../README.md)，或直接运行 `zsh install.sh` / `.\Install.ps1` 一键全量安装），并按需登录 `codex` 与 `agy`。
2. 在「AI 额度」面板顶部开启 **「自动编排」** 开关（默认关闭；关闭时本插件会自动静默，不触发跨 Agent 调用）。
3. 在 Antigravity 的 **Customizations / Plugins** 页面可随时一键开启、关闭或卸载本插件。

## 可选：启用 MCP 桥接工具

本插件默认不强依赖外部 MCP 进程（无头 `codex exec` / `agy` 与 `takeover.py` 可直接工作）。如需在插件内一并挂载桥接 MCP（`ask_codex`、`ask_agy`、`check_quota` 等）：

1. 安装 `@rodolfonobrega/agentbridge`（或在已安装 `bridge.mjs` 的目录准备好依赖）。
2. 将 `mcp_config.example.json` 重命名为 `mcp_config.json`，并把其中的路径替换为本机 `bridge.mjs` 绝对路径。
3. 注意不要与全局 `~/.gemini/config/mcp_config.json` 中的同名 MCP Server 冲突（示例中已使用 `anticx-mcp` 前缀避免碰撞）。
