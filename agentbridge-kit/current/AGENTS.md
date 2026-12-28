# AgentBridge 项目协作

**首轮前置检查（所有项目任务必做）**：新会话首轮收到项目相关任务（含排查、构建、打包、评审或开发，不限任务大小）时，先只读检查「AI 额度」（AI Quota Meter）的**「自动编排」开关**（macOS 为 `~/Library/Application Support/AI Quota Meter/auto-orchestration`，Windows 为 `%LOCALAPPDATA%\AI Quota Meter\auto-orchestration`）。**开关为 `off`、未设置或非 `on` 时，直接无视其他 Agent**，所有任务仅由当前 Agent 独立完成；**开关为 `on` 时，必须先读取并遵循 `agentbridge-coordinator` Skill**，检查当前主 Agent 适用额度窗口与三层路由后再执行。

自动编排开启后，默认以**当前所在的本地编程 Agent**（Codex 或 Antigravity）作为任务入口与唯一写入方（Gemini 仅作为只读需求梳理与复核角色，不作为主 Agent）；跨工具调用的模型与推理档位均以「AI 额度」中的配置为准。主 Agent 适用额度窗口剩余 15% 或更少、或运行中触发 429/限额时，应立即按授权移交写入权；用户显式要求交接或需要浏览器交互验收时也可主动移交；当「AI 额度」中的「Gemini 网页卸载」（`gemini-web-offload`）开关同时开启且 Gemini 网页独立额度充裕时，可在获得相应授权后优先将方案设计、独立盲审、复杂排障、文档撰写等只读思考任务无头卸载给 `gemini-web`。同一任务同一 worktree 始终保持单一写入方。

**派发前核对授权**。自动编排开启时，私有代码评审仍默认由当前会话完成。向其他服务提供源码、diff、盲审包、日志、截图或仓库访问前，须确认用户明确授权了接收方和材料范围。只读和脱敏不代表同意外发。可选复核缺少授权时直接跳过，审批拒绝后不得换通道重试。

**跨 Agent 调用前必须显式告知用户**。每次准备调用与当前主 Agent 不同的 Antigravity、Gemini（含 Gemini 网页）或 Codex 时，先由主 Agent 在主对话发一条醒目的消息，点名当前主 Agent 和实际执行方，说明任务、接收材料或访问范围，以及是否移交写入权。用户已点名或授权时也要告知。只读派发、追问、浏览器验收和接力均适用，包括使用 MCP、CLI 或脚本的调用。工具输出和托盘通知仅作补充。

启动后在主对话主动汇报其他 Agent 的任务编号（如有）、分工、进度、回复和异常。按协调技能用 `anticx_*` 工具或 `tasks.py` 查询、追问、取消和回放托管任务。追问也须核对授权。
