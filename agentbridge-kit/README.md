# AgentBridge 工具包

与 **「AI 额度」（AI Quota Meter）** 配套的 **Codex ↔ Antigravity** 对称协作规则、协调技能与双向接力脚本。

| 目录 / 文件 | 内容 |
| --- | --- |
| [current/](current/) | 当前采用的协作配置（支持 Codex 或 Antigravity 作为当前主 Agent，Gemini 仅只读协作，模型与档位实时读取「AI 额度」配置） |
| ↳ [current/SKILL.md](current/SKILL.md) | `agentbridge-coordinator` 协调技能定义（与全局 `~/.agents/skills/agentbridge-coordinator/SKILL.md` 同步） |
| ↳ [current/AGENTS.md](current/AGENTS.md) | 项目/全局协作规则入口说明 |
| ↳ [current/takeover.py](current/takeover.py) | 低额度（`<= 10%`）双向独立进程接力脚本（支持 `--target agy` 与 `--target codex`、动态定位 CLI 与 worktree 互斥锁） |
| [templates/](templates/) | 早期 [AI 项目模板](templates/ai-project-template/) 和 [Codex 项目协调技能](templates/codex-project-orchestrator/) 源文件 |
| [archives/](archives/) | 历史打包归档 [ai-project-template.zip](archives/ai-project-template.zip) 和 [codex-project-orchestrator.zip](archives/codex-project-orchestrator.zip) |
