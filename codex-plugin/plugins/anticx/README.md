# AntiCX Codex Plugin

将 **AntiCX**（**「AI 额度」（AI Quota Meter）** + Codex ↔ Antigravity 对称协作、结构化独立盲审、免污染上下文共享与 `<= 15%` 低额度双向接力）打包为标准 **OpenAI Codex Plugin** 与本地/Git Marketplace 目录。

启用后对主 Agent 说“列出协作任务，展开查看实时执行过程”。接入新版 MCP 桥接且宿主支持 MCP Apps 时，可逐项展开查看。纯文本会话可跟随命令输出。[查看协作任务指南](../../../docs/tasks.md)

## 插件包含内容

| 路径 | 作用 |
| --- | --- |
| `.agents/plugins/marketplace.json` | Codex Plugin Marketplace 索引（`anticx-local`） |
| `plugins/anticx/.codex-plugin/plugin.json` | Codex 插件清单（`name: anticx`、`displayName: AntiCX`、技能路径与 UI 展示信息） |
| `plugins/anticx/assets/logo.svg` | 插件图标（128×128 矢量图） |
| `plugins/anticx/skills/anticx/SKILL.md` | AntiCX 主协调技能：自动编排前置开关检查、动态模型与档位读取、`.anticx/` Checkpoint 账本、结构化盲审与 Session Delta 双向接力 |
| `plugins/anticx/skills/anticx/scripts/check_quota_meter.py` | 只读环境自检脚本：检查「AI 额度」安装状态、自动编排开关与 CLI 路径，未安装时给出安装引导 |
| `plugins/anticx/skills/anticx/scripts/tasks.py` | 在主会话中发起只读复核、查询进度、追问、取消和回放任务 |
| `plugins/anticx/skills/anticx/scripts/task-view.html` | 内嵌的只读任务时间线，与 `tasks.py` 放在同一目录 |
| `plugins/anticx/agents/anticx_observer.toml` | Codex 原生任务观察员。脚本安装到 Codex 用户目录的 `agents/`，保留同名文件。手动安装可复制到项目 `.codex/agents/` |
| `plugins/anticx/skills/anticx/scripts/takeover.py` | 跨平台双向接力与上下文脚本：支持 `--target agy\|codex`、`.anticx/` 自动脱敏打包、`checkpoint` / `transcript` / `review-pack` / `history` / `pack` 子命令、Session Delta `resume` 与菜单栏/托盘进度通知联动 |
| `plugins/anticx/skills/anticx/scripts/Start-Antigravity.ps1` | Windows PowerShell Antigravity 接力启动脚本 |
| `plugins/anticx/.mcp.example.json` | 可选的 MCP 桥接配置示例（直接指向 `bridge.mjs` 即可零依赖提供 4 个上下文与盲审工具；安装 `@rodolfonobrega/agentbridge` 后自动合并跨端调用工具） |

## 安装方式

### 方式一：使用安装脚本（推荐）

- **macOS / Linux**：
  ```sh
  zsh codex-plugin/install.sh
  ```
  （或在仓库根目录运行 `zsh install.sh` / Windows 运行 `.\Install.ps1` 一键安装桌面端与双端插件。）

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

1. 运行 **「AI 额度」（AI Quota Meter）**（见仓库根目录 [README.md](../../../README.md)），并按需登录 `codex` 与 `agy`。
2. 在「AI 额度」面板顶部开启 **「自动编排」** 开关（默认关闭；关闭时本插件所有工具自动静默，不触发跨 Agent 调用）。
3. 通过 `codex-plugin/install.sh`、`install.sh` 或 `Install.ps1` 安装时，会自动在 `~/.codex/AGENTS.md` 中幂等维护 `<!-- anticx:rules:begin --> ... <!-- anticx:rules:end -->` 协作规则块（保留原有自定义规则）；手动安装时也可将 [antigravity-plugin/anticx/rules/AGENTS.md](../../../antigravity-plugin/anticx/rules/AGENTS.md) 合并至 `~/.codex/AGENTS.md` 或仓库 `AGENTS.md`。

## 可选：启用 MCP 上下文与桥接工具

本插件默认不强依赖外部 MCP 进程（无头 `agy` / `codex exec` 与内置 `takeover.py` 可直接工作）。如需在插件内挂载 MCP：

1. 将 `.mcp.example.json` 复制为 `.mcp.json` 并填入本机 `bridge.mjs` 绝对路径，即可**零依赖**启用 `get_checkpoint`、`update_checkpoint`、`read_handoff_transcript`、`prepare_review_pack` 四个上下文与结构化盲审工具（若同目录已安装 `@rodolfonobrega/agentbridge` 则自动合并暴露 `ask_agy`、`check_quota` 等工具）。
2. 在 `.codex-plugin/plugin.json` 中添加 `"mcpServers": "./.mcp.json"`。
3. 重新安装插件并在 Codex 中开启新会话。
