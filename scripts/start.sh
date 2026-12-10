#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
USER_HOME_DIR="${MY_ASSISTANT_HOME:-$HOME/.my_assistant}"

# Optional per-machine environment overrides (e.g., custom data disk TMPDIR / Python env)
if [ -f "$USER_HOME_DIR/env" ]; then
    # shellcheck disable=SC1090
    source "$USER_HOME_DIR/env"
fi

export TMPDIR="${TMPDIR:-$USER_HOME_DIR/tmp}"
export MY_ASSISTANT_DATA_DIR="${MY_ASSISTANT_DATA_DIR:-$USER_HOME_DIR/data}"
mkdir -p "$TMPDIR" "$MY_ASSISTANT_DATA_DIR"

# Ollama runtime defaults (only used if Ollama is started from this shell; override in ~/.my_assistant/env)
export OLLAMA_KV_CACHE_TYPE="${OLLAMA_KV_CACHE_TYPE:-q8_0}"
export OLLAMA_FLASH_ATTENTION="${OLLAMA_FLASH_ATTENTION:-1}"

# Python: this copy's own .venv (installer) -> MY_ASSISTANT_PYTHON -> sibling ../env -> python3
if [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
    PYTHON="$PROJECT_DIR/.venv/bin/python"
elif [ -n "${MY_ASSISTANT_PYTHON:-}" ] && [ -x "${MY_ASSISTANT_PYTHON}" ]; then
    PYTHON="$MY_ASSISTANT_PYTHON"
elif [ -x "$PROJECT_DIR/../env/bin/python" ]; then
    PYTHON="$PROJECT_DIR/../env/bin/python"
else
    PYTHON="python3"
fi

echo "Starting Blob Assistant..."
echo "   Python : $PYTHON"
echo "   Data   : $MY_ASSISTANT_DATA_DIR"
cd "$PROJECT_DIR"
exec "$PYTHON" "$PROJECT_DIR/main.py" "$@"
