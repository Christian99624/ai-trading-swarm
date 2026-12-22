import hashlib
import hmac
import json
import time

import pytest
from swarm_core.accounts import security as sec


@pytest.fixture
def owner(tmp_path):
    salt = bytes(16)
    f = tmp_path / "secret.json"
    f.write_text(json.dumps({"user": "Boss", "salt": salt.hex(), "session_key": "ab" * 32,
                             "hash": hashlib.scrypt(b"right horse", salt=salt, n=2**14, r=8, p=1).hex()}))
    return sec.Owner(str(f))


def test_password_roundtrip():
    h = sec.hash_password("correct horse")
    assert h != sec.hash_password("correct horse")
    assert sec.check_password("correct horse", h)
    assert not sec.check_password("wrong horse", h)
    assert not sec.check_password("anything", None)


@pytest.mark.parametrize("raw,ok", [
    (" You@Mail.com ", "you@mail.com"), ("a.b+c@sub.example.org", "a.b+c@sub.example.org"),
    ("boss", None), ("a@b", None), ("a@b..com", None), ("a b@c.com", None),
    ("a@b.com\nBcc: x@y.com", None), ("a,b@c.com", None), ("", None)])
def test_norm_email(raw, ok):
    assert sec.norm_email(raw) == ok


def test_owner_cookie(owner):
    assert owner.cookie_ok(owner.cookie(60))
    assert not owner.cookie_ok(owner.cookie(-1))
    exp, sig = owner.cookie(60).split(".")
    for bad in (None, "", "x", ".", f"{int(exp) + 1}.{sig}", f"{exp}.", f"{exp}.{sig[:-1]}", "²." + sig, exp + ".é"):
        assert not owner.cookie_ok(bad)
    # the cookie the old login page gave out keeps working
    old = str(int(time.time()) + 100)
    assert owner.cookie_ok(old + "." + hmac.new(bytes.fromhex("ab" * 32), old.encode(), hashlib.sha256).hexdigest())


def test_owner_login(owner):
    assert owner.is_user(" boss ") and not owner.is_user("boss@mail.com")
    assert owner.password_ok("right horse") and not owner.password_ok("nope")


def test_without_login_file_nobody_is_owner():
    o = sec.Owner(None)
    assert not o.is_user("") and not o.password_ok("") and not o.cookie_ok("1.x")


def test_limiter():
    lim = sec.Limiter(2, 100)
    lim.hit("a", 0)
    lim.hit("a", 50)
    assert lim.blocked("a", 60) and not lim.blocked("b", 60)
    assert not lim.blocked("a", 101)
    lim.hit("a", 102)
    lim.undo("a")
    assert not lim.blocked("a", 103)
