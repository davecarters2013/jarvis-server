import json, os, stat, tempfile, threading, time, unittest, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
import jarvis_server as j

FAKE = {
    "claude": '''#!/usr/bin/env python3
import sys,json,time,os
if sys.argv[1:3]==["auth","status"]: sys.exit(0)
p=sys.stdin.read()
assert sys.argv[sys.argv.index("--tools")+1]=="" and "ANTHROPIC_API_KEY" not in os.environ
if "warte" in p: time.sleep(30)
if "limit" in p: print(json.dumps({"is_error":True,"result":"You've hit your session limit"})); sys.exit(1)
print(json.dumps({"is_error":False,"result":"C:"+p}))''',
    "codex": '''#!/usr/bin/env python3
import sys
if sys.argv[1]=="login": sys.exit(1)
sys.stderr.write("Not logged in\\n"); sys.exit(1)''',
    "agy": '''#!/usr/bin/env python3
import sys,json
if sys.argv[1]=="login": sys.exit(0)
print(json.dumps({"status":"SUCCESS","response":"G:"+sys.argv[2]}))''',
}

class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = tempfile.mkdtemp()
        for n, t in FAKE.items():
            f = os.path.join(d, n); open(f, "w").write(t); os.chmod(f, 0o755)
        os.environ["JARVIS_PATH"] = d + ":" + os.environ["PATH"]; os.environ["ANTHROPIC_API_KEY"] = "x"
        j.Handler.code, j.Handler.runner = "ABCDEFGHJKMN", j.Runner()
        cls.s = ThreadingHTTPServer(("127.0.0.1", 0), j.Handler)
        threading.Thread(target=cls.s.serve_forever, daemon=True).start()

    def call(self, path, data=None, code="abcd-efgh-jkmn"):
        r = urllib.request.Request(f"http://127.0.0.1:{self.s.server_port}{path}", json.dumps(data).encode() if data is not None else None, {"Authorization": "Bearer " + code})
        try:
            with urllib.request.urlopen(r) as a: return a.status, json.load(a)
        except urllib.error.HTTPError as e: return e.code, json.load(e)

    def ask(self, model, prompt, id="1"): return self.call("/ask", {"id": id, "model": model, "prompt": prompt})

    def test_code(self): self.assertEqual(self.call("/status", code="falsch")[0], 401)
    def test_status(self): self.assertEqual(self.call("/status")[1]["models"], {"claude": True, "chatgpt": False, "gemini": True})
    def test_antworten(self):
        self.assertEqual(self.ask("claude", 'Grüße; "$(id)"')[1], {"text": 'C:Grüße; "$(id)"'})
        self.assertEqual(self.ask("gemini", "Hi")[1], {"text": "G:Hi"})
    def test_fehler(self):
        self.assertIn("Limit", self.ask("claude", "limit")[1]["error"])
        self.assertIn("jarvis login chatgpt", self.ask("chatgpt", "x")[1]["error"])
        self.assertEqual(self.ask("anderes", "x")[0], 400)
        self.assertEqual(self.ask("claude", "x" * 150000)[0], 400)
    def test_stopp(self):
        out = []; t = threading.Thread(target=lambda: out.append(self.ask("claude", "warte", "w"))); a = time.time(); t.start(); time.sleep(.6)
        self.call("/cancel", {"id": "w"}); t.join(5)
        self.assertEqual(out[0][0], 502); self.assertLess(time.time() - a, 5)

if __name__ == "__main__": unittest.main()
