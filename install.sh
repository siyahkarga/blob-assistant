#!/usr/bin/env bash
# Blob Assistant — one-command installer for Linux and macOS.
#
#   curl -fsSL https://raw.githubusercontent.com/siyahkarga/blob-assistant/main/install.sh | bash
#
# Also works from inside an existing checkout:  ./install.sh
# Options (environment variables):
#   BLOB_ASSISTANT_DIR   install folder (default: ~/.local/share/blob-assistant/app)
#   BLOB_ASSISTANT_REPO  GitHub repo (default: siyahkarga/blob-assistant)
#   BLOB_NO_DOCK=1       do not add the dock icon        BLOB_NO_START=1  do not start after install
set -euo pipefail

REPO="${BLOB_ASSISTANT_REPO:-siyahkarga/blob-assistant}"
OS="$(uname -s)"
say() { printf '\033[1;31m▸\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m✖ %s\033[0m\n' "$*" >&2; exit 1; }

# Running from a checkout? Then install in place.
SELF_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ] && [ -f "$(dirname "${BASH_SOURCE[0]}")/main.py" ]; then
  SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
APP_DIR="${BLOB_ASSISTANT_DIR:-${SELF_DIR:-$HOME/.local/share/blob-assistant/app}}"
USER_HOME_DIR="${MY_ASSISTANT_HOME:-$HOME/.my_assistant}"

echo ""
echo "  Blob Assistant installer — by blobidea.com"
echo "  Install folder : $APP_DIR"
echo "  Your data      : $USER_HOME_DIR (never inside the install folder)"
echo ""

# ── 1. Prerequisites: git + Python 3.10+ (with venv) ─────────────────────────
pm_install() {
  if [ "$OS" = "Darwin" ]; then
    command -v brew >/dev/null 2>&1 || die "Please install Homebrew (https://brew.sh) or Python 3.10+ / git, then run this again."
    brew install "$@"
  elif command -v apt-get >/dev/null 2>&1; then sudo apt-get update -qq && sudo apt-get install -y "$@"
  elif command -v dnf >/dev/null 2>&1; then sudo dnf install -y "$@"
  elif command -v pacman >/dev/null 2>&1; then sudo pacman -S --noconfirm "$@"
  elif command -v zypper >/dev/null 2>&1; then sudo zypper install -y "$@"
  else die "Please install: $* — then run this again."
  fi
}

command -v git >/dev/null 2>&1 || { say "Installing git…"; pm_install git; }

PY=""
for cand in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$(command -v "$cand")"; break
  fi
done
if [ -z "$PY" ]; then
  say "Installing Python 3…"
  if [ "$OS" = "Darwin" ]; then pm_install python@3.12; else pm_install python3 python3-venv python3-pip; fi
  PY="$(command -v python3)"
fi
if ! "$PY" -c 'import venv, ensurepip' >/dev/null 2>&1; then
  say "Installing python3-venv…"
  pm_install python3-venv || true
fi
say "Python: $("$PY" --version)"

# ── 2. Program files ─────────────────────────────────────────────────────────
if [ -z "$SELF_DIR" ]; then
  if [ -d "$APP_DIR/.git" ]; then
    say "Updating existing installation…"
    git -C "$APP_DIR" fetch --tags --force -q origin
  else
    say "Downloading Blob Assistant…"
    mkdir -p "$(dirname "$APP_DIR")"
    git clone -q "https://github.com/$REPO.git" "$APP_DIR"
  fi
  LATEST_TAG="$(git -C "$APP_DIR" tag --sort=-v:refname | head -1 || true)"
  if [ -n "$LATEST_TAG" ]; then
    git -C "$APP_DIR" checkout -q --force "$LATEST_TAG"
    say "Version: $LATEST_TAG"
  fi
fi

# ── 3. Python environment ───────────────────────────────────────────────────
VENV="$APP_DIR/.venv"
[ -x "$VENV/bin/python" ] || { say "Creating Python environment…"; "$PY" -m venv "$VENV"; }
say "Installing Python packages (this can take a few minutes)…"
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q -r "$APP_DIR/requirements.txt"

# The agent's browser: use an installed Chrome/Chromium if present, otherwise fetch Playwright's Chromium
if ! command -v google-chrome >/dev/null 2>&1 && ! command -v chromium >/dev/null 2>&1 \
   && [ ! -d "/Applications/Google Chrome.app" ]; then
  say "Installing a browser for the agent (Chromium)…"
  "$VENV/bin/python" -m playwright install chromium >/dev/null 2>&1 || say "Chromium download skipped (browser tools stay disabled)."
fi

# ── 4. Personal folder (settings, keys, chats live here — not in the program folder) ──
mkdir -p "$USER_HOME_DIR/personas" "$USER_HOME_DIR/playbooks"
[ -n "$SELF_DIR" ] || touch "$APP_DIR/.blob_install"

# ── 5. Desktop / dock icon ───────────────────────────────────────────────────
chmod +x "$APP_DIR/scripts/"*.sh
if [ "${BLOB_NO_DOCK:-0}" = "1" ]; then
  bash "$APP_DIR/scripts/install_desktop.sh" --no-dock
else
  bash "$APP_DIR/scripts/install_desktop.sh"
fi

# ── 6. Local models (optional) ───────────────────────────────────────────────
if ! command -v ollama >/dev/null 2>&1; then
  say "Tip: for local models install Ollama → https://ollama.com/download (remote APIs work without it)."
fi

say "Done. Open Blob Assistant from your dock / applications menu."
if [ "${BLOB_NO_START:-0}" != "1" ]; then
  "$APP_DIR/scripts/my_assistant_ctl.sh" open || true
fi
