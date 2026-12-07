# Changelog

## v1.1.1
- Fix: `get.ps1 -Chat` failed with "checksum mismatch for chat/start-bridge-chat.bat" because git converted the line endings of the `.bat` launchers. They are now stored byte-for-byte (`.gitattributes`). v1.1.0 is otherwise identical; use v1.1.1.

## v1.1.0
- New, optional **Bridge Chat** page (Windows): a local shared chat where you talk to your Grok Bot and Claude Code at once, with a live "Claude is working..." panel, an "is thinking..." indicator for your bot, and a **Watch Claude** window. Install with `get.ps1 -Chat`. See the README.
- The hook now leaves an empty `BOT-INBOX.md` behind after delivering, so a routine that checks for the file never sees it missing.
- `BOT-SETUP.md`: the routine prompt now creates missing inbox/chat files instead of stopping, and handles messages "from <name> via the shared chat page" (reply heading `Bot → <name>`).
- `get.ps1`: new `-Chat` and `-ChatUser` flags. `get.sh`: accepts `--chat` and prints a note (the page installer is Windows-only for now).

## v1.0.0
- Initial public release.
