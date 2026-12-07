# Grok Claude Bridge (GCB) - shared bash functions (Linux/macOS).
# Sourced by ask-bot.sh, check-inbox.sh and gcb-install.sh. bash 3.2 compatible.
# The caller sets GCB_LIB_DIR to the folder that holds gcb-json.py / gcb-json.js.

GCB_DATA_DIR="$HOME/.local/share/grok-claude-bridge"
GCB_CONFIG_DIR="$HOME/.config/grok-claude-bridge"
GCB_CONFIG="$GCB_CONFIG_DIR/config.json"

gcb_ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# Pick a JSON runtime that exists on stock systems:
#   python3 (stock on Ubuntu) -> node -> macOS JavaScript for Automation (osascript).
# On macOS /usr/bin/python3 is only a stub until the Command Line Tools are
# installed, and calling it would pop up an install dialog, so it is skipped then.
gcb_detect_json() {
  [ -n "${GCB_JSON_RT:-}" ] && return 0
  case "${GCB_JSON_RUNTIME:-auto}" in
    python|node|jxa) GCB_JSON_RT=$GCB_JSON_RUNTIME; return 0 ;;
  esac
  local os py
  os=$(uname -s 2>/dev/null)
  py=$(command -v python3 2>/dev/null)
  if [ -n "$py" ]; then
    if [ "$os" != "Darwin" ] || [ "$py" != "/usr/bin/python3" ] || xcode-select -p >/dev/null 2>&1; then
      if "$py" -I -c 'import json' >/dev/null 2>&1; then GCB_JSON_RT=python; return 0; fi
    fi
  fi
  if command -v node >/dev/null 2>&1 && node -e '' >/dev/null 2>&1; then GCB_JSON_RT=node; return 0; fi
  if [ "$os" = "Darwin" ] && command -v osascript >/dev/null 2>&1; then GCB_JSON_RT=jxa; return 0; fi
  return 1
}

gcb_json() {
  gcb_detect_json || return 70
  case "$GCB_JSON_RT" in
    python) python3 -I "$GCB_LIB_DIR/gcb-json.py" "$@" ;;
    node) node "$GCB_LIB_DIR/gcb-json.js" "$@" ;;
    jxa) osascript -l JavaScript "$GCB_LIB_DIR/gcb-json.js" "$@" ;;
    *) return 70 ;;
  esac
}
