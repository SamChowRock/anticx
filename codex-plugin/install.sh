#!/usr/bin/env zsh
set -euo pipefail

SCRIPT_DIR="${0:A:h}"

resolve_codex() {
  if [[ -n "${CODEX_BIN:-}" && -x "${CODEX_BIN}" ]]; then
    echo "${CODEX_BIN}"
    return 0
  fi
  if command -v codex >/dev/null 2>&1; then
    command -v codex
    return 0
  fi
  local fallback="/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
  if [[ -x "${fallback}" ]]; then
    echo "${fallback}"
    return 0
  fi
  echo "Error: codex CLI not found. Set CODEX_BIN or install Codex CLI first." >&2
  return 3
}

CODEX="$(resolve_codex)"
"${CODEX}" plugin marketplace add "${SCRIPT_DIR}"
"${CODEX}" plugin add anticx@anticx-local
echo "Installed Codex plugin 'anticx@anticx-local' successfully."
