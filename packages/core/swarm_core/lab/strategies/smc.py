"""Asia-low sweep -> break of structure -> fair value gap, from github.com/noahgniffke-sys/mes-smc-backtest
(no license file: re-implemented from the published logic, nothing copied).

The original tests the S&P 500 index (MES proxy) on 5m bars in New York time. Session levels are kept in
New York time on crypto; tick buffers are converted with ADR14 like the other MES ports.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from swarm_core.lab.base import Data, ExitRules, LabStrategy, Order, Plan, no_bars
from swarm_core.lab.indicators import align_htf
from swarm_core.lab.strategies.intraday import Clock

REPO = "noahgniffke-sys/mes-smc-backtest"


class AsiaSweepBosFvg(LabStrategy):
    code = "smc_asia_sweep"
    name = "SMC: Asia low sweep -> BOS -> FVG (long)"
    source = f"{REPO}/backtest_v5.py"
    license = "none (all rights reserved) — clean-room port"
    timeframe = "5m"
    market = "adapted"
    sides = "long"
    exits = ExitRules(time_stop_bars=25)
    lookahead_trend = False  # True reproduces the original's trend-filter timing (see deviations)
    summary = ("Снятие минимума Азии в killzone при восходящем тренде 4H, слом структуры вверх, лимит в середине "
               "FVG; стоп под экстремумом, цель 2R.")
    original = {
        "entry": "killzones 02:00-05:00 and 08:30-11:30 ET; 4H trend up (close > EMA50 and EMA50 rising vs 6 bars "
                 "ago); first 5m bar of the day whose low takes the Asia low (20:00-02:00 ET); within 12 bars a "
                 "close above the 30-minute high before the sweep (BOS); last bullish FVG between sweep and BOS; "
                 "limit at the FVG middle, valid 12 bars",
        "exit": "stop 2 ticks under the lowest low from sweep to BOS; target 2R; otherwise exit at the close 24 "
                "bars after the fill",
        "sl_tp": "structure stop, TP 2R", "sizing": "R-multiples only (no sizing in the study)",
        "data": "S&P 500 index CFD 5m, 1h, 1D (Dukascopy-style CSV), 3 years",
    }
    deviations = [
        "Тики через ADR14 (1 пункт ES = ADR14/60).",
        "Найден lookahead в оригинале: тренд 4H и дневной тренд подставляются по времени ОТКРЫТИЯ свечи "
        "(merge_asof по метке начала + 1 секунда), то есть используют её будущее закрытие. В порте берётся "
        "только закрытая свеча 4H.",
        "Найден оптимистичный учёт в оригинале: на свече исполнения лимита цель засчитывается, даже если "
        "максимум свечи был до отката к входу. В порте на свече входа проверяется только стоп.",
        "README заявляет винрейт 77-79% при 2R; без этих двух эффектов результат другой (см. отчёт).",
    ]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        ck = Clock(df)
        h, low, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
        n = len(df)
        # 4H trend on ET-anchored 4h candles built from 1h
        et = df.tz_convert("America/New_York")
        h1 = et.resample("1h").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
        h4 = h1.resample("4h").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
        ema = h4["close"].ewm(span=50, adjust=False).mean()
        h4["t4"] = np.where((h4["close"] > ema) & (ema > ema.shift(6)), 1,
                            np.where((h4["close"] < ema) & (ema < ema.shift(6)), -1, 0))
        h4 = h4.tz_convert("UTC")
        if self.lookahead_trend:
            t4 = pd.merge_asof(pd.DataFrame({"t": df.index}), pd.DataFrame(
                {"t": h4.index + pd.Timedelta(seconds=1), "t4": h4["t4"].to_numpy()}), on="t")["t4"].to_numpy()
        else:
            t4 = align_htf(df, "5m", h4, "4h", ["t4"])["t4"].to_numpy()
        hm = ck.minute / 60.0
        kz = ((hm >= 2.0) & (hm < 5.0)) | ((hm >= 8.5) & (hm < 11.5))
        orders: list[Order] = []
        days = ck.days()
        lb, bos_win, fill_win = 6, 12, 12
        for k in range(1, len(days)):
            d, ix = days[k]
            _, prev = days[k - 1]
            asia = np.concatenate([prev[ck.minute[prev] >= 1200], ix[ck.minute[ix] < 120]])
            if len(asia) == 0:
                continue
            level = low[asia].min()
            for idx in ix:
                if hm[idx] < 2.0 or not kz[idx] or t4[idx] != 1:
                    continue
                if idx < lb + 1 or not (low[idx - 1] >= level and low[idx] < level):
                    continue
                # first sweep of the day is the only one considered (the original marks the day as swept)
                micro = h[idx - lb:idx].max()
                ext = low[idx]
                ej = None
                for j in range(idx + 1, min(idx + 1 + bos_win, n)):
                    ext = min(ext, low[j])
                    if c[j] > micro:
                        ej = j
                        break
                if ej is not None:
                    fvg = None
                    for a in range(max(idx, 1), ej - 1):
                        if low[a + 2] > h[a]:
                            fvg = (h[a], low[a + 2])
                    pt = ck.pt[idx]
                    if fvg is not None and pt > 0:
                        entry = (fvg[0] + fvg[1]) / 2
                        stop = ext - 2 * 0.25 * pt
                        if entry > stop:
                            orders.append(Order(i=int(ej), side=1, kind="limit", price=entry, sl=stop,
                                                tp=entry + 2 * (entry - stop), ttl=fill_win, group=str(d)))
                break
        return Plan(orders=orders, exit_long=no_bars(n), exit_short=no_bars(n), flat=no_bars(n))


STRATEGIES = [AsiaSweepBosFvg]
