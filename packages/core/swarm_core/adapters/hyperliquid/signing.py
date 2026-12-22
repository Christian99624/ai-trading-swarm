"""Hyperliquid L1 action signature (same scheme as the official python SDK, checked against it in the tests).

Only trading actions are signed here. Transfers and withdrawals use another scheme ("user signed" actions) that
this project deliberately does not implement.
"""

from __future__ import annotations

from typing import Any

import msgpack
from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import keccak, to_hex

_DOMAIN = {"chainId": 1337, "name": "Exchange", "verifyingContract": "0x" + "0" * 40, "version": "1"}
_TYPES = {
    "Agent": [{"name": "source", "type": "string"}, {"name": "connectionId", "type": "bytes32"}],
    "EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                     {"name": "chainId", "type": "uint256"}, {"name": "verifyingContract", "type": "address"}],
}


def action_hash(action: dict[str, Any], nonce: int, expires_after: int | None) -> bytes:
    data = msgpack.packb(action) + nonce.to_bytes(8, "big") + b"\x00"  # 0: no vault / sub-account
    if expires_after is not None:
        data += b"\x00" + expires_after.to_bytes(8, "big")
    return keccak(data)


def sign_action(private_key: str, action: dict[str, Any], nonce: int, expires_after: int | None,
                mainnet: bool) -> dict[str, Any]:
    msg = {"domain": _DOMAIN, "types": _TYPES, "primaryType": "Agent",
           "message": {"source": "a" if mainnet else "b", "connectionId": action_hash(action, nonce, expires_after)}}
    s = Account.sign_message(encode_typed_data(full_message=msg), private_key)
    return {"r": to_hex(s.r), "s": to_hex(s.s), "v": s.v}


def address_of(private_key: str) -> str:
    return Account.from_key(private_key).address.lower()
