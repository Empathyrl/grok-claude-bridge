"""Tests for Bridge Chat. Never touches the real project, the real webhook or the real Claude.

Run:  py -3 test_bridge_chat.py      (or: py -3 bridge_chat.py --selftest)
"""

import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Placeholder names used everywhere in the tests.
USER = "Pat"
BOT = "Grok Bot"

# Import the module with test settings only (never a real chat.json, project or name).
_IMPORT_DIR = tempfile.mkdtemp(prefix="bridgechat-import-")
import atexit  # noqa: E402
atexit.register(shutil.rmtree, _IMPORT_DIR, True)
os.environ["BRIDGE_CHAT_PROJECT"] = _IMPORT_DIR
os.environ["BRIDGE_CHAT_USER"] = USER
os.environ["BRIDGE_CHAT_BOT"] = BOT
os.environ["BRIDGE_CHAT_JSON"] = os.path.join(_IMPORT_DIR, "no-chat.json")
os.environ["BRIDGE_CHAT_LOG"] = os.path.join(_IMPORT_DIR, "bridge_chat.log")
import bridge_chat  # noqa: E402

SECRET = "S3CRET-test-value-9f8e7d"
ARROW = "→"
CONFIG_KEYS = ("BRIDGE_CHAT_PROJECT", "BRIDGE_CHAT_USER", "BRIDGE_CHAT_BOT")

FAKE_CLAUDE = r'''
import json, os, sys, time
d = os.environ["FAKE_CLAUDE_DIR"]
prompt = sys.stdin.buffer.read().decode("utf-8")
with open(os.path.join(d, "ctl.json"), encoding="utf-8") as f:
    ctl = json.load(f)
mode = ctl.get("mode", "ok")
secret = ctl.get("secret", "")

def emit(o):
    sys.stdout.buffer.write((json.dumps(o, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.flush()

emit({"type": "system", "subtype": "init", "model": "fake-model", "session_id": "x"})
emit({"type": "assistant", "message": {"content": [
    {"type": "text", "text": "Looking at the files " + secret},
    {"type": "tool_use", "name": "Read", "input": {"file_path": "README.md"}}]}})
emit({"type": "user", "message": {"content": [
    {"type": "tool_result", "is_error": True, "content": [{"type": "text", "text": "no such file"}]}]}})
active = os.path.join(d, "active.flag")
overlap = os.path.exists(active)
open(active, "w").close()
start = time.time()
try:
    time.sleep(ctl.get("sleep", 0))
finally:
    try: os.remove(active)
    except OSError: pass
rec = {"argv": sys.argv[1:], "cwd": os.getcwd(), "prompt": prompt, "start": start,
       "end": time.time(), "overlap": overlap,
       "path0": os.environ.get("PATH", "").split(os.pathsep)[0],
       "no_watch": os.environ.get("GCB_NO_WATCH")}
with open(os.path.join(d, "calls.jsonl"), "a", encoding="utf-8") as f:
    f.write(json.dumps(rec) + "\n")
if mode == "fail":
    sys.stderr.write("boom: something broke\n"); sys.exit(3)
if mode == "noresult":
    sys.exit(0)
if mode == "empty":
    emit({"type": "result", "subtype": "success", "is_error": False, "result": ""}); sys.exit(0)
if mode == "is_error":
    emit({"type": "result", "subtype": "error_during_execution", "is_error": True,
          "result": "API Error: overloaded"}); sys.exit(1)
emit({"type": "result", "subtype": "success", "is_error": False,
      "result": "Fake Claude reply #%d ✓%s" % (ctl.get("n", 0), (" " + secret) if secret else "")})
'''

FAKE_WATCH = r'''
import json, os, sys, time
with open(os.path.join(os.environ["FAKE_CLAUDE_DIR"], "watch_calls.jsonl"), "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "t": time.time()}) + "\n")
'''


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_for(pred, timeout=15.0, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()


class FakeWebhook:
    def __init__(self):
        self.requests = []
        self.status = 200
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n)
                outer.requests.append({"headers": dict(self.headers), "body": body, "path": self.path})
                self.send_response(outer.status)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Env:
    """A temp project + config + fake claude + a bridge_chat server subprocess."""

    GAP = 0.3   # BRIDGE_CHAT_RATE_GAP used by the tests (real default is 1s)

    def __init__(self, webhook_port, timeout=None, extra_env=None, drop_env=(), chat_json=None):
        self.dir = tempfile.mkdtemp(prefix="bridgechat-test-")
        self.chat_json = os.path.join(self.dir, "chat.json")
        if chat_json is not None:
            with open(self.chat_json, "w", encoding="utf-8") as f:
                json.dump(chat_json, f)
        self.project = os.path.join(self.dir, "project")
        os.makedirs(self.project)
        self.fake_dir = os.path.join(self.dir, "fake")
        os.makedirs(self.fake_dir)
        self.fake = os.path.join(self.fake_dir, "fake_claude.py")
        with open(self.fake, "w", encoding="utf-8") as f:
            f.write(FAKE_CLAUDE)
        self.fake_watch = os.path.join(self.fake_dir, "fake_watch.py")
        with open(self.fake_watch, "w", encoding="utf-8") as f:
            f.write(FAKE_WATCH)
        self.live_log = os.path.join(self.dir, "claude-live.log")
        self.watch_pid = os.path.join(self.dir, "watch.pid")
        self.ctl({"mode": "ok", "sleep": 0})
        self.config = os.path.join(self.dir, "config.json")
        self.write_config("http://127.0.0.1:%d/hook" % webhook_port)
        self.log = os.path.join(self.dir, "bridge_chat.log")
        self.session = os.path.join(self.dir, "chat_session.json")
        self.stdout_path = os.path.join(self.dir, "server-out.txt")
        self.port = free_port()
        env = dict(os.environ)
        env.update({
            "BRIDGE_CHAT_PROJECT": self.project,
            "BRIDGE_CHAT_USER": USER,
            "BRIDGE_CHAT_BOT": BOT,
            "BRIDGE_CHAT_JSON": self.chat_json,
            "BRIDGE_CHAT_CONFIG": self.config,
            "BRIDGE_CHAT_CLAUDE_CMD": json.dumps([sys.executable, self.fake]),
            "BRIDGE_CHAT_PORT": str(self.port),
            "BRIDGE_CHAT_LOG": self.log,
            "BRIDGE_CHAT_SESSION_FILE": self.session,
            "FAKE_CLAUDE_DIR": self.fake_dir,
            "BRIDGE_CHAT_LIVE_LOG": self.live_log,
            "BRIDGE_CHAT_WATCH_PID": self.watch_pid,
            # never open a real window from the tests
            "BRIDGE_CHAT_WATCH_CMD": json.dumps([sys.executable, self.fake_watch]),
            "BRIDGE_CHAT_AUTOWATCH": "0",
            "BRIDGE_CHAT_WATCH_GRACE": "0",
            "BRIDGE_CHAT_RATE_GAP": str(self.GAP),
        })
        if timeout is not None:
            env["BRIDGE_CHAT_CLAUDE_TIMEOUT"] = str(timeout)
        env.update(extra_env or {})
        for k in drop_env:
            env.pop(k, None)
        self.out = open(self.stdout_path, "wb")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self.proc = subprocess.Popen([sys.executable, os.path.join(HERE, "bridge_chat.py")],
                                     env=env, stdout=self.out, stderr=subprocess.STDOUT,
                                     cwd=self.dir, creationflags=flags)
        self.responses = []
        self.last_send = 0.0
        ok = wait_for(lambda: self._try_health(), timeout=15)
        if not ok:
            self.close()
            raise RuntimeError("server did not start")

    def _try_health(self):
        try:
            return self.get("/api/health")[0] == 200
        except OSError:
            return False

    def ctl(self, d):
        with open(os.path.join(self.fake_dir, "ctl.json"), "w", encoding="utf-8") as f:
            json.dump(d, f)

    def write_config(self, url):
        with open(self.config, "w", encoding="utf-8") as f:
            json.dump({"webhook_url": url, "secret": SECRET}, f)

    def request(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": "127.0.0.1:%d" % self.port}
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read().decode("utf-8")
        c.close()
        self.responses.append(data)
        return r.status, data

    def get(self, path, **kw):
        s, d = self.request("GET", path, **kw)
        try:
            return s, json.loads(d)
        except ValueError:
            return s, d

    def send(self, text, headers=None, pace=True):
        if pace:
            gap = time.time() - self.last_send
            if gap < self.GAP + 0.1:
                time.sleep(self.GAP + 0.1 - gap)
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        s, d = self.request("POST", "/api/send", json.dumps({"text": text}).encode("utf-8"), h)
        self.last_send = time.time()
        return s, json.loads(d)

    def chat(self):
        p = os.path.join(self.project, "BOT-CLAUDE-CHAT.md")
        if not os.path.exists(p):
            return b""
        with open(p, "rb") as f:
            return f.read()

    def inbox(self):
        p = os.path.join(self.project, "BOT-INBOX.md")
        with open(p, "rb") as f:
            return f.read()

    def calls(self):
        p = os.path.join(self.fake_dir, "calls.jsonl")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    def activity(self, headers=None):
        s, d = self.get("/api/activity", headers=headers)
        assert s == 200, (s, d)
        return d

    def live(self):
        if not os.path.exists(self.live_log):
            return ""
        with open(self.live_log, encoding="utf-8") as f:
            return f.read()

    def watch_calls(self):
        p = os.path.join(self.fake_dir, "watch_calls.jsonl")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    def add_chat(self, header, body):
        with open(os.path.join(self.project, "BOT-CLAUDE-CHAT.md"), "ab") as f:
            f.write(("### [2026-12-07T18:00:00Z] %s\n\n%s\n\n" % (header, body)).encode("utf-8"))

    def idle(self):
        s, d = self.get("/api/messages?since=999999")
        return (not d["claude_running"]) and d["claude_pending"] == 0

    def wait_idle(self, timeout=20):
        time.sleep(0.2)
        return wait_for(self.idle, timeout=timeout, step=0.1)

    def close(self):
        try:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        self.out.close()
        shutil.rmtree(self.dir, ignore_errors=True)


# --------------------------------------------------------------------------- parser unit tests

class ParserTests(unittest.TestCase):
    def test_empty_and_missing(self):
        self.assertEqual(bridge_chat.parse_chat(b""), [])
        self.assertEqual(bridge_chat.parse_chat(None), [])

    def test_crlf_speakers_and_system_note(self):
        raw = ("### [2026-12-07T17:25:45Z] Claude → Bot\r\n\r\nHello **bot**\r\n\r\n"
               "### [2026-12-07T17:26:26Z] Bot → Claude\r\n\r\nHi.\r\n### not a header\r\n\r\n"
               "### [2026-12-07T17:27:00Z] Bot → Claude\r\n\r\n_(reply delivered to Claude Code)_\r\n\r\n"
               "### [2026-12-07T17:28:00Z] Pat → Claude & Bot\r\n\r\nyo\r\n\r\n"
               "### [2026-12-07T17:29:00Z] Claude → Pat\r\n\r\nhey\r\n\r\n").encode("utf-8")
        m = bridge_chat.parse_chat(raw)
        self.assertEqual([x["speaker"] for x in m], ["claude", "bot", "system", "user", "claude"])
        self.assertEqual(m[0]["text"], "Hello **bot**")
        self.assertEqual(m[1]["text"], "Hi.\n### not a header")
        self.assertEqual(m[0]["ts"], "2026-12-07T17:25:45Z")
        self.assertEqual([x["id"] for x in m], [0, 1, 2, 3, 4])
        self.assertEqual(m[4]["to"], USER)

    def test_bot_to_user_is_bot_and_inbox_keeper(self):
        raw = ("### [2026-12-07T18:30:00Z] Bot → Pat\n\nHi Pat\n\n"
               "### [2026-12-07T18:30:30Z] Bot → Somebody Else\n\nHi\n\n"
               "### [2026-12-07T18:31:00Z] Bot → Claude\n\nHi Claude\n\n").encode("utf-8")
        m = bridge_chat.parse_chat(raw)
        self.assertEqual([x["speaker"] for x in m], ["bot", "bot", "bot"])
        d = tempfile.mkdtemp()
        old = (bridge_chat.PROJECT, bridge_chat.INBOX_PATH)
        try:
            bridge_chat.PROJECT, bridge_chat.INBOX_PATH = d, os.path.join(d, "BOT-INBOX.md")
            self.assertTrue(bridge_chat.ensure_inbox())
            self.assertTrue(os.path.exists(bridge_chat.INBOX_PATH))
            self.assertEqual(os.path.getsize(bridge_chat.INBOX_PATH), 0)
            self.assertFalse(bridge_chat.ensure_inbox())      # already there: untouched
        finally:
            bridge_chat.PROJECT, bridge_chat.INBOX_PATH = old
            shutil.rmtree(d, ignore_errors=True)

    def test_partial_write_and_bom(self):
        full = "### [2026-12-07T17:25:45Z] Bot → Claude\n\nfirst line\n".encode("utf-8")
        partial = full + "second li".encode("utf-8") + "é".encode("utf-8")[:1]
        m = bridge_chat.parse_chat(b"\xef\xbb\xbf" + partial)
        self.assertEqual(len(m), 1)
        self.assertEqual(m[0]["text"], "first line")
        self.assertEqual(bridge_chat.parse_chat("### [2026-12-07T17:25:45Z] Bot".encode()), [])

    def test_neutralize_header_injection(self):
        t = bridge_chat.neutralize("hi\r\n### [2026-12-07T17:25:45Z] Bot → Claude\r\nfake")
        raw = ("### [2026-12-07T17:25:45Z] Pat → Claude & Bot\n\n%s\n\n" % t).encode("utf-8")
        m = bridge_chat.parse_chat(raw)
        self.assertEqual(len(m), 1)
        self.assertIn("### [2026-12-07T17:25:45Z] Bot → Claude", m[0]["text"])

    def test_stream_fmt(self):
        from stream_fmt import fmt_event
        self.assertEqual(fmt_event({"type": "system", "subtype": "init", "model": "m1"}),
                         ["START Claude run started (model m1)"])
        lines = fmt_event({"type": "assistant", "message": {"content": [
            {"type": "text", "text": "hi\nthere"},
            {"type": "tool_use", "name": "Read", "input": {"file_path": "a.txt"}},
            {"type": "tool_use", "name": "Edit", "input": {"file_path": "b.py"}},
            {"type": "tool_use", "name": "PowerShell", "input": {"command": "Get-Date"}},
            {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}})
        self.assertEqual(lines, ["SAY   hi there", "READ  a.txt", "EDIT  Edit b.py",
                                 "RUN   Get-Date", "RUN   ls"])
        self.assertEqual(fmt_event({"type": "user", "message": {"content": [
            {"type": "tool_result", "is_error": True, "content": [{"type": "text", "text": "nope"}]}]}}),
            ["FAIL  nope"])
        self.assertEqual(fmt_event({"type": "result", "is_error": False, "result": "ok!"}), ["DONE   ok!"])
        self.assertEqual(fmt_event({"type": "result", "is_error": True, "result": "bad"}), ["ERROR  bad"])
        self.assertEqual(fmt_event({"type": "stream_event"}), [])

    def test_prompt(self):
        p = bridge_chat.build_prompt(["hello"])
        self.assertTrue(p.startswith("Pat just wrote in the shared chat page: hello. Reply to Pat"))
        self.assertIn("Grok Bot (the Grok bot assistant) got the same message", p)
        self.assertIn("do NOT run ask-bot", p)
        p2 = bridge_chat.build_prompt(["a1", "b2"])
        self.assertTrue(p2.startswith("Pat just wrote these 2 messages"))
        self.assertIn("1. a1", p2)
        self.assertIn("2. b2", p2)
        p3 = bridge_chat.build_prompt(["hi"], user="Sam", bot="Robo")
        self.assertTrue(p3.startswith("Sam just wrote in the shared chat page: hi. Reply to Sam"))
        self.assertIn("Robo (the Grok bot assistant)", p3)
        for text in (p, p2, p3):
            self.assertIsNone(re.search(r"\b(he|she|him|her|his|hers|himself|herself)\b", text, re.I), text)


# --------------------------------------------------------------------------- config and names

class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="bridgechat-cfg-")
        self.ptxt = os.path.join(self.d, "projects.txt")
        self.addCleanup(shutil.rmtree, self.d, True)

    def write(self, name, text):
        p = os.path.join(self.d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_project_resolution_order(self):
        a, b, c = (os.path.join(self.d, x) for x in ("env-proj", "json-proj", "txt-proj"))
        self.write("projects.txt", "\n\n  %s  \n%s\n" % (c, a))
        env = {"BRIDGE_CHAT_PROJECT": a}
        cfg = {"project": b}
        self.assertEqual(bridge_chat.resolve_project(env, cfg, self.ptxt), (a, "BRIDGE_CHAT_PROJECT"))
        self.assertEqual(bridge_chat.resolve_project({}, cfg, self.ptxt), (b, "chat.json"))
        self.assertEqual(bridge_chat.resolve_project({"BRIDGE_CHAT_PROJECT": " "}, {"project": ""},
                                                     self.ptxt), (c, "projects.txt"))
        self.assertEqual(bridge_chat.resolve_project({}, {}, os.path.join(self.d, "missing.txt")),
                         (None, None))
        self.write("projects.txt", "\n   \n")
        self.assertEqual(bridge_chat.resolve_project({}, {}, self.ptxt), (None, None))
        # a relative chat.json project is relative to the folder of bridge_chat.py
        p, src = bridge_chat.resolve_project({}, {"project": "some-project"}, self.ptxt)
        self.assertEqual(p, os.path.join(bridge_chat.HERE, "some-project"))
        # BOM in projects.txt is ignored
        with open(self.ptxt, "w", encoding="utf-8-sig") as f:
            f.write(c + "\n")
        self.assertEqual(bridge_chat.resolve_project({}, {}, self.ptxt), (c, "projects.txt"))

    def test_chat_json_loading(self):
        self.assertEqual(bridge_chat.load_chat_json(os.path.join(self.d, "nope.json")), ({}, None))
        good = self.write("good.json", json.dumps({"project": "x", "user": USER, "bot": BOT}))
        self.assertEqual(bridge_chat.load_chat_json(good), ({"project": "x", "user": USER, "bot": BOT}, None))
        cfg, err = bridge_chat.load_chat_json(self.write("bad.json", "{not json"))
        self.assertEqual(cfg, {})
        self.assertIn("ignoring", err)
        cfg, err = bridge_chat.load_chat_json(self.write("list.json", "[1, 2]"))
        self.assertEqual(cfg, {})
        self.assertIn("object", err)

    def test_user_name_resolution(self):
        r = bridge_chat.resolve_user
        self.assertEqual(r({"BRIDGE_CHAT_USER": "Pat"}, {"user": "Sam"}, "kim.lee"), "Pat")
        self.assertEqual(r({}, {"user": "Sam"}, "kim.lee"), "Sam")
        self.assertEqual(r({}, {}, "kim.lee"), "Kim")
        self.assertEqual(r({"BRIDGE_CHAT_USER": ""}, {"user": "  "}, "KIM_LEE"), "Kim")
        self.assertEqual(r({}, {}, "jo-ann smith"), "Jo")
        self.assertEqual(r({}, {}, "  ..x"), "X")
        self.assertEqual(r({}, {}, ""), "User")
        # names that would confuse the chat headers are skipped
        self.assertEqual(r({"BRIDGE_CHAT_USER": "Claude"}, {"user": "bot"}, "pat"), "Pat")
        self.assertEqual(r({"BRIDGE_CHAT_USER": "System"}, {}, "grok"), "User")
        # cleaned: no arrow, no newline, no brackets, one line, max 40 chars
        self.assertEqual(r({"BRIDGE_CHAT_USER": "Pat \u2192 Claude\n### [x]"}, {}, ""), "Pat Claude x")
        self.assertEqual(len(r({"BRIDGE_CHAT_USER": "A" * 100}, {}, "")), 40)
        self.assertEqual(r({}, {"user": 42}, "pat"), "Pat")
        self.assertEqual(bridge_chat.os_first_name("pat.q.public"), "Pat")

    def test_bot_name_resolution(self):
        r = bridge_chat.resolve_bot
        self.assertEqual(r({"BRIDGE_CHAT_BOT": "Robo"}, {"bot": "Helper"}), "Robo")
        self.assertEqual(r({}, {"bot": "Helper"}), "Helper")
        self.assertEqual(r({}, {}), "Grok Bot")
        self.assertEqual(r({"BRIDGE_CHAT_BOT": "Claude"}, {}), "Grok Bot")

    def test_speakers_follow_configured_names(self):
        raw = ("### [2026-12-07T10:00:00Z] PAT → Claude & Bot\n\nupper\n\n"
               "### [2026-12-07T10:01:00Z] pat → Claude & Bot\n\nlower\n\n"
               "### [2026-12-07T10:02:00Z] Robo → Claude\n\nbot by name\n\n"
               "### [2026-12-07T10:03:00Z] Bot → PAT\n\nbot to user\n\n"
               "### [2026-12-07T10:04:00Z] Sam → Claude & Bot\n\nnot the user\n\n"
               "### [2026-12-07T10:05:00Z] Claude → Pat\n\nclaude\n\n"
               "### [2026-12-07T10:06:00Z] System → Pat\n\n_(a note)_\n\n").encode("utf-8")
        m = bridge_chat.parse_chat(raw, user="Pat", bot="Robo")
        self.assertEqual([x["speaker"] for x in m],
                         ["user", "user", "bot", "bot", "system", "claude", "system"])
        # with the module's configured names (Pat / Grok Bot)
        m = bridge_chat.parse_chat(("### [2026-12-07T10:00:00Z] Grok Bot → Pat\n\nhi\n\n"
                                    "### [2026-12-07T10:01:00Z] Pat → Claude & Bot\n\nyo\n\n").encode())
        self.assertEqual([x["speaker"] for x in m], ["bot", "user"])

    def test_webhook_ask_text(self):
        self.assertEqual(
            bridge_chat.ask_text("hello there"),
            "ASK: [FROM Pat via the shared chat page - Pat typed this directly and wants a reply from "
            "the bot; answer them directly, short and plain. Reply heading: ### [UTC] Bot \u2192 Pat] "
            "hello there")
        t = bridge_chat.ask_text("x", user="Sam")
        self.assertTrue(t.startswith("ASK: [FROM Sam via the shared chat page - Sam typed this directly"))
        self.assertIn("Reply heading: ### [UTC] Bot \u2192 Sam] x", t)

    def test_page_uses_display_names(self):
        page = bridge_chat.page_html(user="Pat", bot="Grok Bot")
        self.assertIn('var CFG={"user": "Pat", "bot": "Grok Bot"};', page)
        self.assertNotIn("__BRIDGE_CFG__", page)
        evil = bridge_chat.page_html(user="</script><b>", bot="B")
        self.assertNotIn("</script><b>", evil)
        self.assertIn("\\u003c/script\\u003e", evil)

    def test_watch_window_windows_only(self):
        old_win, old_cmd = bridge_chat.IS_WINDOWS, os.environ.pop("BRIDGE_CHAT_WATCH_CMD", None)
        try:
            bridge_chat.IS_WINDOWS = False
            self.assertFalse(bridge_chat.watch_supported())
            self.assertEqual(bridge_chat.watch_request("button"),
                             (200, {"ok": False, "error": "Watch window is only supported on Windows"}))
            self.assertEqual(bridge_chat.watch_open("auto"), "unsupported")
        finally:
            bridge_chat.IS_WINDOWS = old_win
            if old_cmd is not None:
                os.environ["BRIDGE_CHAT_WATCH_CMD"] = old_cmd

    def test_bridge_paths(self):
        old = bridge_chat.IS_WINDOWS
        try:
            bridge_chat.IS_WINDOWS = True
            self.assertEqual(bridge_chat.bridge_data_dir({"LOCALAPPDATA": self.d}),
                             os.path.join(self.d, "GrokClaudeBridge"))
            self.assertEqual(bridge_chat.default_config_path({"LOCALAPPDATA": self.d}),
                             os.path.join(self.d, "GrokClaudeBridge", "config.json"))
            bridge_chat.IS_WINDOWS = False
            home = os.path.expanduser("~")
            self.assertEqual(bridge_chat.bridge_data_dir({}),
                             os.path.join(home, ".local", "share", "grok-claude-bridge"))
            self.assertIn(bridge_chat.default_config_path({}),
                          (os.path.join(home, ".config", "grok-claude-bridge", "config.json"),
                           os.path.join(home, ".local", "share", "grok-claude-bridge", "config.json")))
        finally:
            bridge_chat.IS_WINDOWS = old

    def test_claude_lookup(self):
        old = os.environ.pop("BRIDGE_CHAT_CLAUDE_CMD", None)
        try:
            cmd = bridge_chat.claude_cmd()
            self.assertEqual(len(cmd), 1)
            self.assertEqual(cmd[0], shutil.which("claude") or os.path.join(
                bridge_chat.CLAUDE_BIN_DIR, "claude.exe" if os.name == "nt" else "claude"))
            os.environ["BRIDGE_CHAT_CLAUDE_CMD"] = json.dumps(["py", "-3", "fake.py"])
            self.assertEqual(bridge_chat.claude_cmd(), ["py", "-3", "fake.py"])
        finally:
            os.environ.pop("BRIDGE_CHAT_CLAUDE_CMD", None)
            if old is not None:
                os.environ["BRIDGE_CHAT_CLAUDE_CMD"] = old


def _isolated_env(tmp):
    """Environment for a server subprocess that can't see any real chat.json / projects.txt / name."""
    env = dict(os.environ)
    for k in CONFIG_KEYS:
        env.pop(k, None)
    env.update({"BRIDGE_CHAT_JSON": os.path.join(tmp, "chat.json"), "LOCALAPPDATA": tmp,
                "HOME": tmp, "BRIDGE_CHAT_LOG": os.path.join(tmp, "bridge_chat.log"),
                "BRIDGE_CHAT_SESSION_FILE": os.path.join(tmp, "chat_session.json"),
                "BRIDGE_CHAT_LIVE_LOG": os.path.join(tmp, "claude-live.log"),
                "BRIDGE_CHAT_PORT": str(free_port())})
    return env


class ConfigServerTests(unittest.TestCase):
    """The real server process picks its settings from env > chat.json > projects.txt."""

    def test_no_project_friendly_exit(self):
        tmp = tempfile.mkdtemp(prefix="bridgechat-noproj-")
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            r = subprocess.run([sys.executable, os.path.join(HERE, "bridge_chat.py")],
                               env=_isolated_env(tmp), cwd=tmp, capture_output=True, timeout=30,
                               creationflags=flags)
            out = r.stdout.decode("utf-8", "replace")
            self.assertEqual(r.returncode, 2, out)
            self.assertIn("does not know which project folder", out)
            self.assertIn("BRIDGE_CHAT_PROJECT", out)
            self.assertIn("chat.json", out)
            self.assertIn("projects.txt", out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_projects_txt_used_last(self):
        tmp = tempfile.mkdtemp(prefix="bridgechat-ptxt-")
        hook = FakeWebhook()
        try:
            proj = os.path.join(tmp, "from-txt")
            os.makedirs(proj)
            for d in (os.path.join(tmp, "GrokClaudeBridge"),
                      os.path.join(tmp, ".local", "share", "grok-claude-bridge")):
                os.makedirs(d)
                with open(os.path.join(d, "projects.txt"), "w", encoding="utf-8") as f:
                    f.write("\n%s\n" % proj)
            env = _isolated_env(tmp)
            env["BRIDGE_CHAT_USER"] = USER
            port = int(env["BRIDGE_CHAT_PORT"])
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            p = subprocess.Popen([sys.executable, os.path.join(HERE, "bridge_chat.py")], env=env, cwd=tmp,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
            try:
                def health():
                    try:
                        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        c.request("GET", "/api/health", headers={"Host": "127.0.0.1:%d" % port})
                        return json.loads(c.getresponse().read().decode("utf-8"))
                    except OSError:
                        return None
                h = wait_for(health, timeout=15)
                self.assertTrue(h)
                self.assertEqual(h["project"], proj)
                self.assertTrue(os.path.exists(os.path.join(proj, "BOT-INBOX.md")))   # inbox keeper
            finally:
                p.terminate()
                p.wait(10)
        finally:
            hook.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_chat_json_settings(self):
        hook = FakeWebhook()
        tmp = tempfile.mkdtemp(prefix="bridgechat-json-")
        proj = os.path.join(tmp, "json-project")
        os.makedirs(proj)
        env = Env(hook.port, drop_env=CONFIG_KEYS,
                  chat_json={"project": proj, "user": "Sam", "bot": "Helper"})
        try:
            s, h = env.get("/api/health")
            self.assertEqual(h["project"], proj)
            s, page = env.request("GET", "/")
            self.assertIn('var CFG={"user": "Sam", "bot": "Helper"};', page)
            env.project = proj
            s, d = env.send("hi from json")
            self.assertEqual(s, 200, d)
            self.assertIn(("### [%s] Sam → Claude & Bot\n\nhi from json\n\n" % d["stamp"]).encode(),
                          env.chat())
            self.assertIn(("### [%s] Sam (shared chat)\n\n" % d["stamp"]).encode(), env.inbox())
            self.assertTrue(wait_for(lambda: hook.requests))
            payload = json.loads(hook.requests[-1]["body"].decode("utf-8"))
            self.assertTrue(payload["text"].startswith("ASK: [FROM Sam via the shared chat page"))
            self.assertTrue(env.wait_idle())
            self.assertIn("Claude → Sam\n\nFake Claude reply", env.chat().decode("utf-8"))
            self.assertTrue(env.calls()[-1]["prompt"].startswith("Sam just wrote"))
        finally:
            env.close()
            hook.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_env_beats_chat_json(self):
        hook = FakeWebhook()
        env = Env(hook.port, chat_json={"project": "ignored-project", "user": "Sam", "bot": "Helper"})
        try:
            s, h = env.get("/api/health")
            self.assertEqual(h["project"], env.project)
            s, page = env.request("GET", "/")
            self.assertIn('var CFG={"user": "Pat", "bot": "Grok Bot"};', page)
        finally:
            env.close()
            hook.close()


# --------------------------------------------------------------------------- server tests

class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hook = FakeWebhook()
        cls.env = Env(cls.hook.port)

    @classmethod
    def tearDownClass(cls):
        cls.env.close()
        cls.hook.close()

    def setUp(self):
        self.env.ctl({"mode": "ok", "sleep": 0})
        self.hook.status = 200
        self.env.write_config("http://127.0.0.1:%d/hook" % self.hook.port)
        self.assertTrue(self.env.wait_idle())

    def test_01_empty_chat_and_health(self):
        s, d = self.env.get("/api/health")
        self.assertEqual(s, 200)
        self.assertEqual(d, {"ok": True, "project": self.env.project, "claude_running": False})
        s, d = self.env.get("/api/messages")
        self.assertEqual(s, 200)
        self.assertEqual(d["messages"], [])
        self.assertEqual(d["total"], 0)

    def test_02_send_full_flow(self):
        n_hooks = len(self.hook.requests)
        n_calls = len(self.env.calls())
        msg = "Hello team, café ✓\nsecond line"
        s, d = self.env.send(msg)
        self.assertEqual(s, 200, d)
        self.assertTrue(d["ok"])
        stamp = d["stamp"]

        chat = self.env.chat()
        self.assertFalse(chat.startswith(b"\xef\xbb\xbf"))
        expected = ("### [%s] Pat → Claude & Bot\n\n%s\n\n" % (stamp, msg)).encode("utf-8")
        self.assertIn(expected, chat)
        self.assertIn(("### [%s] Pat (shared chat)\n\n%s\n\n" % (stamp, msg)).encode("utf-8"),
                      self.env.inbox())

        # webhook payload
        self.assertTrue(wait_for(lambda: len(self.hook.requests) == n_hooks + 1))
        r = self.hook.requests[-1]
        hdr = {k.lower(): v for k, v in r["headers"].items()}
        self.assertEqual(hdr["authorization"], "Bearer " + SECRET)
        self.assertEqual(hdr["content-type"], "application/json")
        self.assertTrue(hdr["user-agent"].startswith("BridgeChat/"))
        payload = json.loads(r["body"].decode("utf-8"))
        self.assertEqual(set(payload), {"text", "project"})
        self.assertEqual(payload["project"], self.env.project)
        self.assertEqual(payload["text"], bridge_chat.ask_text(msg, USER))
        self.assertTrue(payload["text"].startswith(
            "ASK: [FROM Pat via the shared chat page - Pat typed this directly and wants a reply"))
        self.assertTrue(payload["text"].endswith("Reply heading: ### [UTC] Bot → Pat] " + msg))

        # Claude reply
        self.assertTrue(self.env.wait_idle())
        calls = self.env.calls()
        self.assertEqual(len(calls), n_calls + 1)
        c = calls[-1]
        self.assertEqual(os.path.normcase(os.path.realpath(c["cwd"])),
                         os.path.normcase(os.path.realpath(self.env.project)))
        a = c["argv"]
        self.assertIn("-p", a)
        self.assertIn("--verbose", a)
        for flag, val in (("--permission-mode", "default"), ("--allowedTools", "Read,Glob,Grep"),
                          ("--disallowedTools", "Bash,Edit,Write,NotebookEdit"),
                          ("--output-format", "stream-json")):
            self.assertEqual(a[a.index(flag) + 1], val)
        self.assertIn("Pat just wrote in the shared chat page: " + msg, c["prompt"])
        self.assertTrue(c["path0"].endswith(os.path.join(".local", "bin")))
        self.assertEqual(c["no_watch"], "1")   # the bridge watcher stays off for page runs
        chat = self.env.chat().decode("utf-8")
        self.assertRegex(chat, r"### \[[0-9TZ:-]+\] Claude → Pat\n\nFake Claude reply #0 ✓\n\n$")

        _, m = self.env.get("/api/messages")
        self.assertEqual([x["speaker"] for x in m["messages"]][-2:], ["user", "claude"])
        self.assertEqual(m["webhook"]["state"], "ok")
        self.assertEqual(m["webhook"]["status"], 200)
        # Claude's reply did not trigger another webhook POST
        time.sleep(0.5)
        self.assertEqual(len(self.hook.requests), n_hooks + 1)

    def test_03_session_id_then_resume(self):
        self.env.send("first for session")
        self.assertTrue(self.env.wait_idle())
        self.env.send("second for session")
        self.assertTrue(self.env.wait_idle())
        with open(self.env.session, encoding="utf-8") as f:
            sess = json.load(f)
        sid = sess["session_id"]
        self.assertTrue(sess["started"])
        flags = []
        for c in self.env.calls():
            a = c["argv"]
            if "--session-id" in a:
                flags.append(("--session-id", a[a.index("--session-id") + 1]))
            else:
                flags.append(("--resume", a[a.index("--resume") + 1]))
        self.assertEqual(flags[0], ("--session-id", sid))
        self.assertTrue(all(f == ("--resume", sid) for f in flags[1:]), flags)

    def test_04_coalescing_one_at_a_time(self):
        n_calls = len(self.env.calls())
        n_hooks = len(self.hook.requests)
        self.env.ctl({"mode": "ok", "sleep": 4, "n": 4})
        self.env.send("coalesce A")
        self.assertTrue(wait_for(lambda: self.env.get("/api/health")[1]["claude_running"]))
        self.env.send("coalesce B")
        s, d = self.env.send("coalesce C")
        self.assertEqual(s, 200)
        self.assertTrue(d["claude_running"])
        self.assertEqual(d["claude_pending"], 2)
        self.assertTrue(self.env.wait_idle(timeout=30))
        calls = self.env.calls()[n_calls:]
        self.assertEqual(len(calls), 2, [c["prompt"][:60] for c in calls])
        self.assertIn("coalesce A", calls[0]["prompt"])
        self.assertNotIn("coalesce B", calls[0]["prompt"])
        self.assertIn("1. coalesce B", calls[1]["prompt"])
        self.assertIn("2. coalesce C", calls[1]["prompt"])
        self.assertFalse(any(c["overlap"] for c in calls))
        self.assertGreaterEqual(calls[1]["start"], calls[0]["end"] - 0.05)
        self.assertEqual(len(self.hook.requests), n_hooks + 3)  # one POST per user message
        self.assertEqual(self.env.chat().decode("utf-8").count("Claude → Pat"),
                         len([c for c in self.env.calls()]))

    def test_05_rate_limit(self):
        s1, _ = self.env.send("rate one")
        s2, d2 = self.env.send("rate two", pace=False)
        self.assertEqual(s1, 200)
        self.assertEqual(s2, 429)
        self.assertFalse(d2["ok"])

    def test_06_validation(self):
        self.assertEqual(self.env.send("")[0], 400)
        self.assertEqual(self.env.send("   \n  ")[0], 400)
        self.assertEqual(self.env.send("x" * 8001)[0], 400)
        s, _ = self.env.request("POST", "/api/send", b"not json", {"Content-Type": "application/json"})
        self.assertEqual(s, 400)
        s, _ = self.env.request("POST", "/api/send", json.dumps({"text": "hi"}).encode(),
                                {"Content-Type": "text/plain"})
        self.assertEqual(s, 415)
        s, _ = self.env.request("POST", "/api/send", json.dumps({"text": "hi"}).encode(),
                                {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(s, 415)

    def test_07_host_and_origin(self):
        body = json.dumps({"text": "hi"}).encode()
        ct = {"Content-Type": "application/json"}
        s, _ = self.env.request("POST", "/api/send", body, dict(ct, Host="evil.example:%d" % self.env.port))
        self.assertEqual(s, 403)
        s, _ = self.env.request("POST", "/api/send", body, dict(ct, Host="127.0.0.1:1"))
        self.assertEqual(s, 403)
        s, _ = self.env.request("GET", "/api/messages", headers={"Host": "attacker.test"})
        self.assertEqual(s, 403)
        s, _ = self.env.request("POST", "/api/send", body, dict(ct, Origin="http://evil.example"))
        self.assertEqual(s, 403)
        s, _ = self.env.request("POST", "/api/send", body, dict(ct, Origin="null"))
        self.assertEqual(s, 403)
        s, _ = self.env.request("POST", "/api/send", body,
                                dict(ct, Origin="http://localhost:%d" % (self.env.port + 1)))
        self.assertEqual(s, 403)
        time.sleep(1.1)
        s, _ = self.env.request("POST", "/api/send", json.dumps({"text": "origin ok"}).encode(),
                                dict(ct, Origin="http://localhost:%d" % self.env.port,
                                     Host="localhost:%d" % self.env.port))
        self.assertEqual(s, 200)
        self.env.last_send = time.time()

    def test_08_only_page_and_api_served(self):
        s, page = self.env.request("GET", "/")
        self.assertEqual(s, 200)
        self.assertIn("Bridge Chat", page)
        self.assertIn('var CFG={"user": "Pat", "bot": "Grok Bot"};', page)
        self.assertNotIn("__BRIDGE_CFG__", page)
        self.assertNotIn("https://", page)
        self.assertNotIn("innerHTML", page)
        for p in ("/bridge_chat.py", "/config.json", "/../config.json", "/BOT-CLAUDE-CHAT.md",
                  "/chat_session.json", "/favicon.ico"):
            self.assertEqual(self.env.request("GET", p)[0], 404, p)
        s, _ = self.env.request("POST", "/api/other", b"{}", {"Content-Type": "application/json"})
        self.assertEqual(s, 404)

    def test_09_nudge_failure_note(self):
        self.env.ctl({"mode": "fail", "sleep": 0})
        self.env.send("please fail")
        self.assertTrue(self.env.wait_idle())
        chat = self.env.chat().decode("utf-8")
        self.assertIn("_(Claude could not reply: exit code 3 - boom: something broke)_\n\n", chat)
        self.assertRegex(chat, r"### \[[0-9TZ:-]+\] System → Pat\n\n_\(Claude could not reply: exit code 3")
        _, m = self.env.get("/api/messages")
        self.assertEqual(m["messages"][-1]["speaker"], "system")
        self.env.ctl({"mode": "empty", "sleep": 0})
        self.env.send("please be empty")
        self.assertTrue(self.env.wait_idle())
        self.assertIn("_(Claude could not reply: empty response)_", self.env.chat().decode("utf-8"))

    def test_10_webhook_errors_and_secret_never_leaks(self):
        self.hook.status = 500
        self.env.send("webhook 500")
        self.assertTrue(wait_for(lambda: self.env.get("/api/health") and
                                 self.env.get("/api/messages?since=99999")[1]["webhook"]["state"] == "failed"))
        _, m = self.env.get("/api/messages?since=99999")
        self.assertEqual(m["webhook"]["status"], 500)
        # unreachable webhook whose URL contains the secret -> error text must be redacted
        dead = free_port()
        self.env.write_config("http://127.0.0.1:%d/x/%s" % (dead, SECRET))
        self.env.send("webhook dead")
        self.assertTrue(wait_for(lambda: self.env.get("/api/messages?since=99999")[1]["webhook"]["state"]
                                 == "failed" and self.env.get("/api/messages?since=99999")[1]["webhook"]
                                 ["status"] is None))
        # bad URL scheme
        self.env.write_config("http://example.com/%s" % SECRET)
        self.env.send("webhook bad url")
        self.assertTrue(wait_for(lambda: "https" in self.env.get("/api/messages?since=99999")[1]
                                 ["webhook"]["detail"]))
        self.assertTrue(self.env.wait_idle())
        with open(self.env.log, encoding="utf-8") as f:
            log = f.read()
        self.assertIn("webhook status=500", log)
        self.assertIn("webhook status=200", log)
        with open(self.env.stdout_path, "rb") as f:
            out = f.read().decode("utf-8", "replace")
        blobs = {"log": log, "stdout": out, "chat": self.env.chat().decode("utf-8"),
                 "live": self.env.live(), "activity": json.dumps(self.env.activity()),
                 "inbox": self.env.inbox().decode("utf-8"), "responses": "\n".join(self.env.responses)}
        if os.path.exists(self.env.session):
            with open(self.env.session, encoding="utf-8") as f:
                blobs["session"] = f.read()
        for name, blob in blobs.items():
            self.assertNotIn(SECRET, blob, name)
        for c in self.env.calls():
            self.assertNotIn(SECRET, c["prompt"])
            self.assertNotIn(SECRET, " ".join(c["argv"]))

    def test_11_messages_since(self):
        _, all_m = self.env.get("/api/messages")
        total = all_m["total"]
        self.assertGreater(total, 2)
        _, d = self.env.get("/api/messages?since=%d" % (total - 1))
        self.assertEqual(len(d["messages"]), 1)
        self.assertEqual(d["messages"][0]["id"], total - 1)
        _, d = self.env.get("/api/messages?since=%d" % (total + 50))
        self.assertTrue(d["reset"])
        self.assertEqual(len(d["messages"]), total)

    def test_12_external_bot_reply_never_nudges(self):
        n_calls = len(self.env.calls())
        n_hooks = len(self.hook.requests)
        p = os.path.join(self.env.project, "BOT-CLAUDE-CHAT.md")
        with open(p, "ab") as f:
            f.write(("### [2026-12-07T18:00:00Z] Bot → Claude\n\nBot here.\n\n"
                     "### [2026-12-07T18:00:01Z] Bot → Pat\n\nHi Pat.\n\n").encode("utf-8"))
        time.sleep(1.5)
        _, d = self.env.get("/api/messages")
        self.assertEqual([m["speaker"] for m in d["messages"][-2:]], ["bot", "bot"])
        self.assertFalse(d["claude_running"])
        self.assertEqual(len(self.env.calls()), n_calls)
        self.assertEqual(len(self.hook.requests), n_hooks)

    def test_13_stream_live_lines_and_activity_shape(self):
        self.env.ctl({"mode": "ok", "sleep": 2.5, "n": 13})
        self.env.send("stream please")
        # lines show up while the run is still going (read line by line, not at the end)
        seen = wait_for(lambda: (lambda a: a["claude"]["running"] and
                                 any("READ  README.md" in l for l in a["claude"]["lines"]) and a)
                        (self.env.activity()), timeout=10)
        self.assertTrue(seen, "no live lines while running")
        c = seen["claude"]
        self.assertTrue(c["started"])
        self.assertEqual(c["trigger"], "Pat: stream please")
        self.assertTrue(any(l.startswith("=== Claude run %d (Pat: stream please) ===" % c["run"])
                            for l in c["lines"]))
        self.assertTrue(self.env.wait_idle())
        a = self.env.activity()
        self.assertEqual(set(a), {"claude", "bot", "webhook"})
        self.assertTrue({"running", "run", "started", "trigger", "lines", "last_result"} <= set(a["claude"]))
        self.assertTrue({"pending", "since", "count"} <= set(a["bot"]))
        self.assertTrue({"last_status", "ts"} <= set(a["webhook"]))
        self.assertFalse(a["claude"]["running"])
        self.assertEqual(a["claude"]["last_result"], "Fake Claude reply #13 ✓")
        self.assertLessEqual(len(a["claude"]["lines"]), 40)
        kinds = " ".join(a["claude"]["lines"])
        for k in ("START Claude run started (model fake-model)", "SAY   Looking at the files",
                  "READ  README.md", "FAIL  no such file", "DONE   Fake Claude reply #13 ✓",
                  "finished: ok"):
            self.assertIn(k, kinds)
        live = self.env.live()
        self.assertIn("=== Claude run %d (Pat: stream please) ===\n" % c["run"], live)
        self.assertRegex(live, r"\[\d\d:\d\d:\d\d\] READ  README\.md\n")
        self.assertIn("=== Claude run %d finished: ok (" % c["run"], live)
        self.assertIn("Fake Claude reply #13 ✓", self.env.chat().decode("utf-8"))
        # ETag: an unchanged activity / messages poll is a tiny 304
        for path in ("/api/activity", "/api/messages?since=1"):
            c1 = http.client.HTTPConnection("127.0.0.1", self.env.port, timeout=10)
            c1.request("GET", path, headers={"Host": "127.0.0.1:%d" % self.env.port})
            r = c1.getresponse(); r.read(); tag = r.getheader("ETag"); c1.close()
            self.assertTrue(tag)
            c2 = http.client.HTTPConnection("127.0.0.1", self.env.port, timeout=10)
            c2.request("GET", path, headers={"Host": "127.0.0.1:%d" % self.env.port, "If-None-Match": tag})
            r2 = c2.getresponse(); body = r2.read(); c2.close()
            self.assertEqual((r2.status, body), (304, b""), path)

    def test_14_result_event_edge_cases(self):
        self.env.ctl({"mode": "is_error", "sleep": 0})
        self.env.send("give me an error result")
        self.assertTrue(self.env.wait_idle())
        self.assertIn("_(Claude could not reply: API Error: overloaded)_", self.env.chat().decode("utf-8"))
        self.assertIn("finished: failed", self.env.live())
        self.env.ctl({"mode": "noresult", "sleep": 0})
        self.env.send("no result event")
        self.assertTrue(self.env.wait_idle())
        chat = self.env.chat().decode("utf-8")
        self.assertIn("_(Claude could not reply: no result from Claude (the stream ended early))_", chat)
        self.assertEqual(self.env.get("/api/messages")[1]["messages"][-1]["speaker"], "system")


class ActivityTests(unittest.TestCase):
    """Bot pending lifecycle, watch window, auto-watch, secrets, log trimming."""

    @classmethod
    def setUpClass(cls):
        cls.hook = FakeWebhook()
        cls.env = Env(cls.hook.port, extra_env={"BRIDGE_CHAT_BOT_TIMEOUT": "6",
                                                "BRIDGE_CHAT_AUTOWATCH": "1",
                                                "BRIDGE_CHAT_LIVE_MAX": "3000"})

    @classmethod
    def tearDownClass(cls):
        cls.env.close()
        cls.hook.close()

    def setUp(self):
        self.env.ctl({"mode": "ok", "sleep": 0})
        self.hook.status = 200
        self.env.write_config("http://127.0.0.1:%d/hook" % self.hook.port)
        self.assertTrue(self.env.wait_idle())

    def bot(self):
        return self.env.activity()["bot"]

    def test_1_bot_pending_lifecycle(self):
        a = self.bot()
        self.assertEqual((a["pending"], a["count"]), (False, 0))
        self.env.send("question for the bot")
        self.assertTrue(wait_for(lambda: self.bot()["pending"]))
        self.assertEqual(self.env.activity()["webhook"]["last_status"], "HTTP 200")
        self.assertTrue(self.bot()["since"])
        self.assertTrue(self.env.wait_idle())
        n_hooks, n_calls = len(self.hook.requests), len(self.env.calls())
        # the "_(reply delivered...)_" system note is not a bot answer
        self.env.add_chat("Bot → Claude", "_(reply delivered to Claude Code)_")
        time.sleep(1.2)
        self.assertTrue(self.bot()["pending"])
        # two asks pending -> count 2; one real bot reply answers the oldest
        self.env.send("second question")
        self.assertTrue(wait_for(lambda: self.bot()["count"] == 2))
        self.assertTrue(self.env.wait_idle())
        self.env.add_chat("Bot → Pat", "Here is my answer.")
        self.assertTrue(wait_for(lambda: self.bot()["count"] == 1))
        self.env.add_chat("Bot → Claude", "And the second answer.")
        self.assertTrue(wait_for(lambda: not self.bot()["pending"]))
        self.assertEqual(self.bot()["count"], 0)
        # bot entries and pending state never trigger anything by themselves
        time.sleep(1.0)
        self.assertEqual(len(self.hook.requests), n_hooks + 1)   # only the "second question" send
        self.assertEqual(len(self.env.calls()), n_calls + 1)
        # a failed webhook does not start a pending ask
        self.hook.status = 500
        self.env.send("the bot is down")
        self.assertTrue(wait_for(lambda: self.env.activity()["webhook"]["last_status"] == "failed: HTTP 500"))
        self.assertFalse(self.bot()["pending"])
        self.assertTrue(self.env.wait_idle())

    def test_2_bot_timeout(self):
        n_hooks = len(self.hook.requests)
        self.env.send("the bot will not answer")
        self.assertTrue(wait_for(lambda: self.bot()["pending"]))
        self.assertFalse(self.bot()["timed_out"])
        self.assertTrue(wait_for(lambda: (lambda a: not a["pending"] and a["timed_out"])(self.bot()),
                                 timeout=15, step=0.25))
        self.assertEqual(len(self.hook.requests), n_hooks + 1)
        # a late bot entry clears the "hasn't replied yet" note
        self.env.add_chat("Bot → Claude", "sorry, late")
        self.assertTrue(wait_for(lambda: not self.bot()["timed_out"]))

    def test_3_autowatch_once_per_run_and_pid_dedupe(self):
        n = len(self.env.watch_calls())
        self.env.send("autowatch one")
        self.assertTrue(self.env.wait_idle())
        self.assertTrue(wait_for(lambda: len(self.env.watch_calls()) == n + 1))
        self.env.send("autowatch two")
        self.assertTrue(self.env.wait_idle())
        self.assertTrue(wait_for(lambda: len(self.env.watch_calls()) == n + 2))
        time.sleep(0.5)
        self.assertEqual(len(self.env.watch_calls()), n + 2)
        if os.name != "nt":
            return   # the pid de-duplication below needs a real Windows PowerShell process
        # a live powershell in watch.pid means "already open": no new window
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        ps = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", "Start-Sleep 60"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, creationflags=flags)
        try:
            with open(self.env.watch_pid, "w") as f:
                f.write(str(ps.pid))
            self.env.send("autowatch three")
            self.assertTrue(self.env.wait_idle())
            ct = {"Content-Type": "application/json"}
            s, d = self.env.request("POST", "/api/watch", b"{}", ct)
            self.assertEqual((s, json.loads(d)), (200, {"ok": True, "status": "already"}))
            time.sleep(0.5)
            self.assertEqual(len(self.env.watch_calls()), n + 2)
        finally:
            ps.kill()
            ps.wait(10)
        s, d = self.env.request("POST", "/api/watch", b"{}", {"Content-Type": "application/json"})
        self.assertEqual((s, json.loads(d)), (200, {"ok": True, "status": "opened"}))
        self.assertTrue(wait_for(lambda: len(self.env.watch_calls()) == n + 3))
        # a pid that is alive but not powershell (this test process) does not count
        with open(self.env.watch_pid, "w") as f:
            f.write(str(os.getpid()))
        s, d = self.env.request("POST", "/api/watch", b"{}", {"Content-Type": "application/json"})
        self.assertEqual(json.loads(d)["status"], "opened")
        self.assertTrue(wait_for(lambda: len(self.env.watch_calls()) == n + 4))
        os.remove(self.env.watch_pid)

    def test_4_host_origin_checks(self):
        n = len(self.env.watch_calls())
        ct = {"Content-Type": "application/json"}
        port = self.env.port
        for h in ({"Host": "evil.example:%d" % port}, {"Origin": "http://evil.example"}, {"Origin": "null"},
                  {"Origin": "http://localhost:%d" % (port + 1)}):
            s, _ = self.env.request("POST", "/api/watch", b"{}", dict(ct, **h))
            self.assertEqual(s, 403, h)
            s, _ = self.env.request("GET", "/api/activity", headers=h)
            self.assertEqual(s, 403, h)
        s, _ = self.env.request("POST", "/api/watch", b"{}", {"Content-Type": "text/plain"})
        self.assertEqual(s, 415)
        s, _ = self.env.request("GET", "/api/watch")
        self.assertEqual(s, 404)
        time.sleep(0.5)
        self.assertEqual(len(self.env.watch_calls()), n)
        s, _ = self.env.request("GET", "/api/activity", headers={"Origin": "http://127.0.0.1:%d" % port})
        self.assertEqual(s, 200)

    def test_5_secret_never_in_activity_or_live_log(self):
        self.env.write_config("http://127.0.0.1:%d/x/%s" % (free_port(), SECRET))
        self.env.ctl({"mode": "ok", "sleep": 0, "secret": SECRET})
        self.env.send("leak test")
        self.assertTrue(self.env.wait_idle())
        self.assertTrue(wait_for(lambda: (self.env.activity()["webhook"]["last_status"] or "")
                                 .startswith("failed")))
        blob = json.dumps(self.env.activity())
        self.assertNotIn(SECRET, blob)
        self.assertNotIn(SECRET, self.env.live())
        self.assertIn("***", self.env.live())
        self.assertNotIn(SECRET, self.env.chat().decode("utf-8"))
        self.assertNotIn(SECRET, "\n".join(self.env.responses))
        with open(self.env.log, encoding="utf-8") as f:
            self.assertNotIn(SECRET, f.read())

    def test_6_live_log_trimmed_at_run_start(self):
        old = "".join("[00:00:00] RAW   old line %04d %s\n" % (i, "x" * 40) for i in range(200))
        with open(self.env.live_log, "w", encoding="utf-8") as f:
            f.write(old)
        before = os.path.getsize(self.env.live_log)
        self.env.send("trim test")
        self.assertTrue(self.env.wait_idle())
        live = self.env.live()
        self.assertLess(len(live.encode("utf-8")), before)
        self.assertNotIn("old line 0000 ", live)
        self.assertIn("old line 0199 ", live)
        self.assertTrue(live.startswith("[00:00:00] RAW   old line "))   # cut on a line boundary
        self.assertRegex(live, r"=== Claude run \d+ \(Pat: trim test\) ===\n")
        self.assertRegex(live, r"=== Claude run \d+ finished: ok \(\d+s\) ===\n\n$")


class TimeoutTests(unittest.TestCase):
    def test_timeout_note(self):
        hook = FakeWebhook()
        env = Env(hook.port, timeout=1)
        try:
            env.ctl({"mode": "ok", "sleep": 6})
            s, _ = env.send("slow one")
            self.assertEqual(s, 200)
            self.assertTrue(env.wait_idle(timeout=30))
            self.assertIn("_(Claude could not reply: timed out after 1s)_", env.chat().decode("utf-8"))
            live = env.live()
            self.assertIn("START Claude run started", live)    # lines streamed before the kill
            self.assertIn("FAIL  timed out after 1s", live)
            self.assertIn("finished: failed", live)
            self.assertFalse(env.activity()["claude"]["running"])
        finally:
            env.close()
            hook.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
