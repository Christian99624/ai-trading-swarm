"""Read-only export for the execution-cost review. Runs inside a service container:

  docker exec -i <container> python - demo|prop|hl < dump.py > out.json.gz

Only SELECTs, Redis reads and GET / info requests. No orders, no settings, no keys or wallet address in the output.
"""
import asyncio, gzip, json, sys, time

from sqlalchemy import text
from swarm_core.config.settings import get_settings

MODE = sys.argv[1]
START = 1797292800000  # 2026-12-15 00:00 UTC
WEEK = 7 * 86400 * 1000
cfg = get_settings()


async def sql(q, **kw):
    from swarm_core.db.session import make_engine
    e = make_engine(cfg.database_url)
    async with e.connect() as c:
        await c.execute(text("SET TRANSACTION READ ONLY"))
        rows = [dict(r) for r in (await c.execute(text(q), kw)).mappings()]
    await e.dispose()
    return rows


async def pages(cl, path, **q):
    out, now, a = [], int(time.time() * 1000), START
    while a < now:
        cur = None
        while True:
            try:
                r = await cl._call("GET", path, {"category": "linear", "limit": 100, "startTime": a,
                                                 "endTime": min(a + WEEK - 1000, now), "cursor": cur} | q)
            except Exception as e:  # a window Bybit no longer keeps
                out.append({"_error": str(e)[:200], "_from": a})
                break
            out += r.get("list") or []
            cur = r.get("nextPageCursor")
            if not cur or not r.get("list"):
                break
            await asyncio.sleep(0.15)
        a += WEEK - 1000
        await asyncio.sleep(0.15)
    return out


async def bybit(key, secret):
    from swarm_core.adapters.bybit.demo import BybitDemoClient
    cl = BybitDemoClient(key or "", secret or "")
    out = {"executions": await pages(cl, "/v5/execution/list"), "orders": await pages(cl, "/v5/order/history"),
           "closed_pnl": await pages(cl, "/v5/position/closed-pnl")}
    keep = "transactionTime type symbol side funding fee cashFlow change tradePrice qty".split()
    try:
        log = await pages(cl, "/v5/account/transaction-log", accountType="UNIFIED", type="SETTLEMENT")
        out["funding"] = [{k: r[k] for k in keep + ["_error"] if k in r} for r in log]
    except Exception as e:
        out["funding_error"] = str(e)[:200]
    await cl.close()
    return out


async def redis_get(prefix):
    import redis.asyncio as redis
    r = redis.from_url(cfg.redis_url)
    j = lambda b: json.loads(b)
    out = {"closed": [j(x) for x in await r.lrange(f"{prefix}:closed", 0, -1)],
           "open": [j(x) for x in (await r.hgetall(f"{prefix}:open_trades")).values()],
           "actions": [j(x) for x in await r.lrange(f"{prefix}:actions", 0, -1)]}
    await r.aclose()
    return out


async def demo():
    acc = "(SELECT id FROM accounts WHERE name = 'bybit-demo')"
    out = {"positions": await sql(f"SELECT * FROM positions WHERE account_id = {acc}"),
           "orders_db": await sql(f"SELECT * FROM orders WHERE account_id = {acc}"),
           "fills": await sql(f"SELECT f.* FROM fills f JOIN orders o ON o.id = f.order_id WHERE o.account_id = {acc}"),
           "decisions": await sql("SELECT id, ts, symbol, timeframe, status, final_side, strategy_code, client_order_id,"
                                  " closed_at, realized_pnl, r_multiple FROM decisions WHERE id IN"
                                  f" (SELECT decision_id FROM orders WHERE account_id = {acc})"),
           "proposals": await sql("SELECT decision_id, symbol, side, entry, stop_loss, take_profit, qty, strategy_code,"
                                  " created_at FROM trade_proposals WHERE decision_id IN"
                                  f" (SELECT decision_id FROM orders WHERE account_id = {acc})"),
           "instruments": await sql("SELECT symbol, tick_size, fee_maker, fee_taker FROM instruments WHERE venue='bybit'"),
           "candles": await sql("SELECT symbol, ts, open, high, low, close FROM candles c WHERE venue='bybit' AND"
                                " timeframe='1m' AND ts >= '2026-12-15' AND EXISTS (SELECT 1 FROM fills f JOIN orders o"
                                f" ON o.id = f.order_id WHERE o.account_id = {acc} AND o.symbol = c.symbol AND"
                                " c.ts BETWEEN f.ts - interval '8 minutes' AND f.ts + interval '3 minutes')")}
    return out | await bybit(cfg.bybit_demo_api_key, cfg.bybit_demo_api_secret)


async def hl():
    from swarm_core.adapters.hyperliquid.client import HyperliquidClient
    rows = await sql("SELECT value FROM system_state WHERE key = 'hl:account'")
    addr = (rows[0]["value"] or {}).get("address") if rows else None
    c = HyperliquidClient(addr or getattr(cfg, "hl_address", None) or "")
    out = {"fills": await c.fills(START), "funding": await c.info("userFunding", user=c.address, startTime=START),
           "orders": await c.info("historicalOrders", user=c.address),
           "fees": {k: v for k, v in (await c.info("userFees", user=c.address)).items()
                    if k in ("userCrossRate", "userAddRate")}, "candles": {}}
    for coin in sorted({f["coin"] for f in out["fills"]}):
        out["candles"][coin] = await c.info("candleSnapshot", req={"coin": coin, "interval": "5m", "startTime": START,
                                                                   "endTime": int(time.time() * 1000)})
        await asyncio.sleep(0.3)
    text_ = json.dumps(out)
    assert c.address not in text_.lower()
    await c.http.aclose()
    return out | {"redis": await redis_get("hl")}


async def prop():
    return await bybit(cfg.hyro_api_key, cfg.hyro_api_secret) | {"redis": await redis_get("hyro")}


res = asyncio.run({"demo": demo, "prop": prop, "hl": hl}[MODE]())
sys.stderr.write(json.dumps({k: len(v) for k, v in res.items() if hasattr(v, "__len__")}) + "\n")
sys.stdout.buffer.write(gzip.compress(json.dumps(res, default=str).encode()))
