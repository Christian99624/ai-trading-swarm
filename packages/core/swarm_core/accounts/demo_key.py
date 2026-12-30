"""Checks a pasted Bybit key: it must open a demo account and be able to trade futures there. Read-only calls."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import httpx

from swarm_core.adapters.bybit.demo import BybitDemoClient, BybitDemoError

INVALID = ("Bybit не узнал этот ключ на демо-сервере. Ключ нужно создать в режиме Demo Trading, "
           "ключ реального счёта не подойдёт.")
MESSAGES = {
    10003: INVALID,
    10004: "Секрет не подходит к ключу. Скопируйте оба значения ещё раз.",
    10005: "У ключа нет нужных прав. Включите чтение и запись, контракты: ордера и позиции.",
    10010: "Ключ привязан к другому IP. Укажите в Bybit IP платформы из инструкции.",
    33004: "Срок действия ключа истёк. Создайте новый.",
}


class KeyRejected(Exception):
    """The key is wrong or unsuitable; the text is shown to the user."""


class BybitUnavailable(Exception):
    """Bybit did not answer: nothing can be said about the key."""


@dataclass(frozen=True)
class DemoKeyInfo:
    uid: str
    equity: Decimal
    ip_bound: bool
    expires_at: datetime | None


async def check(api_key: str, api_secret: str, http: httpx.AsyncClient | None = None) -> DemoKeyInfo:
    c = BybitDemoClient(api_key, api_secret, http=http)
    try:
        info = await c._call("GET", "/v5/user/query-api")
        if str(info.get("readOnly")) != "0":
            raise KeyRejected("Ключ только для чтения. Создайте ключ с правом на чтение и запись.")
        if not {"Order", "Position"} <= set((info.get("permissions") or {}).get("ContractTrade") or []):
            raise KeyRejected("У ключа нет права торговать контрактами. Включите «Контракты»: ордера и позиции.")
        uid = str(info.get("userID") or "")
        if not uid:
            raise BybitUnavailable("no user id")
        equity = (await c.wallet())["equity"]
    except BybitDemoError as e:
        if e.code in MESSAGES:
            raise KeyRejected(MESSAGES[e.code]) from None
        raise BybitUnavailable(f"code {e.code}") from None
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            raise KeyRejected(INVALID) from None
        raise BybitUnavailable(f"http {e.response.status_code}") from None
    except httpx.HTTPError as e:
        raise BybitUnavailable(type(e).__name__) from None
    finally:
        if http is None:
            await c.close()
    ips = [ip for ip in info.get("ips") or [] if ip != "*"]
    return DemoKeyInfo(uid, equity, bool(ips), None if ips else expiry_date(info.get("expiredAt")))


def expiry_date(raw: str | None) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone(UTC) if d.year > 2000 else None  # 1970 = "no date"
