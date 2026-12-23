---
name: project-orchestrator
description: 在 Codex 内协调一个项目开发任务，按需用 Gemini 整理需求，用 Antigravity 验收本地网页，再汇总结果。用于用户要求 Codex 总控、跨工具协作或明确调用本技能时。
---

# 项目总控

以仓库的 `AGENTS.md`、项目背景和当前任务记录为准。Codex 负责读需求、写代码、运行项目测试和汇总。Gemini 提供需求分析，Antigravity 提供独立验收。两次调用都由 Codex 发起，避免将同一任务交给两个写入方。

## 可用性与额度

- 大任务开始前或开始下一轮较重工作前，可运行 `python3 <本技能目录>/scripts/codex_quota.py`。它通过 Codex App Server 读主额度桶的 5 小时和周窗口。用户指明快触顶、客户端发出警告，或检查返回 `low` / `exhausted`，进入下方的接力流程。默认预留 10%，用户可指定其他阈值。查询返回 `unknown` 时，以客户端显示或用户提供的额度为准，并先保存当前进度；额度查询失败本身不代表额度耗尽。
- 默认按需优先 Google。适合 Gemini 或 Antigravity 的阶段，优先使用该工具；如果用户指定本次只用 Codex，或当前已知 Google 零额度，直接执行本地流程。
- 需要 Google 时，先用 `agy login --status` 确认登录，再用 `agy usage --json` 查看相关模型组的剩余额度。若某一组用尽，只跳过依赖该组的调用；若 CLI 未登录或账号整体额度用尽，本轮其余 Google 调用也跳过。额度刷新后，下个任务会重新检查。
- 额度状态无法确定时，可按当前调用权限试一次实际需要的调用。遇到 quota exhausted、`RESOURCE_EXHAUSTED`、明确的限流或需要付费的提示，记下原因和已知的刷新时间，继续可执行的本地工作，避免循环重试。默认沿用账号的基础额度。付费 API 或超额积分由用户另行授权。

## Codex 额度临界时接力

1. 在任务文件或同一工作目录的交接文件保存当前状态。记录实际路径、分支、`git rev-parse HEAD`、`git status --short`、已有改动、剩余任务、实际测试结果和验收条件。保留工作区改动。提交按本次任务的授权和项目流程处理。
2. 若 Google 的执行模型有额度、且本次允许 Google 协作，把剩余实现和验证交给 Antigravity。Codex 停止写入该工作目录。把交接文件路径、允许编辑的范围和验收要求传给 Antigravity，在同一任务 worktree 接力。Antigravity 作为写入方时，由它执行项目测试；后续独立验收留到另一方可用时。
3. Codex 还能发起调用时，可在任务工作目录运行 `agy -p "$takeover_prompt" --mode auto --sandbox --output-format json --print-timeout 600s`，使用现有权限。请 Antigravity 将实际进度和验证结果及时写回任务文件，并保存返回的会话 ID。如果进程中断或无界面运行的编辑权限受阻，先读取交接文件和 Git 状态确认已落地改动，再按 [Mac 配置里的接力命令](references/macos.md#codex-接近额度上限时)继续。等 Antigravity 结束写入后再切回 Codex 核对状态。
4. 两边都没有额度时，保留交接记录，等待可用额度再接手。沿用本次的费用边界。

## 路由任务

- 需求明确的小改动直接实现。验收口径、产品范围或关键约束含糊时，让 Gemini 先生成任务草稿。如果用户明确要求 Gemini，直接执行分析步骤。按用户确认的范围采纳结果。
- 实现并运行已有的检查。涉及页面可见行为或用户明确要求 Antigravity 时，启动任务版本的预览，再运行浏览器验收。后端改动按项目已有测试验证。
- 用户只要求分析或只要求验收时，执行相应阶段。Gemini 不可用时由 Codex 梳理任务和待确认问题。Antigravity 不可用时由 Codex 运行项目已有的端到端测试或可用的浏览器工具。需要独立验收的项目保留为待补。用任务编号关联输入、版本和结果。

## 调用 Gemini

1. 找到 `agy`，如果 Codex 的 PATH 找不到，检查 `$HOME/.local/bin/agy`。设置和故障排查见 [Mac 配置](references/macos.md)。
2. 从需求和项目文档提取必要摘要，附上任务编号，要求输出目标、范围、验收条件和待确认项。把摘要作为单一参数传入，使用空临时目录作为命令工作目录，避免把仓库根目录作为需求分析的上下文。初始模型可用 `gemini-3.8-flash-medium`，若账号的可用列表不同，用 `agy models` 找到匹配的 Gemini 模型。
3. 执行 `agy -p "$prompt" --mode plan --disable-slash-commands --model "$gemini_model" --output-format json --print-timeout 120s`。用 JSON 的 `response` 读取草稿并核对项目约束。通过 Antigravity CLI 选用 Gemini 模型，以 Google 登录为起点，不依赖 Gemini 聊天客户端里的会话。

## 调用 Antigravity

1. 根据项目文档启动本任务的开发服务，确认提供的本地地址可访问。记录实际的 commit，以及预览是否包含该任务的未提交改动。
2. 把本地测试地址、需要逐项验收的条件和必要的测试数据写成一个以 `/browser ` 开头的提示词。用空临时目录运行 `agy -p "$browser_prompt" --settings '{"agentMode":""}' --sandbox --output-format json --print-timeout 180s`。本次启动使用 Default 模式，让 `/browser` 直接进入浏览器任务。验收范围为指定测试页面，需要返回实际操作、观察结果和可获取的证据。通过浏览器验证页面，修复仍由 Codex 执行。
3. 读取命令退出码、JSON 的 `status` 和 `response`，以及 stderr 中的权限或浏览器诊断。CLI 完成只代表返回了答复。只有实际执行且返回可核对观察结果的项目，才标为 Antigravity 已验收。
4. Chrome 授权、账号登录或工具权限卡住时，说明具体阻塞。能用项目现有浏览器测试或 Codex 浏览器完成的检查继续做，结果注明由谁执行。发现确切问题后，可在任务范围内由 Codex 修复，并用修复后的版本复验。

## 回报

在 Codex 对话内汇总需求决策、改动、命令与测试结果、实际验收版本和未验证项。有工具被跳过时，简述原因及实际执行方。适用时，把同一份交接信息写到已有任务文件。用户要求更新 PR 或 Issue 时，按指定入口更新。
