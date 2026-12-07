#!/usr/bin/env bash
# Grok Claude Bridge (GCB) - ask-bot for Linux/macOS.
#   ask-bot.sh "message"                  send one message to your Grok Bot
#   printf '%s' "message" | ask-bot.sh    same, message read from stdin
# Fire-and-forget: at most 5 seconds, always exits 0, prints one status line.
# The secret is handed to curl on stdin (curl -K -), never on the command line.

gcb_find_project() {
  if [ -n "${CLAUDE_PROJECT_DIR:-}" ] && [ -d "$CLAUDE_PROJECT_DIR" ]; then
    (cd "$CLAUDE_PROJECT_DIR" 2>/dev/null && pwd) && return 0
  fi
  local d
  d=$(pwd)
  while :; do
    if [ -f "$d/BOT-CLAUDE-CHAT.md" ]; then printf '%s\n' "$d"; return 0; fi
    [ "$d" = "/" ] || [ -z "$d" ] && break
    d=$(dirname "$d")
  done
  pwd
}

gcb_ask_main() {
  GCB_LIB_DIR=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)
  if [ -z "$GCB_LIB_DIR" ] || ! . "$GCB_LIB_DIR/gcb-common.sh" 2>/dev/null; then
    echo "failed: GCB files not found (re-run the installer)"; return 0
  fi

  local msg proj cfg hrc code rc
  if [ $# -gt 0 ]; then
    msg="$*"
  elif [ ! -t 0 ]; then
    msg=$(cat)
  else
    msg=""
  fi
  case "$msg" in
    *[![:space:]]*) ;;
    *) echo "failed: empty message"; return 0 ;;
  esac

  proj=$(gcb_find_project)
  printf '### [%s] Claude → Bot\n\n%s\n\n' "$(gcb_ts)" "$msg" >> "$proj/BOT-CLAUDE-CHAT.md" 2>/dev/null

  if [ ! -f "$GCB_CONFIG" ]; then echo "failed: not configured (run the GCB installer)"; return 0; fi
  if ! command -v curl >/dev/null 2>&1; then echo "failed: curl not found"; return 0; fi
  if ! gcb_detect_json; then echo "failed: python3 not found"; return 0; fi

  cfg=$(printf '%s' "$msg" | gcb_json ask-curlcfg "$GCB_CONFIG" "$proj" 2>/dev/null)
  hrc=$?
  if [ $hrc -ne 0 ]; then
    case "$cfg" in
      "failed: "*) printf '%s\n' "$cfg" ;;
      *) echo "failed: could not build the request" ;;
    esac
    return 0
  fi

  # -q: ignore ~/.curlrc so nothing (e.g. --verbose) can echo the header.
  code=$(printf '%s\n' "$cfg" | curl -q -sS -o /dev/null -w '%{http_code}' \
    --connect-timeout 3 --max-time 5 --proto '=https,http' -K - 2>/dev/null)
  rc=$?
  cfg=""
  case $rc in
    0) case "$code" in
         2??) echo "sent" ;;
         *) echo "failed: HTTP $code" ;;
       esac ;;
    28) echo "failed: timeout after 5s" ;;
    7) echo "failed: could not connect" ;;
    6) echo "failed: could not resolve host" ;;
    35|51|53|54|58|59|60|77|80|83|90|91) echo "failed: TLS error" ;;
    *) echo "failed: curl error $rc" ;;
  esac
  return 0
}

gcb_ask_main "$@"
exit 0
