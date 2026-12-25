# AgentBridge 工具包

与 **「AI 额度」（AI Quota Meter）** 配套的 **Codex ↔ Antigravity** 对称协作规则、主协调技能与双向接力脚本单一真源。修改源脚本后，在仓库根目录运行 `python3 scripts/sync-distributed.py` 更新双端插件副本，由 CI 检查一致性。

| 目录 / 文件 | 内容 |
| --- | --- |
| [current/](current/) | 当前现行协作配置（支持 Codex 或 Antigravity 作为当前主 Agent，Gemini 仅只读协作，模型与档位实时读取「AI 额度」配置） |
| ↳ [current/SKILL.md](current/SKILL.md) | `agentbridge-coordinator` 协调技能定义（含前置总开关、`.anticx/` 免污染上下文、结构化盲审与 Session Delta 接力规范） |
| ↳ [current/AGENTS.md](current/AGENTS.md) | 项目/全局协作规则入口说明 |
| ↳ [current/check_quota_meter.py](current/check_quota_meter.py) | 只读环境自检脚本（检查「AI 额度」桌面端安装状态、`auto-orchestration` 开关、保存的模型与 `codex` / `agy` CLI 路径） |
| ↳ [current/tasks.py](current/tasks.py) | [主会话任务管理](../docs/tasks.md)，支持只读复核、接力进度、追问、取消和回放 |
| ↳ [current/takeover.py](current/takeover.py) | 低额度（`<= 10%`）双向接力与上下文管理脚本：支持 `--target agy\|codex`、`.anticx/` 自动脱敏打包、本地会话日志兜底、`checkpoint` / `transcript` / `review-pack` / `history` / `pack` 子命令、Session Delta `resume` 自动回退及 `active-takeovers.json` 桌面端进度联动 |
| [templates/](templates/) | 早期 [AI 项目模板](templates/ai-project-template/) 和 [Codex 项目协调技能](templates/codex-project-orchestrator/) 源文件 |
| [archives/](archives/) | 历史打包归档 [ai-project-template.zip](archives/ai-project-template.zip) 和 [codex-project-orchestrator.zip](archives/codex-project-orchestrator.zip) |
