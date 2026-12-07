#!/usr/bin/env bash
# Grok Claude Bridge (GCB) - Claude Code hook (UserPromptSubmit + PostToolUse).
# Delivers BOT-INBOX.md to Claude exactly once as hookSpecificOutput.additionalContext.
# Fast path: no inbox text -> exit 0 at once, no output, no child processes.

gcb_d="${CLAUDE_PROJECT_DIR:-$PWD}"
if [ ! -s "$gcb_d/BOT-INBOX.md" ]; then
  # Also look for claims left behind by a hook that was killed mid-delivery.
  for gcb_f in "$gcb_d"/.gcb-inbox-*.tmp; do
    [ -e "$gcb_f" ] && break
    exit 0
  done
fi

# ---- slow path: there is something to deliver ----
GCB_LIB_DIR=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" 2>/dev/null && pwd) || exit 0
. "$GCB_LIB_DIR/gcb-common.sh" 2>/dev/null || exit 0
gcb_detect_json || exit 0   # leave the inbox untouched if we cannot emit JSON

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
[ ${#claims[@]} -gt 0 ] || exit 0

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

gcb_json deliver "$gcb_d" "${claims[@]}"
exit 0
