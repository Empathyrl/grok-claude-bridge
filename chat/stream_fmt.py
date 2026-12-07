"""stream_fmt.py - turn `claude -p --verbose --output-format stream-json` lines into readable text.
Usage:  claude -p --verbose --output-format stream-json ... | py -3 stream_fmt.py [logfile]
Also importable: fmt_event(obj) -> list[str]. Standard library only."""
import json, sys, time

def _short(s, n=160):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 3] + "..."

def _text_of(c):
    """tool_result content may be a string or a list of {type:text,text:...} blocks."""
    if isinstance(c, list):
        return " ".join(str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in c)
    return c

def _tool_line(name, inp):
    inp = inp if isinstance(inp, dict) else {}
    if name in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
        return "EDIT  %s %s" % (name, _short(inp.get("file_path", ""), 120))
    if name == "Read":
        return "READ  %s" % _short(inp.get("file_path", ""), 120)
    if name in ("Bash", "PowerShell"):
        return "RUN   %s" % _short(inp.get("command", ""), 140)
    if name in ("Glob", "Grep"):
        return "FIND  %s %s" % (name, _short(inp.get("pattern", ""), 100))
    return "TOOL  %s %s" % (name, _short(json.dumps(inp), 100))

def fmt_event(o):
    out = []
    t = o.get("type")
    if t == "system" and o.get("subtype") == "init":
        out.append("START Claude run started (model %s)" % o.get("model", "?"))
    elif t == "assistant":
        for b in (o.get("message") or {}).get("content", []) or []:
            if b.get("type") == "text" and b.get("text", "").strip():
                out.append("SAY   " + _short(b["text"], 300))
            elif b.get("type") == "tool_use":
                out.append(_tool_line(b.get("name", "?"), b.get("input")))
            elif b.get("type") == "thinking":
                out.append("THINK ...")
    elif t == "user":
        c = (o.get("message") or {}).get("content", [])
        if isinstance(c, list):
            for b in c:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error"):
                    out.append("FAIL  " + _short(_text_of(b.get("content", "")), 160))
    elif t == "result":
        out.append("%s  %s" % ("ERROR" if o.get("is_error") else "DONE ", _short(o.get("result", ""), 300)))
    return out

def main():
    log = sys.argv[1] if len(sys.argv) > 1 else None
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            o = json.loads(raw)
        except Exception:
            lines = ["RAW   " + _short(raw)]
        else:
            lines = fmt_event(o)
        for ln in lines:
            ln = "[%s] %s" % (time.strftime("%H:%M:%S"), ln)
            print(ln, flush=True)
            if log:
                with open(log, "a", encoding="utf-8") as f:
                    f.write(ln + "\n")


def run_claude(prompt_file, log, claude_args):
    """Spawn claude -p in stream-json mode, show readable lines live, append them to log."""
    import subprocess, os, shutil
    exe = shutil.which("claude") or os.path.join(
        os.path.expanduser("~"), ".local", "bin", "claude.exe" if os.name == "nt" else "claude")
    cmd = [exe, "-p", "--verbose", "--output-format", "stream-json"] + list(claude_args)
    with open(prompt_file, "r", encoding="utf-8-sig") as f:
        prompt = f.read()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         encoding="utf-8", errors="replace", bufsize=1)
    p.stdin.write(prompt); p.stdin.close()
    for raw in p.stdout:
        raw = raw.strip()
        if not raw:
            continue
        try:
            lines = fmt_event(json.loads(raw))
        except Exception:
            lines = ["RAW   " + _short(raw)]
        for ln in lines:
            ln = "[%s] %s" % (time.strftime("%H:%M:%S"), ln)
            print(ln, flush=True)
            if log:
                with open(log, "a", encoding="utf-8") as f:
                    f.write(ln + "\n")
    return p.wait()
if __name__ == "__main__" and len(sys.argv) > 3 and sys.argv[1] == "--run":
    sys.exit(run_claude(sys.argv[2], sys.argv[3], sys.argv[4:]))
elif __name__ == "__main__":
    main()