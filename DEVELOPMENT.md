# Development notes

## Files

| File | Purpose |
|---|---|
| `get.sh` / `get.ps1` | Bootstraps for the one-liners. They check for `claude`, download the payload, verify it against `SHA256SUMS`, then start the installer. `get.sh` reads every prompt from `/dev/tty`. `get.ps1` loads the installer as a script block, so it works under the default execution policy, without admin rights, and never `exit`s the user's PowerShell. |
| `gcb-install.sh` / `gcb-install.ps1` | Install, update and uninstall logic. Install saves the config (600/700, or a user-only ACL), backs up and merges `.claude/settings.local.json`, upserts the `CLAUDE.md` block between `<!-- GCB:BEGIN -->` / `<!-- GCB:END -->`, creates the BOT-*.md files only if missing, and records the project for uninstall. Uninstall removes only what GCB added, keeps the chat/inbox files unless `--purge`, and keeps the `.bak` backups. |
| `ask-bot.sh` / `ask-bot.ps1` | Claude → Grok. POSTs `{"text":"ASK: …","project":"<abs path>"}` with `Authorization: Bearer`. 5 s total budget, always exits 0, prints `sent` or `failed: <reason>`, and appends `### [ts] Claude → Bot` to BOT-CLAUDE-CHAT.md. The message can be an argument or come on stdin. |
| `watch-inbox.sh` / `watch-inbox.ps1` | Background watcher registered on SessionStart and Stop with `"asyncRewake": true`. It checks the size of BOT-INBOX.md every 2 s; when a new, settled reply appears it exits 2 with a short notice on stderr, which wakes Claude even when the session is idle. It never reads out or claims the reply (the notice tells Claude to run `check-inbox --print`). One watcher per session (lock `.gcb-watch-<session>.lock`/`.pid`); `.gcb-watch-notified` stops repeat wakes for the same text. It quits after `GCB_WATCH_SECONDS` (3540), when Claude Code exits, when GCB is uninstalled, or at once when `GCB_NO_WATCH=1` (set by Bridge Chat for its own runs). |
| `check-inbox.sh` / `check-inbox.ps1` | Grok → Claude hook for UserPromptSubmit and PostToolUse. With `--print [PROJECT]` / `-Print -Project` it prints the reply as plain text instead (used after a wake-up). The fast no-op path starts no child process. Otherwise it atomically renames BOT-INBOX.md to a claim file, waits for any in-flight append to settle, emits `hookSpecificOutput.additionalContext`, archives to BOT-INBOX-read.md, logs to the chat, and deletes the claim. Stale claims from a killed hook are recovered. |
| `gcb-common.sh`, `gcb-json.py`, `gcb-json.js` | JSON on Linux/macOS without jq: `python3`, then `node`, then macOS `osascript -l JavaScript` (JXA). Rewrites keep key order, indent style, CRLF, BOM and the trailing newline, so uninstall restores the original bytes. |
| `chat-install.ps1` | Windows installer for the optional Bridge Chat page (v1.1.0). `get.ps1 -Chat` downloads it plus the `chat/` files (all verified against `SHA256SUMS`) and runs it as a script block after the normal install. It copies the page to `%LOCALAPPDATA%\GrokClaudeBridge-Chat`, writes `chat.json` (`project`, `user`, `bot`), and runs `create-shortcut.ps1` in a child `powershell -ExecutionPolicy Bypass`. `-Uninstall` removes the folder and the two desktop shortcuts. |
| `chat/` | The Bridge Chat page: `bridge_chat.py` (Python 3 stdlib web app on 127.0.0.1:8790), `stream_fmt.py` (turns `claude -p --output-format stream-json` into readable lines), `watch-claude.ps1` (tails the run log in a Windows Terminal window), `start-bridge-chat.bat`, `watch-claude.bat`, `create-shortcut.ps1`, `README.md`, and `test_bridge_chat.py`. |
| `SHA256SUMS`, `tools/build.sh` | Checksum manifest of the payload, and the script that regenerates it plus the release zip. |
| `README.md`, `BOT-SETUP.md` | Install, uninstall, flags, troubleshooting, and Grok-side setup with a copy-paste routine prompt. |
| `tests/` | `run_tests.py` and `gcb_testlib.py` (stdlib only: mock webhook, hanging socket, static file server, all on 127.0.0.1 with random ports, plus a PTY driver) and `ps51_compat.ps1` (AST check). |

### Hook JSON written to `.claude/settings.local.json`

Shape checked against the current hooks docs (code.claude.com/docs/en/hooks): UserPromptSubmit takes no matcher, `"*"` matches every tool, and `hookSpecificOutput.additionalContext` works for both events. Plain stdout is **not** passed to Claude for PostToolUse, so the hook always emits JSON.

```json
"UserPromptSubmit": [ …your groups…, {"hooks":[{"type":"command","command":"bash '<home>/.local/share/grok-claude-bridge/check-inbox.sh'","timeout":10}]} ],
"PostToolUse":      [ …your groups…, {"matcher":"*","hooks":[{"type":"command","command":"<same>","timeout":10}]} ],
"SessionStart":     [ …your groups…, {"hooks":[{"type":"command","command":"bash '<home>/.local/share/grok-claude-bridge/watch-inbox.sh'","asyncRewake":true,"timeout":3600}]} ],
"Stop":             [ …your groups…, {"hooks":[{"type":"command","command":"<same watcher>","asyncRewake":true,"timeout":3600}]} ]
```

`asyncRewake` runs the hook in the background; exit code 2 wakes Claude (even when idle) and shows the hook's stderr to it. The watcher starts on SessionStart and is restarted after every turn by Stop, so it covers about an hour after Claude's last turn.

On Windows the command is `powershell -NoProfile -ExecutionPolicy Bypass -File "<%LOCALAPPDATA%>\GrokClaudeBridge\check-inbox.ps1"`.

## Building

From the repository root:

```bash
bash tools/build.sh
```

This regenerates `SHA256SUMS` (the payload files the bootstraps verify) and writes `dist/GrokClaudeBridge.zip`. Run it again whenever you change a payload script. The zip is attached to GitHub releases; `dist/` is not committed.

The one-liners download from:

`https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main`

`--version` / `-Version` replaces the last part of that URL (the branch name `main`) with a git tag or commit.

## Tests

```bash
python3 tests/run_tests.py
python3 chat/test_bridge_chat.py      # Bridge Chat page (py -3 on Windows); fake webhook and fake claude, no network
```

Python 3 stdlib only. PowerShell tests run if `pwsh` is installed. Tests start only local mock servers on 127.0.0.1; they do not call a real webhook.

A previous run on Ubuntu 24.04 with bash 5.2, Python 3.13, node 22, curl 8.5 and pwsh 7.7.0 reported:

```
TOTAL: 29  PASS: 25  FAIL: 0  NOT RUN: 4
```

The four tests that were not run need other machines or a live Claude Code login:

- **T9a: real Windows / PowerShell 5.1.** There is no Windows host in that run. Not tested: the Windows ACL call (`Set-Acl`), the 5.1 runtime itself, and the Windows hook no-op time. As a reference only, pwsh 7 on Linux took a median of 397 ms. Expect PowerShell start-up to dominate on Windows too. On a Windows machine, measure it with `Measure-Command { powershell -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\GrokClaudeBridge\check-inbox.ps1" }` in a folder with an empty BOT-INBOX.md.
- **T9b: macOS JXA.** `osascript` exists only on macOS. JXA shares all its logic with `gcb-json.js`, which is tested under node. Only the small Objective-C I/O layer is untested.
- **T9c: bash 3.2.** Only a lint for bash 4+ features was done.
- **T9d: a live Claude Code session.** It needs a logged-in session. The hook output shape comes from the docs and is checked in T3a; the watcher's exit codes and notice are checked in T10a-e, but an idle session actually being woken by `asyncRewake` was not observed.

The PowerShell scripts in that run executed under pwsh 7 on Linux. Windows PowerShell 5.1 is covered by the static AST check in T0d.

## Design decisions

- **Wake-up watcher (v1.2.0).** Grok → Claude used to wait for your next prompt or Claude's next tool step. The watcher wakes Claude within about 3 s instead. It only signals; delivery still goes through the exactly-once claim in `check-inbox`, so a leftover or duplicate watcher can never lose or double a reply. Claude → Grok needs nothing new: `ask-bot` already calls the webhook right away.
- **The hook leaves an empty `BOT-INBOX.md` behind (v1.1.0).** After the atomic claim (rename), the hook recreates an empty inbox, because a routine that checks "does `BOT-INBOX.md` exist?" used to drop replies in the instant the file was missing. `BOT-SETUP.md` also tells the routine to create a missing file. The chat page additionally recreates an empty inbox once a second.
- **Bridge Chat is separate from the bridge.** It lives in `chat/`, installs to its own folder (`GrokClaudeBridge-Chat`), and reuses only the webhook config and the chat/inbox files. Removing it never touches the bridge. It adds no dependencies (Python stdlib only).
- **Bridge Chat guards.** One Claude run at a time; messages that arrive during a run are coalesced into one follow-up run; only a message typed in the page can start a webhook call or a run, so Ava/Claude replies can never trigger each other. Each nudge runs `claude -p` in a dedicated session (`--session-id`, then `--resume`) with read-only tools. The server binds to 127.0.0.1 only and checks Host and Origin on every request.
- **Why the Watch window uses `wt -w new`.** From a service-like parent process a plain `Start-Process powershell` can end up in a hidden or minimized console; `wt.exe -w new` reliably opens a visible window on the interactive desktop.

- **Plain http only for loopback.** `ask-bot` accepts plain `http://` only for 127.0.0.1/localhost, so the tests can use local mocks. The installer accepts `https://` only.
- **Test-only download override.** The `GCB_BASE_URL` environment variable overrides the download base, so tests can use the local file server.
- **Pinned versions.** `--version` replaces the last part of the raw URL (the branch) with the tag or commit.
- **Uninstall covers every project.** Uninstall cleans every project recorded in `projects.txt` (paths only, no secrets), because deleting the shared scripts would otherwise leave hooks pointing at nothing.
- **Chat transcript duplication.** Both the Grok routine and the hook would otherwise write `### [ts] Bot → Claude` to BOT-CLAUDE-CHAT.md. To avoid repeating the reply in the chat, the hook's entry is a short "(reply delivered to Claude Code)" line. The full text is in BOT-INBOX-read.md.
- **Context size cap.** Replies longer than 9,000 characters are cut in the context (Claude Code caps it at 10,000) with a pointer to BOT-INBOX-read.md.
- **Delivery race window.** On Linux/macOS, a Grok write that opens the inbox *before* the rename but writes more than about 50 ms *after* it, with nothing written in between, could still be lost. The hook keeps checking until the file size stops changing (50 ms steps, up to 1 s). BOT-SETUP.md tells the routine to append each reply in one write, which keeps this window negligible. On Windows the rename simply fails while Grok has the file open, and the hook retries next time.
- **Settings edge cases.** If a settings file had an empty `"hooks": {}` or an empty event list before install, uninstall drops that empty key. Everything else is restored byte for byte.
