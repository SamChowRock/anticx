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

# 1. Install AI Quota Meter desktop app (macOS)
if [[ "${SKIP_APP}" -eq 0 ]]; then
  if [[ "$(uname -s)" == "Darwin" ]]; then
    if [[ "${REBUILD}" -eq 1 || ! -d "${BUILD_APP}" ]]; then
      echo "==> Building ${APP_NAME} from source..."
      zsh "${SCRIPT_DIR}/quota-meter/build.sh"
    fi

    if [[ -d "${BUILD_APP}" ]]; then
      if [[ -w "/Applications" ]]; then
        APP_DEST="/Applications/${APP_NAME}"
      else
        mkdir -p "${HOME}/Applications"
        APP_DEST="${HOME}/Applications/${APP_NAME}"
      fi
      echo "==> Installing ${APP_NAME} to ${APP_DEST}..."
      rm -rf "${APP_DEST}"
      cp -R "${BUILD_APP}" "${APP_DEST}"
      INSTALLED_ITEMS+=("AI 额度桌面端 -> ${APP_DEST}")

      if [[ "${NO_LAUNCH}" -eq 0 ]]; then
        open -a "${APP_DEST}" || true
      fi
    else
      echo "Warning: ${BUILD_APP} not found; skipping desktop app install." >&2
      SKIPPED_ITEMS+=("AI 额度桌面端 (未找到构建产物)")
    fi
  else
    echo "==> Non-macOS platform detected; skipping macOS .app install (on Windows, run .\\Install.ps1)."
    SKIPPED_ITEMS+=("AI 额度桌面端 (非 macOS 平台)")
  fi
else
  SKIPPED_ITEMS+=("AI 额度桌面端 (--skip-app)")
fi

# 2. Install Antigravity Plugin
if [[ "${SKIP_ANTIGRAVITY}" -eq 0 ]]; then
  echo "==> Installing Antigravity plugin..."
  zsh "${SCRIPT_DIR}/antigravity-plugin/install.sh"
  INSTALLED_ITEMS+=("Antigravity Plugin (anticx) -> ${HOME}/.gemini/config/plugins/anticx")
else
  SKIPPED_ITEMS+=("Antigravity Plugin (--skip-antigravity)")
fi

# 3. Install Codex Plugin
if [[ "${SKIP_CODEX}" -eq 0 ]]; then
  echo "==> Installing Codex plugin..."
  if zsh "${SCRIPT_DIR}/codex-plugin/install.sh"; then
    INSTALLED_ITEMS+=("Codex Plugin (anticx) -> anticx@anticx-local")
  else
    echo "Warning: Codex CLI not found or install failed; skipped Codex plugin." >&2
    SKIPPED_ITEMS+=("Codex Plugin (未检测到 codex CLI)")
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
