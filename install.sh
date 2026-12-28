#!/usr/bin/env zsh
set -euo pipefail

SCRIPT_DIR="${0:A:h}"
APP_NAME="AI 额度.app"
BUILD_APP="${SCRIPT_DIR}/quota-meter/build/${APP_NAME}"

SKIP_APP=0
SKIP_ANTIGRAVITY=0
SKIP_CODEX=0
NO_LAUNCH=0
REBUILD=0

usage() {
  cat <<'EOF'
Usage: zsh install.sh [options]

One-step installer for AntiCX: AI Quota Meter (AI 额度) + Antigravity Plugin + Codex Plugin.

Options:
  --skip-app          Skip installing AI 额度.app (macOS)
  --skip-antigravity  Skip installing the Antigravity plugin
  --skip-codex        Skip installing the Codex plugin
  --no-launch         Do not launch AI 额度.app after installing
  --rebuild           Rebuild AI 额度.app from source before installing (macOS)
  -h, --help          Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-app) SKIP_APP=1 ;;
    --skip-antigravity) SKIP_ANTIGRAVITY=1 ;;
    --skip-codex) SKIP_CODEX=1 ;;
    --no-launch) NO_LAUNCH=1 ;;
    --rebuild) REBUILD=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
  shift
done

INSTALLED_ITEMS=()
SKIPPED_ITEMS=()

source "$SCRIPT_DIR/scripts/install-macos-lib.sh"

quota_meter_pids() {
  local app="$1" pid command_line
  for pid in $(pgrep -x QuotaMeter || true); do
    command_line=$(ps -p "$pid" -o command=) || continue
    [[ "$command_line" == "$app/Contents/MacOS/QuotaMeter" ]] && print -r -- "$pid"
  done
  return 0
}

stop_quota_meter() {
  local app="$1" pid
  for pid in $(quota_meter_pids "$app"); do
    kill "$pid" 2>/dev/null || true
  done
  for _ in {1..30}; do
    [[ -z "$(quota_meter_pids "$app")" ]] && return 0
    sleep 0.1
  done
  print -u2 "AI 额度仍在运行，无法升级 $app"
  return 1
}

launch_quota_meter() {
  local app="$1"
  [[ "$NO_LAUNCH" == 0 ]] || return 0
  open -g "$app" || return 1
  for _ in {1..30}; do
    if [[ -n "$(quota_meter_pids "$app")" ]]; then
      sleep 0.5
      if [[ -n "$(quota_meter_pids "$app")" ]]; then
        return 0
      fi
      break
    fi
    sleep 0.1
  done
  stop_quota_meter "$app" || true
  print -u2 "AI 额度启动失败 $app"
  return 1
}

if [[ "$SKIP_APP" == 0 && "$(uname -s)" == Darwin ]]; then
  if [[ "$REBUILD" == 1 ]]; then
    zsh "$SCRIPT_DIR/quota-meter/build.sh"
  else
    zsh "$SCRIPT_DIR/quota-meter/build.sh" --if-needed
  fi
  APP_DEST="/Applications/$APP_NAME"
  if [[ ! -d "$APP_DEST" && ( -d "$HOME/Applications/$APP_NAME" || ! -w /Applications ) ]]; then
    APP_DEST="$HOME/Applications/$APP_NAME"
  fi
  if [[ -d "$APP_DEST" ]] && /usr/bin/diff -qr "$BUILD_APP" "$APP_DEST" >/dev/null; then
    if [[ -z "$(quota_meter_pids "$APP_DEST")" ]]; then
      launch_quota_meter "$APP_DEST"
    fi
  else
    mkdir -p "${APP_DEST:h}"
    stage=$(mktemp -d "${APP_DEST:h}/.anticx-install.XXXXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
    /usr/bin/ditto "$BUILD_APP" "$stage/$APP_NAME"
    /usr/bin/codesign --verify --strict "$stage/$APP_NAME"
    anticx_macos_check_upgrade_identity "$APP_DEST" "$stage/$APP_NAME"
    previous=$(quota_meter_pids "$APP_DEST")
    if ! replace_anticx_directory "$stage/$APP_NAME" "$APP_DEST" launch_quota_meter stop_quota_meter; then
      if [[ -n "$previous" && -d "$APP_DEST" ]]; then
        open -g "$APP_DEST" || print -u2 "旧版本已恢复，需要重新打开。"
      fi
      exit 1
    fi
  fi
  INSTALLED_ITEMS+=("AI 额度桌面端 -> $APP_DEST")
else
  SKIPPED_ITEMS+=("AI 额度桌面端")
fi

# 2. Install Antigravity Plugin
if [[ "${SKIP_ANTIGRAVITY}" -eq 0 ]]; then
  echo "==> Installing Antigravity plugin..."
  zsh "${SCRIPT_DIR}/antigravity-plugin/install.sh"
  INSTALLED_ITEMS+=("Antigravity Plugin (anticx) -> ${HOME}/.gemini/config/plugins/anticx")
  if [[ -d "${HOME}/.agents/skills/agentbridge-coordinator" ]]; then
    coordinator="$HOME/.agents/skills/agentbridge-coordinator/SKILL.md"
    if ! cmp -s "$SCRIPT_DIR/agentbridge-kit/current/SKILL.md" "$coordinator"; then
      if [[ -f "$coordinator" ]]; then
        cp -p "$coordinator" "$(mktemp "${coordinator}.backup.XXXXXXXX")"
      fi
      skill_stage=$(mktemp "${coordinator}.new.XXXXXXXX")
      cp "$SCRIPT_DIR/agentbridge-kit/current/SKILL.md" "$skill_stage"
      mv -- "$skill_stage" "$coordinator"
    fi
    mkdir -p "$HOME/.agents/skills/agentbridge-coordinator/scripts"
    for f in tasks.py takeover.py check_quota_meter.py task-view.html gemini_web.mjs; do
      cp "$SCRIPT_DIR/agentbridge-kit/current/$f" "$HOME/.agents/skills/agentbridge-coordinator/scripts/$f"
    done
    INSTALLED_ITEMS+=("Global Skill Sync -> ${HOME}/.agents/skills/agentbridge-coordinator")
  fi
  if [[ -d "${HOME}/.local/share/agentbridge" && -f "${HOME}/.local/share/agentbridge/quota-meter-bridge.mjs" ]]; then
    cp "$SCRIPT_DIR/quota-meter/macos/AgentBridge/bridge.mjs" "$HOME/.local/share/agentbridge/quota-meter-bridge.mjs"
    for f in tasks.py takeover.py check_quota_meter.py task-view.html gemini_web.mjs; do
      cp "$SCRIPT_DIR/agentbridge-kit/current/$f" "$HOME/.local/share/agentbridge/$f"
    done
    INSTALLED_ITEMS+=("AgentBridge Runtime Sync -> ${HOME}/.local/share/agentbridge")
  fi
else
  SKIPPED_ITEMS+=("Antigravity Plugin (--skip-antigravity)")
fi

# 3. Install Codex Plugin
if [[ "${SKIP_CODEX}" -eq 0 ]]; then
  echo "==> Installing Codex plugin..."
  if zsh "${SCRIPT_DIR}/codex-plugin/install.sh"; then
    INSTALLED_ITEMS+=("Codex Plugin (anticx) -> anticx@anticx-local")
  else
    result=$?
    if [[ "$result" == 3 ]]; then
      SKIPPED_ITEMS+=("Codex Plugin (未检测到 codex CLI)")
    else
      print -u2 "Codex 插件安装失败 ($result)"
      exit "$result"
    fi
  fi
else
  SKIPPED_ITEMS+=("Codex Plugin (--skip-codex)")
fi

echo ""
echo "=== 安装完成 ==="
for item in "${INSTALLED_ITEMS[@]}"; do
  echo "  [OK] ${item}"
done
for item in "${SKIPPED_ITEMS[@]}"; do
  echo "  [SKIP] ${item}"
done

cat <<'EOF'

下一步：
  1. 在菜单栏打开「AI 额度」并按需登录 Codex CLI 与 Antigravity CLI (`agy login`)。
  2. 如需读取 Gemini 额度，在「系统设置 → 隐私与安全性 → 辅助功能」中允许「AI 额度」。
  3. 需要跨 Agent 协作或低额度接力时，在「AI 额度」面板顶部打开「自动编排」开关。
EOF
