"""Test helpers for Grok Claude Bridge. Python 3 stdlib only.

Mock servers listen on 127.0.0.1 with random ports and are never reachable
from outside this machine. No real webhook is ever called.
"""
import functools
import http.server
import json
import os
import pty
import select
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import traceback

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PWSH = shutil.which("pwsh")
NODE = shutil.which("node")
import uuid  # noqa: E402
CANARY = "GCB-CANARY-" + uuid.uuid4().hex + "-SECRET"  # made at run time, so no file contains it

# ---------------------------------------------------------------- runner

RESULTS = []          # (name, status, seconds, note)
_TESTS = []


class NotRun(Exception):
    """Raise to mark a test NOT RUN (never counted as passed)."""


def test(name):
    def deco(fn):
        _TESTS.append((name, fn))
        return fn
    return deco


def note(msg):
    """Attach an informational line (e.g. a timing) to the current test."""
    _CURRENT["notes"].append(msg)
    print("      " + msg)


_CURRENT = {"notes": []}


def run_all(selected=None):
    for name, fn in _TESTS:
        if selected and not any(s in name for s in selected):
            continue
        _CURRENT["notes"] = []
        t0 = time.time()
        print("[ RUN  ] " + name, flush=True)
        try:
            fn()
            status, extra = "PASS", ""
        except NotRun as e:
            status, extra = "NOT RUN", str(e)
        except Exception as e:  # noqa: BLE001
            status = "FAIL"
            extra = "%s: %s" % (type(e).__name__, e)
            traceback.print_exc()
        dt = time.time() - t0
        notes = list(_CURRENT["notes"])
        if extra:
            notes.append(extra)
        RESULTS.append((name, status, dt, notes))
        print("[%-7s] %s (%.2fs)%s" % (status, name, dt, (" - " + extra) if extra else ""), flush=True)
    print("\n================ SUMMARY ================")
    for name, status, dt, notes in RESULTS:
        print("%-8s %6.2fs  %s" % (status, dt, name))
        for n in notes:
            print("                  " + n)
    counts = {}
    for _, s, _, _ in RESULTS:
        counts[s] = counts.get(s, 0) + 1
    print("TOTAL: %d  PASS: %d  FAIL: %d  NOT RUN: %d" % (
        len(RESULTS), counts.get("PASS", 0), counts.get("FAIL", 0), counts.get("NOT RUN", 0)))
    return 1 if counts.get("FAIL") else 0


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


# ---------------------------------------------------------------- sandbox

class Sandbox:
    """A throwaway HOME / LOCALAPPDATA / project under the system temp folder."""

    def __init__(self, with_claude=True, extra_path=None):
        self.root = tempfile.mkdtemp(prefix="gcb-test-")
        self.home = os.path.join(self.root, "home")
        self.lad = os.path.join(self.root, "localappdata")
        self.project = os.path.join(self.root, "proj with space")
        self.bin = os.path.join(self.root, "bin")
        for d in (self.home, self.lad, self.project, self.bin):
            os.makedirs(d)
        if with_claude:
            p = os.path.join(self.bin, "claude")
            with open(p, "w") as f:
                f.write("#!/bin/sh\necho 'fake claude for tests'\n")
            os.chmod(p, 0o755)
        path = [self.bin]
        if extra_path:
            path += extra_path
        path += ["/usr/local/bin", "/usr/bin", "/bin"]
        self.env = {
            "HOME": self.home,
            "LOCALAPPDATA": self.lad,
            "PATH": os.pathsep.join(path),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TMPDIR": os.path.join(self.root, "tmp"),
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "POWERSHELL_TELEMETRY_OPTOUT": "1",
            "POWERSHELL_UPDATECHECK": "Off",
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        }
        os.makedirs(self.env["TMPDIR"])

    @property
    def data_dir(self):
        return os.path.join(self.home, ".local", "share", "grok-claude-bridge")

    @property
    def config(self):
        return os.path.join(self.home, ".config", "grok-claude-bridge", "config.json")

    @property
    def win_dir(self):
        return os.path.join(self.lad, "GrokClaudeBridge")

    def p(self, *parts):
        return os.path.join(self.project, *parts)

    def write_config(self, url, secret=CANARY):
        os.makedirs(os.path.dirname(self.config), exist_ok=True)
        with open(self.config, "w") as f:
            json.dump({"webhook_url": url, "secret": secret}, f)
        os.chmod(self.config, 0o600)
        os.makedirs(self.win_dir, exist_ok=True)
        with open(os.path.join(self.win_dir, "config.json"), "w") as f:
            json.dump({"webhook_url": url, "secret": secret}, f)

    def install_scripts(self):
        """Copy the payload into both per-user folders (for tests that skip the installer)."""
        os.makedirs(self.data_dir, exist_ok=True)
        os.makedirs(self.win_dir, exist_ok=True)
        for f in ("ask-bot.sh", "check-inbox.sh", "watch-inbox.sh", "gcb-common.sh", "gcb-json.py", "gcb-json.js"):
            shutil.copy(os.path.join(REPO, f), self.data_dir)
        for f in ("ask-bot.ps1", "check-inbox.ps1", "watch-inbox.ps1"):
            shutil.copy(os.path.join(REPO, f), self.win_dir)

    def run(self, args, stdin=None, env=None, cwd=None, timeout=60):
        e = dict(self.env)
        if env:
            e.update(env)
        t0 = time.time()
        r = subprocess.run(args, input=stdin, env=e, cwd=cwd or self.project,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        r.elapsed = time.time() - t0
        r.out = r.stdout.decode("utf-8", "replace")
        r.err = r.stderr.decode("utf-8", "replace")
        return r

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.cleanup()


def need_pwsh():
    if not PWSH:
        raise NotRun("pwsh not available")


def need_node():
    if not NODE:
        raise NotRun("node not available")


def runtimes():
    """JSON runtimes for the bash scripts that can run here."""
    r = [("python", [])]
    if NODE:
        r.append(("node", [os.path.dirname(NODE)]))
    return r


# ---------------------------------------------------------------- mock webhook

class _Recorder(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        self.server.requests.append({"path": self.path, "headers": dict(self.headers.items()),
                                     "body": body})
        code = self.server.status
        self.send_response(code)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


class _TS(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class MockWebhook:
    """Records POSTs on 127.0.0.1:<random>."""

    def __init__(self, status=200):
        self.srv = _TS(("127.0.0.1", 0), _Recorder)
        self.srv.requests = []
        self.srv.status = status
        self.port = self.srv.server_address[1]
        self.url = "http://127.0.0.1:%d/hook" % self.port
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    @property
    def requests(self):
        return self.srv.requests

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class HangingWebhook:
    """Accepts TCP connections on 127.0.0.1 and never answers."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.url = "http://127.0.0.1:%d/hook" % self.port
        self.conns = []
        self.stop = False
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    def _loop(self):
        self.sock.settimeout(0.2)
        while not self.stop:
            try:
                c, _ = self.sock.accept()
                self.conns.append(c)
            except OSError:
                pass

    def close(self):
        self.stop = True
        for c in self.conns:
            c.close()
        self.sock.close()


def closed_port_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return "http://127.0.0.1:%d/hook" % port


# ---------------------------------------------------------------- static file server

class StaticServer:
    """Serves a folder over http on 127.0.0.1 (stands in for REPO_RAW_BASE)."""

    def __init__(self, folder):
        handler = functools.partial(_QuietStatic, directory=folder)
        self.srv = _TS(("127.0.0.1", 0), handler)
        self.port = self.srv.server_address[1]
        self.base = "http://127.0.0.1:%d" % self.port
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class _QuietStatic(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def make_site(root, refs=("main",)):
    """Lay out the repo files as REPO_RAW_BASE/<ref>/<file> for each ref."""
    for ref in refs:
        d = os.path.join(root, ref)
        os.makedirs(d)
        for f in os.listdir(REPO):
            src = os.path.join(REPO, f)
            if os.path.isfile(src):
                shutil.copy(src, d)
    return root


# ---------------------------------------------------------------- pty driver

def run_pty(argv, env, cwd, script, timeout=90):
    """Run argv on a new pseudo-terminal (it becomes /dev/tty).

    script: list of (expected_substring, text_to_type). Returns (exit_code, transcript).
    """
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.chdir(cwd)
            os.execvpe(argv[0], argv, env)
        finally:
            os._exit(127)
    out = b""
    step = 0
    deadline = time.time() + timeout
    status = None
    try:
        while time.time() < deadline:
            r, _, _ = select.select([fd], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                out += chunk
                # Answer cursor-position queries like a real terminal would
                # (pwsh's console host waits for the reply before echoing).
                for _ in range(chunk.count(b"\x1b[6n")):
                    os.write(fd, b"\x1b[1;1R")
            if step < len(script) and script[step][0].encode() in out:
                time.sleep(0.15)
                os.write(fd, script[step][1].encode())
                step += 1
                out += b"\n<<typed step %d>>\n" % step
            wp, st = os.waitpid(pid, os.WNOHANG)
            if wp:
                status = st
                # drain
                while True:
                    r, _, _ = select.select([fd], [], [], 0.2)
                    if not r:
                        break
                    try:
                        chunk = os.read(fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    out += chunk
                break
    finally:
        if status is None:
            try:
                os.kill(pid, signal.SIGKILL)
                _, status = os.waitpid(pid, 0)
            except OSError:
                pass
        os.close(fd)
    code = os.waitstatus_to_exitcode(status) if status is not None else -1
    return code, out.decode("utf-8", "replace")


def ps_snapshot():
    """Command lines of every process (what `ps` would show)."""
    lines = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                lines.append(f.read().replace(b"\0", b" ").decode("utf-8", "replace"))
        except OSError:
            pass
    return lines


def grep_tree(root, needle, skip=()):
    """Return files under root whose bytes contain needle (also inside .zip files)."""
    import zipfile
    hits = []
    nb = needle.encode()
    for dp, dn, fn in os.walk(root):
        for f in fn:
            p = os.path.join(dp, f)
            if any(os.path.abspath(p) == os.path.abspath(s) for s in skip):
                continue
            try:
                with open(p, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
            if nb in data:
                hits.append(p)
            if f.endswith(".zip"):
                try:
                    with zipfile.ZipFile(p) as z:
                        for n in z.namelist():
                            if nb in z.read(n):
                                hits.append(p + "!" + n)
                except zipfile.BadZipFile:
                    pass
    return hits


def main_entry():
    sel = sys.argv[1:]
    sys.exit(run_all(sel))
