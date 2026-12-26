# AntiCX · 在主对话里跟进其他 Agent

在 **Codex 或 Antigravity** 里发起任务，直接看谁在处理、做到了哪一步、返回了什么。你可以继续追问、取消指定任务，或回放之前的协作记录。

**[下载与快速开始](#下载与快速开始)** · [协作任务指南](docs/tasks.md) · [macOS](quota-meter/macos/README.md) · [Windows](quota-meter/windows/README.md)

## 在主对话展开执行过程

> 列出这个项目里的协作任务，我想展开看它们正在做什么。

在支持 MCP Apps 的会话中，点任务下方的 **展开执行过程**，就能看见执行步骤、命令、文件变更和回复。展开后每 2 秒刷新，收起或暂停只影响显示，后台任务继续执行。

<img src="docs/screenshots/task-view.png" width="600" alt="Codex 接力任务已展开，显示修改测试文件和运行 pytest 的时间线。下方 Gemini 只读复核任务可单独展开。">

上图是离线测试宿主中的实际卡片，任务数据为模拟示例。卡片需要[接入新版 MCP 桥接](docs/tasks.md#展开实时执行过程)。[Antigravity App](https://antigravity.google/docs/mcp-apps/) 支持内嵌卡片。未提供该能力的 Codex 等会话通过命令输出或文字进度跟随。

## 在原生子会话里跟踪一个任务

> 用原生子 Agent 跟踪刚才的 Gemini 复核。只观察进度，不要重新派发。

在已开启自动编排且支持原生子 Agent 的会话中，主 Agent 可以为运行中的任务创建一个**观察员**。点击宿主显示的子会话，就能单独看这项任务的新增日志。外部任务仍由原来的 CLI 执行，关闭观察不会取消它。

观察员会额外消耗宿主模型额度，只有明确要求时才创建。查看[两端的安装方式、入口与限制](docs/tasks.md#原生子会话观察)。

## 在 Codex 里试一次

安装插件，在「AI 额度」中开启「自动编排」，登录 `agy` 并选好 Gemini 模型。然后在项目对话中输入：

> 让 Gemini 只读复核“下单超时后直接重试”这个方案。只发这句话，不分享仓库。把进度和结论告诉我。

主 Agent 会汇报任务编号和进度。收到回复后，继续说 **“追问它，怎么写回归测试？可以附上刚才的回复。”**

以下是离线演示的任务记录节选，回复由测试程序模拟。实际聊天排版由主 Agent 决定。

```text
Codex → Gemini · 只读复核 · 已完成 · #1451b784 · gemini-demo
任务  下单超时后直接重试，有什么风险？
回复  超时后直接重试可能重复下单，建议复用同一个幂等键。

Codex → Gemini · 追问 1451b784 · 已完成 · #c7090951 · gemini-demo
任务  怎么写回归测试？
回复  模拟两次并发提交，断言只生成一笔订单。
```

还可以直接说 **“展开刚才的复核”**、**“取消刚才的复核”** 或 **“回放这次追问”**。[查看命令、授权范围与记录保存方式](docs/tasks.md)

## 查看额度与后台接力

用 **「AI 额度」（AI Quota Meter）** 查看 Codex、Antigravity 和 Gemini 的剩余额度与重置时间。额度不足时，Codex 和 Antigravity 可以在获得授权后接手彼此的任务。

<p align="center">
  <img src="docs/screenshots/quota.png" width="380" alt="macOS 菜单栏 Cx 显示 72%。点开面板可见 Codex 的 5 小时额度剩余 72%，每周剩余 58%，下方可选默认模型和推理档位。">
  <img src="docs/screenshots/relay.png" width="380" alt="自动编排已开启，Codex 的 5 小时额度剩余 8%。菜单栏出现 ⇄，后台接力显示 Antigravity 正在接手任务，并提供日志入口。">
</p>

*macOS 局部截图，使用示例数据。菜单栏从左到右依次为 Codex（Cx）、Antigravity 的 Gemini 组（A）和第三方模型组（cc）、Gemini 聊天（G）。*

1. **打开面板。** 在 macOS 点击菜单栏的额度数字，在 Windows 点击任务栏右下角的三色托盘图标。
2. **查看额度，选择模型。** 图中的 `Cx 72%` 表示 Codex 的 5 小时额度还剩 72%。在额度下方选择「默认模型」和「推理档位」，无需开启「自动编排」。
3. **按需开启接力。** 「自动编排」默认关闭。装好协作插件后，可在面板顶部打开开关。看到 `⇄` 时，展开面板查看「后台接力」中的任务方向和进度，点「日志」查看详情。

## 核心能力

- **三端额度实时监控**：在 macOS 菜单栏（`Cx` / `A` / `cc` / `G`）或 Windows 系统托盘查看 **Codex**、**Antigravity**、**Gemini** 的剩余额度百分比/次数与重置时间（每 5 分钟自动刷新，支持手动刷新）。
- **统一默认模型与推理档位**：在「AI 额度」面板直接选择三端默认模型与推理档位，协作技能与接力脚本实时读取配置，**不硬编码任何模型 ID**，也支持设为**「按协作规则」**根据实时可用额度动态选型。
- **自动编排总开关**：面板顶部提供「自动编排」开关（默认关闭），写入 `AI Quota Meter/auto-orchestration`（`on`/`off`）。仅打开时才允许触发跨 Agent 协作、上下文状态读写与低额度接力；关闭时所有工具与插件自动静默，全部由当前 Agent 独立完成。
- **Codex ↔ Antigravity 双主控对称协作**：自动识别当前所在的本地编程 Agent（**Codex** 或 **Antigravity**）作为任务入口与唯一代码写入方；**Gemini** 仅作为按需调用的只读需求梳理与方案复核角色，不作为主 Agent。
- **免污染上下文共享与全链路脱敏**：协作文件统一存放在工作区 `.anticx/` 并自动写入 `git info/exclude`（既在 `workspace-write` 沙箱读写白名单内，又不污染 `git status` 和 `.gitignore`）；跨模型提取日志、测试输出与 diff 时自动脱敏 API Key、Token、私钥与连接串密码。
- **结构化独立盲审（防确认偏误）**：通过 `prepare_review_pack` 自动锚定任务初始 `base_head`，一键合成「任务目标 + `D-xxx` 已拍板决策 + 脱敏净 Unified Diff」，刻意剥离编码方对话推理过程，供对端模型按 `[P0]/[P1]/[P2]` + `file:line` 做无偏误审查。
- **≤ 10% 低额度双向接力（自动打包 + Session Delta 续跑 + 桌面通知）**：突发限额未手写 `handoff.md` 时自动采集 Git 实时态并按预算截取本地原生会话日志兜底；切回原 Agent 时优先通过 `resume` 恢复原会话并仅注入期间增量（仅在满足下方安全条件时自动回退一次）；接管进度实时显示在菜单栏/托盘（`⇄`）并在完成或异常退出时推送系统通知。

---

## 协作架构与联动机制

### 1. 角色分工

| 角色 | 支持作为主 Agent（代码写入） | 职责定位 |
| --- | --- | --- |
| **Codex** | 是 | 本地任务主控与代码写入；或在 Antigravity 主控时提供独立只读代码盲审 / 低额度接管写入 |
| **Antigravity** | 是 | 本地任务主控、代码写入与内置浏览器交互验收；或在 Codex 主控时按条件执行浏览器验收 / 低额度接管写入 |
| **Gemini** | 否（仅只读） | 通过 `agy` / AgentBridge MCP 按需提供只读需求消歧、架构梳理与独立方案复核 |

> 同一任务、同一 worktree 在同一时间始终只保留**一个写入方**（通过 worktree 级文件锁防重入）。

#### 私有代码评审与授权

普通的“帮我检查项目”由当前会话完成。打开自动编排后，技能仍需在构造跨端请求前确认用户已授权接收方、用途和数据范围。只读权限限制写入，脱敏只覆盖部分敏感格式，两者都不能代替授权。

- **可选的外部复核**缺少授权时直接跳过。明确要求外部复核但范围不清时，先确认具体文件和接收方。允许分享某个文件的差异不会同时允许读取整个仓库。
- **本地盲审包**包含已跟踪文件的差异、未跟踪文件名、路径、提交记录及检查点。工具不会摘录未跟踪文件正文。需要审查这些文件时可在当前会话单独检查。
- **宿主拒绝派发**后，继续当前会话能完成的工作，不换通道重试。开关关闭或无效时，桥接层阻止本地及上游工具调用。开启时由技能判断授权范围，宿主保留独立审批权，桥接层无法从请求文本验证用户授权。

可在仓库根目录运行 `python3 -m unittest discover -s agentbridge-kit/tests -v`。测试使用临时 Git 仓库和本地模拟服务，无需登录模型账号。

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

项目交接文件保存在当前 worktree 的 `.anticx/` 目录（自动写入 `git rev-parse --git-path info/exclude`，兼容普通仓库与 `git worktree`）：

| 文件 | 用途 |
| --- | --- |
| `.anticx/checkpoint.json` | 任务初始 `base_head`、一行当前进展 `status`、自动编号决策账本（`D-001`…）、阻塞项 `blockers` 与验证命令 |
| `.anticx/handoff.md` | 默认交接简报（支持手写；缺失时由 `takeover.py` 自动生成兜底简报，亦兼容传入自定义路径） |
| `.anticx/context-pack.md` | `takeover.py` 自动合成的仓库实时快照（Git 状态、diff 统计、最近提交、测试日志，以及短交接时的脱敏原生对话切片） |
| `.anticx/last-transcript.md` | 按工作目录匹配提取并脱敏的上一任 Codex / Antigravity 对话预算切片，供按需回溯 |
| `.anticx/review-pack.md` | 锚定 `base_head` 的脱敏独立盲审包（仅含任务目标、`D-xxx` 约束与净 diff，不含编码方推理历史） |
| `.anticx/sessions.json` | 当前 worktree 双端最近一次 `session_id` 与交接 `HEAD` 映射，支撑切回时的 Delta `resume` |
| `.anticx/history.jsonl` | 轻量 AI 改动归属账本：记录每次接力的方向、模型、执行模式、`start_head..end_head` 提交跨度与触达文件清单 |

#### 并发接力与改动统计

- **进度同步**采用跨进程文件锁。后台任务更新和桌面端清除操作共用 `active-takeovers.json.lock`。运行中的任务不会因历史条数限制被清掉，已结束的任务也不会被延迟到达的进度改回运行中。
- **文件统计**比较接力开始前与结束后的暂存状态、内容、模式及提交差异。保留未跟踪文件和完整路径清单，不计入未变的原有改动。基线不可用时显示“未知”。统计反映这段时间的净变化，不能区分同时操作的其他编辑器或用户。
- **执行超时**默认 1200 秒，续跑和回退共用总时限。可用 `python3 agentbridge-kit/current/takeover.py --target codex --timeout 1800 --follow` 调整。超时后终止该次执行的进程树，记录失败和退出码 124，不自动重跑。退出跟随只会停止显示进度。

#### 恢复失败与工作区隔离

- **自动重试**仅限明确的会话不存在、无效或上下文超限等恢复错误。脚本核对分支、提交、暂存区、已修改及未跟踪文件的内容与关键交接文件。必须两次快照都成功且相同、没有执行迹象且自动编排仍开启，才允许回退一次。额度不足、普通异常、已执行命令或无法判断时保留失败结果。Git 忽略的普通文件和外部服务的副作用无法单靠快照判定，手动重启前请核对进度记录。
- **会话归属**以结构化工作目录、工作区根目录或可验证的接力记录为准。允许同一仓库内的子目录，排除嵌套仓库、混合工作区和仅在正文中提到路径的记录。指定对话来源时只返回该来源。缺少工作区信息的日志不会被自动引用。
- **升级和迁移**时，旧版没有归属标记的对话缓存、历史记录和无法验证的会话 ID 不再自动采用。原文件不会因安装而删除。复制或移动仓库后，若检查点或会话账本仍指向旧目录，工具会停止打包。请先单独保存旧的 `.anticx/`，再在新目录建立当前项目的交接记录。

#### 上下文与接力工具对照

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
  已签名的本机构建只在源码、资源、工具链和签名配置一致时复用。升级会先验证新应用，保留旧版，替换或启动失败时恢复旧版。可用 `--rebuild` 强制重建，或用 `--skip-app`、`--skip-antigravity`、`--skip-codex`、`--no-launch` 调整安装步骤。Linux 只执行插件相关步骤。
- **Windows (PowerShell)**：将 [Windows x64 发行 ZIP][windows-x64-download] 保存到 `quota-meter/releases/` 后运行以下命令。
  ```powershell
  .\Install.ps1
  ```
  安装器先解包并检查程序，再替换现有安装。相同内容会复用，替换或启动失败时恢复旧目录。`-Rebuild` 用当前源码生成并安装新包，`-PackagePath` 可指定本地 ZIP。使用 `-NoShortcut` 可跳过开始菜单快捷方式。

桌面应用和 Antigravity 插件升级时，终端会输出备份路径。Windows ZIP 重新打包也会保留前一个发行包。Codex 插件继续由 Codex CLI 安装并报告错误。

### 1. 单独运行「AI 额度」桌面端

- **macOS 13+（Apple Silicon）**：解压 [AIQuotaMeter-macos-arm64.zip][macos-arm64-download]，将 `AI 额度.app` 拖入「应用程序」。此包使用临时签名，未经 Apple 公证，首次打开可能被系统拦截。也可从源码运行 `zsh install.sh --skip-antigravity --skip-codex`。详见 [macOS 安装与使用说明](quota-meter/macos/README.md)。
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

  # 4. Antigravity -> Codex 切回接力（自动识别原会话执行 Delta resume，仅在确认可安全重试时回退一次）
  python3 agentbridge-kit/current/takeover.py --target codex

  # 5. 按需检索上一任对话切片 / 查看 AI 改动归属历史
  python3 agentbridge-kit/current/takeover.py transcript --query "AssertionError"
  python3 agentbridge-kit/current/takeover.py history
  ```

### 3. 接入 AgentBridge MCP（可选，推荐）

- **macOS**：将 MCP 入口指向 [quota-meter/macos/AgentBridge/bridge.mjs](quota-meter/macos/AgentBridge/bridge.mjs)。
  - **零依赖独立模式**：即使未安装 `@rodolfonobrega/agentbridge`，也可直接提供 `get_checkpoint`、`update_checkpoint`、`read_handoff_transcript`、`prepare_review_pack` 四个上下文与盲审工具。仓库内桥接还可调用 Python [协作任务工具](docs/tasks.md)（支持换行 JSON-RPC 与 `Content-Length` 双帧协议）。
  - **完整桥接合并模式**：在同目录安装 `@rodolfonobrega/agentbridge` 后，自动合并暴露 `ask_agy`、`ask_codex`、`dispatch_*`、`check_quota` 等跨端调用工具，并实时读取 `AI Quota Meter/gemini-model` 最新配置。
- **Windows**：可直接挂载 [quota-meter/windows/AgentBridge/bridge.mjs](quota-meter/windows/AgentBridge/bridge.mjs) 使用独立上下文工具，或在已安装本地 Node AgentBridge MCP 的前提下运行 [quota-meter/windows/AgentBridge/Connect-Codex.ps1](quota-meter/windows/AgentBridge/Connect-Codex.ps1) 联动完整桥接与托盘模型选择。

---

## 目录结构

| 路径 | 说明 |
| --- | --- |
| [quota-meter/](quota-meter/README.md) | 「AI 额度」双平台源码、构建产物、发行包与平台交接记录 |
| ↳ [quota-meter/macos/](quota-meter/macos/README.md) | macOS 菜单栏应用源码（Swift）、`build.sh` 与 `AgentBridge/bridge.mjs` |
| ↳ [quota-meter/windows/](quota-meter/windows/README.md) | Windows 托盘应用源码（.NET 10 / WinForms）、自检程序、`Publish.ps1` 与 AgentBridge 脚本 |
| ↳ `quota-meter/build/` | 本机构建输出（含 macOS `AI 额度.app`） |
| ↳ [GitHub Releases](https://github.com/SamChowRock/anticx/releases) | [macOS Apple Silicon][macos-arm64-download] · [Windows x64 自包含发行包][windows-x64-download] |
| ↳ [quota-meter/docs/handoff/](quota-meter/docs/handoff/) | [macOS](quota-meter/docs/handoff/macos.md) 与 [Windows](quota-meter/docs/handoff/windows.md) 平台实现交接文档 |
| [install.sh](install.sh) / [Install.ps1](Install.ps1) | 跨平台一键安装脚本，安装「AI 额度」桌面端、Antigravity Plugin 与 Codex Plugin |
| [antigravity-plugin/](antigravity-plugin/anticx/README.md) | 独立可分发的 Antigravity Plugin（`anticx`）源码 |
| [codex-plugin/](codex-plugin/plugins/anticx/README.md) | 独立可分发的 OpenAI Codex Plugin（`anticx`）与本地 Marketplace 源码 |
| [agentbridge-kit/](agentbridge-kit/README.md) | AgentBridge 协作配置、接力脚本单一真源与历史模板集合 |
| ↳ [agentbridge-kit/current/](agentbridge-kit/current/) | 当前现行 `SKILL.md`、`AGENTS.md`、环境自检 `check_quota_meter.py` 与双向接力脚本 `takeover.py` |

---

## 开发与持续集成

接力和环境检查由 `agentbridge-kit/current/` 维护。桥接源码位于 `quota-meter/macos/AgentBridge/bridge.mjs`。修改后运行 `python3 scripts/sync-distributed.py` 生成独立插件和 Windows 桥接副本。安装器直接使用仓库中的发布副本。

`python3 scripts/sync-distributed.py --check` 检查副本是否一致。`python3 -m unittest discover -s agentbridge-kit/tests -v` 运行离线回归测试。GitHub Actions 在 macOS 和 Windows 运行回归、自检及构建，并在 Windows 测试安装新生成的 ZIP。测试无需登录模型账号。将 `ANTICX_TEST_BROWSER` 指向本机 Chrome 可执行文件后，回归测试还会使用临时浏览器配置，离线验证卡片展开、刷新、暂停、收起和结束状态。

## 从源码构建「AI 额度」

- **macOS**（需 macOS 13+ 与 Apple Command Line Tools）：
  ```sh
  zsh quota-meter/build.sh
  ```
- **Windows**（需 .NET 10 SDK）：
  ```powershell
  .\quota-meter\windows\Publish.ps1
  ```

[macos-arm64-download]: https://github.com/SamChowRock/anticx/releases/download/v1.1.0/AIQuotaMeter-macos-arm64.zip
[windows-x64-download]: https://github.com/SamChowRock/anticx/releases/download/v1.1.0/AIQuotaMeter-win-x64.zip
