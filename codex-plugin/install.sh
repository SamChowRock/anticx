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

# Codex discovers roles in its agents directory, independently of marketplace skills.
roles="${CODEX_HOME:-$HOME/.codex}/agents"
role="anticx_observer.toml"
source_role="$SCRIPT_DIR/plugins/anticx/agents/$role"
mkdir -p "$roles"
if [[ -L "$roles/$role" || -e "$roles/$role" ]]; then
  if [[ -L "$roles/$role" ]] || ! cmp -s "$source_role" "$roles/$role"; then
    print -u2 "Keeping existing Codex role $roles/$role. Compare with $source_role before using it."
  fi
else
  cp -n "$source_role" "$roles/$role"
  echo "Installed Codex role $roles/$role"
fi
