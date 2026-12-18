"""Parser tests use payload shapes from the venues' public API documentation."""

from decimal import Decimal as D

import pytest
from swarm_core.adapters.binance import parse as bn
from swarm_core.adapters.bybit import parse as bb
from swarm_core.domain.models import Side


def test_binance_kline_ws():
    c = bn.kline_ws({"e": "kline", "E": 1, "s": "BTCUSDT", "k": {
        "t": 1765800000000, "T": 1765800059999, "s": "BTCUSDT", "i": "1m", "f": 1, "L": 2,
        "o": "100.0", "c": "101.5", "h": "102.0", "l": "99.5", "v": "12.3", "n": 40,
        "x": True, "q": "1240.0", "V": "7.1", "Q": "716.0", "B": "0"}})
    assert c.close == D("101.5") and c.buy_volume == D("7.1") and c.closed and c.timeframe == "1m"


def test_binance_agg_trade_taker_side():
    t = bn.agg_trade({"e": "aggTrade", "E": 1, "s": "BTCUSDT", "a": 5933014, "p": "0.001",
                      "q": "100", "f": 100, "l": 105, "T": 123456785, "m": True})
    assert t.side is Side.SELL and t.trade_id == "5933014"


def test_binance_depth_and_route():
    data = {"e": "depthUpdate", "E": 1571889248277, "T": 1571889248276, "s": "BTCUSDT",
            "U": 1, "u": 2, "pu": 0, "b": [["7403.89", "0.002"], ["7403.90", "0"]],
            "a": [["7405.96", "3.340"]]}
    book = bn.route("btcusdt@depth20@100ms", data)
    assert book.best_bid == D("7403.89") and len(book.bids) == 1 and book.best_ask == D("7405.96")


def test_binance_mark_price_and_liquidation():
    m = bn.mark_price({"e": "markPriceUpdate", "E": 1562305380000, "s": "BTCUSDT",
                       "p": "11794.15", "i": "11784.62", "P": "11784.25", "r": "0.00038167",
                       "T": 1562306400000})
    assert m.funding_rate == D("0.00038167")
    liq = bn.force_order({"e": "forceOrder", "E": 1568014460893, "o": {
        "s": "BTCUSDT", "S": "SELL", "o": "LIMIT", "f": "IOC", "q": "0.014", "p": "9910",
        "ap": "9910", "X": "FILLED", "l": "0.014", "z": "0.014", "T": 1568014460893}})
    assert liq.side is Side.SELL and liq.qty == D("0.014")


def test_binance_instrument_filters():
    inst = bn.instrument({"symbol": "BTCUSDT", "filters": [
        {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
        {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"}]}, D("0.0002"), D("0.0005"))
    assert inst.tick_size == D("0.10") and inst.lot_size == D("0.001")


def test_bybit_trade_and_liquidation():
    t = bb.public_trade({"T": 1672304486865, "s": "BTCUSDT", "S": "Buy", "v": "0.001",
                         "p": "16578.50", "L": "PlusTick", "i": "20f43950", "BT": False})
    assert t.side is Side.BUY
    liq = bb.liquidation({"T": 1739502302929, "s": "ROSEUSDT", "S": "Buy", "v": "20000", "p": "0.04499"})
    assert liq.side is Side.SELL  # a long was liquidated


def test_bybit_kline_ws():
    c = bb.kline_ws("kline.5.BTCUSDT", {"start": 1672324800000, "end": 1672325099999,
        "interval": "5", "open": "16649.5", "close": "16677", "high": "16677", "low": "16608",
        "volume": "2.081", "turnover": "34666.4005", "confirm": False, "timestamp": 1672324988882})
    assert c.timeframe == "5m" and not c.closed


def test_bybit_local_book_snapshot_delta_and_gap():
    from datetime import UTC, datetime
    book = bb.LocalBook("BTCUSDT")
    assert not book.apply("delta", {"s": "BTCUSDT", "b": [], "a": [], "u": 5})  # no snapshot yet
    assert book.apply("snapshot", {"s": "BTCUSDT", "b": [["100", "1"], ["99", "2"]],
                                   "a": [["101", "1"]], "u": 10})
    assert book.apply("delta", {"s": "BTCUSDT", "b": [["100", "0"], ["99.5", "3"]], "a": [], "u": 11})
    snap = book.snapshot(datetime.now(UTC))
    assert [lv.price for lv in snap.bids] == [D("99.5"), D("99")]


def test_bybit_ticker_merge():
    st = bb.TickerState()
    st.apply({"symbol": "BTCUSDT", "markPrice": "100", "fundingRate": "0.0001",
              "openInterest": "500"}, 1)
    snap = st.apply({"symbol": "BTCUSDT", "markPrice": "101"}, 2)
    assert snap.mark_price == D("101") and snap.open_interest == D("500")


def test_bybit_book_and_ticker_are_thinned_but_deltas_applied(monkeypatch):
    from swarm_core.adapters.bybit import client as bc

    clock = [100.0]
    monkeypatch.setattr(bc.time, "monotonic", lambda: clock[0])
    st = bc._State(["BTCUSDT"])

    def book(kind, u, bids):
        return {"topic": "orderbook.50.BTCUSDT", "type": kind, "ts": 1700000000000,
                "data": {"s": "BTCUSDT", "u": u, "b": bids, "a": [["101", "1"]]}}

    out = list(bc._route(book("snapshot", 1, [["100", "1"]]), "orderbook.50.BTCUSDT", st))
    assert len(out) == 1  # snapshot always goes out
    clock[0] += 0.05
    assert list(bc._route(book("delta", 2, [["100.5", "2"]]), "orderbook.50.BTCUSDT", st)) == []
    clock[0] += 0.3
    [b] = list(bc._route(book("delta", 3, [["100", "0"]]), "orderbook.50.BTCUSDT", st))
    assert [str(x.price) for x in b.bids] == ["100.5"]  # the skipped delta was still applied
    tick = {"topic": "tickers.BTCUSDT", "ts": 1700000000000, "data": {"symbol": "BTCUSDT", "markPrice": "100"}}
    assert len(list(bc._route(tick, "tickers.BTCUSDT", st))) == 1
    tick["data"] = {"symbol": "BTCUSDT", "markPrice": "101"}
    assert list(bc._route(tick, "tickers.BTCUSDT", st)) == []
    clock[0] += 1.1
    [t] = list(bc._route({**tick, "data": {"symbol": "BTCUSDT", "fundingRate": "0.0001"}}, "tickers.BTCUSDT", st))
    assert str(t.mark_price) == "101" and str(t.funding_rate) == "0.0001"


async def test_market_data_batches_trades(monkeypatch):
    from swarm_core.bus import streams as S

    from services.market_data.main import MarketDataService

    sent = []

    class Pipe:
        def xadd(self, stream, fields, **kw):
            sent.append((stream, fields["kind"]))

        async def execute(self):
            return None

    class R:
        def pipeline(self, transaction=False):
            return Pipe()

    svc = MarketDataService.__new__(MarketDataService)
    svc._trades = [{"kind": "trade", "data": b"{}"}] * 3
    svc.bus = type("B", (), {"r": R()})()
    await svc.flush_trades()
    assert sent == [(S.MD_TRADES, "trade")] * 3 and svc._trades == []


async def test_market_data_streams_while_backfilling(monkeypatch):
    import asyncio

    from services.market_data import main as M

    seen, filled = [], []

    class Fake:
        async def stream(self, symbols, tfs):
            for i in range(3):
                yield i
            raise RuntimeError("stop")

    async def bootstrap(name, adapter, backfill=True):
        assert backfill is False

    async def backfill(name, adapter, symbols):
        await asyncio.sleep(5)
        filled.append(1)

    async def on_event(ev):
        seen.append(ev)

    svc = M.MarketDataService.__new__(M.MarketDataService)
    svc.cfg = type("C", (), {"symbols": ["BTCUSDT"], "timeframes": ["1m"]})()

    class R:
        async def set(self, *a, **k):
            return None

    svc.bus = type("B", (), {"r": R()})()
    monkeypatch.setitem(M.ADAPTERS, "fake", Fake)
    monkeypatch.setattr(svc, "bootstrap", bootstrap)
    monkeypatch.setattr(svc, "backfill", backfill)
    monkeypatch.setattr(svc, "on_event", on_event)
    with pytest.raises(RuntimeError):
        await svc._run_venue_once("fake")
    assert seen == [0, 1, 2] and not filled  # live events did not wait for the history


async def test_positioning_parsers():
    import httpx
    from swarm_core.adapters.binance.client import BinanceFutures
    from swarm_core.adapters.bybit.client import BybitLinear

    def bn_handler(req: httpx.Request) -> httpx.Response:
        key = "buySellRatio" if "taker" in req.url.path else "longShortRatio"
        val = {"globalLongShortAccountRatio": "1.5", "topLongShortPositionRatio": "0.9",
               "takerlongshortRatio": "1.1"}[req.url.path.rsplit("/", 1)[1]]
        return httpx.Response(200, json=[{"symbol": "BTCUSDT", key: val, "timestamp": 1700000100000},
                                         {"symbol": "BTCUSDT", key: val, "timestamp": 1700000400000}])

    bn = BinanceFutures(http=httpx.AsyncClient(base_url="https://fapi.binance.com",
                                               transport=httpx.MockTransport(bn_handler)))
    rows = await bn.positioning("BTCUSDT", 2)
    assert len(rows) == 2 and rows[0]["ls_account"] == D("1.5") and rows[0]["ls_top_position"] == D("0.9")
    assert rows[1]["taker_buy_sell"] == D("1.1") and rows[0]["ts"] < rows[1]["ts"]

    def bb_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"retCode": 0, "result": {"list": [
            {"symbol": "BTCUSDT", "buyRatio": "0.6", "sellRatio": "0.4", "timestamp": "1700000400000"},
            {"symbol": "BTCUSDT", "buyRatio": "0.5", "sellRatio": "0.5", "timestamp": "1700000100000"}]}})

    bb = BybitLinear(http=httpx.AsyncClient(base_url="https://api.bybit.com",
                                            transport=httpx.MockTransport(bb_handler)))
    rows = await bb.positioning("BTCUSDT", 2)
    assert [r["ls_account"] for r in rows] == [D("1"), D("1.5")]
