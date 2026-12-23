# 在 Mac 上配置项目总控

## 现在即可使用 Codex

解压下载包，把 `project-orchestrator/` 文件夹放进项目根目录下的 `.agents/skills/`。在桌面 App 的 Codex 模式打开该项目，用本机执行的会话发送下面这句。找不到技能时，重新打开项目或重启 App。 [Codex Skill 查找规则](https://learn.chatgpt.com/docs/build-skills)

```text
$project-orchestrator 完成 docs/tasks/024-product-filter.md。
有额度时优先用 Gemini 梳理需求、用 Antigravity 验收页面。
Google 不可用时由 Codex 接手。在这里汇总实际结果。
```

已知当前没有 Google 额度时，可以直接加一句「本次只用 Codex」。等账号恢复额度，发送原提示词即可按需使用 Google。

## Codex 接近额度上限时

默认在适用的额度窗口剩余约 10% 时准备接力，这是本流程的预留值。Mac 桌面端可以在 **Settings → Usage** 查剩余额度和刷新时间，Codex CLI 可以用 `/status`。技能里的检查脚本使用 Codex App Server 查询主额度桶。查询失败时可以在对话里直接给出剩余额度。 [Codex 用量说明](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)、[App Server 额度接口](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt)

```sh
python3 .agents/skills/project-orchestrator/scripts/codex_quota.py
```

Codex 还可用且 Google 有额度时，让 Codex 先把进度写进任务单，再发起 Antigravity 接力。Codex 已触顶时，从交接记录里的原工作目录运行下面的命令。把目录和任务路径换成你自己的。Antigravity 是这一阶段的写入方，完成后把实际改动和验证结果写回任务单。 [Antigravity CLI 启动参数](https://antigravity.google/docs/cli/reference/)

```sh
cd "/path/to/task-worktree" && "$HOME/.local/bin/agy" --sandbox \
  -i '读取 AGENTS.md 与 docs/tasks/024-product-filter.md 的交接记录。核对当前分支和已有改动，继续完成剩余任务，并将实际验证结果写回任务单。'
```

等 Codex 额度刷新、Antigravity 完成写入后，在 Codex 里指向同一任务文件和工作目录，即可继续审查或实现。两边都触顶时，用交接记录保留进度。

## 将来接入 Google 时检查 CLI

Google 浏览器验收与 Codex 本机执行会话在同一台 Mac 上运行。使用 Google 登录后，CLI 可以用同一个账号分别做 Gemini 需求分析和 Antigravity 验收。

```sh
"$HOME/.local/bin/agy" --version
"$HOME/.local/bin/agy" login --status
```

显示未登录时运行 `"$HOME/.local/bin/agy" login`，在浏览器完成 Google 登录，再运行 `login --status`。如果你把 `agy` 装在其他位置，使用终端中 `command -v agy` 给出的路径。 [Antigravity 登录命令](https://antigravity.google/docs/install/?tab=cli)

用 `"$HOME/.local/bin/agy" usage` 看相关模型组额度。只想使用账号基础额度时，在 CLI 的 `/config` 里把 **Use AI Credits** 设为关闭。两项调用都通过 `agy`，额度取决于对应模型组。这套配置以账号基础额度为默认来源，付费 API 或积分由你另行选择。 [查询模型额度](https://antigravity.google/docs/cli/commands/usage/)、[超额积分设置](https://antigravity.google/docs/plans/#overages)

确认有额度后，用一条无项目数据的消息测试 Gemini 连接。

```sh
"$HOME/.local/bin/agy" -p '用中文回复：需求分析已连通。' \
  --mode plan --model gemini-3.8-flash-medium \
  --output-format json --print-timeout 60s
```

预期 JSON 的 `status` 为 `SUCCESS`，`response` 有答复。如果该模型对当前账号不可用，先运行 `agy models` 找到可用的 Gemini 模型，并在任务里指定或替换技能中的默认模型。 [Antigravity 无界面模式](https://antigravity.google/docs/cli/headless/)

## 验证浏览器连接

确保 Chrome 144 或更高版本已打开，且 CLI 能找到 Node.js 的 `npx`。在 Chrome 打开 `chrome://inspect/#remote-debugging`，为验收用的浏览器实例启用远程调试。Chrome 提示连接授权时，在 60 秒内点允许。 [Antigravity 浏览器配置](https://antigravity.google/docs/commands/browser/#set-up-chrome)

启动项目开发服务，把下面的地址替换为实际测试地址，再用一条检查试跑。

```sh
"$HOME/.local/bin/agy" \
  -p '/browser 打开 http://localhost:5173，返回实际看到的页面标题。若未连接浏览器，请写明阻塞。' \
  --settings '{"agentMode":""}' --sandbox --output-format json --print-timeout 90s
```

先核对实际页面标题或截图，再判断浏览器是否测通。如果 stderr 表示访问地址需要批准，可在 Antigravity 的 CLI 权限中只允许这个测试端口，例如使用 `execute_url(localhost:5173)`。若无界面运行无法完成浏览器连接，先用交互式 `agy` 的 `/browser` 排查授权。在 Codex 中将受阻的独立验收标为待验证，并继续运行项目已有的浏览器测试。 [Antigravity 无界面权限](https://antigravity.google/docs/cli/headless/#permissions-in-headless-mode)、[URL 权限规则](https://antigravity.google/docs/permissions/?tab=cli)

如果终端找得到 `npx` 而 Codex 的进程找不到，用 `command -v npx` 确认安装目录，再把该目录加到验收命令的 PATH。若 Codex 提示网络或本机权限，按当前项目的权限提示处理对应的调用。登录完成、浏览器可连接、所需权限可用后，再测试从 Codex 发起的整条链路。 [Codex 本地执行权限](https://learn.chatgpt.com/docs/sandboxing)

## 社区方案

- **AgentBridge** 可以在 Codex 外发起任务，读两边额度并按阈值选择执行方。其文档指出，编辑工具已执行的任务会返回部分执行结果，留给交接流程处理。对于已经开始写入的任务，继续用任务记录和 Git 状态交接。 [AgentBridge 的额度路由](https://github.com/rodolfonobrega/agentbridge#fallback-and-quota-routing)
- **antigravity-codex** 提供手动接管。按项目文档，在 Antigravity 中选择 Codex 本地历史，再切到 Context Only · Antigravity Only。这个模式依赖 Antigravity 的可用额度。 [antigravity-codex 用法](https://github.com/agy-codex/antigravity-codex/blob/main/docs/README.en.md#4-how-to-use)
- **CodexBar** 可在 Mac 菜单栏查看额度和刷新时间。它的 Antigravity 数据可以来自已登录的官方 CLI。 [CodexBar 发布说明](https://github.com/steipete/CodexBar/releases/tag/v0.87.0)
