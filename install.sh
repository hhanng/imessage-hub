#!/usr/bin/env bash
set -euo pipefail

# One-command installer for iMessage Hub on macOS.
# Works both via curl pipe or from a local git clone:
#   curl -fsSL https://raw.githubusercontent.com/khanimation/imessage-hub/main/install.sh | bash
#   ./install.sh
#   ./install.sh --non-interactive

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Error: iMessage Hub requires macOS (reads ~/Library/Messages/chat.db)." >&2
  exit 1
fi

REPO_URL="${IMESSAGE_HUB_REPO_URL:-https://github.com/khanimation/imessage-hub.git}"
DATA_DIR="${IMESSAGE_HUB_DATA_DIR:-$HOME/.imessage-hub}"
VENV_DIR="$DATA_DIR/venv"
NON_INTERACTIVE=false

for arg in "$@"; do
  case "$arg" in
    --non-interactive) NON_INTERACTIVE=true ;;
    *) echo "Unknown option: $arg" >&2; exit 1 ;;
  esac
done

# Detect whether we're running from a local clone or piped via `curl | bash`
SCRIPT_PATH="${BASH_SOURCE[0]:-}"
if [[ -n "$SCRIPT_PATH" && -f "$(cd "$(dirname "$SCRIPT_PATH")" 2>/dev/null && pwd)/pyproject.toml" ]]; then
  SRC_DIR="$(cd "$(dirname "$SCRIPT_PATH")" && pwd)"
else
  SRC_DIR="$DATA_DIR/repo"
  mkdir -p "$DATA_DIR"
  chmod 700 "$DATA_DIR"
  if [[ -d "$SRC_DIR/.git" ]]; then
    echo "==> Updating existing checkout in $SRC_DIR..."
    git -C "$SRC_DIR" pull --ff-only
  else
    echo "==> Cloning iMessage Hub into $SRC_DIR..."
    git clone --depth 1 "$REPO_URL" "$SRC_DIR"
  fi
fi

echo "==> Installing iMessage Hub into $VENV_DIR"

# 1. Check uv
if ! command -v uv >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo "==> Installing uv via Homebrew..."
    brew install uv
  else
    echo "Error: 'uv' is required. Install Homebrew (https://brew.sh) and run: brew install uv" >&2
    exit 1
  fi
fi

# 2. Check imsg CLI (used for real-time watch & sending via Messages.app)
if ! command -v imsg >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1 && [[ "$NON_INTERACTIVE" == "false" && -r /dev/tty ]]; then
    read -r -p "Install 'imsg' CLI via Homebrew (brew install steipete/tap/imsg)? [Y/n]: " ans </dev/tty
    if [[ -z "$ans" || "$ans" =~ ^[Yy]$ ]]; then
      brew install steipete/tap/imsg || echo "Warning: imsg install skipped; install later with: brew install steipete/tap/imsg"
    fi
  else
    echo "Note: 'imsg' CLI not found. Install it for sending & live streaming:"
    echo "  brew install steipete/tap/imsg"
  fi
fi

# 3. Create isolated local runtime dir & Python venv (kept outside cloud-synced folders)
mkdir -p "$DATA_DIR"
chmod 700 "$DATA_DIR"

cd "$SRC_DIR"
UV_PROJECT_ENVIRONMENT="$VENV_DIR" uv sync --python 3.13

# 4. Convenience symlink in ~/.local/bin
mkdir -p "$HOME/.local/bin"
ln -sf "$VENV_DIR/bin/imessage-hub" "$HOME/.local/bin/imessage-hub"

echo ""
echo "==> Installed CLI: $VENV_DIR/bin/imessage-hub"
echo "    (symlinked to ~/.local/bin/imessage-hub)"
echo ""

if [[ "$NON_INTERACTIVE" == "true" ]]; then
  "$VENV_DIR/bin/imessage-hub" init
elif [[ -r /dev/tty ]]; then
  "$VENV_DIR/bin/imessage-hub" setup </dev/tty
else
  "$VENV_DIR/bin/imessage-hub" init
  echo "Run '$VENV_DIR/bin/imessage-hub setup' in an interactive terminal to finish configuration."
fi
