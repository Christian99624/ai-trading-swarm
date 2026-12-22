"""Async Hyperliquid client for perpetuals: account state, market orders with stop / take, cancels.

Orders are signed by an **API wallet** ("agent") the person approves at app.hyperliquid.xyz/API. The client refuses
the main wallet's own key, and has no transfer or withdrawal call at all.
Docs: https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api
"""

from __future__ import annotations

import re
import time
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_EVEN, Decimal
from typing import Any

import httpx

from swarm_core.adapters.hyperliquid.signing import address_of, sign_action

MAINNET = "https://api.hyperliquid.xyz"
TESTNET = "https://api.hyperliquid-testnet.xyz"
EXPIRES_MS = 10_000  # an order that reaches the exchange later than this is refused, so a timeout can't fill late
SLIPPAGE = Decimal("0.01")  # worst fill price of a market order, from the mid
TRIGGER_SLIPPAGE = Decimal("0.10")  # Hyperliquid's own tolerance for market stop / take
MODE_EVERY_S = 300
D0 = Decimal(0)
UNIFIED = {"unifiedAccount", "portfolioMargin"}


class HyperliquidError(RuntimeError):
    pass


def coin_of(symbol: str) -> str:
    """Bybit symbol -> Hyperliquid coin: BTCUSDT -> BTC, 1000PEPEUSDT -> kPEPE (both are 1000 PEPE)."""
    base = symbol.removesuffix("USDT")
    return "k" + base[4:] if base.startswith("1000") else base


def fmt(v: Decimal) -> str:
    return format(v.normalize(), "f")


def round_price(px: Decimal, sz_decimals: int, rounding: str = ROUND_HALF_EVEN) -> Decimal:
    """Perp prices: at most 5 significant figures and 6 - szDecimals decimals; whole numbers are always allowed."""
    if px <= 0:
        raise ValueError("price must be positive")
    decimals = min(max(4 - px.adjusted(), 0), max(6 - sz_decimals, 0))
    return px.quantize(Decimal(1).scaleb(-decimals), rounding=rounding)


class HyperliquidClient:
    def __init__(self, address: str, agent_key: str | None = None, testnet: bool = False,
                 http: httpx.AsyncClient | None = None) -> None:
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", address or ""):
            raise ValueError("адрес кошелька Hyperliquid должен быть вида 0x и 40 символов")
        self.address, self.mainnet = address.lower(), not testnet
        self.key = agent_key or None
        self.agent = address_of(self.key) if self.key else None
        if self.agent == self.address:
            raise ValueError("это ключ основного кошелька: нужен ключ API-кошелька (app.hyperliquid.xyz/API)")
        self.http = http or httpx.AsyncClient(base_url=TESTNET if testnet else MAINNET, timeout=10)
        self.assets: dict[str, dict[str, Any]] = {}
        self._nonce = 0
        self._mode: tuple[str, float] | None = None

    async def info(self, kind: str, **kw: Any) -> Any:
        r = await self.http.post("/info", json={"type": kind} | kw)
        r.raise_for_status()
        return r.json()

    async def _exchange(self, action: dict[str, Any]) -> list[Any]:
        if not self.key:
            raise HyperliquidError("нет ключа API-кошелька")
        now = int(time.time() * 1000)
        self._nonce = nonce = max(now, self._nonce + 1)
        expires = now + EXPIRES_MS
        sig = sign_action(self.key, action, nonce, expires, self.mainnet)
        r = await self.http.post("/exchange", json={"action": action, "nonce": nonce, "signature": sig,
                                                    "vaultAddress": None, "expiresAfter": expires})
        r.raise_for_status()
        body = r.json()
        if body.get("status") != "ok":
            raise HyperliquidError(str(body.get("response"))[:200])
        return ((body.get("response") or {}).get("data") or {}).get("statuses") or []

    # ---- reading ---------------------------------------------------------------------

    async def load_assets(self) -> None:
        meta = await self.info("meta")
        self.assets = {a["name"]: a | {"index": i} for i, a in enumerate(meta["universe"]) if not a.get("isDelisted")}

    async def mids(self) -> dict[str, Decimal]:
        return {k: Decimal(v) for k, v in (await self.info("allMids")).items()}

    async def account(self) -> dict[str, Any]:
        """Equity, free margin and open positions (coin -> signed size, entry, value, PnL)."""
        st = await self.info("clearinghouseState", user=self.address)
        if self._mode is None or time.monotonic() - self._mode[1] > MODE_EVERY_S:  # costs 20 of 1200 weight a minute
            self._mode = (await self.info("userAbstraction", user=self.address), time.monotonic())
        mode = self._mode[0]
        spot = await self.info("spotClearinghouseState", user=self.address)
        usdc = next((b for b in spot.get("balances", []) if b.get("coin") == "USDC"), {})
        pos = {p["position"]["coin"]: p["position"] for p in st.get("assetPositions", [])
               if Decimal(p["position"]["szi"]) != 0}
        upnl = sum((Decimal(p["unrealizedPnl"]) for p in pos.values()), Decimal(0))
        equity, available = Decimal(st["marginSummary"]["accountValue"]), Decimal(st["withdrawable"])
        total = Decimal(usdc.get("total") or 0)
        # Unified accounts keep all USDC in the spot state, open PnL already included (compared with the account
        # value in "portfolio" on live accounts, 22.12.2026); there the perp figures mean nothing.
        if mode in UNIFIED:
            equity, available = total, total - Decimal(usdc.get("hold") or 0)
        return {"equity": equity, "available": available, "upnl": upnl, "positions": pos, "mode": mode,
                "idle_spot": D0 if mode in UNIFIED else total}

    async def triggers(self) -> dict[str, list[dict[str, Any]]]:
        """Resting reduce-only stop / take orders by coin: oid, kind (sl | tp), px, size, side."""
        out: dict[str, list[dict[str, Any]]] = {}
        for o in await self.info("frontendOpenOrders", user=self.address):
            if o.get("isTrigger") and o.get("reduceOnly"):
                out.setdefault(o["coin"], []).append(
                    {"oid": o["oid"], "kind": "sl" if o["orderType"].startswith("Stop") else "tp",
                     "px": Decimal(o["triggerPx"]), "size": Decimal(o["sz"]), "side": o["side"]})
        return out

    async def agent_until(self) -> int | None:
        """When the API wallet's approval ends (ms). Raises if the main account has not approved it."""
        for a in await self.info("extraAgents", user=self.address):
            if a["address"].lower() == self.agent:
                return a.get("validUntil")
        role = await self.info("userRole", user=self.agent)  # the one unnamed agent is not in extraAgents
        if role.get("role") == "agent" and str((role.get("data") or {}).get("user", "")).lower() == self.address:
            return None
        raise HyperliquidError("API-кошелёк не подтверждён этим счётом или срок его доступа истёк")

    async def fills(self, start_ms: int) -> list[dict[str, Any]]:
        return await self.info("userFillsByTime", user=self.address, startTime=start_ms)

    # ---- orders ----------------------------------------------------------------------

    def _wire(self, coin: str, buy: bool, px: Decimal, size: Decimal, reduce_only: bool,
              kind: dict[str, Any]) -> dict[str, Any]:
        # key order matters: the signature covers the msgpack bytes
        return {"a": self.assets[coin]["index"], "b": buy, "p": fmt(px), "s": fmt(size), "r": reduce_only, "t": kind}

    def _trigger(self, coin: str, buy: bool, size: Decimal, px: Decimal, kind: str) -> dict[str, Any]:
        dec = self.assets[coin]["szDecimals"]
        worst = round_price(px * (1 + TRIGGER_SLIPPAGE if buy else 1 - TRIGGER_SLIPPAGE), dec)
        return self._wire(coin, buy, worst, size, True,
                          {"trigger": {"isMarket": True, "triggerPx": fmt(round_price(px, dec)), "tpsl": kind}})

    async def set_leverage(self, coin: str, leverage: int) -> None:
        """Isolated margin: a coin can lose at most the margin set aside for it."""
        lev = min(leverage, int(self.assets[coin]["maxLeverage"]))
        await self._exchange({"type": "updateLeverage", "asset": self.assets[coin]["index"], "isCross": False,
                              "leverage": lev})

    async def market(self, coin: str, buy: bool, size: Decimal, mid: Decimal, reduce_only: bool = False,
                     stop: Decimal | None = None, take: Decimal | None = None) -> tuple[Decimal, Decimal]:
        """Immediate-or-cancel order at most 1% through the mid, with stop / take attached. -> (filled, avg price)."""
        px = round_price(mid * (1 + SLIPPAGE if buy else 1 - SLIPPAGE), self.assets[coin]["szDecimals"],
                         ROUND_FLOOR if buy else ROUND_CEILING)
        orders = [self._wire(coin, buy, px, size, reduce_only, {"limit": {"tif": "Ioc"}})]
        if not reduce_only:
            orders += [self._trigger(coin, not buy, size, v, k) for k, v in (("sl", stop), ("tp", take)) if v]
        st = await self._exchange({"type": "order", "orders": orders,
                                   "grouping": "normalTpsl" if len(orders) > 1 else "na"})
        first = st[0] if st else {}
        if isinstance(first, dict) and "error" in first:
            raise HyperliquidError(first["error"])
        filled = first.get("filled") if isinstance(first, dict) else None
        if not filled:
            raise HyperliquidError(f"ордер не исполнен: {first}")
        return Decimal(filled["totalSz"]), Decimal(filled["avgPx"])

    async def place_trigger(self, coin: str, buy: bool, size: Decimal, px: Decimal, kind: str) -> None:
        st = await self._exchange({"type": "order", "orders": [self._trigger(coin, buy, size, px, kind)],
                                   "grouping": "na"})
        if not st or (isinstance(st[0], dict) and "error" in st[0]):
            raise HyperliquidError(st[0]["error"] if st else "пустой ответ на стоп / тейк")

    async def cancel(self, coin: str, oids: list[int]) -> None:
        a = self.assets[coin]["index"]
        await self._exchange({"type": "cancel", "cancels": [{"a": a, "o": o} for o in oids]})


def round_size(qty: Decimal, sz_decimals: int) -> Decimal:
    return qty.quantize(Decimal(1).scaleb(-sz_decimals), rounding=ROUND_DOWN)
