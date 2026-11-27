#!/usr/bin/env bash
# Install dual-ai-codex-orchestrator Antigravity plugin and global `codex-orch` CLI.
# Usage:
#   ./install.sh            # Default: symlink repo for instant `git pull` sync
#   ./install.sh --copy     # Copy files instead of symlinking
#   ./install.sh --no-test  # Skip self-test after install
set -euo pipefail

MODE="link"
RUN_TEST=1
for arg in "$@"; do
  case "$arg" in
    --link) MODE="link" ;;
    --copy) MODE="copy" ;;
    --no-test) RUN_TEST=0 ;;
    -h|--help)
      sed -n '2,6p' "${BASH_SOURCE[0]}"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PLUGIN_NAME="dual-ai-codex-orchestrator"
PLUGINS_ROOT="${HOME}/.gemini/config/plugins"
TARGET_PLUGIN_DIR="${PLUGINS_ROOT}/${PLUGIN_NAME}"
BIN_DIR="${HOME}/.local/bin"
TARGET_BIN="${BIN_DIR}/codex-orch"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 (>= 3.12) is required." >&2
  exit 1
fi
python3 -c 'import sys; assert sys.version_info >= (3, 12), f"Python 3.12+ required, got {sys.version}"'

mkdir -p "${PLUGINS_ROOT}" "${BIN_DIR}"

# Safely replace previous install of this exact plugin
if [[ -L "${TARGET_PLUGIN_DIR}" ]]; then
  rm -f "${TARGET_PLUGIN_DIR}"
elif [[ -d "${TARGET_PLUGIN_DIR}" ]]; then
  if [[ -f "${TARGET_PLUGIN_DIR}/plugin.json" ]] && grep -q "\"name\"[[:space:]]*:[[:space:]]*\"${PLUGIN_NAME}\"" "${TARGET_PLUGIN_DIR}/plugin.json"; then
    rm -rf "${TARGET_PLUGIN_DIR}"
  else
    echo "Refusing to overwrite unrecognized directory: ${TARGET_PLUGIN_DIR}" >&2
    exit 1
  fi
fi

if [[ "${MODE}" == "link" ]]; then
  ln -s "${REPO_DIR}" "${TARGET_PLUGIN_DIR}"
  SCRIPT_PATH="${REPO_DIR}/skills/${PLUGIN_NAME}/scripts/codex_orch.py"
else
  mkdir -p "${TARGET_PLUGIN_DIR}"
  cp -a "${REPO_DIR}/plugin.json" "${REPO_DIR}/README.md" "${REPO_DIR}/skills" "${TARGET_PLUGIN_DIR}/"
  rm -rf "${TARGET_PLUGIN_DIR}/skills/${PLUGIN_NAME}/scripts/__pycache__"
  SCRIPT_PATH="${TARGET_PLUGIN_DIR}/skills/${PLUGIN_NAME}/scripts/codex_orch.py"
fi

chmod +x "${SCRIPT_PATH}"
ln -sfn "${SCRIPT_PATH}" "${TARGET_BIN}"

echo "Installed plugin (${MODE} mode): ${TARGET_PLUGIN_DIR}"
echo "Installed global CLI:            ${TARGET_BIN} -> ${SCRIPT_PATH}"

if [[ ":${PATH}:" != *":${BIN_DIR}:"* ]]; then
  echo "Note: ${BIN_DIR} is not currently on your PATH. Add: export PATH=\"\$HOME/.local/bin:\$PATH\""
fi

if [[ "${RUN_TEST}" -eq 1 ]]; then
  python3 -m unittest discover -s "${REPO_DIR}/skills/${PLUGIN_NAME}/scripts" -p "test_*.py" -v
fi

echo "Done. Antigravity discovers the plugin automatically on the next turn."
