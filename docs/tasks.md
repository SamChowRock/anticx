# 在主对话中管理协作任务

在 Git 工作区启用 AntiCX 插件，登录需要的 CLI，在「AI 额度」中打开「自动编排」，再打开加载了新版技能的会话。使用 Gemini 时，可在「AI 额度」中选定 Gemini 默认模型。只读复核和接力使用同一份本地任务列表。只有接力会出现在桌面端的「后台接力」里。

## 可以直接这样说

| 目的 | 在 Codex 或 Antigravity 中输入 |
| --- | --- |
| 发起复核 | 请 Gemini 只读复核这句话：“下单超时后直接重试”。只发这句话，不分享仓库。 |
| 看进度 | 列出当前项目的协作任务、负责人和最新进度。 |
| 看执行过程 | 展开刚才的复核，实时跟随它的执行过程。 |
| 打开子会话 | 用原生子 Agent 跟踪编号 a13b92ef 的任务，只观察，不重复派发。 |
| 停止观察 | 关闭这个观察员，让原任务继续跑。 |
| 追问 | 继续问刚才的 Gemini，怎么写回归测试？可以附上它的上一轮回复。 |
| 取消 | 取消编号 a13b92ef 的任务。确认停下后告诉我已经改了哪些文件。 |
| 回放 | 回放这次追问和前面的问答，告诉我哪些结论经过了验证。 |

主 Agent 根据任务记录在聊天中汇报。任务编号来自实际启动记录。任务处于运行中但没有新输出时，只能确认它仍在运行。主会话停止执行后不会主动推送聊天消息，可以回来后继续查询。终端的 `--follow` 和 `watch` 可单独跟随。

## 展开实时执行过程

1. 将宿主 MCP 服务指向仓库内的 [macOS 桥接](../quota-meter/macos/AgentBridge/bridge.mjs) 或 [Windows 桥接](../quota-meter/windows/AgentBridge/bridge.mjs)，重启服务并打开新会话。已单独安装桥接时，同步更新 `bridge.mjs` 以及 `ANTICX_TASKS_PY` 所在目录的 `tasks.py`、`takeover.py`、`task-view.html`。沿用四个任务工具的权限设置。
2. 对主 Agent 说“列出协作任务”或“展开任务 a13b92ef”。在支持 [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) 的宿主中，派发、追问和查询结果包含任务卡片。点击 **展开执行过程** 读取最新记录。每张卡片独立跟随，可以同时展开多个任务。
3. 卡片只读，展开后每 2 秒通过本机桥接刷新。暂停、收起、页面隐藏或任务结束时停止刷新。收起时显示上次读取的状态。服务重启、任务记录被清理或自动编排关闭后可能无法刷新，请在主对话重新查询。

卡片展示 CLI 公开的进度事件，具体内容取决于接收方。最近 100 行取自日志末尾 32 KiB 的完整行，最终回复最多显示 6000 字符。完整记录可用回放查看。卡片不会展示模型的内部推理，也不会自动接管在其他窗口独立启动的任务。

[Antigravity App](https://antigravity.google/docs/mcp-apps/) 支持对话内嵌卡片。桥接只在宿主初始化时声明 `io.modelcontextprotocol/ui` 能力后提供界面。未声明该能力的 Codex、Antigravity CLI 等会话仍可跟随文本日志。支持进度通知的宿主可在 `watch` 等待期间收到新事件。也可让主 Agent 在对话的命令工具中运行 `python3 -u /实际路径/tasks.py watch ID`，能否展开命令输出由宿主决定。

## 原生子会话观察

已有任务在后台运行时，说“在原生子会话里跟踪刚才的任务”。主 Agent 核对工作区、任务编号和授权，用宿主自己的委派工具创建一个观察员。比如 `anticx_gemini_a13b92ef` 代表观察 Gemini 任务 `#a13b92ef` 的子会话。具体显示名由宿主决定。

| 主会话 | 角色安装 | 在哪里看 |
| --- | --- | --- |
| [Codex](https://learn.chatgpt.com/docs/agent-configuration/subagents) | 仓库安装脚本将 `anticx_observer.toml` 放入 Codex 用户目录的 `agents/`，保留同名自定义文件。只通过市场安装插件时，可将[角色文件](../codex-plugin/plugins/anticx/agents/anticx_observer.toml)放入项目的 `.codex/agents/` | 桌面端打开子会话，CLI 使用 `/subagents`。仅支持通用委派时由主会话传入观察指令 |
| [Antigravity](https://antigravity.google/docs/subagents/) | 插件自带 [anticx-observer](../antigravity-plugin/anticx/agents/anticx-observer.md)，继承当前工作区 | 点击会话中的子 Agent，或从 Overview 的 Subagents 列表进入。CLI 可按 `Alt+J` |

更新插件后开启新会话。仅在明确要求、自动编排开启且允许宿主读取对应进度时委派。观察员会使用宿主模型的额度和权限。只读约束由观察指令与查询命令实现，宿主仍负责沙箱和审批。任务已结束时直接回放，宿主不提供原生委派时可看卡片或命令输出。

**执行方和观察员分开管理。** 观察员读取 AntiCX 管理的复核、追问或接力日志。外部 CLI 进程仍独立运行。观察员无法控制外部模型或查看其内部推理。要改变任务或取消执行，请在主会话向原任务发出追问或取消请求。关闭观察员只停止跟随。

**增量读取**使用 `anticx_tasks(action="observe", id=ID)` 或 `tasks.py observe ID --json`。首次立即返回最近的事件、状态和 `cursor`。后续调用传回同一任务的 `cursor`（命令行用 `--cursor`），有新事件或进入终态时返回，最长等待 15 秒。脚本可用 `--seconds 0` 立即检查。每次最多展示日志末尾 32 KiB 内的 60 行，`truncated` 表示可能有省略或日志已重置。只读公开事件，不额外读取原始问题和会话转录。日志可能包含公开回复和项目内容，按授权范围使用。

## MCP 与命令行

插件内置 `skills/anticx/scripts/tasks.py`，也可使用仓库里的 [tasks.py](../agentbridge-kit/current/tasks.py)。无需 MCP 即可通过脚本操作。命令在目标项目的 Git 工作区执行，下表省略 `python3 /实际路径/tasks.py`。Windows 也可用 `python`。

| 操作 | MCP | 脚本参数 |
| --- | --- | --- |
| 发起只读复核 | `anticx_ask` | `ask gemini - --host codex` |
| 列表 | `anticx_tasks` 的 `list` | `list --limit 20` |
| 查询 | `anticx_tasks` 的 `status` | `status ID` |
| 最近执行过程 | `anticx_tasks` 的 `live` | `live ID` |
| 观察新增事件 | `anticx_tasks` 的 `observe` | `observe ID [--cursor 上次游标]` |
| 跟随最多 15 秒 | `anticx_tasks` 的 `watch` | `watch ID --seconds 15` |
| 追问 | `anticx_followup` | `followup ID -` |
| 取消 | `anticx_cancel` | `cancel ID` |
| 回放 | `anticx_tasks` 的 `replay` | `replay ID` |

- 脚本支持 `--json`。ID 可写完整编号或至少 8 位的唯一前缀，不带 `#`。列表按当前 Git 工作区过滤，活动任务优先。回放包括本次可用的事件日志和最多 12 轮关联问答摘要。
- `ask` 和 `followup` 默认在后台执行，加 `--follow` 可持续跟随。用 `-` 从标准输入读取问题，也可直接提供带引号的问题。主端取 `codex` 或 `agy`，接收方取另一端或 `gemini`。Gemini 没有已保存的型号时需用 `--model` 指定可用的 Gemini 型号。任务默认超时 1200 秒。
- 在仓库内使用随附的 [macOS](../quota-meter/macos/AgentBridge/bridge.mjs) 或 [Windows](../quota-meter/windows/AgentBridge/bridge.mjs) 桥接时，这四个任务工具会自动注册。将桥接单独复制到别处时，给 MCP 进程设置 `ANTICX_TASKS_PY`，指向受信任的 `tasks.py` 绝对路径，保证同目录有配套的 `takeover.py`。可用 `ANTICX_PYTHON` 指定 Python 解释器。重启 MCP 服务使配置生效。
- MCP 传入项目的 `worktree` 路径。`anticx_ask` 需要 `host`、`target`、`question`，可传 `model`。`anticx_tasks` 需要 `action`，除 `list` 外还需要 `id`。取消需要 `id`，追问还需要 `question`。外部 AgentBridge 的 `ask_*`、`dispatch_*` 仍由原服务管理。

## 任务边界

**只读复核**从临时空目录启动，使用 Codex 的只读沙箱或 Antigravity 的计划模式。只提供已授权的文本，不自动打包工作区。空目录无法保证隔离所有本机资源，无法约束访问范围时留在主会话。追问针对已完成且有回复的任务，会向原接收方发送上轮任务摘要、最多 6000 字回复和新问题，创建新的只读任务，不恢复写入权限。发送前需核对授权。

**接力**仍由 `takeover.py --target agy` 或 `--target codex` 启动，支持附加 `--task "简短目标"` 作为显示标签。实际执行范围以授权和交接文件为准。移交后主 Agent 停止写入。只有收到 `cancelled` 才表示监督进程已确认取消，`cancelling` 表示仍在等待。取消保留已有改动，停止跟随不影响后台任务。关闭自动编排会阻止新操作，不会撤回已发出的请求，需要取消时先取消再关闭。

**记录**保存在本机用户的接力状态目录，默认位于系统临时目录，系统清理后可能无法回放。需要长期保留时，在首次启动前为 CLI 和 MCP 统一设置 `ANTICX_STATE_DIR` 指向仓库外的个人专用目录。问答和日志可能包含项目内容，脱敏只覆盖部分格式。不要将该目录提交或共享。
