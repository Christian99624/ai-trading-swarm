"""Signed REST client for the Bybit V5 **demo trading** account (virtual money).

The base URL is pinned to ``https://api-demo.bybit.com``. The constructor refuses any other host, so this
client can never place an order on a real-money Bybit account, whatever the configuration says.
Docs: https://bybit-exchange.github.io/docs/v5/demo
"""

from __future__ import annotations

import hashlib
import hmac
import time
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

import httpx
import orjson

DEMO_REST = "https://api-demo.bybit.com"
RECV_WINDOW = "5000"
LEVERAGE_NOT_MODIFIED = 110043


class BybitDemoError(RuntimeError):
    def __init__(self, path: str, code: int, msg: str) -> None:
        super().__init__(f"{path}: {code} {msg}")
        self.code, self.msg = code, msg


def sign(secret: str, ts: str, api_key: str, payload: str) -> str:
    """V5 HMAC-SHA256 over timestamp + api_key + recv_window + (query string | JSON body)."""
    return hmac.new(secret.encode(), f"{ts}{api_key}{RECV_WINDOW}{payload}".encode(), hashlib.sha256).hexdigest()


def fmt(v: Decimal) -> str:
    return format(v.normalize(), "f")


class BybitDemoClient:
    def __init__(self, api_key: str, api_secret: str, base_url: str = DEMO_REST,
                 http: httpx.AsyncClient | None = None) -> None:
        if base_url.rstrip("/") != DEMO_REST:
            raise ValueError("BybitDemoClient only talks to the demo-trading host api-demo.bybit.com")
        if not api_key or not api_secret:
            raise ValueError("Bybit demo API key/secret are empty")
        self.key, self.secret = api_key, api_secret
        self.http = http or httpx.AsyncClient(base_url=DEMO_REST, timeout=10)

    async def _call(self, method: str, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        ts = str(int(time.time() * 1000))
        if method == "GET":
            payload = urlencode(params)
            headers = self._headers(ts, payload)
            r = await self.http.get(path + (f"?{payload}" if payload else ""), headers=headers)
        else:
            payload = orjson.dumps(params).decode()
            headers = self._headers(ts, payload) | {"Content-Type": "application/json"}
            r = await self.http.post(path, content=payload, headers=headers)
        r.raise_for_status()
        body = r.json()
        if body.get("retCode") != 0:
            raise BybitDemoError(path, int(body.get("retCode", -1)), str(body.get("retMsg")))
        return body.get("result") or {}

    def _headers(self, ts: str, payload: str) -> dict[str, str]:
        return {"X-BAPI-API-KEY": self.key, "X-BAPI-TIMESTAMP": ts, "X-BAPI-RECV-WINDOW": RECV_WINDOW,
                "X-BAPI-SIGN": sign(self.secret, ts, self.key, payload)}

    # ---- account / positions ---------------------------------------------------------

    async def wallet(self) -> dict[str, Decimal]:
        """USDT figures of the unified account (other coins on the demo account don't move sizing or limits)."""
        res = await self._call("GET", "/v5/account/wallet-balance", {"accountType": "UNIFIED", "coin": "USDT"})
        acc = (res.get("list") or [{}])[0]
        coin = next((c for c in acc.get("coin", []) if c.get("coin") == "USDT"), {})

        def d(src: dict[str, Any], k: str) -> Decimal:
            return Decimal(src.get(k) or "0")

        return {"equity": d(coin, "equity"), "wallet": d(coin, "walletBalance"), "upnl": d(coin, "unrealisedPnl"),
                "available": d(acc, "totalAvailableBalance"), "account_equity": d(acc, "totalEquity")}

    async def positions(self) -> list[dict[str, Any]]:
        res = await self._call("GET", "/v5/position/list", {"category": "linear", "settleCoin": "USDT", "limit": 200})
        return [p for p in res.get("list", []) if Decimal(p.get("size") or "0") != 0]

    async def instrument(self, symbol: str) -> dict[str, Any] | None:
        res = await self._call("GET", "/v5/market/instruments-info", {"category": "linear", "symbol": symbol})
        items = res.get("list") or []
        return items[0] if items else None

    async def turnover_24h(self, symbol: str) -> Decimal:
        res = await self._call("GET", "/v5/market/tickers", {"category": "linear", "symbol": symbol})
        items = res.get("list") or [{}]
        return Decimal(items[0].get("turnover24h") or "0")

    async def set_leverage(self, symbol: str, leverage: int) -> None:
        try:
            await self._call("POST", "/v5/position/set-leverage", {
                "category": "linear", "symbol": symbol, "buyLeverage": str(leverage), "sellLeverage": str(leverage)})
        except BybitDemoError as e:
            if e.code != LEVERAGE_NOT_MODIFIED:
                raise

    # ---- orders ----------------------------------------------------------------------

    async def market(self, symbol: str, side: str, qty: Decimal, reduce_only: bool, link_id: str,
                     stop_loss: Decimal | None = None, take_profit: Decimal | None = None) -> str:
        """Market order; stop_loss / take_profit are attached to the resulting position by Bybit itself."""
        params: dict[str, Any] = {
            "category": "linear", "symbol": symbol, "side": side, "orderType": "Market", "qty": fmt(qty),
            "reduceOnly": reduce_only, "positionIdx": 0, "orderLinkId": link_id[:36]}
        if not reduce_only and (stop_loss is not None or take_profit is not None):
            params["tpslMode"] = "Full"
            if stop_loss is not None:
                params["stopLoss"] = fmt(stop_loss)
            if take_profit is not None:
                params["takeProfit"] = fmt(take_profit)
        res = await self._call("POST", "/v5/order/create", params)
        return str(res.get("orderId", ""))

    async def limit(self, symbol: str, side: str, qty: Decimal, price: Decimal, link_id: str,
                    stop_loss: Decimal | None = None, take_profit: Decimal | None = None) -> str:
        """Resting limit order (GTC; our engine cancels it when its bar is over); SL/TP attach on fill."""
        params: dict[str, Any] = {
            "category": "linear", "symbol": symbol, "side": side, "orderType": "Limit", "qty": fmt(qty),
            "price": fmt(price), "timeInForce": "GTC", "reduceOnly": False, "positionIdx": 0,
            "orderLinkId": link_id[:36]}
        if stop_loss is not None or take_profit is not None:
            params["tpslMode"] = "Full"
            if stop_loss is not None:
                params["stopLoss"] = fmt(stop_loss)
            if take_profit is not None:
                params["takeProfit"] = fmt(take_profit)
        res = await self._call("POST", "/v5/order/create", params)
        return str(res.get("orderId", ""))

    async def cancel(self, symbol: str, link_id: str) -> None:
        await self._call("POST", "/v5/order/cancel", {"category": "linear", "symbol": symbol,
                                                      "orderLinkId": link_id[:36]})

    async def trading_stop(self, symbol: str, stop_loss: Decimal | None, take_profit: Decimal | None) -> None:
        await self._call("POST", "/v5/position/trading-stop", {
            "category": "linear", "symbol": symbol, "tpslMode": "Full", "positionIdx": 0,
            "stopLoss": fmt(stop_loss) if stop_loss is not None else "0",
            "takeProfit": fmt(take_profit) if take_profit is not None else "0"})

    async def order(self, symbol: str, link_id: str) -> dict[str, Any] | None:
        """Order by orderLinkId: open orders first, then history (filled market orders move there fast)."""
        for path in ("/v5/order/realtime", "/v5/order/history"):
            res = await self._call("GET", path, {"category": "linear", "symbol": symbol, "orderLinkId": link_id[:36]})
            items = res.get("list") or []
            if items:
                return items[0]
        return None

    async def executions(self, symbol: str, start_ms: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """Own trade executions (newest first): execPrice, execQty, execFee, side, orderLinkId, stopOrderType."""
        res = await self._call("GET", "/v5/execution/list",
                               {"category": "linear", "symbol": symbol, "startTime": start_ms, "limit": limit})
        return res.get("list") or []

    async def closed_pnl(self, symbol: str | None, limit: int = 10,
                         start_ms: int | None = None) -> list[dict[str, Any]]:
        """Closed positions, newest first; ``symbol=None`` lists every coin (Bybit keeps 7 days without startTime)."""
        q: dict[str, Any] = {"category": "linear", "limit": limit}
        if symbol:
            q["symbol"] = symbol
        if start_ms:
            q["startTime"] = start_ms
        res = await self._call("GET", "/v5/position/closed-pnl", q)
        return res.get("list") or []

    async def close(self) -> None:
        await self.http.aclose()
