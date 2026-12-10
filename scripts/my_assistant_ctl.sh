#!/usr/bin/env bash
# Dock / terminal entry point: my_assistant_ctl.sh [open|start|stop|restart|status] [--keep-apps]
set -euo pipefail
SRC="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(cd "$(dirname "$SRC")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
USER_HOME_DIR="${MY_ASSISTANT_HOME:-$HOME/.my_assistant}"
if [ -f "$USER_HOME_DIR/env" ]; then
    # shellcheck disable=SC1090
    source "$USER_HOME_DIR/env"
fi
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
cd "$PROJECT_DIR"
exec "$PYTHON" "$PROJECT_DIR/scripts/my_assistant_ctl.py" "$@"
