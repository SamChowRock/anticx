# AntiCX（AI 额度与 Codex ↔ Antigravity 协作）

跨平台 AI 额度监控与模型配置工具 **「AI 额度」（AI Quota Meter）**，配套 **Codex ↔ Antigravity** 对称协作插件（Antigravity Plugin / Codex Plugin）与低额度双向接力工具包。

## 核心能力

- **三端额度实时监控**：在 macOS 菜单栏或 Windows 系统托盘查看 **Codex**、**Gemini**、**Antigravity** 的剩余额度百分比/次数与重置时间（每 5 分钟自动刷新，支持手动刷新）。
- **统一默认模型与推理档位**：在「AI 额度」面板直接选择三端默认模型与推理档位，协作技能与接力脚本实时读取配置，**不硬编码任何模型 ID**，也支持设为**「按协作规则」**根据实时可用额度动态选型。
- **自动编排总开关**：在「AI 额度」面板顶部提供「自动编排」开关（默认关闭），写入 `AI Quota Meter/auto-orchestration`（`on`/`off`）。仅打开时才允许触发跨 Agent 协作与低额度接力；关闭时直接无视其他 Agent，全部由当前 Agent 独立完成。
- **Codex ↔ Antigravity 双主控对称协作**：自动识别当前所在的本地编程 Agent（**Codex** 或 **Antigravity**）作为任务入口与唯一代码写入方；**Gemini** 仅作为按需调用的只读需求梳理与方案复核角色，不作为主 Agent。
- **零路径硬编码**：动态发现 `codex`、`agy`、接力脚本及系统标准用户数据目录，不依赖固定安装位置。
- **≤ 10% 低额度双向接力**：当当前主 Agent 适用额度窗口剩余 `<= 10%` 且另一端有可用额度时，自动落盘 `handoff.md` 并通过独立沙箱进程与 worktree `.lock` 互斥锁完成 **Codex ⇄ Antigravity** 写入权移交。

---

## 协作架构与联动机制

### 1. 角色分工

| 角色 | 支持作为主 Agent（代码写入） | 职责定位 |
| --- | --- | --- |
| **Codex** | 是 | 本地任务主控与代码写入；或在 Antigravity 主控时提供独立只读代码审查 / 低额度接管写入 |
| **Antigravity** | 是 | 本地任务主控、代码写入与内置浏览器交互验收；或在 Codex 主控时按条件执行浏览器验收 / 低额度接管写入 |
| **Gemini** | 否（仅只读） | 通过 `agy` / AgentBridge MCP 按需提供只读需求消歧、架构梳理与独立方案复核 |

> 同一任务、同一 worktree 在同一时间始终只保留**一个写入方**。

### 2. 「AI 额度」与 Skill 如何配合

模型优先级固定为：**单次请求显式指定 > 「AI 额度」保存的默认模型与档位 > 「按协作规则」动态选型**。

| 配置项 | 「AI 额度」写入位置 | 协作与接力读取方式 |
| --- | --- | --- |
| **自动编排总开关** | `<系统用户数据目录>/AI Quota Meter/auto-orchestration` | `SKILL.md`、`AGENTS.md`、`takeover.py` 与 `Start-Antigravity.ps1` 实时读取；仅 `on` 时触发跨 Agent 编排，关闭或未设置时直接无视其他 Agent |
| **Codex 默认模型与档位** | 通过 `codex app-server` 写入用户级 Codex 配置 | Codex 主会话、`ask_codex` / `dispatch_codex`、`codex exec` 与 `takeover.py --target codex` 自动沿用 |
| **Gemini 协作模型与档位** | `<系统用户数据目录>/AI Quota Meter/gemini-model` | `AgentBridge/bridge.mjs`（动态 `AGENTBRIDGE_MODEL_AGY`）及无头只读 `agy --mode plan` 实时读取 |
| **Antigravity 执行模型与档位** | `<系统用户数据目录>/AI Quota Meter/antigravity-model` | Codex 侧发起委托或 `takeover.py --target agy` / `Start-Antigravity.ps1` 实时读取（Antigravity 主会话直接使用当前会话模型） |

- **系统用户数据目录**（与软件安装位置无关）：
  - **macOS**：`~/Library/Application Support/AI Quota Meter/`
  - **Windows**：`%LOCALAPPDATA%\AI Quota Meter\`
- **「按协作规则」（清除菜单指定）**：当对应模型文件为空时，Skill 与接力脚本会通过 `agy models` 和 `agy usage --json` 从当前账号有剩余额度的可用独立模型（排除 `orchestrator`）中动态选择，或交由 CLI 默认模型处理。

### 3. 三种跨端调用方式

1. **只读协作（不改变写入方）**：通过 `@rodolfonobrega/agentbridge` + `AgentBridge/bridge.mjs` MCP（`ask_agy`、`ask_codex`、`check_quota` 等）或无头只读 CLI（`agy -p ... --mode plan`、`codex exec --sandbox read-only ...`）在当前回合内获取分析结论。
2. **浏览器交互验收**：Antigravity 为主 Agent 时直接使用当前会话内置浏览器能力；Codex 为主 Agent 时按模型锁定条件委托验收或运行仓库端到端测试。
3. **低额度独立进程接力（移交写入方）**：当主 Agent 任一适用窗口额度 `<= 10%` 时，先将分支、`HEAD`、未提交 diff、复现命令与待办写入 `handoff.md`，再调用 `takeover.py <handoff.md> --target agy|codex`（Windows 亦可用 `Start-Antigravity.ps1`）启动后台接管进程，期间原主 Agent 停止对该 worktree 写入。

---

## 下载与快速开始

### 一键全量安装（推荐：「AI 额度」桌面端 + Antigravity Plugin + Codex Plugin）

- **macOS / Linux**：
  ```sh
  zsh install.sh
  ```
  自动安装 `AI 额度.app` 到 `/Applications`（或 `~/Applications`）并启动，同时安装 Antigravity Plugin 与 Codex Plugin（支持 `--skip-app`、`--skip-antigravity`、`--skip-codex`、`--rebuild`、`--no-launch`）。
- **Windows (PowerShell)**：先将 [Windows x64 发行 ZIP][windows-x64-download] 保存到项目的 `quota-meter/releases/` 目录，再运行：
  ```powershell
  .\Install.ps1
  ```
  自动解压安装 `AIQuotaMeter.exe` 到 `%LOCALAPPDATA%\AIQuotaMeter` 并创建开始菜单快捷方式，同时安装 Antigravity Plugin 与 Codex Plugin（支持 `-SkipApp`、`-SkipAntigravity`、`-SkipCodex`、`-NoLaunch`）。

### 1. 单独运行「AI 额度」桌面端

- **macOS**：打开 [quota-meter/build/AI 额度.app](quota-meter/build/AI%20%E9%A2%9D%E5%BA%A6.app) → 详见 [macOS 安装与使用说明](quota-meter/macos/README.md)
- **Windows (x64)**：解压 [AIQuotaMeter-win-x64.zip][windows-x64-download] 后运行 `AIQuotaMeter.exe`。详见 [Windows 安装与使用说明](quota-meter/windows/README.md)

初次使用时按需连接数据源：
- **Codex**：本机安装并登录 Codex CLI。
- **Antigravity & Gemini 模型列表**：本机安装 Antigravity CLI 并执行 `agy login`（需 `1.5.22+` 支持 `agy usage --json`）。
- **Gemini 聊天额度**：打开已登录的 Gemini「设置 → Usage limits（用量限制）」页面（macOS 需授权辅助功能；Windows 支持 UI Automation 自动读取或复制页面文本后点「读取剪贴板」）。

### 2. 安装 AntiCX Plugin（Antigravity / Codex，推荐）或手动配置协作技能

- **Antigravity Plugin（`anticx`）**：位于 [antigravity-plugin/anticx/](antigravity-plugin/anticx/)，内置 `plugin.json`、图标、协作规则（`rules/AGENTS.md`）、`anticx` 技能、环境自检及接力脚本，详见 [Antigravity 插件说明](antigravity-plugin/anticx/README.md)。
  ```sh
  # macOS / Linux 一键安装到 ~/.gemini/config/plugins/anticx
  zsh antigravity-plugin/install.sh
  ```
- **Codex Plugin（`anticx@anticx-local`）**：位于 [codex-plugin/](codex-plugin/plugins/anticx/README.md)，包含 `.agents/plugins/marketplace.json`、`.codex-plugin/plugin.json`、`anticx` 技能、环境自检与内置接力脚本，详见 [Codex 插件说明](codex-plugin/plugins/anticx/README.md)。
  ```sh
  # macOS / Linux 一键注册本地 marketplace 并安装 anticx@anticx-local
  zsh codex-plugin/install.sh
  ```
- **独立协作文件（通用）**：位于 [agentbridge-kit/current/](agentbridge-kit/current/)：

- **[SKILL.md](agentbridge-kit/current/SKILL.md)**（`agentbridge-coordinator`）：主协调技能。可安装至全局技能目录（如 `~/.agents/skills/agentbridge-coordinator/SKILL.md`）供 Codex 与 Antigravity 共同加载。
- **[AGENTS.md](agentbridge-kit/current/AGENTS.md)**：项目级或用户级协作入口规则，声明由当前所在的 Codex 或 Antigravity 担任唯一写入方并与「AI 额度」联动。
- **[takeover.py](agentbridge-kit/current/takeover.py)**：跨平台双向接力脚本，支持 `--target agy` 与 `--target codex`、worktree `.lock` 防重入以及动态 CLI/模型解析。

```sh
# Codex -> Antigravity 接力
python3 agentbridge-kit/current/takeover.py path/to/handoff.md --target agy

# Antigravity -> Codex 接力
python3 agentbridge-kit/current/takeover.py path/to/handoff.md --target codex
```

### 3. 接入 AgentBridge MCP（可选，推荐）

- **macOS**：将 MCP 入口指向 [quota-meter/macos/AgentBridge/bridge.mjs](quota-meter/macos/AgentBridge/bridge.mjs)，每次调用时会自动读取 `AI Quota Meter/gemini-model` 最新配置。
- **Windows**：在已安装本地 Node AgentBridge MCP 的前提下运行 [quota-meter/windows/AgentBridge/Connect-Codex.ps1](quota-meter/windows/AgentBridge/Connect-Codex.ps1)，随后重启一次客户端即可实时联动托盘模型选择。

---

## 目录结构

| 路径 | 说明 |
| --- | --- |
| [quota-meter/](quota-meter/README.md) | 「AI 额度」双平台源码、构建产物、发行包与平台交接记录 |
| ↳ [quota-meter/macos/](quota-meter/macos/README.md) | macOS 菜单栏应用源码（Swift）、`build.sh` 与 `AgentBridge/bridge.mjs` |
| ↳ [quota-meter/windows/](quota-meter/windows/README.md) | Windows 托盘应用源码（.NET 10 / WinForms）、自检程序、`Publish.ps1` 与 AgentBridge 脚本 |
| ↳ [quota-meter/build/](quota-meter/build/) | 本机构建输出（含 macOS `AI 额度.app`） |
| ↳ [GitHub Releases](https://github.com/SamChowRock/anticx/releases) | [Windows x64 自包含发行包][windows-x64-download] |
| ↳ [quota-meter/docs/handoff/](quota-meter/docs/handoff/) | [macOS](quota-meter/docs/handoff/macos.md) 与 [Windows](quota-meter/docs/handoff/windows.md) 平台实现交接文档 |
| [install.sh](install.sh) / [Install.ps1](Install.ps1) | 跨平台一键安装脚本：同时安装「AI 额度」桌面端、Antigravity Plugin（`anticx`）与 Codex Plugin（`anticx`） |
| [antigravity-plugin/](antigravity-plugin/anticx/README.md) | 独立可分发的 Antigravity Plugin（`anticx`）源码（含 `plugin.json`、`rules/AGENTS.md`、`skills/anticx/`、`scripts/` 与 `install.sh`） |
| [codex-plugin/](codex-plugin/plugins/anticx/README.md) | 独立可分发的 OpenAI Codex Plugin（`anticx`）与本地 Marketplace 源码（含 `.agents/plugins/marketplace.json`、`.codex-plugin/plugin.json`、`skills/anticx/`、`scripts/` 与 `install.sh`） |
| [agentbridge-kit/](agentbridge-kit/README.md) | AgentBridge 协作配置、接力脚本与项目模板集合 |
| ↳ [agentbridge-kit/current/](agentbridge-kit/current/) | 当前现行 `SKILL.md`、`AGENTS.md` 与双向接力脚本 `takeover.py` |
| ↳ [agentbridge-kit/templates/](agentbridge-kit/templates/) | 历史项目模板与早期技能源文件 |
| ↳ [agentbridge-kit/archives/](agentbridge-kit/archives/) | 历史打包归档 ZIP |

---

## 从源码构建「AI 额度」

- **macOS**（需 macOS 13+ 与 Apple Command Line Tools）：
  ```sh
  zsh quota-meter/build.sh
  ```
- **Windows**（需 .NET 10 SDK）：
  ```powershell
  .\quota-meter\windows\Publish.ps1
  ```

[windows-x64-download]: https://github.com/SamChowRock/anticx/releases/download/v1.0.0/AIQuotaMeter-win-x64.zip
