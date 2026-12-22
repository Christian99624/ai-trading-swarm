"""Manual control of the prop account: gateway queues the command, services/prop_hyro runs it on (fake) Bybit."""

from __future__ import annotations

import asyncio
from decimal import Decimal as D

from swarm_core.bus import streams as S


class FakeProp:
    def __init__(self):
        self.pos = {"SOLUSDT": {"side": "Sell", "size": D("10"), "sl": D("105"), "tp": D("90")}}
        self.orders = []

    async def positions(self):
        return [{"symbol": s, "side": p["side"], "size": str(p["size"]), "avgPrice": "100", "markPrice": "99",
                 "unrealisedPnl": "10", "stopLoss": str(p["sl"] or ""), "takeProfit": str(p["tp"] or "")}
                for s, p in self.pos.items() if p["size"] > 0]

    async def instrument(self, sym):
        return {"lotSizeFilter": {"qtyStep": "0.1", "minOrderQty": "0.1"}, "priceFilter": {"tickSize": "0.01"}}

    async def market(self, sym, side, qty, reduce_only, link, stop_loss=None, take_profit=None):
        self.orders.append((sym, side, qty, reduce_only))
        self.pos[sym]["size"] -= qty
        return "oid"

    async def trading_stop(self, sym, sl, tp):
        self.pos[sym]["sl"], self.pos[sym]["tp"] = sl, tp


async def test_prop_buttons_reach_the_prop_service(stack):
    bus, client, _ = stack
    from services.prop_hyro.main import HyroFollower

    f = HyroFollower()
    f.cfg = f.cfg.model_copy(update={"hyro_dry_run": False})
    f.client = FakeProp()
    await bus.set_json("hyro:status", {"enabled": True, "ok": True, "positions": [
        {"symbol": "SOLUSDT", "side": "Sell", "size": "10", "avg_price": "100", "mark": "99"}]})
    await bus.set_json("md:instrument:bybit:SOLUSDT", {"tick_size": "0.01", "fee_taker": "0.00055"})
    task = asyncio.create_task(f.commands())
    try:
        r = await client.post("/api/v1/prop/hyro/positions/SOLUSDT/protect", json={"stop_loss": "101"})
        assert r.status_code == 200, r.text
        assert f.client.pos["SOLUSDT"]["sl"] == D("101") and f.client.pos["SOLUSDT"]["tp"] == D("90")
        st = await bus.get_json("hyro:status")
        assert st["positions"][0]["manual"] is True and st["positions"][0]["stop_loss"] == "101"

        bad = await client.post("/api/v1/prop/hyro/positions/SOLUSDT/protect", json={"take_profit": "100"})
        assert bad.status_code == 400 and "тейк" in bad.json()["detail"]

        half = await client.post("/api/v1/prop/hyro/positions/SOLUSDT/close?fraction=0.5")
        assert half.status_code == 200, half.text
        assert f.client.orders == [("SOLUSDT", "Buy", D("5.0"), True)]

        low = await client.put("/api/v1/prop/hyro/positions/SOLUSDT/auto-breakeven", json={"trigger": "99.95"})
        assert low.status_code == 400  # short: breakeven ~99.87, trigger must be below it
        ok = await client.put("/api/v1/prop/hyro/positions/SOLUSDT/auto-breakeven", json={"trigger": "98"})
        assert ok.status_code == 200, ok.text
        assert S.loads(await bus.r.hget("hyro:auto_be", "SOLUSDT"))["stop"] == ok.json()["stop"]
        assert (await client.delete("/api/v1/prop/hyro/positions/SOLUSDT/auto-breakeven")).json()["ok"]

        none = await client.post("/api/v1/prop/hyro/positions/BTCUSDT/close")
        assert none.status_code == 400

        # the prop-only order: never without a stop, refused on a coin that already has a position or a wrong stop
        from swarm_core.prop.hyro import make_rules
        f.rules = make_rules("two_step", D("5000"))
        order = {"symbol": "SOLUSDT", "side": "buy", "qty": "1", "stop_loss": "95"}
        assert (await client.post("/api/v1/prop/hyro/orders", json=order | {"stop_loss": None})).status_code == 422
        held = await client.post("/api/v1/prop/hyro/orders", json=order)
        assert held.status_code == 400 and "уже есть позиция" in held.json()["detail"]
        await bus.set_json(S.mark_key("bybit", "BTCUSDT"), {"mark_price": "100"})
        wrong = await client.post("/api/v1/prop/hyro/orders", json=order | {"symbol": "BTCUSDT", "stop_loss": "101"})
        assert wrong.status_code == 400 and "стоп" in wrong.json()["detail"]
        assert len(f.client.orders) == 1  # only the earlier half close reached Bybit
    finally:
        task.cancel()
