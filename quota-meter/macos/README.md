# AI 额度 macOS 版

macOS 菜单栏工具。菜单栏按 `Cx`、`A`、`G` 显示三组独立额度，分别对应 Codex、Antigravity（Gemini 模型组）和 Gemini（Antigravity 的 Claude/第三方模型组可在下拉面板中查看）。同时存在 5 小时与每周限额时按 `5h 48% w 84%` 显示。如果只有每周限额，则直接显示周额度百分比（如 `98%`）。点开面板可切换「自动编排」总开关、查看后台接力实时进度、查看各窗口余额与重置时间，并统一选择默认模型与推理档位。额度每 5 分钟自动检查一次，也可以点刷新或按 ⌘R。

## 打开与数据源

在 Apple Silicon Mac（macOS 13 或更高版本）上，下载 [macOS arm64 发行包](https://github.com/SamChowRock/anticx/releases/download/v1.1.0/AIQuotaMeter-macos-arm64.zip)，解压后将 `AI 额度.app` 拖入「应用程序」并打开。此包使用临时签名，未经 Apple 公证，首次打开可能被系统拦截。Intel Mac 或希望自行构建的用户可在仓库根目录运行 `zsh install.sh --skip-antigravity --skip-codex`，需要 Apple Command Line Tools。

应用启动后常驻菜单栏。首次使用时按需连接数据源。

- **Codex**：使用本机已登录的 Codex CLI。主额度桶有 5 小时和每周两个窗口时会同时显示。
- **Antigravity**：在终端运行 `agy login` 后点刷新，工具从 `agy usage --json` 读取该 CLI 账号的模型组额度（需 Antigravity CLI `1.5.22+`）。
- **Gemini**：点「打开辅助功能设置」，在「系统设置 → 隐私与安全性 → 辅助功能」中允许「AI 额度」，然后点「打开 Gemini 用量限额」。用量窗口打开时，工具每 5 分钟尝试刷新，并核对 Gemini 页面显示的更新时间。页面更新距今达 10 分钟、更新时间无法识别或页面无法读取时，菜单栏显示 `G —`，仍有效的历史读数在面板中标为「缓存」。读数到达页面给出的重置时间后失效，保存时长最多为各自窗口的 5 小时或 7 天。
- **Gemini 后台刷新**：在面板顶部的「Gemini 网页 → 设置」中打开「后台刷新 G」后，G 每 5 分钟通过专用 Chrome 登录状态读取 Gemini 官方用量页。需要 Chrome 或 Chromium 和 Node.js 22 或更高版本。首次使用时点「登录」，登录要监测的账号并关闭专用登录窗口。面板显示「网页更新于」，Gemini 桌面端的用量窗口可以关闭。后台刷新只读取用量页，可独立于「自动编排」和「Gemini 网页卸载」使用。

「—」表示当前没有可显示的百分比。Antigravity 只提供剩余次数的窗口会在详情里显示次数。

## 自动编排开关与后台接力监控

- **自动编排开关**：位于下拉面板顶部，状态写入 `~/Library/Application Support/AI Quota Meter/auto-orchestration`（`on`/`off`，默认关闭）。仅开启时才允许 AntiCX 技能、`takeover.py` 与 `bridge.mjs` 执行跨 Agent 协作与接力。
- **后台接力实时状态与通知**：当 `takeover.py` 启动后台接管进程时，会实时更新 `~/Library/Application Support/AI Quota Meter/active-takeovers.json`：
  - 有活跃接力运行或回退续跑时，菜单栏最左侧会自动显示 `⇄ ·` 指示符（鼠标悬停可查看详情）；
  - 下拉面板自动展开 **「后台接力」** 分区，展示仓库与分支、交接方向（`Codex → Antigravity` / `Antigravity → Codex`）、当前状态（`运行中…` / `增量续跑中…` / `回退新会话…` / `已完成` / `已取消` / `失败` / `已中断`）及「清除已完成」按钮；
  - 后台接力完成或异常退出时，自动推送一次 macOS 原生系统通知。

## 选择默认模型与 AgentBridge MCP

- **Codex → 默认模型**：列出 App Server 返回的可用型号，「推理档位」随型号更新，保存到用户级 Codex 配置供新会话与接力使用。
- **Gemini → 默认模型 / 推理档位**：保存在 `~/Library/Application Support/AI Quota Meter/gemini-model`。`AgentBridge/bridge.mjs` 每次调用实时读取该配置；同时 `bridge.mjs` 内置 `get_checkpoint`、`update_checkpoint`、`read_handoff_transcript`、`prepare_review_pack` 四个免污染上下文与结构化盲审 MCP 工具（未安装 `@rodolfonobrega/agentbridge` 时亦可零依赖独立运行）。
- **Antigravity → 默认模型 / 推理档位**：统一管理 Antigravity 内所有可用模型（含 Gemini 与 Claude 模型），同时写入 `~/Library/Application Support/AI Quota Meter/antigravity-model`、`~/.gemini/antigravity-cli/settings.json` 与 `~/.gemini/antigravity/antigravity_state.pbtxt`，供 Antigravity 新会话与协作接管直接使用。
- 单次任务显式指定的模型优先，「按协作规则」可清除菜单选择。

## 构建与命令行诊断

需要 macOS 13 或以上及 Apple Command Line Tools。在本目录运行：

```sh
zsh build.sh
open '../build/AI 额度.app'
```

可用应用的命令行诊断查看额度、自动编排开关、活跃后台接力与模型列表：

```sh
'../build/AI 额度.app/Contents/MacOS/QuotaMeter' --check
'../build/AI 额度.app/Contents/MacOS/QuotaMeter' --models
```

本机构建会在 `~/Library/Application Support/AI Quota Meter/signing` 中保存并复用此应用专用的签名身份，以便连续重建时保留同一签名要求。无法使用本地签名身份时，构建会报错并保留上一版。安装程序会核对新版本是否符合已安装版本的签名要求。可以用 `QUOTA_METER_SIGN_IDENTITY` 显式指定其他身份，或用 `-` 生成临时签名。迁移签名身份后，请在辅助功能设置中移除旧条目，重新添加并允许已安装的「AI 额度」。

运行 Gemini 解析、缓存与排序自检：

```sh
swiftc -parse-as-library Sources/{Command,GeminiQuota,GeminiQuotaCache,ModelSources,QuotaSources}.swift \
    Checks/GeminiQuotaChecks.swift -o /tmp/anticx-gemini-checks
/tmp/anticx-gemini-checks
```

## 数据来源

- [Codex App Server](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt)
- [本地 Codex 默认模型](https://learn.chatgpt.com/docs/models#configure-your-default-local-model)
- [Gemini Apps 用量限制](https://support.google.com/gemini/answer/16275805)
- [Antigravity CLI 模型额度](https://antigravity.google/docs/cli/commands/usage/)
