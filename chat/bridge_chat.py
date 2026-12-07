"""Bridge Chat - a small local shared-chat page for you, your Grok bot and Claude Code.

Standard library only. Run:  py -3 bridge_chat.py [--port 8790] [--open]   (python3 on Linux/macOS)
Self-test:                  py -3 bridge_chat.py --selftest

Settings (first match wins):
  project folder   BRIDGE_CHAT_PROJECT > chat.json "project" > first line of the bridge's projects.txt
  your name        BRIDGE_CHAT_USER    > chat.json "user"    > first word of the OS user name
  bot name         BRIDGE_CHAT_BOT     > chat.json "bot"     > "Grok Bot"
  webhook config   BRIDGE_CHAT_CONFIG  > the bridge's config.json (webhook_url, secret)

Other environment overrides (mainly for tests):
  BRIDGE_CHAT_JSON           chat.json location (default: next to this file)
  BRIDGE_CHAT_CLAUDE_CMD     claude command: a JSON list (["py","-3","fake.py"]) or a plain path
  BRIDGE_CHAT_PORT           port (default 8790)
  BRIDGE_CHAT_SESSION_FILE   chat_session.json location (default: next to this file)
  BRIDGE_CHAT_LOG            bridge_chat.log location (default: next to this file)
  BRIDGE_CHAT_CLAUDE_TIMEOUT seconds for one Claude run (default 180)
  BRIDGE_CHAT_LIVE_LOG       claude-live.log location (default: next to this file)
  BRIDGE_CHAT_LIVE_MAX       trim claude-live.log above this many bytes (default 500000)
  BRIDGE_CHAT_WATCH_PID      watch.pid location (default: next to this file)
  BRIDGE_CHAT_WATCH_CMD      command that opens the watch window (JSON list or plain string)
  BRIDGE_CHAT_WATCH_GRACE    seconds after a launch during which no second window opens (default 8)
  BRIDGE_CHAT_AUTOWATCH      1/0: open the watch window when a Claude run starts (default 1)
  BRIDGE_CHAT_BOT_TIMEOUT    seconds to wait for the bot before "hasn't replied yet" (default 600)
  BRIDGE_CHAT_RATE_GAP       minimum seconds between sends (default 1)
"""

import argparse
import collections
import ctypes
import getpass
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
ARROW = "→"
IS_WINDOWS = os.name == "nt"
MAX_TEXT = 8000
MAX_BODY = 64 * 1024
WEBHOOK_TIMEOUT = 10
DEFAULT_BOT = "Grok Bot"
FALLBACK_USER = "User"
WATCH_UNSUPPORTED = "Watch window is only supported on Windows"
# Names that would make chat headers ambiguous; such a user name is ignored.
RESERVED_USER_NAMES = {"claude", "bot", "system", "grok", "grok bot"}

HEADER_RE = re.compile(
    r"^### \[(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)\] (.+?) → (.+?)\s*$")
SYSTEM_NOTE_RE = re.compile(r"^_\(.*\)_$", re.S)


# --------------------------------------------------------------------------- settings

def _env(name, default):
    v = os.environ.get(name)
    return v if v else default


def bridge_data_dir(environ=None):
    """Where the Grok Claude Bridge keeps projects.txt (and config.json on Windows)."""
    environ = os.environ if environ is None else environ
    if IS_WINDOWS:
        base = environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "GrokClaudeBridge")
    return os.path.join(os.path.expanduser("~"), ".local", "share", "grok-claude-bridge")


def default_config_path(environ=None):
    """The bridge's config.json. On Linux/macOS check ~/.config first, then ~/.local/share."""
    environ = os.environ if environ is None else environ
    if IS_WINDOWS:
        return os.path.join(bridge_data_dir(environ), "config.json")
    cands = [os.path.join(os.path.expanduser("~"), ".config", "grok-claude-bridge", "config.json"),
             os.path.join(bridge_data_dir(environ), "config.json")]
    return next((c for c in cands if os.path.exists(c)), cands[0])


def load_chat_json(path):
    """Read chat.json. Returns (dict, error text or None). A missing file is not an error."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}, None
    except Exception as e:
        return {}, "chat.json could not be read (%s) - ignoring it" % type(e).__name__
    if not isinstance(d, dict):
        return {}, "chat.json must hold a JSON object - ignoring it"
    return d, None


def first_project_line(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip().strip('"')
                if line:
                    return line
    except OSError:
        pass
    return None


def resolve_project(environ, chat_cfg, projects_txt):
    """Project folder: env > chat.json "project" > projects.txt. Returns (path or None, source)."""
    v = (environ.get("BRIDGE_CHAT_PROJECT") or "").strip()
    if v:
        return os.path.abspath(os.path.expanduser(v)), "BRIDGE_CHAT_PROJECT"
    v = chat_cfg.get("project")
    if isinstance(v, str) and v.strip():
        return os.path.abspath(os.path.join(HERE, os.path.expanduser(v.strip()))), "chat.json"
    v = first_project_line(projects_txt)
    if v:
        return os.path.abspath(os.path.expanduser(v)), "projects.txt"
    return None, None


def clean_name(s):
    """Make a display name safe for a chat header: one line, no arrow, no brackets, max 40 chars."""
    s = re.sub(r"[\x00-\x1f\x7f→#\[\]<>]", " ", str(s or ""))
    return " ".join(s.split())[:40].strip()


def os_first_name(login=None):
    """First word of the OS user name, title-cased: "pat.smith" -> "Pat"."""
    if login is None:
        try:
            login = getpass.getuser()
        except Exception:
            login = ""
    for part in re.split(r"[._\-\s]+", str(login or "")):
        if part:
            return part[:1].upper() + part[1:].lower()
    return ""


def resolve_user(environ, chat_cfg, login=None):
    """Your display name: env BRIDGE_CHAT_USER > chat.json "user" > OS user name > "User"."""
    for cand in (environ.get("BRIDGE_CHAT_USER"), chat_cfg.get("user"), os_first_name(login)):
        name = clean_name(cand) if isinstance(cand, str) else ""
        if name and name.lower() not in RESERVED_USER_NAMES and not name.lower().startswith("claude"):
            return name
    return FALLBACK_USER


def resolve_bot(environ, chat_cfg):
    """Bot display name: env BRIDGE_CHAT_BOT > chat.json "bot" > "Grok Bot"."""
    for cand in (environ.get("BRIDGE_CHAT_BOT"), chat_cfg.get("bot")):
        name = clean_name(cand) if isinstance(cand, str) else ""
        if name and not name.lower().startswith(("claude", "system")):
            return name
    return DEFAULT_BOT


CHAT_JSON = _env("BRIDGE_CHAT_JSON", os.path.join(HERE, "chat.json"))
CHAT_CFG, CHAT_CFG_ERROR = load_chat_json(CHAT_JSON)
PROJECTS_TXT = os.path.join(bridge_data_dir(), "projects.txt")
_proj, PROJECT_SOURCE = resolve_project(os.environ, CHAT_CFG, PROJECTS_TXT)
PROJECT = _proj or ""
USER_NAME = resolve_user(os.environ, CHAT_CFG)
BOT_NAME = resolve_bot(os.environ, CHAT_CFG)
CONFIG_PATH = _env("BRIDGE_CHAT_CONFIG", default_config_path())
SESSION_FILE = _env("BRIDGE_CHAT_SESSION_FILE", os.path.join(HERE, "chat_session.json"))
LOG_PATH = _env("BRIDGE_CHAT_LOG", os.path.join(HERE, "bridge_chat.log"))
CLAUDE_BIN_DIR = os.path.join(os.path.expanduser("~"), ".local", "bin")

NO_PROJECT_HELP = """Bridge Chat does not know which project folder to use.
Set it in one of these ways (the first one found wins):
  1. Environment variable:  BRIDGE_CHAT_PROJECT=<path to your project folder>
  2. A chat.json file next to bridge_chat.py:  {"project": "<path to your project folder>"}
  3. Install the Grok Claude Bridge in your project; it lists the folder in
     %s""" % PROJECTS_TXT


def _num(name, default):
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return float(default)


CLAUDE_TIMEOUT = _num("BRIDGE_CHAT_CLAUDE_TIMEOUT", 180)
LIVE_LOG = _env("BRIDGE_CHAT_LIVE_LOG", os.path.join(HERE, "claude-live.log"))
LIVE_MAX = int(_num("BRIDGE_CHAT_LIVE_MAX", 500000))
WATCH_PID = _env("BRIDGE_CHAT_WATCH_PID", os.path.join(HERE, "watch.pid"))
WATCH_SCRIPT = os.path.join(HERE, "watch-claude.ps1")
WATCH_TITLE = "Claude live - Bridge Chat"
WATCH_GRACE = _num("BRIDGE_CHAT_WATCH_GRACE", 8)
AUTOWATCH = _env("BRIDGE_CHAT_AUTOWATCH", "1").strip().lower() not in ("0", "false", "no", "off")
BOT_TIMEOUT = _num("BRIDGE_CHAT_BOT_TIMEOUT", 600)
RATE_GAP = _num("BRIDGE_CHAT_RATE_GAP", 1.0)

sys.path.insert(0, HERE)
from stream_fmt import fmt_event, _short  # noqa: E402

# Empty when no project is configured (main() then exits with NO_PROJECT_HELP).
CHAT_PATH = os.path.join(PROJECT, "BOT-CLAUDE-CHAT.md") if PROJECT else ""
INBOX_PATH = os.path.join(PROJECT, "BOT-INBOX.md") if PROJECT else ""


# --------------------------------------------------------------------------- texts with names

def ask_text(message, user=None):
    """The webhook text for the bot. Keeps the leading "ASK:" the bridge expects."""
    user = user or USER_NAME
    return ("ASK: [FROM %s via the shared chat page - %s typed this directly and wants a reply "
            "from the bot; answer them directly, short and plain. Reply heading: ### [UTC] Bot %s %s] %s"
            % (user, user, ARROW, user, message))


def prompt_tail(user=None, bot=None):
    user, bot = user or USER_NAME, bot or BOT_NAME
    return ("Reply to %s directly in 1-5 plain sentences. %s (the Grok bot assistant) got the same "
            "message separately and will answer on its own, so do not ask the bot anything and do NOT "
            "run ask-bot or send anything to the bot. Do not make file changes. Read-only help only."
            % (user, bot))


def find_claude():
    """claude on PATH first, then ~/.local/bin (where the Claude Code installer puts it)."""
    found = shutil.which("claude")
    if found:
        return found
    return os.path.join(CLAUDE_BIN_DIR, "claude.exe" if IS_WINDOWS else "claude")


def claude_cmd():
    raw = os.environ.get("BRIDGE_CHAT_CLAUDE_CMD", "").strip()
    if not raw:
        return [find_claude()]
    if raw.startswith("["):
        return [str(x) for x in json.loads(raw)]
    parts = shlex.split(raw, posix=False)
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]


# --------------------------------------------------------------------------- helpers

_secret_cache = {"s": ""}   # last secret seen, used only for redaction
_log_lock = threading.Lock()
_write_lock = threading.Lock()


def redact(text, secret=None):
    text = str(text)
    for s in (secret, _secret_cache["s"]):
        if s:
            text = text.replace(s, "***")
    return text


def log(msg):
    line = "[%s] %s\n" % (utc_stamp(), redact(msg).replace("\n", " "))
    with _log_lock:
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


def utc_stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def neutralize(text):
    """Normalize newlines and stop a body line from looking like an entry header."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for line in text.split("\n"):
        if line.startswith("### [") and HEADER_RE.match(line):
            line = "\u200b" + line
        out.append(line)
    return "\n".join(out).strip("\n")


def append_bytes(path, data, retries=10, delay=0.1):
    """One write call per append; retry while another process is renaming the file."""
    last = None
    for _ in range(retries):
        try:
            with _write_lock:
                with open(path, "ab") as f:
                    f.write(data)
            return
        except (PermissionError, FileNotFoundError, OSError) as e:
            last = e
            time.sleep(delay)
    raise last


def append_chat(sender_to, body, stamp=None):
    stamp = stamp or utc_stamp()
    entry = "### [%s] %s\n\n%s\n\n" % (stamp, sender_to, neutralize(body))
    append_bytes(CHAT_PATH, entry.encode("utf-8"))
    return stamp


def ensure_inbox():
    """Keep BOT-INBOX.md present (empty). The bridge hook claims the inbox by renaming it, and
    a bot routine can fail when the file is missing, so recreate it as an empty file."""
    try:
        if PROJECT and os.path.isdir(PROJECT) and not os.path.exists(INBOX_PATH):
            with open(INBOX_PATH, "ab"):
                pass
            return True
    except OSError:
        pass
    return False


def _inbox_keeper():
    while True:
        ensure_inbox()
        time.sleep(1.0)


def append_system_note(note):
    note = note.replace("\n", " ").strip()
    return append_chat("System %s %s" % (ARROW, USER_NAME), "_(%s)_" % note)


# --------------------------------------------------------------------------- parsing

def parse_chat(raw, user=None, bot=None):
    """Parse BOT-CLAUDE-CHAT.md bytes into [{id, ts, speaker, text, from, to}]."""
    if not raw:
        return []
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    cut = raw.rfind(b"\n")
    if cut < 0:
        return []
    text = raw[:cut + 1].decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    entries, cur = [], None
    for line in text.split("\n"):
        m = HEADER_RE.match(line)
        if m:
            if cur is not None:
                entries.append(cur)
            cur = {"ts": m.group(1), "from": m.group(2).strip(), "to": m.group(3).strip(), "lines": []}
        elif cur is not None:
            cur["lines"].append(line)
    if cur is not None:
        entries.append(cur)
    out = []
    for i, e in enumerate(entries):
        body = "\n".join(e["lines"]).strip("\n").replace("\u200b### [", "### [")
        out.append({"id": i, "ts": e["ts"], "speaker": speaker_of(e["from"], body, user, bot),
                    "text": body, "from": e["from"], "to": e["to"]})
    return out


def speaker_of(frm, body, user=None, bot=None):
    """"user" (the configured human, any case), "bot", "claude" or "system"."""
    if SYSTEM_NOTE_RE.match(body.strip()):
        return "system"
    f = " ".join(frm.split()).lower()
    if f == (user or USER_NAME).lower():
        return "user"
    if f in ("bot", "grok", "grok bot", (bot or BOT_NAME).lower()):
        return "bot"
    if f.startswith("claude"):
        return "claude"
    return "system"


_parse_cache = {"key": None, "msgs": []}
_parse_lock = threading.Lock()


def read_messages():
    try:
        st = os.stat(CHAT_PATH)
    except OSError:
        return []
    key = (st.st_size, st.st_mtime_ns)
    with _parse_lock:
        if _parse_cache["key"] == key:
            return _parse_cache["msgs"]
        try:
            with open(CHAT_PATH, "rb") as f:
                raw = f.read()
        except OSError:
            return _parse_cache["msgs"]
        msgs = parse_chat(raw)
        _parse_cache["key"], _parse_cache["msgs"] = key, msgs
        return msgs


# --------------------------------------------------------------------------- webhook

class ConfigError(Exception):
    pass


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        raise ConfigError("not configured (config.json missing)")
    except Exception:
        raise ConfigError("config unreadable")
    url = str(cfg.get("webhook_url") or "")
    secret = str(cfg.get("secret") or "")
    if secret:
        _secret_cache["s"] = secret
    is_https = url.startswith("https://") and len(url) > 8
    is_local = re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?(/|$)", url) is not None
    if re.search(r'[\s"\\]', url) or not (is_https or is_local):
        raise ConfigError("webhook URL must start with https://")
    if not secret or "\r" in secret or "\n" in secret:
        raise ConfigError("no secret configured")
    return url, secret, is_local


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):   # never forward the Authorization header elsewhere
        return None


_status_lock = threading.Lock()
_webhook = {"state": "none", "status": None, "detail": "", "at": None}


def set_webhook(**kw):
    with _status_lock:
        _webhook.update(kw)


def webhook_status():
    with _status_lock:
        return dict(_webhook)


def webhook_activity():
    w = webhook_status()
    st = w.get("state")
    if st == "sending":
        last = "sent"
    elif st == "ok":
        last = "HTTP %s" % w.get("status")
    elif st == "failed":
        last = "failed: %s" % (w.get("detail") or "unknown")
    else:
        last = None
    return {"last_status": last, "ts": w.get("at")}


def post_webhook(message, baseline=None):
    secret = None
    try:
        set_webhook(state="sending", status=None, detail="", at=utc_stamp())
        url, secret, is_local = load_config()
        body = json.dumps({"text": ask_text(message), "project": PROJECT},
                          ensure_ascii=True).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": "Bearer " + secret,
            "Content-Type": "application/json",
            "User-Agent": "BridgeChat/1.0",
        })
        handlers = [_NoRedirect()]
        if is_local:
            handlers.append(urllib.request.ProxyHandler({}))
        opener = urllib.request.build_opener(*handlers)
        try:
            with opener.open(req, timeout=WEBHOOK_TIMEOUT) as r:
                code = r.status
        except urllib.error.HTTPError as e:
            code = e.code
            try:
                e.close()
            except Exception:
                pass
        ok = 200 <= code < 300
        set_webhook(state="ok" if ok else "failed", status=code,
                    detail="" if ok else "HTTP %d" % code, at=utc_stamp())
        log("webhook status=%d" % code)
        if ok and baseline is not None:
            bot_add(baseline)
    except ConfigError as e:
        set_webhook(state="failed", status=None, detail=str(e), at=utc_stamp())
        log("webhook not sent: %s" % e)
    except Exception as e:
        reason = redact("%s: %s" % (type(e).__name__, e), secret)
        reason = re.sub(r"\s+", " ", reason)[:120]
        if "timed out" in reason.lower():
            reason = "timeout after %ds" % WEBHOOK_TIMEOUT
        set_webhook(state="failed", status=None, detail=reason, at=utc_stamp())
        log("webhook failed: %s" % reason)


# --------------------------------------------------------------------------- bot pending asks
# Display only: this never sends anything. An ask starts when the webhook POST for a user
# message returns 2xx; it ends when a real bot entry appears after that message, or times out.

_bot_lock = threading.Lock()
_bot = {"asks": [], "consumed": -1, "timed_out": None, "timed_out_idx": None}


def bot_add(baseline):
    with _bot_lock:
        _bot["asks"].append({"baseline": int(baseline), "since": utc_stamp(), "t": time.monotonic()})
        _bot["timed_out"] = None
        _bot["timed_out_idx"] = None


def bot_state():
    msgs = read_messages()
    n = len(msgs)
    bot_ids = [m["id"] for m in msgs if m["speaker"] == "bot"]
    now = time.monotonic()
    with _bot_lock:
        if _bot["consumed"] >= n:              # chat file was replaced / shortened
            _bot["consumed"] = n - 1
        keep = []
        for ask in _bot["asks"]:
            if ask["baseline"] > n:
                ask["baseline"] = n
            hit = next((i for i in bot_ids if i >= ask["baseline"] and i > _bot["consumed"]), None)
            if hit is not None:
                _bot["consumed"] = hit
                continue
            if now - ask["t"] >= BOT_TIMEOUT:
                _bot["timed_out"] = utc_stamp()
                _bot["timed_out_idx"] = n
                log("bot reply not seen within %ds" % int(BOT_TIMEOUT))
                continue
            keep.append(ask)
        _bot["asks"] = keep
        if _bot["timed_out_idx"] is not None and any(i >= _bot["timed_out_idx"] for i in bot_ids):
            _bot["timed_out"] = _bot["timed_out_idx"] = None
        return {"pending": bool(keep), "since": keep[0]["since"] if keep else None,
                "count": len(keep), "timed_out": _bot["timed_out"]}


# --------------------------------------------------------------------------- live Claude activity

_live_lock = threading.Lock()
_live = {"running": False, "run": None, "started": None, "trigger": "", "finished": None,
         "lines": collections.deque(maxlen=60), "last_result": ""}


def _live_append(text):
    """Append raw text to claude-live.log (best effort, never raises)."""
    try:
        with open(LIVE_LOG, "a", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except OSError:
        pass


def _trim_live_log():
    """Drop the oldest half of claude-live.log once it is bigger than LIVE_MAX."""
    try:
        if os.path.getsize(LIVE_LOG) <= LIVE_MAX:
            return
        with open(LIVE_LOG, "r+b") as f:
            data = f.read()
            cut = data.find(b"\n", len(data) // 2)
            keep = data[cut + 1:] if cut >= 0 else b""
            f.seek(0)
            f.write(keep)
            f.truncate()
    except OSError:
        pass


def _last_run_number():
    try:
        with open(LIVE_LOG, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 256 * 1024))
            tail = f.read().decode("utf-8", "replace")
        nums = re.findall(r"^=== Claude run (\d+) \(", tail, re.M)
        return int(nums[-1]) if nums else 0
    except OSError:
        return 0


def live_line(kind_text):
    """Record one readable line ("KIND  text") for the page and the log file."""
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), redact(kind_text).replace("\n", " "))
    with _live_lock:
        _live["lines"].append(line)
        _live_append(line + "\n")


def live_begin(trigger):
    trigger = redact(" ".join(str(trigger).split()))
    with _live_lock:
        if _live["run"] is None:
            _live["run"] = _last_run_number()
        _live["run"] += 1
        _trim_live_log()
        _live.update(running=True, started=utc_stamp(), trigger=trigger, finished=None)
        _live["lines"].clear()
        header = "=== Claude run %d (%s) ===" % (_live["run"], trigger)
        _live["lines"].append(header)
        _live_append(header + "\n")
        return _live["run"]


def live_end(outcome, result_text, seconds):
    with _live_lock:
        footer = "=== Claude run %d finished: %s (%ds) ===" % (_live["run"], outcome, int(seconds))
        _live["lines"].append(footer)
        _live_append(footer + "\n\n")
        _live.update(running=False, finished=utc_stamp(),
                     last_result=_short(redact(result_text or ""), 300))


def live_activity():
    with _live_lock:
        return {"running": _live["running"], "run": _live["run"] or 0, "started": _live["started"],
                "finished": _live["finished"], "trigger": _live["trigger"],
                "lines": list(_live["lines"])[-40:], "last_result": _live["last_result"]}


# --------------------------------------------------------------------------- watch window

_watch_lock = threading.Lock()
_watch = {"launched": -1e9}


def _pid_is_powershell(pid):
    """True if pid is a live powershell/pwsh process."""
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            with open("/proc/%d/comm" % pid) as f:
                comm = f.read()
            return "pwsh" in comm or "powershell" in comm
        except Exception:
            return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p,
                                               ctypes.POINTER(ctypes.c_uint32)]
    h = k32.OpenProcess(0x1000, 0, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_uint32(0)
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:   # STILL_ACTIVE
            return False
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_uint32(1024)
        if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return False
        return os.path.basename(buf.value).lower() in ("powershell.exe", "pwsh.exe")
    finally:
        k32.CloseHandle(h)


def watch_alive():
    try:
        with open(WATCH_PID, "r", encoding="utf-8-sig") as f:
            pid = int(f.read().strip() or "0")
    except (OSError, ValueError):
        return False
    return _pid_is_powershell(pid)


def watch_cmd():
    raw = os.environ.get("BRIDGE_CHAT_WATCH_CMD", "").strip()
    if raw:
        if raw.startswith("["):
            return [str(x) for x in json.loads(raw)]
        parts = shlex.split(raw, posix=False)
        return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
    ps = ["powershell", "-NoProfile", "-NoExit", "-ExecutionPolicy", "Bypass", "-File", WATCH_SCRIPT,
          "-Log", LIVE_LOG, "-PidFile", WATCH_PID]
    wt = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WindowsApps", "wt.exe")
    if os.path.exists(wt):
        return [wt, "-w", "new", "--title", WATCH_TITLE] + ps
    return ["cmd", "/c", "start", WATCH_TITLE] + ps


def watch_supported():
    """The watch window needs Windows (powershell / Windows Terminal), unless a test command is set."""
    return IS_WINDOWS or bool(os.environ.get("BRIDGE_CHAT_WATCH_CMD", "").strip())


def watch_request(reason):
    """Answer for POST /api/watch: (HTTP status, JSON body)."""
    if not watch_supported():
        return 200, {"ok": False, "error": WATCH_UNSUPPORTED}
    status = watch_open(reason)
    return (200 if status != "failed" else 500), {"ok": status != "failed", "status": status}


def watch_open(reason):
    """Open the watch window unless one is already open. Returns opened/already/failed/unsupported."""
    if not watch_supported():
        return "unsupported"
    with _watch_lock:
        if watch_alive() or time.monotonic() - _watch["launched"] < WATCH_GRACE:
            return "already"
        try:
            cmd = watch_cmd()
            flags = 0
            if os.name == "nt":
                flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            subprocess.Popen(cmd, cwd=HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
        except Exception as e:
            log("watch window failed (%s): %s" % (reason, type(e).__name__))
            return "failed"
        _watch["launched"] = time.monotonic()
        log("watch window opened (%s)" % reason)
        return "opened"


# --------------------------------------------------------------------------- Claude nudges

_nudge_cond = threading.Condition()
_nudge = {"running": False, "pending": []}


def nudge_state():
    with _nudge_cond:
        return _nudge["running"], len(_nudge["pending"])


def request_nudge(message):
    """Queue a message for Claude. Only one run at a time; everything that arrives
    while a run is busy is coalesced into ONE follow-up run."""
    with _nudge_cond:
        _nudge["pending"].append(message)
        if _nudge["running"]:
            return False
        _nudge["running"] = True
    threading.Thread(target=_nudge_worker, name="claude-nudge", daemon=True).start()
    return True


def _nudge_worker():
    while True:
        with _nudge_cond:
            if not _nudge["pending"]:
                _nudge["running"] = False
                _nudge_cond.notify_all()
                return
            batch = list(_nudge["pending"])
            _nudge["pending"].clear()
        t0 = time.monotonic()
        outcome, result_text = "failed", ""
        try:
            live_begin(trigger_of(batch))
            if AUTOWATCH:
                watch_open("auto")
            outcome, result_text = run_claude(batch)
        except Exception as e:   # never leave the user hanging
            log("nudge crashed: %s" % type(e).__name__)
            result_text = "Claude could not reply: internal error (%s)" % type(e).__name__
            try:
                append_system_note(result_text)
            except Exception:
                pass
        finally:
            live_end(outcome, result_text, time.monotonic() - t0)


def trigger_of(batch):
    if len(batch) == 1:
        return "%s: %s" % (USER_NAME, _short(batch[0], 60))
    return "%s: %d messages, last: %s" % (USER_NAME, len(batch), _short(batch[-1], 40))


def build_prompt(batch, user=None, bot=None):
    user = user or USER_NAME
    tail = prompt_tail(user, bot)
    if len(batch) == 1:
        return "%s just wrote in the shared chat page: %s. %s" % (user, batch[0], tail)
    items = "\n\n".join("%d. %s" % (i + 1, m) for i, m in enumerate(batch))
    return ("%s just wrote these %d messages in the shared chat page (oldest first):\n\n%s\n\n"
            "Answer them together in one reply. %s" % (user, len(batch), items, tail))


def load_session():
    try:
        with open(SESSION_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        sid = str(uuid.UUID(str(d["session_id"])))
        return {"session_id": sid, "started": bool(d.get("started"))}
    except Exception:
        d = {"session_id": str(uuid.uuid4()), "started": False}
        save_session(d)
        return d


def save_session(d):
    tmp = SESSION_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, SESSION_FILE)


def _kill_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        proc.kill()
    except Exception:
        pass


def _claude_once(prompt, flag, sid):
    """Run claude in stream-json mode. Each stdout line is turned into readable live lines as
    it arrives. Returns (returncode or None on timeout, result event or None, raw text, stderr)."""
    args = claude_cmd() + [
        "-p", "--verbose", "--output-format", "stream-json",
        flag, sid,
        "--permission-mode", "default",
        "--allowedTools", "Read,Glob,Grep",
        "--disallowedTools", "Bash,Edit,Write,NotebookEdit",
    ]
    env = dict(os.environ)
    env["PATH"] = CLAUDE_BIN_DIR + os.pathsep + env.get("PATH", "")
    env.pop("CLAUDECODE", None)          # allow running even if launched from a Claude session
    env["GCB_NO_WATCH"] = "1"            # this page nudges Claude itself; no inbox watcher for its runs
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(args, cwd=PROJECT, env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    st = {"result": None, "raw": [], "err": []}

    def read_out():
        for rawb in iter(proc.stdout.readline, b""):
            raw = rawb.decode("utf-8", "replace").strip()
            if not raw:
                continue
            try:
                o = json.loads(raw)
            except ValueError:
                o = None
            if not isinstance(o, dict):
                st["raw"].append(raw)
                live_line("RAW   " + _short(raw))
                continue
            if o.get("type") == "result":
                st["result"] = o
            try:
                lines = fmt_event(o)
            except Exception:
                lines = []
            for ln in lines:
                live_line(ln)

    def read_err():
        st["err"].append(proc.stderr.read())

    def write_in():
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            proc.stdin.close()
        except OSError:
            pass

    threads = [threading.Thread(target=f, daemon=True) for f in (read_out, read_err, write_in)]
    for t in threads:
        t.start()
    try:
        rc = proc.wait(timeout=CLAUDE_TIMEOUT)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        rc = None
    threads[0].join(10)
    threads[1].join(5)
    err = b"".join(x for x in st["err"] if x).decode("utf-8", "replace")
    return rc, st["result"], "\n".join(st["raw"]), err


def _needs_retry(rc, res):
    if rc is None:
        return False
    if res is not None:
        return bool(res.get("is_error"))
    return rc != 0


def _fail(note):
    log("nudge failed: %s" % note[:80])
    live_line("FAIL  " + note)
    append_system_note("Claude could not reply: %s" % note)
    return "failed", "Claude could not reply: %s" % note


def run_claude(batch):
    """One Claude run (with at most one session retry). Returns (outcome, result text)."""
    sess = load_session()
    sid = sess["session_id"]
    flag = "--resume" if sess["started"] else "--session-id"
    prompt = build_prompt(batch)
    try:
        load_config()          # only primes secret redaction for the live log; errors don't matter
    except Exception:
        pass
    log("nudge start (%d message%s, %s)" % (len(batch), "" if len(batch) == 1 else "s", flag))
    try:
        rc, res, out, err = _claude_once(prompt, flag, sid)
        if _needs_retry(rc, res):
            blob = (out + " " + err + " " + str((res or {}).get("result", ""))).lower()
            if flag == "--resume" and "no conversation found" in blob:
                flag = "--session-id"
                live_line("NOTE  session not found - starting it again")
                rc, res, out, err = _claude_once(prompt, flag, sid)
            elif flag == "--session-id" and "already in use" in blob:
                flag = "--resume"
                live_line("NOTE  session already exists - resuming it")
                rc, res, out, err = _claude_once(prompt, flag, sid)
    except FileNotFoundError:
        return _fail("Claude CLI not found")
    except OSError as e:
        return _fail("could not start Claude (%s)" % type(e).__name__)

    if rc is None:
        return _fail("timed out after %ds" % int(CLAUDE_TIMEOUT))
    if res is not None and not res.get("is_error") or (res is None and rc == 0):
        if not sess["started"] or flag == "--session-id":
            save_session({"session_id": sid, "started": True})
    if res is not None:
        if res.get("is_error"):
            detail = str(res.get("result") or res.get("subtype") or "error")
            return _fail(_short(redact(detail), 150))
        reply = redact(str(res.get("result") or "")).strip()
        if not reply:
            return _fail("empty response")
        append_chat("Claude %s %s" % (ARROW, USER_NAME), reply)
        log("nudge done (%d chars)" % len(reply))
        return "ok", reply
    if rc != 0:
        first = next((l.strip() for l in (err or out).splitlines() if l.strip()), "")
        return _fail("exit code %d" % rc + (" - " + redact(first)[:150] if first else ""))
    return _fail("no result from Claude (the stream ended early)")


# --------------------------------------------------------------------------- HTTP

_rate_lock = threading.Lock()
_rate = {"last": 0.0}


class Handler(BaseHTTPRequestHandler):
    server_version = "BridgeChat/1.0"
    sys_version = ""

    def log_message(self, fmt, *args):   # keep the console quiet; never log bodies
        pass

    # -- helpers
    def _allowed(self):
        port = self.server.server_address[1]
        return {"127.0.0.1:%d" % port, "localhost:%d" % port}

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        data = redact(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; "
                         "frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _err(self, code, msg):
        self._send(code, {"ok": False, "error": msg})

    def _send_etag(self, body):
        """JSON with an ETag; answers 304 (no body) when the page already has this version."""
        data = redact(json.dumps(body, ensure_ascii=False))
        tag = '"%s"' % hashlib.sha1(data.encode("utf-8")).hexdigest()[:20]
        if (self.headers.get("If-None-Match") or "").strip() == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return self._send(200, data, extra={"ETag": tag})

    def _host_ok(self):
        return (self.headers.get("Host") or "").lower() in self._allowed()

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        return origin is None or origin.lower() in {"http://" + h for h in self._allowed()}

    def _activity(self):
        return {"claude": live_activity(), "bot": bot_state(), "webhook": webhook_activity()}

    def _status(self):
        running, pending = nudge_state()
        return {"claude_running": running, "claude_pending": pending, "webhook": webhook_status()}

    # -- GET
    def do_GET(self):
        if not self._host_ok():
            return self._err(403, "forbidden host")
        u = urlsplit(self.path)
        if u.path.startswith("/api/") and not self._origin_ok():
            return self._err(403, "forbidden origin")
        if u.path == "/api/activity":
            return self._send_etag(self._activity())
        if u.path in ("/", "/index.html"):
            return self._send(200, page_html(), "text/html; charset=utf-8")
        if u.path == "/api/health":
            running, _ = nudge_state()
            return self._send(200, {"ok": True, "project": PROJECT, "claude_running": running})
        if u.path == "/api/messages":
            q = parse_qs(u.query)
            try:
                since = max(0, int(q.get("since", ["0"])[0]))
            except ValueError:
                since = 0
            msgs = read_messages()
            reset = since > len(msgs)
            if reset:
                since = 0
            body = {"ok": True, "project": PROJECT, "total": len(msgs), "since": since,
                    "reset": reset, "messages": msgs[since:]}
            body.update(self._status())
            return self._send_etag(body)
        return self._err(404, "not found")

    def do_HEAD(self):
        return self.do_GET()

    # -- POST
    def do_POST(self):
        # Read (small) bodies first so an early rejection doesn't reset the connection.
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self.close_connection = True
            return self._err(413 if length > MAX_BODY else 400, "bad body size")
        raw = self.rfile.read(length) if length else b""
        if not self._host_ok():
            return self._err(403, "forbidden host")
        if not self._origin_ok():
            return self._err(403, "forbidden origin")
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return self._err(415, "content-type must be application/json")
        if not raw:
            return self._err(400, "empty body")
        path = urlsplit(self.path).path
        if path == "/api/watch":
            code, body = watch_request("button")
            return self._send(code, body)
        if path != "/api/send":
            return self._err(404, "not found")
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return self._err(400, "invalid JSON")
        text = data.get("text") if isinstance(data, dict) else None
        if not isinstance(text, str):
            return self._err(400, "text is required")
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            return self._err(400, "message is empty")
        if len(text) > MAX_TEXT:
            return self._err(400, "message is longer than %d characters" % MAX_TEXT)
        with _rate_lock:
            now = time.monotonic()
            if now - _rate["last"] < RATE_GAP:
                return self._err(429, "slow down - one message per second")
            _rate["last"] = now
        try:
            stamp = append_chat("%s %s Claude & Bot" % (USER_NAME, ARROW), text)
        except Exception as e:
            log("chat append failed: %s" % type(e).__name__)
            return self._err(500, "could not write the chat file")
        inbox_ok = True
        try:
            append_bytes(INBOX_PATH, ("### [%s] %s (shared chat)\n\n%s\n\n"
                                      % (stamp, USER_NAME, neutralize(text))).encode("utf-8"))
        except Exception as e:
            inbox_ok = False
            log("inbox append failed: %s" % type(e).__name__)
        log("send accepted (%d chars)" % len(text))
        baseline = len(read_messages())    # bot replies after this index count as answers
        threading.Thread(target=post_webhook, args=(text, baseline), name="webhook",
                         daemon=True).start()
        request_nudge(text)
        body = {"ok": True, "stamp": stamp, "inbox": inbox_ok}
        body.update(self._status())
        return self._send(200, body)


# --------------------------------------------------------------------------- page

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bridge Chat</title>
<style>
:root{--bg:#f4f6fb;--panel:#fff;--ink:#1d2433;--muted:#6b7385;--line:#e3e7ef;
--me:#2563eb;--botbg:#e7f6ec;--bot-b:#1f9d55;--cl:#f6ecff;--cl-b:#8b5cf6;--cl2:#fff3e8;--cl2-b:#ea7a1a}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink);
display:flex;flex-direction:column}
header{background:var(--panel);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;
flex-wrap:wrap;align-items:center;gap:8px 14px;position:sticky;top:0;z-index:2}
header h1{font-size:18px;margin:0;font-weight:700;letter-spacing:-.01em}
#proj{color:var(--muted);font-size:12px;font-family:ui-monospace,Consolas,monospace;overflow:hidden;
text-overflow:ellipsis;white-space:nowrap;max-width:100%;flex:1 1 220px}
.chips{display:flex;gap:6px;flex-wrap:wrap}
.chip{font-size:12px;padding:3px 10px;border-radius:999px;background:#eef1f6;color:var(--muted);white-space:nowrap}
.chip.ok{background:#e3f6ea;color:#17703c}.chip.bad{background:#fde8e8;color:#b42318}
.chip.busy{background:#f1eaff;color:#6d3fd6}
.chip.busy::after{content:"";display:inline-block;width:1.2em;text-align:left;animation:dots 1.2s steps(4) infinite}
@keyframes dots{0%{content:""}25%{content:"."}50%{content:".."}75%{content:"..."}}
#log{flex:1;overflow-y:auto;padding:16px 12px 8px}
.wrap{max-width:860px;margin:0 auto;display:flex;flex-direction:column;gap:10px}
.msg{max-width:min(78%,640px);display:flex;flex-direction:column}
.msg .meta{font-size:12px;color:var(--muted);margin:0 6px 3px}
.msg .meta b{color:var(--ink);font-weight:600}
.bubble{padding:9px 13px;border-radius:16px;white-space:normal;overflow-wrap:anywhere;
box-shadow:0 1px 1px rgba(16,24,40,.05)}
.bubble code{font-family:ui-monospace,Consolas,monospace;font-size:.92em;background:rgba(0,0,0,.06);
padding:0 4px;border-radius:4px}
.user{align-self:flex-end;align-items:flex-end}
.user .bubble{background:var(--me);color:#fff;border-bottom-right-radius:5px}
.user .bubble code{background:rgba(255,255,255,.2)}
.bot{align-self:flex-start}
.bot .bubble{background:var(--botbg);border:1px solid #c9ebd5;border-bottom-left-radius:5px}
.bot .meta b{color:var(--bot-b)}
.claude{align-self:flex-start}
.claude .bubble{background:var(--cl2);border:1px solid #f6d6b8;border-bottom-left-radius:5px}
.claude .meta b{color:var(--cl2-b)}
.claude.tobot .bubble{background:var(--cl);border-color:#e1d1fb}
.claude.tobot .meta b{color:var(--cl-b)}
.system{align-self:center;max-width:90%;text-align:center}
.system .bubble{background:transparent;box-shadow:none;color:var(--muted);font-size:12.5px;padding:2px 8px}
.system .meta{display:none}
.empty{color:var(--muted);text-align:center;margin-top:20vh}
footer{background:var(--panel);border-top:1px solid var(--line);padding:10px 12px calc(10px + env(safe-area-inset-bottom))}
form{max-width:860px;margin:0 auto;display:flex;gap:8px;align-items:flex-end}
textarea{flex:1;resize:none;min-height:44px;max-height:40vh;padding:11px 14px;border:1px solid var(--line);
border-radius:14px;font:inherit;background:#fafbfd;color:inherit;outline:none}
textarea:focus{border-color:var(--me);background:#fff;box-shadow:0 0 0 3px rgba(37,99,235,.15)}
button{height:44px;padding:0 18px;border:0;border-radius:14px;background:var(--me);color:#fff;font:inherit;
font-weight:600;cursor:pointer}
button:disabled{opacity:.5;cursor:default}
#hint{max-width:860px;margin:4px auto 0;font-size:11.5px;color:var(--muted);display:flex;justify-content:space-between;gap:8px}
#err{color:#b42318}
#watch{height:30px;padding:0 12px;border-radius:999px;font-size:12.5px;background:#1d2433}
#watch.done{background:#17703c}
#act{max-width:860px;margin:0 auto 8px;border:1px solid var(--line);border-radius:12px;background:#fbfcfe}
#act summary{cursor:pointer;padding:6px 12px;font-size:13px;color:var(--muted);list-style:revert}
#act.on summary{color:#6d3fd6;font-weight:600}
#act.on summary .spin{display:inline-block;width:.8em;height:.8em;margin-right:6px;border:2px solid #c7b4f5;
border-top-color:#6d3fd6;border-radius:50%;animation:spin 1s linear infinite;vertical-align:-1px}
@keyframes spin{to{transform:rotate(360deg)}}
#lines{margin:0;padding:8px 12px;max-height:24vh;overflow-y:auto;background:#141821;color:#d5dae4;
border-radius:0 0 11px 11px;font:12px/1.5 ui-monospace,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
#lines div{min-height:1.5em}
.k-EDIT{color:#f7b955}.k-RUN{color:#6cc4ff}.k-READ,.k-FIND{color:#9aa4b8}.k-SAY{color:#ffffff}
.k-FAIL,.k-ERROR{color:#ff7a7a}.k-DONE{color:#5fd38d}.k-START,.k-NOTE,.k-TOOL{color:#c9a7ff}
.k-THINK,.k-RAW{color:#6b7385}.k-HEAD{color:#8b93a7;font-weight:700}
.typing .bubble{display:flex;align-items:center;gap:8px;color:var(--muted);font-size:13px}
.dots{display:inline-flex;gap:3px}
.dots i{width:7px;height:7px;border-radius:50%;background:var(--bot-b);opacity:.3;animation:blink 1.2s infinite}
.dots i:nth-child(2){animation-delay:.2s}.dots i:nth-child(3){animation-delay:.4s}
@keyframes blink{0%,80%,100%{opacity:.25;transform:translateY(0)}40%{opacity:1;transform:translateY(-2px)}}
[hidden]{display:none!important}
#after{margin-top:10px}
#botnote{align-self:flex-start;font-size:12px;color:var(--muted);margin-left:6px}
@media (max-width:560px){.msg{max-width:90%}header{padding:8px 12px}#hint .keys{display:none}}
</style>
</head>
<body>
<header>
  <h1>Bridge Chat</h1>
  <div id="proj"></div>
  <div class="chips"><span id="cchip" class="chip" hidden></span><span id="wchip" class="chip" hidden></span></div>
  <button id="watch" type="button" title="Open a window that shows Claude's work live">Watch Claude</button>
</header>
<main id="log"><div class="wrap" id="list"><div class="empty" id="empty">Loading&hellip;</div></div>
<div class="wrap" id="after">
  <div class="msg bot typing" id="typing" hidden><div class="meta"><b id="typname">Bot</b></div>
    <div class="bubble"><span class="dots"><i></i><i></i><i></i></span><span id="typtxt">thinking&hellip;</span></div></div>
  <div id="botnote" hidden>The bot hasn't replied yet</div>
</div></main>
<footer>
  <details id="act"><summary id="actsum">Claude is idle</summary><div id="lines"></div></details>
  <form id="f" autocomplete="off">
    <textarea id="t" rows="1" maxlength="8000" placeholder="Message the bot and Claude&hellip;" aria-label="Message"></textarea>
    <button id="b" type="submit">Send</button>
  </form>
  <div id="hint"><span id="err"></span><span class="keys">Enter to send &middot; Shift+Enter for a new line</span></div>
</footer>
<script>
(function(){
"use strict";
var list=document.getElementById("list"), logEl=document.getElementById("log"),
    ta=document.getElementById("t"), btn=document.getElementById("b"), errEl=document.getElementById("err"),
    cchip=document.getElementById("cchip"), wchip=document.getElementById("wchip"),
    proj=document.getElementById("proj"), empty=document.getElementById("empty");
var CFG=__BRIDGE_CFG__;
var USER=CFG.user, BOT=CFG.bot, userLc=USER.toLowerCase();
var total=0, nodes={}, texts={}, sending=false;
var fmt=new Intl.DateTimeFormat(undefined,{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
var NAMES={user:USER,bot:BOT,claude:"Claude",system:""};
document.getElementById("typname").textContent=BOT;
document.getElementById("botnote").textContent=BOT+" hasn't replied yet";
ta.placeholder="Message "+BOT+" and Claude…";

function fmtTs(ts){ var d=new Date(ts); return isNaN(d)?ts:fmt.format(d); }
function who(name){ var n=(name||"").toLowerCase();
  if(n==="bot"||n===BOT.toLowerCase()) return BOT;
  if(n.indexOf("claude")===0&&n.indexOf("&")>0) return "Claude & "+BOT;
  if(n.indexOf("claude")===0) return "Claude"; if(n===userLc) return USER; return name; }

// Safe inline renderer: text nodes only; supports **bold** and `code`.
function inline(parent, s){
  var re=/\*\*([^*]+?)\*\*|`([^`]+?)`/g, last=0, m;
  while((m=re.exec(s))){
    if(m.index>last) parent.appendChild(document.createTextNode(s.slice(last,m.index)));
    var el=document.createElement(m[1]!==undefined?"strong":"code");
    el.textContent=m[1]!==undefined?m[1]:m[2]; parent.appendChild(el); last=re.lastIndex;
  }
  if(last<s.length) parent.appendChild(document.createTextNode(s.slice(last)));
}
function renderBody(el, text){
  while(el.firstChild) el.removeChild(el.firstChild);
  var lines=String(text).split("\n");
  for(var i=0;i<lines.length;i++){ if(i) el.appendChild(document.createElement("br")); inline(el, lines[i]); }
}
function build(m){
  var row=document.createElement("div"); row.className="msg "+m.speaker;
  var to=(m.to||"").toLowerCase();
  if(m.speaker==="claude" && to==="bot") row.className+=" tobot";
  var meta=document.createElement("div"); meta.className="meta";
  var b=document.createElement("b"); b.textContent=NAMES[m.speaker]||m.from; meta.appendChild(b);
  var extra="";
  if(m.speaker==="bot" || (m.speaker==="claude" && to!==userLc)) extra=" \u2192 "+who(m.to);
  meta.appendChild(document.createTextNode(extra+" \u00b7 "+fmtTs(m.ts)));
  var bub=document.createElement("div"); bub.className="bubble";
  var t=m.text;
  if(m.speaker==="system"){ t=t.replace(/^_\(/,"(").replace(/\)_$/,")"); bub.title=fmtTs(m.ts); }
  renderBody(bub, t);
  row.appendChild(meta); row.appendChild(bub);
  return row;
}
function atBottom(){ return logEl.scrollHeight-logEl.scrollTop-logEl.clientHeight<60; }
function clearAll(){ while(list.firstChild) list.removeChild(list.firstChild); nodes={}; texts={}; total=0; }

function apply(data, forceScroll){
  if(data.project) proj.textContent=data.project;
  var pin=forceScroll||atBottom();
  if(data.reset) clearAll();
  var msgs=data.messages||[];
  for(var i=0;i<msgs.length;i++){
    var m=msgs[i], key=String(m.id), sig=m.speaker+"|"+m.text;
    if(nodes[key]){ if(texts[key]!==sig){ var n=build(m); list.replaceChild(n,nodes[key]); nodes[key]=n; texts[key]=sig; } }
    else { var nn=build(m); list.appendChild(nn); nodes[key]=nn; texts[key]=sig; }
  }
  total=data.total;
  if(empty.parentNode && total>0) empty.parentNode.removeChild(empty);
  if(total===0){ if(!empty.parentNode){ list.appendChild(empty); } empty.textContent="No messages yet. Say hi to "+BOT+" and Claude."; }
  status(data);
  if(pin) logEl.scrollTop=logEl.scrollHeight;
}
function status(d){
  if(d.claude_running){ cchip.hidden=false; cchip.className="chip busy";
    cchip.textContent="Claude is thinking"+(d.claude_pending?" (+"+d.claude_pending+" queued)":""); }
  else cchip.hidden=true;
}

// GET with ETag: resolves to null when the server says nothing changed (304).
var etags={};
function getJSON(url, key){
  var h={}; if(etags[key]) h["If-None-Match"]=etags[key];
  return fetch(url,{cache:"no-store",headers:h}).then(function(r){
    if(r.status===304) return null;
    if(!r.ok) throw new Error("HTTP "+r.status);
    etags[key]=r.headers.get("ETag"); return r.json();
  });
}

var polling=false;
function poll(forceScroll){
  if(polling) return; polling=true;
  var since=Math.max(0,total-1);   // re-check the last message in case it was still being written
  getJSON("/api/messages?since="+since,"m")
    .then(function(d){ if(d&&d.ok) apply(d, forceScroll); })
    .catch(function(){})
    .then(function(){ polling=false; });
}

// ---- live activity: Claude panel, bot typing indicator, webhook chip
var act=document.getElementById("act"), actsum=document.getElementById("actsum"),
    linesEl=document.getElementById("lines"), typing=document.getElementById("typing"),
    typtxt=document.getElementById("typtxt"), botnote=document.getElementById("botnote"),
    watchBtn=document.getElementById("watch");
var hms=new Intl.DateTimeFormat("en-GB",{hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
var actState=null, wasRunning=null, actBusy=false, lastActText="";

function setSummary(){
  var c=(actState&&actState.claude)||{};
  while(actsum.firstChild) actsum.removeChild(actsum.firstChild);
  if(c.running){
    var sp=document.createElement("span"); sp.className="spin"; actsum.appendChild(sp);
    var secs=Math.max(0,Math.round((Date.now()-Date.parse(c.started))/1000));
    actsum.appendChild(document.createTextNode("Claude is working\u2026 "+(isNaN(secs)?"":secs+"s")+
      " \u00b7 run "+c.run+(c.trigger?" ("+c.trigger+")":"")));
  } else if(c.finished){
    var d=new Date(c.finished);
    actsum.appendChild(document.createTextNode("Claude is idle - last run finished "+(isNaN(d)?c.finished:hms.format(d))));
  } else actsum.appendChild(document.createTextNode("Claude is idle"));
}
function kindOf(line){
  if(/^===/.test(line)) return "HEAD";
  var m=/^\[\d\d:\d\d:\d\d\] ([A-Z]+)/.exec(line); return m?m[1]:"RAW";
}
function renderActivity(a){
  actState=a;
  var c=a.claude||{}, running=!!c.running;
  if(wasRunning===null) act.open=running;
  else if(running && !wasRunning) act.open=true;
  else if(!running && wasRunning) act.open=false;
  wasRunning=running;
  act.className=running?"on":"";
  setSummary();
  var stick=linesEl.scrollHeight-linesEl.scrollTop-linesEl.clientHeight<30;
  while(linesEl.firstChild) linesEl.removeChild(linesEl.firstChild);
  var ls=c.lines||[];
  for(var i=0;i<ls.length;i++){ var div=document.createElement("div"); div.className="k-"+kindOf(ls[i]);
    div.textContent=ls[i]; linesEl.appendChild(div); }
  if(stick||running) linesEl.scrollTop=linesEl.scrollHeight;

  var pin=atBottom(), bs=a.bot||{};
  typing.hidden=!bs.pending;
  typtxt.textContent=BOT+" is thinking\u2026"+(bs.count>1?" ("+bs.count+" questions)":"");
  botnote.hidden=!(bs.timed_out && !bs.pending);
  if(pin) logEl.scrollTop=logEl.scrollHeight;

  var w=a.webhook||{}, st=w.last_status;
  if(!st){ wchip.hidden=true; return; }
  wchip.hidden=false; wchip.title=st;
  if(st==="sent"){ wchip.className="chip"; wchip.textContent=BOT+": sending\u2026"; }
  else if(/^HTTP 2/.test(st)){ wchip.className="chip ok"; wchip.textContent=BOT+": delivered"; }
  else { wchip.className="chip bad"; wchip.textContent=BOT+" could not be reached"; }
}
function pollActivity(){
  if(actBusy) return; actBusy=true;
  getJSON("/api/activity","a").then(function(a){
      if(!a) return; var s=JSON.stringify(a); if(s===lastActText) return; lastActText=s; renderActivity(a); })
    .catch(function(){})
    .then(function(){ actBusy=false; });
}
watchBtn.addEventListener("click", function(){
  watchBtn.disabled=true;
  fetch("/api/watch",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"})
    .then(function(r){ return r.json(); })
    .then(function(d){ watchBtn.textContent=d.status==="already"?"Already open":(d.ok?"Opened":
      (d.error&&/only supported on Windows/.test(d.error)?"Windows only":"Could not open")); })
    .catch(function(){ watchBtn.textContent="Could not open"; })
    .then(function(){ watchBtn.className="done"; setTimeout(function(){ watchBtn.textContent="Watch Claude";
      watchBtn.className=""; watchBtn.disabled=false; }, 2500); });
});

function grow(){ ta.style.height="auto"; ta.style.height=Math.min(ta.scrollHeight, window.innerHeight*0.4)+"px"; }
ta.addEventListener("input", grow);
ta.addEventListener("keydown", function(e){
  if(e.key==="Enter" && !e.shiftKey && !e.isComposing){ e.preventDefault(); send(); }
});
document.getElementById("f").addEventListener("submit", function(e){ e.preventDefault(); send(); });

function send(){
  var text=ta.value.trim();
  if(sending) return;
  if(!text){ errEl.textContent=""; return; }
  if(text.length>8000){ errEl.textContent="Message is too long (max 8000 characters)."; return; }
  sending=true; btn.disabled=true; errEl.textContent="";
  fetch("/api/send",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:text})})
    .then(function(r){ return r.json().then(function(d){ return {s:r.status,d:d}; }); })
    .then(function(x){
      if(x.d && x.d.ok){ ta.value=""; grow(); status(x.d); poll(true); setTimeout(pollActivity, 300); }
      else errEl.textContent=(x.d&&x.d.error)||("Send failed ("+x.s+")");
    })
    .catch(function(){ errEl.textContent="Could not reach Bridge Chat. Is the window still open?"; })
    .then(function(){ setTimeout(function(){ sending=false; btn.disabled=false; ta.focus(); }, 1000); });
}

poll(true);
pollActivity();
setInterval(function(){ poll(false); pollActivity(); }, 1000);
setInterval(function(){ if(actState&&actState.claude&&actState.claude.running) setSummary(); }, 1000);
ta.focus();
})();
</script>
</body>
</html>
"""


def page_html(user=None, bot=None):
    """The page with the display names filled in (JSON, with "<" escaped so it can't end the script)."""
    cfg = json.dumps({"user": user or USER_NAME, "bot": bot or BOT_NAME}, ensure_ascii=True)
    return PAGE.replace("__BRIDGE_CFG__", cfg.replace("<", "\\u003c").replace(">", "\\u003e"))


# --------------------------------------------------------------------------- main

class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second process steal a busy port; use exclusive bind instead.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _health_ok(port):
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/api/health" % port)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=2) as r:
            return bool(json.loads(r.read().decode("utf-8")).get("ok"))
    except Exception:
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bridge Chat local server")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--open", action="store_true", help="open the page in the default browser")
    ap.add_argument("--selftest", action="store_true", help="run the test suite and exit")
    a = ap.parse_args(argv)

    if a.selftest:
        import unittest
        sys.path.insert(0, HERE)
        suite = unittest.defaultTestLoader.loadTestsFromName("test_bridge_chat")
        res = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if res.wasSuccessful() else 1

    if CHAT_CFG_ERROR:
        print("Warning: " + CHAT_CFG_ERROR)
    if not PROJECT:
        print(NO_PROJECT_HELP)
        return 2

    port = a.port if a.port is not None else int(_env("BRIDGE_CHAT_PORT", "8790"))
    url = "http://127.0.0.1:%d/" % port
    try:
        srv = Server(("127.0.0.1", port), Handler)
    except OSError:
        if _health_ok(port):
            print("Bridge Chat is already running at %s - opening it." % url)
            if a.open:
                webbrowser.open(url)
            return 0
        print("Port %d is in use by something else. Set BRIDGE_CHAT_PORT to another port." % port)
        return 2
    srv.daemon_threads = True
    if not os.path.isdir(PROJECT):
        print("Warning: project folder not found: %s" % PROJECT)
    ensure_inbox()
    threading.Thread(target=_inbox_keeper, name="inbox-keeper", daemon=True).start()
    log("server start port=%d" % port)
    print("Bridge Chat running - close this window to stop")
    print("  %s" % url)
    print("  project: %s  (from %s)" % (PROJECT, PROJECT_SOURCE))
    print("  you: %s   bot: %s" % (USER_NAME, BOT_NAME))
    if not watch_supported():
        print("  (the Watch Claude window is only available on Windows)")
    sys.stdout.flush()
    if a.open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        log("server stop")
    return 0


if __name__ == "__main__":
    sys.exit(main())
