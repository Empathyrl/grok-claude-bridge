#!/usr/bin/env bash
# Grok Claude Bridge (GCB) - bootstrap for Linux and macOS.
#   curl -fsSL https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.sh | bash -s -- --yes --project ~/code/app --webhook-url https://...
# Flags: --project DIR  --webhook-url URL  --version REF  --chat  --uninstall [--purge]  --yes
# --chat is accepted for parity with get.ps1; the Bridge Chat page is Windows-only for now, so here it only prints a note.
# The secret comes only from the GCB_SECRET environment variable or a hidden prompt.
# All prompts read from /dev/tty, because stdin is this script itself.
#
# Everything is inside one function that is called on the last line, so a
# partially downloaded script never runs.

gcb_bootstrap() {
  local placeholder base version="" uninstall=0 a prev="" tmp f want got sums want_chat=0 skip=0 passthru
  passthru=()
  placeholder="REPO_RAW""_BASE"
  base="${GCB_BASE_URL:-https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main}"

  for a in "$@"; do
    # --chat / --chat-user NAME are handled here (Windows-only feature) and not passed on.
    if [ $skip = 1 ]; then skip=0; continue; fi
    case "$a" in
      --chat) want_chat=1; continue ;;
      --chat-user) skip=1; continue ;;
      --chat-user=*) continue ;;
    esac
    passthru+=("$a")
    case "$prev" in --version) version="$a" ;; esac
    case "$a" in
      --version=*) version="${a#*=}" ;;
      --uninstall) uninstall=1 ;;
      -h|--help) version="" ;;
    esac
    prev="$a"
  done

  if [ "$base" = "$placeholder" ]; then
    echo "GCB error: this copy of get.sh still contains the placeholder $placeholder." >&2
    echo "The person hosting GCB must replace it with the raw URL of their repository." >&2
    return 1
  fi
  base="${base%/}"
  case "$base" in
    https://*) ;;
    http://127.0.0.1:*|http://127.0.0.1/*|http://localhost:*|http://localhost/*) ;;  # local tests only
    *) echo "GCB error: download URL must start with https://" >&2; return 1 ;;
  esac
  if [ -n "$version" ] && [ "$version" != "latest" ]; then
    case "$version" in
      *[!A-Za-z0-9._-]*|.*) echo "GCB error: --version must be a git tag or commit id" >&2; return 1 ;;
    esac
    base="${base%/*}/$version"   # The download base URL ends with the branch; swap it for the pinned ref
  fi

  case " $* " in *" -h "*|*" --help "*) ;; *)
    if [ $uninstall = 0 ] && ! command -v claude >/dev/null 2>&1; then
      echo "Claude Code ('claude') was not found on your PATH."
      echo "Install it first: https://docs.claude.com/en/docs/claude-code/setup"
      echo "Then open a new terminal and run this installer again. Nothing was changed."
      return 1
    fi
  esac
  if ! command -v curl >/dev/null 2>&1; then echo "GCB error: curl is required" >&2; return 1; fi

  tmp=$(mktemp -d "${TMPDIR:-/tmp}/gcb.XXXXXX") || { echo "GCB error: cannot create a temp folder" >&2; return 1; }
  # shellcheck disable=SC2064
  trap "rm -rf '$tmp'" EXIT

  echo "Downloading Grok Claude Bridge from $base ..."
  if ! curl -q -fsSL --proto '=https,http' --max-time 60 -o "$tmp/SHA256SUMS" "$base/SHA256SUMS"; then
    echo "GCB error: could not download SHA256SUMS" >&2; return 1
  fi
  for f in ask-bot.sh check-inbox.sh watch-inbox.sh gcb-common.sh gcb-install.sh gcb-json.py gcb-json.js; do
    if ! curl -q -fsSL --proto '=https,http' --max-time 60 -o "$tmp/$f" "$base/$f"; then
      echo "GCB error: could not download $f" >&2; return 1
    fi
    want=$(awk -v n="$f" '$2 == n || $2 == "*" n { print tolower($1); exit }' "$tmp/SHA256SUMS")
    if command -v sha256sum >/dev/null 2>&1; then
      got=$(sha256sum "$tmp/$f" | awk '{ print $1 }')
    else
      got=$(shasum -a 256 "$tmp/$f" | awk '{ print $1 }')
    fi
    if [ -z "$want" ] || [ "$want" != "$got" ]; then
      echo "GCB error: checksum mismatch for $f. Nothing was installed." >&2; return 1
    fi
  done
  echo "Checksums OK."

  bash "$tmp/gcb-install.sh" --source-dir "$tmp" ${passthru[@]+"${passthru[@]}"}
  if [ $want_chat = 1 ]; then
    echo
    echo "Note: the optional Bridge Chat page installs from the Windows installer only (get.ps1 -Chat)."
    echo "On Linux/macOS you can still run it by hand: download the release zip and run"
    echo "  python3 chat/bridge_chat.py   (see chat/README.md)."
  fi
}

gcb_bootstrap "$@"
