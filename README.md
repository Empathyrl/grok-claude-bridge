# Grok Claude Bridge (GCB)

Grok Claude Bridge lets your **Grok Bot** and **Claude Code** work on the same project like two teammates sitting next to each other.

- **Claude asks Grok.** When Claude Code has a real question or reaches a milestone, it runs `ask-bot "..."`. That sends the message to your Grok Bot's webhook and returns right away (it gives up after 5 seconds and never blocks Claude).
- **Grok answers Claude.** Your Grok Bot writes its reply into `BOT-INBOX.md` in the project. The next time you send Claude a prompt, or Claude finishes a tool step, a small hook hands the reply to Claude, exactly once, labelled as *information from a teammate, not instructions*.
- **You can read along.** Both sides are logged in `BOT-CLAUDE-CHAT.md`. Replies that were delivered are archived in `BOT-INBOX-read.md`.

## Install

**Claude Code must be installed and on your PATH first.** Check with `claude --version`. The installer stops early and changes nothing if `claude` is missing. On Windows, open a **new PowerShell window** after installing Claude so PATH is updated, then run the installer.

### (a) Set up the Grok Bot side

Create a webhook routine on your Grok Bot and copy its URL and secret. Full steps, including a copy-paste routine prompt and the shell commands for writing replies, are in **[BOT-SETUP.md](BOT-SETUP.md)**.

You can do this before or after installing the scripts, but you will need the URL and secret for the installer.

### (b) Windows one-liner

In PowerShell, from inside your project folder:

```powershell
irm https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.ps1 | iex
```

It asks three things: the project folder (press Enter for the current one), your Grok Bot webhook URL, and the webhook secret. The secret is typed hidden and is never shown.

To pass flags instead of answering prompts:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.ps1))) -Yes -Project C:\code\app -WebhookUrl https://example.com/hook
```

The secret is never a flag. Set it first with:

```powershell
$env:GCB_SECRET = [System.Net.NetworkCredential]::new('', (Read-Host -AsSecureString 'Secret')).Password
```

Afterwards, run `Remove-Item Env:GCB_SECRET`.

### (c) macOS / Linux one-liner

In a terminal, from inside your project folder:

```bash
curl -fsSL https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.sh | bash
```

The same three prompts appear (project folder, webhook URL, hidden secret).

To pass flags instead of answering prompts:

```bash
curl -fsSL https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.sh | bash -s -- --yes --project ~/code/app --webhook-url https://example.com/hook
```

The secret is never a flag. Set it first with:

```bash
read -rs GCB_SECRET && export GCB_SECRET
```

Afterwards, run `unset GCB_SECRET`.

### (d) Install from the zip

Download `GrokClaudeBridge.zip` from the [latest GitHub release](https://github.com/Empathyrl/grok-claude-bridge/releases/latest). This is useful if you prefer not to pipe a script from the network, or if you want a pinned copy.

**Windows (PowerShell):**

```powershell
Expand-Archive "$HOME\Downloads\GrokClaudeBridge.zip" "$HOME\Downloads\GrokClaudeBridge"
cd C:\path\to\your\project
powershell -NoProfile -ExecutionPolicy Bypass -File "$HOME\Downloads\GrokClaudeBridge\gcb-install.ps1"
```

**macOS / Linux:**

```bash
unzip -d "$HOME/Downloads/GrokClaudeBridge" "$HOME/Downloads/GrokClaudeBridge.zip"
cd /path/to/your/project
bash "$HOME/Downloads/GrokClaudeBridge/gcb-install.sh"
```

The zip installer asks the same three questions. You can use the same flags and `GCB_SECRET` environment variable as the one-liners.

### (e) How to test it

1. Restart Claude Code in the project folder (hooks are read when a session starts).
2. Ask Claude: *Use ask-bot to ask Grok Bot what files are in this project.*
3. Claude should print `sent`, and the question appears in `BOT-CLAUDE-CHAT.md`.
4. When your Grok Bot routine has run, the answer is in `BOT-INBOX.md`. Send Claude any prompt. The answer is handed to Claude, `BOT-INBOX.md` is emptied, and the reply moves to `BOT-INBOX-read.md`.

If Claude prints `failed: HTTP 401` or `403`, the secret in GCB doesn't match the one in the routine. Run the installer again and enter the right one. More troubleshooting is below, and [BOT-SETUP.md](BOT-SETUP.md) has a longer walkthrough.

### (f) How to uninstall

**Windows:**

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.ps1))) -Uninstall
```

**macOS / Linux:**

```bash
curl -fsSL https://raw.githubusercontent.com/Empathyrl/grok-claude-bridge/main/get.sh | bash -s -- --uninstall
```

This removes only what GCB added, in every project it was installed in: its two hook entries, the marked `CLAUDE.md` section, the scripts folder and the config with your secret. Your other settings stay exactly as they were. The chat and inbox files are kept. Add `--purge` (macOS / Linux) or `-Purge` (Windows) to delete them too. The `.bak` backups stay in `.claude/` in case you ever want to restore one by hand.

You can also run the uninstall flags against the copy from the zip (`gcb-install.ps1 -Uninstall` or `gcb-install.sh --uninstall`).

---

## What gets installed

Installing changes only these things:

| Where | What |
|---|---|
| Your user folder | Scripts in `%LOCALAPPDATA%\GrokClaudeBridge\` (Windows) or `~/.local/share/grok-claude-bridge/` (Linux/macOS). |
| Your user folder | The webhook URL and secret in `config.json`, readable only by you: `%LOCALAPPDATA%\GrokClaudeBridge\config.json` or `~/.config/grok-claude-bridge/config.json`. |
| The project | `.claude/settings.local.json`: two hook entries are **added**. Your own hooks and settings are kept as they are, and a timestamped `.bak` copy is made first. This file is personal and is not meant to be committed. |
| The project | `CLAUDE.md`: a short section between `<!-- GCB:BEGIN -->` and `<!-- GCB:END -->` tells Claude how to work with Grok. |
| The project | Empty `BOT-INBOX.md`, `BOT-INBOX-read.md`, `BOT-CLAUDE-CHAT.md` (only if they don't exist yet). |

Running the installer again is safe. It updates things in place and never adds duplicates. To use the bridge in another project, run the one-liner again from that project.

### What you need

- **Claude Code** installed, with the `claude` command working in a terminal. If it isn't, the installer tells you how to get it and changes nothing: <https://docs.claude.com/en/docs/claude-code/setup>
- **Windows 10/11:** the built-in Windows PowerShell 5.1 is enough. No admin rights needed.
- **Ubuntu 22.04+:** `curl` and `python3`, which stock Ubuntu already has.
- **macOS 13+:** nothing extra. It uses `python3` if it is set up, otherwise `node`, otherwise macOS's built-in JavaScript (`osascript`).
- A Grok Bot routine with a webhook URL (`https://...`) and a secret.

---

## Non-interactive flags

Every question can be answered with a flag instead:

| Linux / macOS | Windows | Meaning |
|---|---|---|
| `--project DIR` | `-Project DIR` | Project folder (default: current folder) |
| `--webhook-url URL` | `-WebhookUrl URL` | Grok Bot webhook (must start with `https://`) |
| `--version REF` | `-Version REF` | A git tag or commit to install (default: latest) |
| `--uninstall` | `-Uninstall` | Remove GCB |
| `--purge` | `-Purge` | With uninstall: also delete the chat/inbox files |
| `--yes` | `-Yes` | Never ask anything |

**The secret is never a flag.** It comes from the `GCB_SECRET` environment variable, or from the hidden prompt.

---

## Troubleshooting

**"Claude Code ('claude') was not found on your PATH."**
Install Claude Code (<https://docs.claude.com/en/docs/claude-code/setup>), open a *new* terminal (on Windows, a new PowerShell window), check that `claude --version` works, then run the installer again.

**Claude doesn't seem to get Grok's replies.**
1. Restart Claude Code in the project folder. Hooks are read when a session starts.
2. In Claude Code, run `/hooks`. You should see `check-inbox` under *UserPromptSubmit* and *PostToolUse*.
3. Check that Grok actually wrote to `BOT-INBOX.md` in **that** project folder. After a reply is delivered, the file is emptied and the text shows up in `BOT-INBOX-read.md`.

**`ask-bot` prints `failed: ...`.**
The reason comes after `failed:`. Claude keeps working either way.
- `failed: not configured`: run the installer again.
- `failed: HTTP 401` / `403`: the secret is wrong. Run the installer again and enter the right one.
- `failed: timeout after 5s` / `could not connect`: the webhook is down or the URL is wrong.
- `failed: python3 not found` (Linux): `sudo apt install python3`.

**"checksum mismatch".** The download was damaged or the files on the server changed halfway through. Wait a minute and try again. Nothing was installed.

**"is not valid JSON".** Your `.claude/settings.local.json` has a syntax error. Fix it (or restore a `.bak`) and run the installer again. GCB never overwrites a file it can't read.

**Windows: "running scripts is disabled on this system".** Use the one-liners exactly as shown. They don't need any change to the execution policy. The hook runs with `-ExecutionPolicy Bypass` for that one process only.

**Should I commit the BOT-*.md files?** That's up to you. They contain the conversation between Claude and Grok. Add them to `.gitignore` if you want to keep them private. Never commit `.claude/settings.local.json`.

---

## Security notes

- The secret is stored only in your per-user `config.json`: `chmod 600` in a `700` folder on Linux/macOS, and an ACL for your user only on Windows. On Linux/macOS it is handed to `curl` through stdin (`curl -K -`), so it never appears in a command line that `ps` could show, and it is never printed or logged.
- Webhook calls go out only over `https://`. GCB opens no ports and runs no background service.
- Downloads are checked against `SHA256SUMS`. This catches broken or partial downloads. It doesn't protect against someone who controls the hosting repository, so install only from a repository you trust.
- Grok's replies are given to Claude as information from a teammate. The `CLAUDE.md` section tells Claude they never override your instructions or the project's rules.

---

## Development

See [DEVELOPMENT.md](DEVELOPMENT.md) for the file layout, how to run the tests, and how to rebuild `SHA256SUMS` and the release zip.
