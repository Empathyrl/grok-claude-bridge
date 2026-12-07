#!/usr/bin/env bash
# Regenerate SHA256SUMS and dist/GrokClaudeBridge.zip. Run from anywhere.
# Run it again whenever you change a payload script, because the bootstraps
# refuse files whose checksum differs.
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"

payload="ask-bot.ps1 ask-bot.sh check-inbox.ps1 check-inbox.sh watch-inbox.ps1 watch-inbox.sh gcb-common.sh gcb-install.ps1 gcb-install.sh gcb-json.js gcb-json.py"
# Optional Bridge Chat page (v1.1.0): downloaded by get.ps1 -Chat, so its files are checksummed too.
chat_payload="chat-install.ps1 chat/bridge_chat.py chat/stream_fmt.py chat/watch-claude.ps1 chat/start-bridge-chat.bat chat/watch-claude.bat chat/create-shortcut.ps1 chat/README.md"
if command -v sha256sum >/dev/null 2>&1; then sum="sha256sum"; else sum="shasum -a 256"; fi
# shellcheck disable=SC2086
$sum $payload $chat_payload > SHA256SUMS
echo "Wrote SHA256SUMS"

rm -rf dist
mkdir -p dist
files=""
for f in get.ps1 get.sh $payload $chat_payload chat/test_bridge_chat.py SHA256SUMS README.md BOT-SETUP.md DEVELOPMENT.md LICENSE tools/build.sh; do
  if [ -f "$f" ]; then files="$files $f"; else echo "warning: $f missing, not zipped" >&2; fi
done
tests=$(find tests -type f \( -name '*.py' -o -name '*.ps1' -o -name '*.sh' \) ! -path '*/__pycache__/*' | sort)
# shellcheck disable=SC2086
if command -v zip >/dev/null 2>&1; then
  zip -q -X dist/GrokClaudeBridge.zip $files $tests
else
  # Fallback when the zip CLI is not installed (same file set, deflated).
  python3 -c '
import sys, zipfile
files = [p for arg in sys.argv[1:] for p in arg.split() if p]
with zipfile.ZipFile("dist/GrokClaudeBridge.zip", "w", compression=zipfile.ZIP_DEFLATED) as z:
    for f in files:
        z.write(f)
' $files $tests
fi
echo "Wrote dist/GrokClaudeBridge.zip"
