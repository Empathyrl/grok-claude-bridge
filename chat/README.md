# Bridge Chat

A small local chat page for the **Grok Claude Bridge**. You type one message, and both your **Grok bot** (through the bridge webhook) and **Claude Code** (running in your project folder) get it. Their replies show up in the same thread. The page is a live view of `BOT-CLAUDE-CHAT.md` in your project.

Python standard library only. Nothing is installed, and nothing listens beyond `127.0.0.1`.

## Requirements
- Python 3.10 or newer (`py -3` or `python` on Windows, `python3` on Linux/macOS)
- [Claude Code](https://docs.claude.com/en/docs/claude-code) (`claude` on your PATH, or in `~/.local/bin`)
- The Grok Claude Bridge installed in your project, with a webhook URL and secret configured

## Configuration
For each setting, the first source that has a value wins.

| Setting | 1. Environment variable | 2. `chat.json` key | 3. Fallback |
|---|---|---|---|
| Project folder | `BRIDGE_CHAT_PROJECT` | `project` | First non-empty line of the bridge's `projects.txt`: `%LOCALAPPDATA%\GrokClaudeBridge\projects.txt` (Windows) or `~/.local/share/grok-claude-bridge/projects.txt` (Linux/macOS). If none of these is set, Bridge Chat stops and explains how to set it. |
| Your display name | `BRIDGE_CHAT_USER` | `user` | First word of your OS user name, capitalised (`pat.smith` becomes `Pat`) |
| Bot display name | `BRIDGE_CHAT_BOT` | `bot` | `Grok Bot` |
| Webhook config | `BRIDGE_CHAT_CONFIG` | (none) | The bridge's `config.json` (`webhook_url`, `secret`): `%LOCALAPPDATA%\GrokClaudeBridge\config.json` on Windows. On Linux/macOS it uses `~/.config/grok-claude-bridge/config.json`, or `~/.local/share/grok-claude-bridge/config.json` if only that one exists. |
| Port | `BRIDGE_CHAT_PORT` (or `--port N`) | (none) | `8790` |

`chat.json` goes next to `bridge_chat.py`. Every key is optional, and a relative `project` path is read relative to that folder:

```json
{
  "project": "C:/path/to/your/project",
  "user": "Pat",
  "bot": "Grok Bot"
}
```

Display names are one line, at most 40 characters. Arrows, `#` and brackets are removed. A user name of `Claude`, `Bot`, `System` or `Grok` is ignored, because it would make the chat headers ambiguous.

## Open it
- **Windows:** double-click `start-bridge-chat.bat`. It tries `py -3` first, then `python`. For Desktop shortcuts, run `create-shortcut.ps1` once (right-click, then **Run with PowerShell**). That creates **Bridge Chat** and **Bridge Chat - Watch Claude**. Both work from whatever folder you put Bridge Chat in, and running the script again updates them without making duplicates.
- **Any OS:** `python3 bridge_chat.py --open` (or `py -3 bridge_chat.py --open`).
- The page is at http://127.0.0.1:8790. If Bridge Chat is already running, starting it again just opens the page.

## Message flow
When you press Send (`POST /api/send`), with `<User>` being your display name:
1. The message goes into `BOT-CLAUDE-CHAT.md` as `### [UTC] <User> → Claude & Bot`.
2. It goes into `BOT-INBOX.md` as `### [stamp] <User> (shared chat)`, where Claude's bridge hook picks it up. Bridge Chat recreates an empty `BOT-INBOX.md` whenever the bridge has moved it away.
3. It is POSTed once to the bot webhook as
   `ASK: [FROM <User> via the shared chat page - <User> typed this directly and wants a reply from the bot; answer them directly, short and plain. Reply heading: ### [UTC] Bot → <User>] <message>`.
   The bot writes its own reply into the chat file.
4. One background Claude run answers (`claude -p --verbose --output-format stream-json`, read-only tools, with its own session in `chat_session.json`). The answer goes in as `Claude → <User>`. If the run fails, times out (180 s) or ends without a result, a grey `System → <User>` note says why.

These entries count as the bot: `Bot → Claude`, `Bot → <anyone>`, and anything from `<bot display name>`. Your name matches in any letter case. The bot's bubble is green and yours is blue. Times are shown in your browser's local time.

## Watching it live
- **Claude panel** (above the message box) shows what Claude is doing while it works (READ, RUN, EDIT, SAY, FAIL...). When Claude is idle, the panel folds to one line.
- **"<Bot> is thinking..."** dots appear after the webhook accepts a message (HTTP 2xx). They stay until a real bot entry appears. After 10 minutes they change to "<Bot> hasn't replied yet". This is display only and never sends anything.
- **Watch Claude** (Windows only): a separate console window titled "Claude live - Bridge Chat" that follows `claude-live.log`. Open it with the button on the page, with `watch-claude.bat`, or with the **Bridge Chat - Watch Claude** shortcut. It also opens by itself when a Claude run starts; set `BRIDGE_CHAT_AUTOWATCH=0` to turn that off. On Linux/macOS the page works normally, but `POST /api/watch` answers `{"ok": false, "error": "Watch window is only supported on Windows"}` and the button shows "Windows only". To follow Claude's work there, run `tail -f claude-live.log`.

## Guards
- Only a message you type can start anything. Each message makes at most one webhook POST and at most one Claude run. Replies from Claude or the bot never trigger anything.
- Only one Claude run happens at a time. Messages sent while it is busy are combined into one follow-up run.
- You can send at most one message per second. Empty messages and messages over 8000 characters are rejected.
- The server listens on `127.0.0.1` only. Requests must carry a localhost `Host` header, and a localhost `Origin` header if they send one. POSTs must be JSON. Together these block other websites and DNS rebinding. Only the page and the API are served.
- The webhook secret is read from `config.json` on each send. It is never logged or shown, and it is redacted from error text, logs and the live panel. Redirects are never followed, so the secret can't be forwarded elsewhere.

## Files
| File | Purpose |
|---|---|
| `bridge_chat.py` | Server and page |
| `stream_fmt.py` | Turns Claude's stream-json events into readable lines |
| `start-bridge-chat.bat` | Windows launcher |
| `watch-claude.bat`, `watch-claude.ps1` | Windows live window |
| `create-shortcut.ps1` | Creates the two Desktop shortcuts |
| `test_bridge_chat.py` | Tests (`py -3 test_bridge_chat.py` or `python3 bridge_chat.py --selftest`). They use temp folders, a fake webhook, a fake Claude and a fake window launcher. |
| `chat.json` | Settings (written by `get.ps1 -Chat`; otherwise optional and created by you) |
| `chat_session.json` | Claude session id for the shared chat (created on first use) |
| `bridge_chat.log` | Events and webhook status codes, never message text or secrets |
| `claude-live.log` | Readable lines from every Claude run. When it passes about 500 KB, the oldest half is dropped. |
| `watch.pid` | Process id of the open watch window (safe to delete) |

Test and tuning overrides (`BRIDGE_CHAT_JSON`, `BRIDGE_CHAT_CLAUDE_CMD`, `BRIDGE_CHAT_CLAUDE_TIMEOUT`, `BRIDGE_CHAT_BOT_TIMEOUT`, `BRIDGE_CHAT_RATE_GAP` and others) are listed at the top of `bridge_chat.py`.

## Stop it
Close the "Bridge Chat" console window, or press Ctrl+C in it. You can close the watch window at any time.
