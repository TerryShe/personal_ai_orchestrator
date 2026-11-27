#!/usr/bin/env bash
# Uninstall dual-ai-codex-orchestrator plugin and global `codex-orch` CLI symlink.
set -euo pipefail

PLUGIN_NAME="dual-ai-codex-orchestrator"
TARGET_PLUGIN_DIR="${HOME}/.gemini/config/plugins/${PLUGIN_NAME}"
TARGET_BIN="${HOME}/.local/bin/codex-orch"

if [[ -L "${TARGET_BIN}" ]]; then
  rm -f "${TARGET_BIN}"
  echo "Removed CLI symlink: ${TARGET_BIN}"
fi

if [[ -L "${TARGET_PLUGIN_DIR}" ]]; then
  rm -f "${TARGET_PLUGIN_DIR}"
  echo "Removed plugin symlink: ${TARGET_PLUGIN_DIR}"
elif [[ -d "${TARGET_PLUGIN_DIR}" && -f "${TARGET_PLUGIN_DIR}/plugin.json" ]]; then
  if grep -q "\"name\"[[:space:]]*:[[:space:]]*\"${PLUGIN_NAME}\"" "${TARGET_PLUGIN_DIR}/plugin.json"; then
    rm -rf "${TARGET_PLUGIN_DIR}"
    echo "Removed plugin directory: ${TARGET_PLUGIN_DIR}"
  fi
fi

echo "Uninstall complete."
