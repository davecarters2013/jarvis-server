#!/usr/bin/env python3
"""Jarvis-Server: reicht Aufgaben aus der App an die offiziellen Programme von Claude, ChatGPT und Gemini weiter.

Lauscht nur auf 127.0.0.1. Von außen erreichbar wird er allein über `tailscale serve` im privaten Netz.
"""
import hmac
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CODE_FILE = os.environ.get("JARVIS_CODE_FILE", "/etc/jarvis/code")
PORT = int(os.environ.get("JARVIS_PORT", "8787"))
TIMEOUT = int(os.environ.get("JARVIS_TIMEOUT", "280"))
MAX_PROMPT = 100_000  # Bytes; ein einzelnes Argument darf unter Linux höchstens 128 KB haben
SYSTEM = "Du bist ein hilfreicher Assistent. Beantworte die Aufgabe direkt als Text."
NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}
STATUS = {
    "claude": ["claude", "auth", "status"],
    "chatgpt": ["codex", "login", "status"],
    "gemini": ["agy", "login", "--status"],
}


class JarvisError(Exception):
    pass


def child_env():
    """Nur das Nötigste, damit nie versehentlich ein API-Schlüssel statt des Abos benutzt wird."""
    home = os.environ.get("HOME", "/home/jarvis")
    path = f"{home}/.local/bin:/usr/local/bin:/usr/bin:/bin"
    return {"HOME": home, "PATH": os.environ.get("JARVIS_PATH", path), "LANG": "C.UTF-8", "TERM": "dumb", "NO_COLOR": "1"}


def command(model, prompt):
    """Befehl und Eingabe je Modell. Werkzeuge sind aus, soweit das Programm es zulässt."""
    chosen = os.environ.get(f"JARVIS_{model.upper()}_MODEL", "")
    pick = ["--model", chosen] if chosen else []
    if model == "claude":
        return ["claude", "-p", "--output-format", "json", "--tools", "", "--disallowedTools", "mcp__*",
                "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
                "--system-prompt", SYSTEM, *pick], prompt
    if model == "chatgpt":
        return ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
                "--sandbox", "read-only", "-c", "features.shell_tool=false", *pick, "-"], prompt
    # Bei Gemini sperren die Regeln in settings.json alle Werkzeuge.
    return ["agy", "-p", prompt, "--output-format", "json", "--disable-slash-commands", *pick], None


def parse(model, out):
    if model == "chatgpt":
        return out.strip()
    try:
        data = json.loads(out)
    except ValueError:
        return ""
    if model == "claude":
        if data.get("is_error"):
            raise JarvisError(explain(model, str(data.get("result") or data.get("subtype") or "")))
        return str(data.get("result") or "").strip()
    if data.get("status") not in (None, "SUCCESS"):
        raise JarvisError(explain(model, str(data.get("error") or data.get("status"))))
    return str(data.get("response") or "").strip()


def explain(model, detail):
    name, low = NAMES[model], detail.lower()
    if re.search(r"(usage|rate|weekly|hour|session|quota)[\w -]{0,20}(limit|exceeded|exhausted)|limit reached|hit your .*limit|too many requests|\b429\b", low):
        return f"{name}: Das Limit deines Abos ist gerade erreicht. Versuche es später noch einmal."
    if re.search(r"log ?in|logged|authenticat|unauthorized|credential|\b401\b|oauth", low):
        return f"{name} ist nicht angemeldet. Führe im Container aus: jarvis login {model}"
    lines = [x.strip() for x in detail.splitlines() if x.strip()]
    return f"{name} meldet einen Fehler. {lines[-1][:200] if lines else ''}".strip()


class Runner:
    def __init__(self):
        self.jobs, self.cancelled, self.lock = {}, {}, threading.Lock()
        self.slots = {m: threading.Semaphore(2) for m in NAMES}

    def ask(self, job, model, prompt):
        if not self.slots[model].acquire(timeout=60):
            raise JarvisError(f"{NAMES[model]} ist noch mit anderen Aufgaben beschäftigt.")
        try:
            return self._run(job, model, prompt)
        finally:
            self.slots[model].release()

    def _run(self, job, model, prompt):
        cmd, stdin = command(model, prompt)
        with tempfile.TemporaryDirectory(prefix="jarvis-") as empty:
            with self.lock:
                if self.cancelled.pop(job, None):
                    raise JarvisError("Gestoppt")
                try:
                    p = subprocess.Popen(cmd, cwd=empty, env=child_env(), text=True, encoding="utf-8", errors="replace",
                                         stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
                except FileNotFoundError:
                    raise JarvisError(f"Das Programm für {NAMES[model]} ist nicht installiert.") from None
                self.jobs[job] = p
            try:
                out, err = p.communicate(stdin, timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                kill(p)
                p.communicate()
                raise JarvisError(f"{NAMES[model]} hat zu lange gebraucht.") from None
            finally:
                with self.lock:
                    self.jobs.pop(job, None)
        text = parse(model, out)
        if p.returncode or not text:
            raise JarvisError(explain(model, err if err.strip() else out))
        return text

    def cancel(self, job):
        with self.lock:
            p = self.jobs.get(job)
            now = time.monotonic()
            self.cancelled = {k: t for k, t in self.cancelled.items() if now - t < 600}
            if not p:
                self.cancelled[job] = now
        if p:
            kill(p)


def kill(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def ready(model):
    try:
        return subprocess.run(STATUS[model], env=child_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def status():
    with ThreadPoolExecutor(3) as pool:
        return dict(zip(NAMES, pool.map(ready, NAMES)))


def clean(code):
    return re.sub(r"[^A-Z0-9]", "", code.upper())


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "Jarvis", ""
    timeout = 30
    code, runner = "", None

    def reply(self, status_code, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        given = clean(self.headers.get("Authorization", "").removeprefix("Bearer "))
        if self.code and hmac.compare_digest(given, self.code):
            return True
        time.sleep(1)
        self.reply(401, {"error": "Der Zugangscode stimmt nicht."})
        return False

    def do_GET(self):
        if self.allowed():
            self.reply(200, {"models": status()}) if self.path == "/status" else self.reply(404, {"error": "Unbekannt"})

    def do_POST(self):
        if not self.allowed():
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_PROMPT * 3:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            job = data["id"]
            if not (isinstance(job, str) and 0 < len(job) <= 80):
                raise ValueError
            if self.path == "/ask":
                model, prompt = data["model"], data["prompt"]
                if model not in NAMES or not isinstance(prompt, str) or not prompt.strip() or "\0" in prompt:
                    raise ValueError
            elif self.path != "/cancel":
                return self.reply(404, {"error": "Unbekannt"})
        except (ValueError, KeyError, TypeError):
            return self.reply(400, {"error": "Die Anfrage war ungültig oder zu lang."})
        if self.path == "/cancel":
            self.runner.cancel(job)
            return self.reply(200, {"ok": True})
        if len(prompt.encode()) > MAX_PROMPT:
            return self.reply(400, {"error": "Die Aufgabe ist zu lang."})
        try:
            self.reply(200, {"text": self.runner.ask(job, model, prompt)})
        except JarvisError as e:
            self.reply(502, {"error": str(e)})
        except BrokenPipeError:
            pass

    def log_message(self, *_):
        """Aufgaben und Zugangscode landen nicht im Protokoll."""


def main():
    if sys.argv[1:2] == ["test"]:
        bad = 0
        for m in sys.argv[2:] or NAMES:
            try:
                Runner().ask("test", m, "Antworte nur mit dem Wort OK.")
                print(f"  {NAMES[m]}: funktioniert")
            except JarvisError as e:
                bad += 1
                print(f"  {e}")
        return sys.exit(bad == len(sys.argv[2:] or NAMES))
    with open(CODE_FILE, encoding="utf-8") as f:
        Handler.code = clean(f.read())
    if len(Handler.code) < 12:
        sys.exit("Zugangscode fehlt oder ist zu kurz.")
    Handler.runner = Runner()
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    httpd.daemon_threads = True
    httpd.serve_forever()


if __name__ == "__main__":
    main()
