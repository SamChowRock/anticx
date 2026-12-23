# AntiCX Codex Plugin

将 **AntiCX**（**「AI 额度」（AI Quota Meter）** + Codex ↔ Antigravity 对称协作、只读交叉复核与 `<= 10%` 低额度双向接力）打包为标准 **OpenAI Codex Plugin** 与本地/Git Marketplace 目录。

## 插件包含内容

| 路径 | 作用 |
| --- | --- |
| `.agents/plugins/marketplace.json` | Codex Plugin Marketplace 索引（`anticx-local`） |
| `plugins/anticx/.codex-plugin/plugin.json` | Codex 插件清单（`name: anticx`、`displayName: AntiCX`、技能路径与 UI 展示信息） |
| `plugins/anticx/assets/logo.svg` | 插件图标（128×128 矢量图） |
| `plugins/anticx/skills/anticx/SKILL.md` | AntiCX 主协调技能：自动编排前置开关检查、动态模型与档位读取、额度检查、只读协作与低额度双向接力 |
| `plugins/anticx/skills/anticx/scripts/check_quota_meter.py` | 只读环境自检脚本：检查「AI 额度」安装状态、自动编排开关与 CLI 路径，未安装时给出安装引导 |
| `plugins/anticx/skills/anticx/scripts/takeover.py` | 跨平台双向独立进程接力脚本（支持 `--target agy` 与 `--target codex`、worktree `.lock` 互斥） |
| `plugins/anticx/skills/anticx/scripts/Start-Antigravity.ps1` | Windows PowerShell Antigravity 接力启动脚本 |
| `plugins/anticx/.mcp.example.json` | 可选的 MCP 桥接配置示例 |

## 安装方式

### 方式一：使用安装脚本（macOS / Linux）

```sh
zsh codex-plugin/install.sh
```

### 方式二：使用 Codex CLI 手动安装（macOS / Linux / Windows）

```sh
# 1. 注册本地 marketplace
codex plugin marketplace add ./codex-plugin

# 2. 安装插件
codex plugin add anticx@anticx-local
```

安装完成后，在 Codex 会话中输入 `/plugins` 即可查看或启停 **AntiCX**（开启后通过 `/new` 开启新会话加载）。

### 方式三：作为仓库级团队插件

将 `.agents/plugins/marketplace.json` 与 `plugins/anticx/` 放入你的 Git 仓库根目录（或通过 `codex plugin marketplace add owner/repo --sparse codex-plugin` 远程订阅）。

## 使用前提

1. 运行 **「AI 额度」（AI Quota Meter）**（见仓库根目录 [README.md](../../../README.md)，或直接运行 `zsh install.sh` / `.\Install.ps1` 一键全量安装），并按需登录 `codex` 与 `agy`。
2. 在「AI 额度」面板顶部开启 **「自动编排」** 开关（默认关闭；关闭时本插件会自动静默，不触发跨 Agent 调用）。
3. 如需在项目或用户级始终启用前置规则，可将 [antigravity-plugin/anticx/rules/AGENTS.md](../../../antigravity-plugin/anticx/rules/AGENTS.md) 合并至 `~/.codex/AGENTS.md` 或仓库 `AGENTS.md`。

## 可选：启用 MCP 桥接工具

本插件默认不强依赖外部 MCP 进程（无头 `agy` / `codex exec` 与 `takeover.py` 可直接工作）。如需在插件内一并挂载桥接 MCP：

1. 将 `.mcp.example.json` 复制为 `.mcp.json` 并填入本机 `bridge.mjs` 绝对路径。
2. 在 `.codex-plugin/plugin.json` 中添加 `"mcpServers": "./.mcp.json"`。
3. 重新安装插件并在 Codex 中开启新会话。
