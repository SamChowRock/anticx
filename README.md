# AntiCX（AI 额度与 Codex ↔ Antigravity 协作）

跨平台 AI 额度监控与模型配置工具 **「AI 额度」（AI Quota Meter）**，配套 **Codex ↔ Antigravity** 对称协作插件（Antigravity Plugin / Codex Plugin）、免污染上下文共享层与低额度双向接力工具包。

## 核心能力

- **三端额度实时监控**：在 macOS 菜单栏（`Cx` / `A` / `cc` / `G`）或 Windows 系统托盘查看 **Codex**、**Antigravity**、**Gemini** 的剩余额度百分比/次数与重置时间（每 5 分钟自动刷新，支持手动刷新）。
- **统一默认模型与推理档位**：在「AI 额度」面板直接选择三端默认模型与推理档位，协作技能与接力脚本实时读取配置，**不硬编码任何模型 ID**，也支持设为**「按协作规则」**根据实时可用额度动态选型。
- **自动编排总开关**：面板顶部提供「自动编排」开关（默认关闭），写入 `AI Quota Meter/auto-orchestration`（`on`/`off`）。仅打开时才允许触发跨 Agent 协作、上下文状态读写与低额度接力；关闭时所有工具与插件自动静默，全部由当前 Agent 独立完成。
- **Codex ↔ Antigravity 双主控对称协作**：自动识别当前所在的本地编程 Agent（**Codex** 或 **Antigravity**）作为任务入口与唯一代码写入方；**Gemini** 仅作为按需调用的只读需求梳理与方案复核角色，不作为主 Agent。
- **免污染上下文共享与全链路脱敏**：协作文件统一存放在工作区 `.anticx/` 并自动写入 `git info/exclude`（既在 `workspace-write` 沙箱读写白名单内，又不污染 `git status` 和 `.gitignore`）；跨模型提取日志、测试输出与 diff 时自动脱敏 API Key、Token、私钥与连接串密码。
- **结构化独立盲审（防确认偏误）**：通过 `prepare_review_pack` 自动锚定任务初始 `base_head`，一键合成「任务目标 + `D-xxx` 已拍板决策 + 脱敏净 Unified Diff」，刻意剥离编码方对话推理过程，供对端模型按 `[P0]/[P1]/[P2]` + `file:line` 做无偏误审查。
- **≤ 10% 低额度双向接力（自动打包 + Session Delta 续跑 + 桌面通知）**：突发限额未手写 `handoff.md` 时自动采集 Git 实时态并按预算截取本地原生会话日志兜底；切回原 Agent 时优先通过 `resume` 恢复原会话并仅注入期间增量（上下文超限自动回退新会话）；接管进度实时显示在菜单栏/托盘（`⇄`）并在完成或异常退出时推送系统通知。

---

## 协作架构与联动机制

### 1. 角色分工

| 角色 | 支持作为主 Agent（代码写入） | 职责定位 |
| --- | --- | --- |
| **Codex** | 是 | 本地任务主控与代码写入；或在 Antigravity 主控时提供独立只读代码盲审 / 低额度接管写入 |
| **Antigravity** | 是 | 本地任务主控、代码写入与内置浏览器交互验收；或在 Codex 主控时按条件执行浏览器验收 / 低额度接管写入 |
| **Gemini** | 否（仅只读） | 通过 `agy` / AgentBridge MCP 按需提供只读需求消歧、架构梳理与独立方案复核 |

> 同一任务、同一 worktree 在同一时间始终只保留**一个写入方**（通过 worktree 级文件锁防重入）。

### 2. 「AI 额度」与 Skill / 脚本联动配置

模型优先级固定为：**单次请求显式指定 > 「AI 额度」保存的默认模型与档位 > 「按协作规则」动态选型**。

| 配置 / 状态文件 | 所在位置（系统用户数据目录） | 联动作用 |
| --- | --- | --- |
| `auto-orchestration` | `AI Quota Meter/auto-orchestration` | 自动编排总开关（`on`/`off`）。`SKILL.md`、`takeover.py`、`Start-Antigravity.ps1` 与 `bridge.mjs` 实时校验；关闭时拒绝一切跨端操作 |
| Codex 默认模型与档位 | 用户级 Codex 配置（经 `codex app-server` 写入） | Codex 主会话、`ask_codex` / `dispatch_codex`、`codex exec` 与 `takeover.py --target codex` 自动沿用 |
| `gemini-model` | `AI Quota Meter/gemini-model` | `AgentBridge/bridge.mjs`（动态 `AGENTBRIDGE_MODEL_AGY`）及无头只读 `agy --mode plan` 实时读取 |
| `antigravity-model` | `AI Quota Meter/antigravity-model` | Codex 侧委托或 `takeover.py --target agy` / `Start-Antigravity.ps1` 实时读取（macOS 同步写入 Antigravity 新会话默认配置） |
| `active-takeovers.json` | `AI Quota Meter/active-takeovers.json` | `takeover.py` 后台守护进程实时写入运行/回退/完成/失败状态，「AI 额度」菜单栏/托盘每 3 秒轮询展示并触发完成通知 |

- **系统用户数据目录**（与软件安装位置无关）：
  - **macOS**：`~/Library/Application Support/AI Quota Meter/`
  - **Windows**：`%LOCALAPPDATA%\AI Quota Meter\`

### 3. 上下文共享、盲审与接力机制（`.anticx/`）

所有任务级协作产物均保存在当前 worktree 的 `.anticx/` 目录（自动写入 `git rev-parse --git-path info/exclude`，兼容普通仓库与 `git worktree`）：

| 文件 | 用途 |
| --- | --- |
| `.anticx/checkpoint.json` | 任务初始 `base_head`、一行当前进展 `status`、自动编号决策账本（`D-001`…）、阻塞项 `blockers` 与验证命令 |
| `.anticx/handoff.md` | 默认交接简报（支持手写；缺失时由 `takeover.py` 自动生成兜底简报，亦兼容传入自定义路径） |
| `.anticx/context-pack.md` | `takeover.py` 自动合成的仓库实时快照（Git 状态、diff 统计、最近提交、测试日志，以及短交接时的脱敏原生对话切片） |
| `.anticx/last-transcript.md` | 按工作目录匹配提取并脱敏的上一任 Codex / Antigravity 对话预算切片，供按需回溯 |
| `.anticx/review-pack.md` | 锚定 `base_head` 的脱敏独立盲审包（仅含任务目标、`D-xxx` 约束与净 diff，不含编码方推理历史） |
| `.anticx/sessions.json` | 当前 worktree 双端最近一次 `session_id` 与交接 `HEAD` 映射，支撑切回时的 Delta `resume` |
| `.anticx/history.jsonl` | 轻量 AI 改动归属账本：记录每次接力的方向、模型、执行模式、`start_head..end_head` 提交跨度与触达文件清单 |

#### MCP 工具与 CLI 子命令对照（无 MCP 时 CLI 可独立完成全部操作）

| MCP 工具（`bridge.mjs`） | 等价 CLI 命令（`takeover.py`） | 说明 |
| --- | --- | --- |
| `get_checkpoint` | `python3 takeover.py checkpoint get` | 读取当前进展、`D-xxx` 决策、`HEAD` 偏移及最近 5 条 AI 改动归属记录 |
| `update_checkpoint` | `python3 takeover.py checkpoint update ...` | 原子更新进展、新增或按 ID 修改决策（如 `D-001: ...`）、阻塞项、验证命令或 `base_ref` |
| `read_handoff_transcript` | `python3 takeover.py transcript [--query ...]` | 按字符预算与关键词按需拉取上一任 Agent 的脱敏对话切片 |
| `prepare_review_pack` | `python3 takeover.py review-pack [--goal ...]` | 生成锚定 `base_head` 的结构化盲审包（`[P0]/[P1]/[P2]` + `file:line` 契约） |
| — | `python3 takeover.py history [--json]` | 查看当前 worktree 跨模型接力与文件改动归属时间线 |
| — | `python3 takeover.py pack [--target agy\|codex]` | 仅打包 `.anticx/context-pack.md` 与兜底 `handoff.md`（适合宿主沙箱禁止后台脱离进程时） |

---

## 下载与快速开始

### 一键全量安装（推荐：「AI 额度」桌面端 + Antigravity Plugin + Codex Plugin）

- **macOS / Linux**：
  ```sh
  zsh install.sh
  ```
  自动同步最新脚本至双端插件目录，停止旧版进程后安装 `AI 额度.app` 到 `/Applications`（或 `~/Applications`）并启动，同时安装 Antigravity Plugin 与 Codex Plugin（若存在 `~/.agents/skills/agentbridge-coordinator` 也会一并同步；支持 `--skip-app`、`--skip-antigravity`、`--skip-codex`、`--rebuild`、`--no-launch`）。
- **Windows (PowerShell)**：先将 [Windows x64 发行 ZIP][windows-x64-download] 保存到项目的 `quota-meter/releases/` 目录（或运行 `.\quota-meter\windows\Publish.ps1` 本地构建），再运行：
  ```powershell
  .\Install.ps1
  ```
  自动同步插件脚本、关闭旧版进程、解压安装 `AIQuotaMeter.exe` 到 `%LOCALAPPDATA%\AIQuotaMeter` 并创建开始菜单快捷方式，同时安装双端插件（支持 `-SkipApp`、`-SkipAntigravity`、`-SkipCodex`、`-NoLaunch`）。

### 1. 单独运行「AI 额度」桌面端

- **macOS**：打开 [quota-meter/build/AI 额度.app](quota-meter/build/AI%20%E9%A2%9D%E5%BA%A6.app) → 详见 [macOS 安装与使用说明](quota-meter/macos/README.md)
- **Windows (x64)**：解压 [AIQuotaMeter-win-x64.zip][windows-x64-download] 后运行 `AIQuotaMeter.exe` → 详见 [Windows 安装与使用说明](quota-meter/windows/README.md)

初次使用时按需连接数据源：
- **Codex**：本机安装并登录 Codex CLI。
- **Antigravity & Gemini 模型列表**：本机安装 Antigravity CLI 并执行 `agy login`（需 `1.5.22+` 支持 `agy usage --json`）。
- **Gemini 聊天额度**：打开已登录的 Gemini「设置 → Usage limits（用量限制）」页面（macOS 需授权辅助功能；Windows 支持 UI Automation 自动读取或复制页面文本后点「读取剪贴板」）。

### 2. 安装 AntiCX Plugin 或手动使用接力脚本

- **Antigravity Plugin（`anticx`）**：位于 [antigravity-plugin/anticx/](antigravity-plugin/anticx/)，详见 [Antigravity 插件说明](antigravity-plugin/anticx/README.md)。
  ```sh
  zsh antigravity-plugin/install.sh
  ```
- **Codex Plugin（`anticx@anticx-local`）**：位于 [codex-plugin/](codex-plugin/plugins/anticx/README.md)，详见 [Codex 插件说明](codex-plugin/plugins/anticx/README.md)。
  ```sh
  zsh codex-plugin/install.sh
  ```
- **常用 CLI 操作示例**（脚本位于 [agentbridge-kit/current/takeover.py](agentbridge-kit/current/takeover.py) 或各插件 `skills/anticx/scripts/takeover.py`）：
  ```sh
  # 1. 记录当前进展与编号决策（自动排除 .anticx/，不污染 git status）
  python3 agentbridge-kit/current/takeover.py checkpoint update \
    --status "完成接口层改造，待补边界测试" \
    --decision "所有协作快照存入 .anticx/" \
    --verify-cmd "pytest -q" \
    --by agy

  # 2. 生成锚定初始 base_head 的脱敏独立盲审包
  python3 agentbridge-kit/current/takeover.py review-pack --goal "检查并发锁与回退分支"

  # 3. Codex -> Antigravity 低额度接力（未传 handoff.md 时自动合成兜底交接包）
  python3 agentbridge-kit/current/takeover.py --target agy

  # 4. Antigravity -> Codex 切回接力（自动识别原会话执行 Delta resume，超限自动回退新会话）
  python3 agentbridge-kit/current/takeover.py --target codex

  # 5. 按需检索上一任对话切片 / 查看 AI 改动归属历史
  python3 agentbridge-kit/current/takeover.py transcript --query "AssertionError"
  python3 agentbridge-kit/current/takeover.py history
  ```

### 3. 接入 AgentBridge MCP（可选，推荐）

- **macOS**：将 MCP 入口指向 [quota-meter/macos/AgentBridge/bridge.mjs](quota-meter/macos/AgentBridge/bridge.mjs)。
  - **零依赖独立模式**：即使未安装 `@rodolfonobrega/agentbridge`，也可直接提供 `get_checkpoint`、`update_checkpoint`、`read_handoff_transcript`、`prepare_review_pack` 四个上下文与盲审工具（支持换行 JSON-RPC 与 `Content-Length` 双帧协议）。
  - **完整桥接合并模式**：在同目录安装 `@rodolfonobrega/agentbridge` 后，自动合并暴露 `ask_agy`、`ask_codex`、`dispatch_*`、`check_quota` 等跨端调用工具，并实时读取 `AI Quota Meter/gemini-model` 最新配置。
- **Windows**：可直接挂载 [quota-meter/windows/AgentBridge/bridge.mjs](quota-meter/windows/AgentBridge/bridge.mjs) 使用独立上下文工具，或在已安装本地 Node AgentBridge MCP 的前提下运行 [quota-meter/windows/AgentBridge/Connect-Codex.ps1](quota-meter/windows/AgentBridge/Connect-Codex.ps1) 联动完整桥接与托盘模型选择。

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
| [install.sh](install.sh) / [Install.ps1](Install.ps1) | 跨平台一键安装脚本：自动同步核心脚本并安装「AI 额度」桌面端、Antigravity Plugin 与 Codex Plugin |
| [antigravity-plugin/](antigravity-plugin/anticx/README.md) | 独立可分发的 Antigravity Plugin（`anticx`）源码 |
| [codex-plugin/](codex-plugin/plugins/anticx/README.md) | 独立可分发的 OpenAI Codex Plugin（`anticx`）与本地 Marketplace 源码 |
| [agentbridge-kit/](agentbridge-kit/README.md) | AgentBridge 协作配置、接力脚本单一真源与历史模板集合 |
| ↳ [agentbridge-kit/current/](agentbridge-kit/current/) | 当前现行 `SKILL.md`、`AGENTS.md`、环境自检 `check_quota_meter.py` 与双向接力脚本 `takeover.py` |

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
