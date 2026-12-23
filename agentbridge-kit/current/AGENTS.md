# AgentBridge 项目协作

**前置条件**：仅当「AI 额度」（AI Quota Meter）中的**「自动编排」开关已打开**（用户数据目录下 `AI Quota Meter/auto-orchestration` 为 `on`）时，才按 `agentbridge-coordinator` Skill 触发自动编排、跨 Agent 协作与低额度接力；**开关关闭或未设置时，直接无视其他 Agent**，所有任务仅由当前 Agent 独立完成。

自动编排开启后，涉及较长开发、跨工具需求分析或浏览器验收的任务，默认以**当前所在的本地编程 Agent**（Codex 或 Antigravity）作为任务入口与唯一写入方（Gemini 仅作为只读需求梳理与复核角色，不作为主 Agent）；跨工具调用的模型与推理档位均以「AI 额度」中的配置为准。当主 Agent 适用额度窗口剩余 10% 或更少、且另一端（Codex ↔ Antigravity）有可用额度时，在下一段重活开始前保存交接记录并移交写入权。同一任务同一 worktree 始终保持单一写入方。
