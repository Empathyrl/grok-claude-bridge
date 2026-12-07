#!/usr/bin/env bash
# Grok Claude Bridge (GCB) - Claude Code hook (UserPromptSubmit + PostToolUse).
# Delivers BOT-INBOX.md to Claude exactly once as hookSpecificOutput.additionalContext.
# Fast path: no inbox text -> exit 0 at once, no output, no child processes.

# Manual mode (used after watch-inbox.sh wakes Claude):
#   check-inbox.sh --print [PROJECT_DIR]   -> prints the reply as plain text, same exactly-once claim.
gcb_print=0
gcb_d="${CLAUDE_PROJECT_DIR:-$PWD}"
if [ "${1:-}" = "--print" ]; then
  gcb_print=1
  [ -n "${2:-}" ] && gcb_d=$2
fi
if [ ! -s "$gcb_d/BOT-INBOX.md" ]; then
  # Also look for claims left behind by a hook that was killed mid-delivery.
  for gcb_f in "$gcb_d"/.gcb-inbox-*.tmp; do
    [ -e "$gcb_f" ] && break
    [ $gcb_print = 1 ] && echo "No new reply from Grok Bot."
    exit 0
  done
fi

# ---- slow path: there is something to deliver ----
GCB_LIB_DIR=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" 2>/dev/null && pwd) || exit 0
. "$GCB_LIB_DIR/gcb-common.sh" 2>/dev/null || exit 0
if ! gcb_detect_json; then   # leave the inbox untouched if we cannot emit JSON
  [ $gcb_print = 1 ] && echo "GCB: python3 not found; the reply stays in BOT-INBOX.md."
  exit 0
fi

now=$(date +%s)
claims=()

# Re-claim stale claims (name holds the claim time; hooks time out after 10 s).
for f in "$gcb_d"/.gcb-inbox-*.tmp; do
  [ -e "$f" ] || continue
  b=${f##*/}; t=${b#.gcb-inbox-}; t=${t%%-*}
  case "$t" in ''|*[!0-9]*) continue ;; esac
  if [ $((now - t)) -ge 120 ]; then
    n="$gcb_d/.gcb-inbox-$now-$$-$RANDOM.tmp"
    mv -f -- "$f" "$n" 2>/dev/null && claims+=("$n")
  fi
done

# Atomically claim the inbox: rename(2) succeeds for exactly one process.
# Anything Grok writes after this lands in a fresh BOT-INBOX.md.
if [ -s "$gcb_d/BOT-INBOX.md" ]; then
  n="$gcb_d/.gcb-inbox-$now-$$-$RANDOM.tmp"
  mv -f -- "$gcb_d/BOT-INBOX.md" "$n" 2>/dev/null && claims+=("$n")
  # Leave an empty inbox behind, so a routine that checks "does BOT-INBOX.md exist?" never sees it missing.
  [ -e "$gcb_d/BOT-INBOX.md" ] || : > "$gcb_d/BOT-INBOX.md" 2>/dev/null || true
fi
if [ ${#claims[@]} -eq 0 ]; then
  [ $gcb_print = 1 ] && echo "No new reply from Grok Bot."
  exit 0
fi

# Let an append that was already in flight during the rename finish.
for f in "${claims[@]}"; do
  prev=-1; i=0
  while [ $i -lt 20 ]; do
    cur=$(wc -c < "$f" 2>/dev/null | tr -d ' ')
    [ "$cur" = "$prev" ] && break
    prev=$cur; i=$((i + 1))
    sleep 0.05
  done
done

if [ $gcb_print = 1 ]; then
  gcb_json deliver --print "$gcb_d" "${claims[@]}" </dev/null
else
  gcb_json deliver "$gcb_d" "${claims[@]}"
fi
exit 0
