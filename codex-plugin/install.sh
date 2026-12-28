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

# Refresh cached local plugin files when the version number did not change.
codex_home="${CODEX_HOME:-$HOME/.codex}"
src_plugin="$SCRIPT_DIR/plugins/anticx"
PYTHON_BIN="$(command -v python3 2>/dev/null || echo /usr/bin/python3)"
plugin_version=$("$PYTHON_BIN" -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("version", ""))' "$src_plugin/.codex-plugin/plugin.json" 2>/dev/null || true)
cache_dir="$codex_home/plugins/cache/anticx-local/anticx/$plugin_version"
if [[ -n "$plugin_version" && -d "$cache_dir" ]] && ! diff -qr -x '__pycache__' "$src_plugin" "$cache_dir" >/dev/null 2>&1; then
  "${CODEX}" plugin remove anticx@anticx-local >/dev/null 2>&1 || true
  "${CODEX}" plugin add anticx@anticx-local
fi
echo "Installed Codex plugin 'anticx@anticx-local' successfully."

# Codex plugins do not auto-inject global rules; keep an idempotent AntiCX block in ~/.codex/AGENTS.md.
rules_src="$SCRIPT_DIR/../antigravity-plugin/anticx/rules/AGENTS.md"
if [[ -f "$rules_src" ]]; then
  "$PYTHON_BIN" - "$rules_src" "$codex_home/AGENTS.md" <<'PY'
from pathlib import Path
import re
import shutil
import sys
import tempfile

src = Path(sys.argv[1]).read_text(encoding="utf-8").strip()
dest = Path(sys.argv[2])
begin = "<!-- anticx:rules:begin -->"
end = "<!-- anticx:rules:end -->"
block = f"{begin}\n{src}\n{end}\n"

dest.parent.mkdir(parents=True, exist_ok=True)
existing = dest.read_text(encoding="utf-8") if dest.exists() else ""
pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end) + r"\n?", re.S)

if not existing.strip():
    updated = block
elif pattern.search(existing):
    updated = pattern.sub(lambda _: block, existing, count=1)
elif existing.lstrip().startswith(("# AgentBridge 项目协作", "# AntiCX 项目协作")):
    backup = Path(tempfile.mktemp(prefix="AGENTS.md.anticx-backup.", dir=str(dest.parent)))
    shutil.copy2(dest, backup)
    updated = block
else:
    sep = "\n\n" if not existing.endswith("\n\n") else ""
    if existing.endswith("\n") and not existing.endswith("\n\n"):
        sep = "\n"
    updated = existing + sep + block

if updated != existing:
    tmp = Path(tempfile.mktemp(prefix=".AGENTS.md.new.", dir=str(dest.parent)))
    tmp.write_text(updated, encoding="utf-8")
    tmp.replace(dest)
    print(f"Synced AntiCX rules -> {dest}")
PY
fi

# Codex discovers roles in its agents directory, independently of marketplace skills.
roles="$codex_home/agents"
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
