"""Web Push (RFC 8030/8291 + VAPID): the browser's own push service delivers to the phone, no third-party app.

iPhone: works for the dashboard added to the Home Screen (Share -> Add to Home Screen), iOS 16.4+.
Android/desktop Chrome, Edge, Firefox: works from the browser tab.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import urlparse

import structlog

log = structlog.get_logger("notify.push")

FALLBACK_SUB = "mailto:swarm-terminal@example.com"


def claims_sub(origin: str | None) -> str:
    """Apple rejects a VAPID token without a reachable contact; the dashboard's own https address is one."""
    if origin and urlparse(origin).scheme == "https" and urlparse(origin).hostname not in (None, "localhost"):
        return origin
    return FALLBACK_SUB


def _send_one(sub: dict[str, Any], body: str, private_pem: str, ttl: int) -> int:
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush

    info = {"endpoint": sub["endpoint"], "keys": sub["keys"]}
    try:
        resp = webpush(info, body, vapid_private_key=Vapid.from_pem(private_pem.encode()),
                       vapid_claims={"sub": claims_sub(sub.get("origin"))}, ttl=ttl, timeout=10,
                       headers={"Urgency": "high"})
        return getattr(resp, "status_code", 201)
    except WebPushException as e:
        code = e.response.status_code if e.response is not None else 0
        log.warning("push_refused", host=urlparse(sub["endpoint"]).hostname, status=code, error=str(e)[:200])
        return code


async def send(subs: list[dict[str, Any]], payload: dict[str, Any], private_pem: str,
               ttl: int = 6 * 3600) -> tuple[int, list[str]]:
    """Push to every subscription. Returns (delivered, endpoints that are gone and should be forgotten)."""
    body = json.dumps(payload, ensure_ascii=False)
    codes = await asyncio.gather(*(asyncio.to_thread(_send_one, s, body, private_pem, ttl) for s in subs),
                                 return_exceptions=True)
    ok, gone = 0, []
    for sub, code in zip(subs, codes, strict=True):
        if isinstance(code, BaseException):
            log.warning("push_failed", host=urlparse(sub["endpoint"]).hostname, error=str(code)[:200])
        elif code in (404, 410):  # unsubscribed or expired on the phone
            gone.append(sub["endpoint"])
        elif 200 <= code < 300:
            ok += 1
    return ok, gone
