# macOS 交接记录

- `quota-meter/macos/` 现已完成三项核心改造：
  1. **Antigravity 新会话默认模型与推理档位同步**：在 `Antigravity` 下选择默认模型与推理档位时，除写入 `~/Library/Application Support/AI Quota Meter/antigravity-model`（供 `takeover.py` 使用）外，同步更新 `~/.gemini/antigravity-cli/settings.json`（`model` 标签）与 `~/.gemini/antigravity/antigravity_state.pbtxt`（`last_selected_agent_model` 枚举并清理自定义模型覆盖项），使 Antigravity 应用与 CLI 打开新会话时直接采用工具选中的模型和推理档位。
  2. **菜单栏同时显示 `5h` 与 `w` 额度并统一窗口顺序**：菜单栏对同时存在 5 小时和每周限额的项目按 `5h XX% w YY%` 显示；仅存在每周限额（无 5 小时限额）时直接显示 `YY%`；仅存在 5 小时限额时显示 `5h XX%`。下拉详情中所有提供商统一按「5 小时」在前、「每周」在后排列。
  3. **菜单栏 `C` 改为 `Cx`，拆分 Antigravity 独立 `cc` 额度，下拉统一归入 `Antigravity`**：菜单栏依次展示 `Cx`（Codex）、`G`（Gemini）、`A`（Antigravity Gemini 模型组）、`cc`（Antigravity Claude/GPT 模型组）；下拉面板在 `Antigravity` 分区集中展示两组额度与统一的默认模型/推理档位选择器。
- 在项目根目录执行 `zsh quota-meter/macos/build.sh` 构建并签名 `quota-meter/build/AI 额度.app`，包内 `Contents/MacOS/QuotaMeter --check` 与 `--models` 可直接校验菜单栏输出、各额度窗口和模型同步状态。
