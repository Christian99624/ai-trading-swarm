"""Improved variants. Each changes one thing, the same way for every strategy it applies to, and the rule
and its parameter were fixed before the out-of-sample period was looked at:

- `+stop`: strategies that trade without a stop (whole-balance sizing) get a protective stop at 3 x ATR14
  of their timeframe and are sized at 1% risk like everything else. The platform's Risk Engine rejects
  orders without a stop, so this is also what makes them tradable here at all.
- `+costfilter`: intraday ports skip setups whose stop is closer than 0.6% of price. At Binance taker fees
  plus slippage a round trip costs ~0.14% of price, so a tighter stop spends over 0.23R on costs alone;
  the originals were designed for CME micro futures where costs per R are several times smaller.
- `+trend` (added after the first OOS review, rule fixed before testing it): longs only while the last closed
  daily close is above its 100-day SMA, shorts only while below. One fixed parameter, not tuned. Applied to the
  strategies that were PASS/WATCH on 8 coins and to the agents' trend setups; because that list was chosen
  after seeing OOS results, a `+trend` variant must also improve in-sample to count.
"""

from __future__ import annotations

import talib

from swarm_core.lab import indicators as I
from swarm_core.lab.base import Data, LabStrategy, Plan
from swarm_core.lab.strategies import agents, freqtrade, intraday, jesse, smc

ATR_MULT = 3.0
MIN_STOP_FRAC = 0.006
TREND_SMA_DAYS = 100


def with_stop(cls: type[LabStrategy]) -> type[LabStrategy]:
    def plan(self, data: Data) -> Plan:
        p = cls.plan(self, data)
        df = self.frame(data)
        a = I.atr(df, 14)
        c = df["close"].to_numpy(float)
        for od in p.orders:
            if od.sl is None and a[od.i] == a[od.i]:
                od.sl = c[od.i] - od.side * ATR_MULT * a[od.i]
        return p

    return type(cls.__name__ + "Stop", (cls,), {
        "code": cls.code + "_stop", "name": cls.name + " +stop 3ATR", "sizing": "risk", "plan": plan,
        "live_limits": False,
        "variant_of": cls.code,
        "improvement": "защитный стоп 3 x ATR14 и размер по риску 1% вместо всего баланса без стопа",
    })


def with_cost_filter(cls: type[LabStrategy]) -> type[LabStrategy]:
    def keep(self, data: Data, orders: list) -> list:
        c = self.frame(data)["close"].to_numpy(float)
        out = []
        for od in orders:
            ref = od.price if od.price is not None else c[od.i]
            if od.sl is not None and abs(ref - od.sl) / ref >= MIN_STOP_FRAC:
                out.append(od)
        return out

    def plan(self, data: Data) -> Plan:
        p = cls.plan(self, data)
        p.orders = keep(self, data, p.orders)
        return p

    def pending(self, data: Data) -> list:
        return keep(self, data, cls.pending(self, data))

    return type(cls.__name__ + "Cost", (cls,), {
        "code": cls.code + "_cf", "name": cls.name + " +cost filter", "plan": plan, "pending": pending,
        "variant_of": cls.code,
        "improvement": "пропуск сетапов со стопом ближе 0.6% цены: на Binance комиссии и проскальзывание "
                       "съедают там больше 0.23R",
    })


def with_trend_filter(cls: type[LabStrategy]) -> type[LabStrategy]:
    def plan(self, data: Data) -> Plan:
        p = cls.plan(self, data)
        df = self.frame(data)
        d = data.get("1d").copy()
        d["sma"] = talib.SMA(d["close"].to_numpy(float), TREND_SMA_DAYS)
        al = I.align_htf(df, self.timeframe, d, "1d", ["close", "sma"])
        up = (al["close"] > al["sma"]).to_numpy()
        dn = (al["close"] < al["sma"]).to_numpy()
        p.orders = [od for od in p.orders if (up[od.i] if od.side > 0 else dn[od.i])]
        return p

    return type(cls.__name__ + "Trend", (cls,), {
        "code": cls.code + "_trend", "name": cls.name + " +trend 1D SMA100", "plan": plan, "live_limits": False,
        "variant_of": cls.code,
        "improvement": "лонги только когда дневное закрытие выше SMA100, шорты только ниже (фильтр режима)",
    })


NO_STOP = [jesse.JsDonchian, jesse.JsIFR2, jesse.JsMacdEma, jesse.JsRSI2, jesse.JsSMACrossover,
           jesse.JsSimpleBollinger, freqtrade.FtVolatilitySystem]
INTRADAY = [*intraday.STRATEGIES, *smc.STRATEGIES]

_stop = {c.code: with_stop(c) for c in NO_STOP}
TREND = [_stop["js_donchian"], _stop["ft_volatility"], jesse.JsDualThrust, jesse.JsTurtle, freqtrade.FtAdxSma,
         freqtrade.FtBinHV45, agents.AgTrendPullback, agents.AgBreakout, agents.AgSessionBreakout]

STRATEGIES = [*_stop.values(), *(with_cost_filter(c) for c in INTRADAY), *(with_trend_filter(c) for c in TREND)]
