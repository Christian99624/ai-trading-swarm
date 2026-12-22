"""Passwords, codes, tokens and the dashboard owner's login. No I/O except reading the owner's login file."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass, field

EMAIL_RE = re.compile(r"^[^@\s<>,;:\"()\[\]\\]{1,64}@[a-z0-9](?:[a-z0-9.-]{0,185})\.[a-z]{2,63}$")
MIN_PASSWORD, MAX_PASSWORD = 10, 200
_N, _R, _P = 2**15, 8, 1


def norm_email(raw: str) -> str | None:
    e = raw.strip().lower()
    return e if len(e) <= 254 and ".." not in e and EMAIL_RE.match(e) else None


def _scrypt(pw: str, salt: bytes, n: int) -> bytes:
    return hashlib.scrypt(pw.encode(), salt=salt, n=n, r=_R, p=_P, maxmem=128 * 1024 * 1024)


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${_N}${salt.hex()}${_scrypt(pw, salt, _N).hex()}"


def check_password(pw: str, stored: str | None) -> bool:
    """Takes the same time for an unknown user (stored=None), so replies don't reveal who is registered."""
    if stored is None:
        _scrypt(pw, b"\0" * 16, _N)
        return False
    _, n, salt, digest = stored.split("$")
    return hmac.compare_digest(_scrypt(pw, bytes.fromhex(salt), int(n)), bytes.fromhex(digest))


def new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def code_hash(code_id: str, code: str) -> str:
    return hashlib.sha256(f"{code_id}:{code}".encode()).hexdigest()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Owner:
    """The dashboard owner's login: same file and same 30-day cookie format as infra/login/app.py, so a browser
    that is already logged in stays logged in. Without the file nobody is the owner."""

    def __init__(self, path: str | None) -> None:
        self.cfg: dict | None = None
        if path:
            with open(path) as f:
                self.cfg = json.load(f)
            self.key = bytes.fromhex(self.cfg["session_key"])

    def _sign(self, exp: str) -> str:
        return hmac.new(self.key, exp.encode(), hashlib.sha256).hexdigest()

    def cookie(self, ttl: int) -> str:
        exp = str(int(time.time()) + ttl)
        return f"{exp}.{self._sign(exp)}"

    def cookie_ok(self, value: str | None) -> bool:
        if not self.cfg or not value:
            return False
        exp, _, sig = value.partition(".")
        if not (exp.isascii() and exp.isdigit() and sig.isascii()):
            return False
        return hmac.compare_digest(sig, self._sign(exp)) and int(exp) > time.time()

    def is_user(self, login: str) -> bool:
        return bool(self.cfg) and hmac.compare_digest(login.strip().lower().encode(), self.cfg["user"].lower().encode())

    def password_ok(self, pw: str) -> bool:
        if not self.cfg:
            return False
        h = hashlib.scrypt(pw.strip().encode(), salt=bytes.fromhex(self.cfg["salt"]), n=2**14, r=8, p=1)
        return hmac.compare_digest(h, bytes.fromhex(self.cfg["hash"]))


@dataclass
class Limiter:
    """At most `limit` hits per key in `window` seconds (in memory: one process serves all logins)."""

    limit: int
    window: float
    hits: dict[str, list[float]] = field(default_factory=dict)

    def blocked(self, key: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        recent = [t for t in self.hits.get(key, []) if t > now - self.window]
        if recent:
            self.hits[key] = recent
        else:
            self.hits.pop(key, None)
        return len(recent) >= self.limit

    def hit(self, key: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if len(self.hits) > 10_000:
            self.hits = {k: v for k, v in self.hits.items() if v[-1] > now - self.window}
        self.hits.setdefault(key, []).append(now)

    def undo(self, key: str) -> None:
        if self.hits.get(key):
            self.hits[key].pop()
        if not self.hits.get(key):
            self.hits.pop(key, None)
