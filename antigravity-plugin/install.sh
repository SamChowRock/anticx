#!/usr/bin/env zsh
set -euo pipefail

SCRIPT_DIR="${0:A:h}"
SRC_DIR="${SCRIPT_DIR}/anticx"
DEST_DIR="${HOME}/.gemini/config/plugins/anticx"

if [[ ! -f "${SRC_DIR}/plugin.json" ]]; then
  echo "Error: plugin.json not found in ${SRC_DIR}" >&2
  exit 1
fi

mkdir -p "${HOME}/.gemini/config/plugins"
rm -rf "${DEST_DIR}"
cp -R "${SRC_DIR}" "${DEST_DIR}"

echo "Installed Antigravity plugin 'anticx' to ${DEST_DIR}"
