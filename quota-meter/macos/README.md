# AI 额度 macOS 版

macOS 菜单栏工具。菜单栏按 `Cx`、`G`、`A`、`cc` 显示四组独立额度，分别对应 Codex、Gemini、Antigravity（Gemini 模型组）和 Antigravity 中的 Claude/第三方模型组（`cc`）。同时存在 5 小时与每周限额时按 `5h 48% w 84%` 显示；若账号没有 5 小时限额、仅有每周限额，则直接显示周额度百分比（如 `98%`）。点开面板可查看各窗口的余额、重置时间并统一选择默认模型与推理档位。工具每 5 分钟检查一次，也可以点刷新或按 ⌘R。

## 打开

双击 [AI 额度.app](../build/AI%20%E9%A2%9D%E5%BA%A6.app)。应用打开后显示在菜单栏。

- **Codex** 使用本机已登录的 Codex CLI。主额度桶有 5 小时和每周两个窗口时会同时显示。
- **Gemini** 点「打开辅助功能设置」，在「系统设置 → 隐私与安全性 → 辅助功能」中允许「AI 额度」。然后在 Gemini 中打开「设置 → Usage limits（用量限制）」，保留这个设置页面。工具只从该窗口读取额度，页面提供 Reload 按钮时会用它更新读数。
- **Antigravity** 在终端运行 `agy login`。登录后点刷新，工具从 `agy usage --json` 读取该 CLI 账号的模型组额度。此命令需要 Antigravity CLI 1.5.22 或更新版本。

「—」表示当前没有可显示的百分比。Antigravity 只提供剩余次数的窗口会在详情里显示次数。

## 选择默认模型

- **Codex → 默认模型**列出 App Server 返回的可用型号。「推理档位」随型号更新。两项保存到用户级 Codex 配置，供新会话使用。
- **Gemini → 默认模型 / 推理档位**用于 Codex 发起的 Gemini 协作。选择来自 `agy models`，并保存在 `~/Library/Application Support/AI Quota Meter/gemini-model`。换用新版桥接入口后，重新打开 Codex 一次即可读取后续的菜单选择。
- **Antigravity → 默认模型 / 推理档位**统一管理 Antigravity 内所有可用模型（含 Gemini 与 Claude 模型），同时写入 `~/Library/Application Support/AI Quota Meter/antigravity-model`、`~/.gemini/antigravity-cli/settings.json` 与 `~/.gemini/antigravity/antigravity_state.pbtxt`，供 Antigravity 新会话与协作接管直接使用。
- 两个 Google 选择器都需要先运行 `agy login` 再刷新。单次任务指定的模型优先，「按协作规则」可清除菜单选择。

## 构建

需要 macOS 13 或以上及 Apple Command Line Tools。在本目录运行：

```sh
zsh build.sh
open '../build/AI 额度.app'
```

可用同一应用的只读诊断命令查看数据源状态：

```sh
'../build/AI 额度.app/Contents/MacOS/QuotaMeter' --check
'../build/AI 额度.app/Contents/MacOS/QuotaMeter' --models
```

Gemini 使用 macOS 辅助功能权限。重新构建后如果系统再次要求授权，在辅助功能设置中重新添加应用即可。

## 数据来源

- [Codex App Server](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt)
- [本地 Codex 默认模型](https://learn.chatgpt.com/docs/models#configure-your-default-local-model)
- [Gemini Apps 用量限制](https://support.google.com/gemini/answer/16275805)
- [Antigravity CLI 模型额度](https://antigravity.google/docs/cli/commands/usage/)
