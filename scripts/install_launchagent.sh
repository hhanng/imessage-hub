#!/usr/bin/env bash
set -euo pipefail

# Renders and installs the 24/7 macOS LaunchAgent for the current user.
# Equivalent to running: ~/.imessage-hub/venv/bin/imessage-hub install-daemon

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE="$SCRIPT_DIR/../deploy/com.imessage-hub.daemon.plist.template"
PLIST_DST="$HOME/Library/LaunchAgents/com.imessage-hub.daemon.plist"

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/.imessage-hub/logs"
sed "s|__HOME__|$HOME|g" "$TEMPLATE" > "$PLIST_DST"

launchctl bootout "gui/$(id -u)/com.imessage-hub.daemon" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST_DST"
launchctl kickstart -k "gui/$(id -u)/com.imessage-hub.daemon"

echo "Installed and started com.imessage-hub.daemon"
echo "Web Approval Inbox: http://127.0.0.1:8765/"
echo "Logs: $HOME/.imessage-hub/logs/"
