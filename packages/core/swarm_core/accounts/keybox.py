"""Sealed storage for users' API keys.

The public site only has the public key, so it can seal a secret but never open one: a break-in there does not
reveal the stored keys. The private key belongs to the service that trades for users and to nobody else.

New pair: python -m swarm_core.accounts.keybox <file for the private key>   (prints the public key)
"""

from __future__ import annotations

import base64
import json
import os
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_NONCE = bytes(12)  # safe: every message has its own one-time key


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _key(shared: bytes, eph: bytes, pub: bytes) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt=eph + pub, info=b"swarm site keybox v1").derive(shared)


def new_pair() -> tuple[str, str]:
    """(private, public), base64."""
    k = X25519PrivateKey.generate()
    return _b64(k.private_bytes_raw()), _b64(k.public_key().public_bytes_raw())


def seal(public: str, owner: str, data: dict[str, str]) -> str:
    """`owner` (the user's id) is bound to the result: it can't be moved to another user's row."""
    pub = base64.b64decode(public, validate=True)
    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes_raw()
    k = _key(eph.exchange(X25519PublicKey.from_public_bytes(pub)), eph_pub, pub)
    return "v1." + _b64(eph_pub + AESGCM(k).encrypt(_NONCE, json.dumps(data).encode(), owner.encode()))


def unseal(private: str, owner: str, sealed: str) -> dict[str, str]:
    version, _, body = sealed.partition(".")
    if version != "v1":
        raise ValueError("unknown keybox version")
    raw = base64.b64decode(body, validate=True)
    priv = X25519PrivateKey.from_private_bytes(base64.b64decode(private.strip(), validate=True))
    k = _key(priv.exchange(X25519PublicKey.from_public_bytes(raw[:32])), raw[:32], priv.public_key().public_bytes_raw())
    return json.loads(AESGCM(k).decrypt(_NONCE, raw[32:], owner.encode()))


if __name__ == "__main__":
    private, public = new_pair()
    # O_EXCL: never overwrite an existing key, the stored secrets would be lost
    with os.fdopen(os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(private + "\n")
    print(public)
