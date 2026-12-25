#!/usr/bin/env zsh
set -euo pipefail

SCRIPT_DIR="${0:A:h}"
source "$SCRIPT_DIR/../scripts/install-macos-lib.sh"
SRC_DIR="$SCRIPT_DIR/anticx"
DEST_DIR="$HOME/.gemini/config/plugins/anticx"

[[ -f "$SRC_DIR/plugin.json" ]]
if [[ -d "$DEST_DIR" ]] && diff -qr "$SRC_DIR" "$DEST_DIR" >/dev/null; then
  print -r -- "Antigravity plugin is current: $DEST_DIR"
  exit 0
fi
mkdir -p "${DEST_DIR:h}"
stage=$(mktemp -d "${DEST_DIR:h}/.anticx-install.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
cp -R "$SRC_DIR" "$stage/anticx"
replace_anticx_directory "$stage/anticx" "$DEST_DIR"
print -r -- "Installed Antigravity plugin: $DEST_DIR"
