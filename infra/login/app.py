"""Login page for the public dashboard. Caddy asks /check before proxying anything (forward_auth)."""
import hashlib, hmac, json, os, threading, time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

CFG = json.load(open(os.environ.get("LOGIN_CONFIG", "/app/secret.json")))
KEY = bytes.fromhex(CFG["session_key"])
COOKIE, TTL = "swarm_session", 30 * 86400
WINDOW, MAX_FAILS = 900, 10
fails: dict[str, list[float]] = {}
lock = threading.Lock()

PAGE = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Вход</title><style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0a0a0a;color:#e5e5e5;font:16px system-ui,sans-serif}
form{width:min(320px,86vw);display:grid;gap:14px}h1{font-size:20px;margin:0 0 6px}label{display:grid;gap:6px;color:#a3a3a3;font-size:14px}
input{font:16px system-ui;padding:12px;background:#171717;color:#fff;border:1px solid #404040;border-radius:8px}
button{font:600 16px system-ui;padding:13px;border:0;border-radius:8px;background:#ff7a1a;color:#111}p{margin:0;color:#f87171}</style>
<form method="post" action="/login"><h1>AI Trading Swarm</h1>%s
<label>Логин<input name="username" autocomplete="username" autocapitalize="none" autocorrect="off" spellcheck="false" required autofocus></label>
<label>Пароль<input name="password" type="password" autocomplete="current-password" required></label>
<button>Войти</button></form></html>"""


def sign(exp: str) -> str:
    return hmac.new(KEY, exp.encode(), hashlib.sha256).hexdigest()


def valid(header: str | None) -> bool:
    try:
        exp, sig = SimpleCookie(header or "")[COOKIE].value.split(".")
        return hmac.compare_digest(sig, sign(exp)) and int(exp) > time.time()
    except Exception:
        return False


def password_ok(user: str, pw: str) -> bool:
    h = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(CFG["salt"]), n=2**14, r=8, p=1)
    return hmac.compare_digest(h, bytes.fromhex(CFG["hash"])) & hmac.compare_digest(user.encode(), CFG["user"].encode())


class H(BaseHTTPRequestHandler):
    timeout = 15

    def out(self, code: int, body: str = "", **headers: str) -> None:
        data = body.encode()
        self.send_response(code)
        for k, v in {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
                     "Content-Length": str(len(data)), **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/check":
            if valid(self.headers.get("Cookie")):
                return self.out(200)
            uri = self.headers.get("X-Forwarded-Uri", "/")
            if uri.startswith(("/api/", "/ws", "/_next/")):
                return self.out(401, "login required")
            return self.out(302, Location="/login")
        if path == "/login":
            if valid(self.headers.get("Cookie")):
                return self.out(302, Location="/")
            return self.out(200, PAGE % "")
        if path == "/logout":
            return self.out(302, Location="/login", Set_Cookie=f"{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Lax")
        self.out(404)

    do_HEAD = do_GET

    def do_POST(self) -> None:
        n = int(self.headers.get("Content-Length") or 0)
        if self.path != "/login" or not 0 < n <= 4096:
            return self.out(400)
        form = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
        ip, now = self.headers.get("X-Forwarded-For", "?"), time.time()
        with lock:
            for k in [k for k, v in fails.items() if v[-1] < now - WINDOW]:
                del fails[k]
            recent = [t for t in fails.get(ip, []) if t > now - WINDOW]
            if len(recent) >= MAX_FAILS:
                return self.out(429, PAGE % "<p>Слишком много попыток. Подожди 15 минут.</p>")
            # Scrypt under the lock: password guesses run one at a time.
            good = password_ok(form.get("username", [""])[0].strip().lower(), form.get("password", [""])[0].strip())
            if good:
                fails.pop(ip, None)
            else:
                fails[ip] = [*recent, now]
        print(json.dumps({"event": "login", "ok": good, "ip": ip}), flush=True)
        if not good:
            return self.out(401, PAGE % "<p>Неверный логин или пароль.</p>")
        exp = str(int(now) + TTL)
        self.out(303, Location="/", Set_Cookie=f"{COOKIE}={exp}.{sign(exp)}; Path=/; Max-Age={TTL}; Secure; HttpOnly; SameSite=Lax")

    def log_message(self, *a) -> None:
        pass


ThreadingHTTPServer(("0.0.0.0", 9000), H).serve_forever()
