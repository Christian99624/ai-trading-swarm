"""Intraday strategies from github.com/spagnola-analytics/intraday-strategies (no license file: all rights
reserved, so nothing is copied; the published rules are re-implemented from their description and logic).

The originals trade MES (Micro E-mini S&P 500, CME) on 1-minute bars during US regular trading hours.
Port to crypto perpetuals:
- the session clock is kept: New York time, RTH 09:30-16:00, weekdays only (crypto liquidity also peaks then);
- prices in MES points are converted with the instrument's average daily range: 1 ES point =
  ADR14 / ES_PTS_PER_ADR, where ES_PTS_PER_ADR = 60 is the typical ES daily range in points (2022-2026).
  A 20-point MES threshold therefore means one third of a normal day's range on BTC, ETH or SOL;
- 1-minute logic runs on 5-minute bars (the lab's base timeframe); minute counts are converted to bars.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from swarm_core.lab import indicators as I
from swarm_core.lab.base import Data, ExitRules, LabStrategy, Order, Plan, no_bars

ET = "America/New_York"
ES_PTS_PER_ADR = 60.0
LICENSE = "none (all rights reserved) — clean-room port"
REPO = "spagnola-analytics/intraday-strategies"
RTH_OPEN, RTH_CLOSE = 570, 960  # minutes after ET midnight


class Clock:
    """New York session fields for every bar of a 5m frame."""

    def __init__(self, df: pd.DataFrame):
        et = df.index.tz_convert(ET)
        self.minute = (et.hour * 60 + et.minute).to_numpy()
        day = et.normalize()
        self.day = day
        self.dcode = day.asi8
        self.weekday = et.day_of_week.to_numpy()
        self.rth = (self.minute >= RTH_OPEN) & (self.minute < RTH_CLOSE) & (self.weekday < 5)
        g = df.groupby(day).agg(h=("high", "max"), l=("low", "min"))
        adr = (g["h"] - g["l"]).rolling(14).mean().shift(1)  # previous 14 ET days, known at the open
        self.pt = adr.reindex(day).to_numpy() / ES_PTS_PER_ADR  # price units per ES point

    def days(self, mask: np.ndarray | None = None) -> list[tuple[int, np.ndarray]]:
        """(day code, bar indices) for every day, restricted to mask."""
        idx = np.arange(len(self.dcode)) if mask is None else np.flatnonzero(mask)
        if len(idx) == 0:
            return []
        codes = self.dcode[idx]
        cut = np.flatnonzero(np.diff(codes)) + 1
        return [(int(self.dcode[p[0]]), p) for p in np.split(idx, cut)]


def _flat_at(clock: Clock, minute: int) -> np.ndarray:
    return (clock.minute == minute) & (clock.weekday < 5)


def rth_15m(df: pd.DataFrame, clock: Clock) -> tuple[pd.DataFrame, np.ndarray]:
    """15-minute candles built from RTH 5m bars only (as the originals resample RTH-only data), plus the
    15m candle number of every 5m bar (-1 outside RTH)."""
    r = df[clock.rth]
    c15 = r.resample("15min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna(subset=["open"])
    pos = np.full(len(df), -1)
    k = c15.index.get_indexer(df.index.floor("15min"))
    pos[clock.rth] = k[clock.rth]
    return c15, pos


class ORB(LabStrategy):
    code = "sa_orb"
    name = "Opening Range Breakout (NY 30m)"
    source = f"{REPO}/orb/orb_backtest.py"
    license = LICENSE
    timeframe = "5m"
    market = "adapted"
    sides = "both"
    summary = ("Диапазон первых 30 минут Нью-Йорка; стоп-ордера за его границами; стоп — противоположная граница, "
               "цель 2R.")
    original = {
        "entry": "OR = 09:30-10:00 ET high/low; buy stop OR high + 2 ticks, sell stop OR low - 2 ticks; first fill "
                 "wins; OR range must be 8-120 ticks",
        "exit": "stop at the opposite side of the OR; take profit 2R; forced close 15:50 ET",
        "sl_tp": "SL = opposite OR side, TP = 2R", "sizing": "1 MES contract", "data": "MES 1m, RTH",
    }
    deviations = ["MES-тики переведены через средний дневной диапазон (1 пункт ES = ADR14/60).",
                  "5m вместо 1m: если за 5 минут пробиты обе границы, берётся ближайшая к открытию свечи."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        ck = Clock(df)
        h, low, o = (df[k].to_numpy(float) for k in ("high", "low", "open"))
        orders: list[Order] = []
        for d, ix in ck.days(ck.rth):
            m = ck.minute[ix]
            orb = ix[(m >= 570) & (m < 600)]
            if len(orb) < 6:
                continue
            pt = ck.pt[orb[0]]
            if not pt > 0:
                continue
            hi, lo = h[orb].max(), low[orb].min()
            rng = (hi - lo) / pt
            if rng < 8 * 0.25 or rng > 120 * 0.25:
                continue
            lt, st = hi + 0.5 * pt, lo - 0.5 * pt
            for j in ix[(m >= 600) & (m < 950)]:
                hl, hs = h[j] >= lt, low[j] <= st
                if not (hl or hs):
                    continue
                side = 1 if hl and (not hs or abs(o[j] - lt) <= abs(o[j] - st)) else -1
                trig, sl = (lt, lo) if side > 0 else (st, hi)
                orders.append(Order(i=int(j - 1), side=side, kind="stop", price=trig, sl=sl,
                                    tp=trig + side * 2 * abs(trig - sl), ttl=1, group=str(d)))
                break
        n = len(df)
        return Plan(orders=orders, exit_long=no_bars(n), exit_short=no_bars(n), flat=_flat_at(ck, 945))


class VWAPReversion(LabStrategy):
    code = "sa_vwap_mr"
    name = "VWAP mean reversion (NY session)"
    source = f"{REPO}/vwap_mr/vwap_backtest.py"
    license = LICENSE
    timeframe = "5m"
    market = "adapted"
    sides = "both"
    summary = "Цена ушла на 20 тиков от сессионного VWAP — вход против движения, цель — VWAP, стоп 16 тиков."
    original = {
        "entry": "after 10:00 ET and before 15:30: previous close 20+ ticks below session VWAP -> long at the "
                 "open, 20+ ticks above -> short; max 2 trades a day",
        "exit": "target = current VWAP (updated every bar), stop 16 ticks, close 15:50 ET",
        "sl_tp": "SL 16 ticks fixed, TP = VWAP", "sizing": "1 MES contract", "data": "MES 1m, RTH",
    }
    deviations = ["Тики через ADR14 (1 пункт ES = ADR14/60).", "5m вместо 1m."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        ck = Clock(df)
        c = df["close"].to_numpy(float)
        sess = np.where(ck.rth, ck.dcode, -1)
        vwap = I.session_vwap(df, sess).copy()
        vwap[~ck.rth] = np.nan
        orders = []
        ok = ck.rth & (ck.minute >= 595) & (ck.minute < 925) & (ck.pt > 0)
        dist = (c - vwap) / ck.pt
        for i in np.flatnonzero(ok & ((dist <= -5) | (dist >= 5))):
            side = 1 if dist[i] <= -5 else -1
            orders.append(Order(i=int(i), side=side, sl=c[i] - side * 4 * ck.pt[i], dyn_tp=True,
                                group=str(ck.dcode[i])))
        n = len(df)
        return Plan(orders=orders, exit_long=no_bars(n), exit_short=no_bars(n), flat=_flat_at(ck, 945),
                    tp_line=vwap, max_per_group=2)


class OvernightFade(LabStrategy):
    code = "sa_m4_fade"
    name = "M4 fade of the overnight high/low"
    source = f"{REPO}/m4_fade/mes_m4_backtest.py"
    license = LICENSE
    timeframe = "5m"
    market = "adapted"
    sides = "both"
    summary = "В первый час Нью-Йорка лимитный вход против первого касания ночного максимума или минимума, 1R."
    original = {
        "entry": "09:30-10:30 ET, first touch of the overnight (18:00-09:30) high -> short limit at it, of the low "
                 "-> long; overnight range >= 20 points; one trade a day",
        "exit": "stop = level + 3 pt buffer, but at least 8 pt (so always 8 pt), skip if > 15 pt; target 1R",
        "sl_tp": "SL 8 pt, TP 1R; partials only for stops >= 18 pt (never reached)",
        "sizing": "risk budget / stop", "data": "MES 1m, full session",
    }
    deviations = ["Пункты через ADR14 (1 пункт ES = ADR14/60).", "5m вместо 1m.",
                  "Находка в оригинале: из-за минимального стопа 8 пунктов буфер 3 пункта и частичные фиксации "
                  "никогда не срабатывают; стоп всегда 8 пунктов."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        ck = Clock(df)
        h, low = df["high"].to_numpy(float), df["low"].to_numpy(float)
        orders = []
        days = ck.days()
        for k in range(1, len(days)):
            d, ix = days[k]
            if ck.weekday[ix[0]] >= 5:
                continue
            _, prev = days[k - 1]
            on = np.concatenate([prev[ck.minute[prev] >= 1080], ix[ck.minute[ix] < 570]])
            pt = ck.pt[ix[0]]
            if len(on) < 12 or not pt > 0:
                continue
            onh, onl = h[on].max(), low[on].min()
            if (onh - onl) / pt < 20:
                continue
            risk = max(3.0, 8.0) * pt
            for j in ix[(ck.minute[ix] >= 570) & (ck.minute[ix] < 630)]:
                if h[j] >= onh:
                    orders.append(Order(i=int(j - 1), side=-1, kind="limit", price=onh, sl=onh + risk, tp=onh - risk,
                                        ttl=1, group=str(d)))
                    break
                if low[j] <= onl:
                    orders.append(Order(i=int(j - 1), side=1, kind="limit", price=onl, sl=onl - risk, tp=onl + risk,
                                        ttl=1, group=str(d)))
                    break
        n = len(df)
        return Plan(orders=orders, exit_long=no_bars(n), exit_short=no_bars(n), flat=_flat_at(ck, 1435))


class GapFill(LabStrategy):
    code = "sa_fvg_gap"
    name = "Unfilled candle-body gap fill (15m)"
    source = f"{REPO}/fvg_gap/mes_backtest.py"
    license = LICENSE
    timeframe = "5m"
    market = "adapted"
    sides = "both"
    summary = ("Незаполненные тела 15m-свечей как поддержка/сопротивление: лимитный вход на 3 пункта внутрь тела, "
               "1R.")
    original = {
        "entry": "RTH 15m candle bodies not yet covered by later wicks (age <= 21 days, size 4-25 pt) are zones; "
                 "a 15m candle opening above a zone -> long limit at body top - 3 pt (below -> short at bottom + 3); "
                 "09:30-15:00 ET, no entries 12:30-14:00, one position at a time, one trade per zone",
        "exit": "stop 3 pt beyond the zone candle's wick (widened to the previous candle if under 8 pt); "
                "target 1R; close at 16:00 ET",
        "sl_tp": "structure stop, 1R", "sizing": "$600 risk / stop", "data": "MES 1m + 15m RTH",
    }
    deviations = ["Пункты через ADR14.", "5m вместо 1m для исполнения.",
                  "Найден lookahead в оригинале: состояние зон на свече входа считается с учётом всей этой свечи "
                  "(её тени 'съедают' зоны, через которые цена прошла бы до стопа). В порте зоны считаются только "
                  "по закрытым свечам.",
                  "Если в одном 15m окне срабатывают несколько зон, берётся первая по времени, а не самая большая."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        ck = Clock(df)
        c15, pos = rth_15m(df, ck)
        o15, h15, l15, c15c = (c15[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        t15 = c15.index
        m15 = (t15.tz_convert(ET).hour * 60 + t15.tz_convert(ET).minute).to_numpy()
        bars_of = pd.Series(np.arange(len(df)))[pos >= 0].groupby(pos[pos >= 0]).apply(list).to_dict()
        low5, h5 = df["low"].to_numpy(float), df["high"].to_numpy(float)
        max_age = pd.Timedelta(days=21)
        active: list[list] = []  # [k, ranges]
        orders = []
        for k in range(len(c15)):
            bars = bars_of.get(k, [])
            if 570 <= m15[k] < 900 and bars:
                pt = ck.pt[bars[0]]
                best = None
                if pt > 0:
                    for g in active:
                        gk, ranges = g
                        if g[0] < 0 or t15[k] - t15[gk] > max_age:
                            continue
                        top_b, bot_b = max(o15[gk], c15c[gk]), min(o15[gk], c15c[gk])
                        for bot, top in ranges:
                            size = (top - bot) / pt
                            if size <= 4 or size > 25:
                                continue
                            if o15[k] >= top_b:
                                side = 1
                            elif o15[k] <= bot_b:
                                side = -1
                            else:
                                side = 1 if o15[k] >= (top_b + bot_b) / 2 else -1
                            entry = top_b - 3 * pt if side > 0 else bot_b + 3 * pt
                            wick = l15[gk] if side > 0 else h15[gk]
                            if abs(wick - entry) < 8 * pt and gk > 0:
                                wick = min(wick, l15[gk - 1]) if side > 0 else max(wick, h15[gk - 1])
                            sl = wick - side * 3 * pt
                            if side * (entry - sl) <= 0 or abs(entry - sl) < 1 * pt:
                                continue
                            for b in bars:
                                if 750 <= ck.minute[b] < 840:
                                    continue
                                hit = low5[b] <= entry if side > 0 else h5[b] >= entry
                                if hit:
                                    cand = (b, -size, side, entry, sl, g)
                                    if best is None or cand[:2] < best[:2]:
                                        best = cand
                                    break
                if best is not None:
                    b, _, side, entry, sl, g = best
                    orders.append(Order(i=int(b - 1), side=side, kind="limit", price=entry, sl=sl,
                                        tp=entry + side * abs(entry - sl), ttl=1, group=str(ck.dcode[b])))
                    g[0] = -1  # zone used: no re-entry
            # this candle fills older zones, then becomes a zone itself
            keep = []
            for g in active:
                gk, ranges = g
                if gk >= 0 and t15[k] - t15[gk] > max_age:
                    continue
                new = []
                for bot, top in ranges:
                    if l15[k] <= bot and h15[k] >= top:
                        continue
                    if h15[k] <= bot or l15[k] >= top:
                        new.append((bot, top))
                        continue
                    if l15[k] > bot:
                        new.append((bot, min(l15[k], top)))
                    if h15[k] < top:
                        new.append((max(h15[k], bot), top))
                if new and gk >= 0:
                    g[1] = new
                    keep.append(g)
            bt, bb = max(o15[k], c15c[k]), min(o15[k], c15c[k])
            if bt - bb > 0:
                keep.append([k, [(bb, bt)]])
            active = keep
        n = len(df)
        return Plan(orders=orders, exit_long=no_bars(n), exit_short=no_bars(n), flat=_flat_at(ck, 955))


class MSBOrderBlock(LabStrategy):
    code = "sa_msb_ob"
    live_limits = True
    name = "Market structure break + order block (15m)"
    source = f"{REPO}/msb_ob/mes_msb_ob_backtest.py"
    license = LICENSE
    timeframe = "5m"
    market = "adapted"
    sides = "both"
    summary = ("Слом структуры с импульсом (z>0.5) создаёт ордер-блок; лимит на первом возврате к нему, стоп за "
               "блоком, 1R.")
    original = {
        "entry": "15m RTH: pivot highs/lows (7 bars each side); close breaks the last pivot with momentum z-score "
                 "> 0.5 -> order block = last opposite candle within 10 bars; first return into an unmitigated "
                 "block -> limit at its near edge",
        "exit": "stop 2 pt beyond the far edge (risk 4-30 pt), target 1R (also swept 0.5-3R), flat 15:55 ET",
        "sl_tp": "SL far edge + 2 pt, TP 1R", "sizing": "$600 risk / stop", "data": "MES 1m + 15m RTH",
    }
    deviations = ["Пункты через ADR14.", "Касание блока ищется на 5m внутри 15m свечи.",
                  "Найден lookahead в оригинале: свеча, которая касается блока и пробивает его насквозь, считается "
                  "'митигацией' и не торгуется, хотя лимитный ордер на ней исполнился бы и ушёл в стоп. В порте "
                  "такая сделка открывается."]

    def _blocks(self, df: pd.DataFrame) -> tuple[Clock, np.ndarray, list[dict]]:
        ck = Clock(df)
        c15, pos = rth_15m(df, ck)
        o, h, low, c = (c15[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        n15 = len(c15)
        lb = 7
        ph = np.zeros(n15, bool)
        pl = np.zeros(n15, bool)
        for i in range(lb, n15 - lb):
            w_h = np.delete(h[i - lb:i + lb + 1], lb)
            w_l = np.delete(low[i - lb:i + lb + 1], lb)
            ph[i] = (w_h < h[i]).all()
            pl[i] = (w_l > low[i]).all()
        chg = np.diff(c, prepend=c[0])
        s = pd.Series(chg)
        mean, sd = s.rolling(50).mean().to_numpy(), s.rolling(50).std(ddof=0).to_numpy()
        obs: list[dict] = []
        last_ph = last_pl = None
        for i in range(50, n15):
            p = i - lb
            if p >= 0 and ph[p]:
                last_ph = h[p]
            if p >= 0 and pl[p]:
                last_pl = low[p]
            if last_ph is None or last_pl is None or not sd[i] > 1e-12:
                continue
            z = (chg[i] - mean[i]) / sd[i]
            bull = c[i] > last_ph and c[i - 1] <= last_ph and z > 0.5
            bear = c[i] < last_pl and c[i - 1] >= last_pl and z < -0.5
            if not (bull or bear):
                continue
            ob = 0
            for k in range(1, min(11, i + 1)):
                if (bull and c[i - k] < o[i - k]) or (bear and c[i - k] > o[i - k]):
                    ob = k
                    break
            if ob:
                obs.append({"k": i, "bull": bull, "top": h[i - ob], "bottom": low[i - ob]})
            if bull:
                last_ph = None
            else:
                last_pl = None
        return ck, pos, obs

    @staticmethod
    def _order(ob: dict, b: int, pt: float) -> Order | None:
        if ob["bull"]:
            entry, sl, side = ob["top"], ob["bottom"] - 2 * pt, 1
        else:
            entry, sl, side = ob["bottom"], ob["top"] + 2 * pt, -1
        risk = abs(entry - sl)
        if pt > 0 and 4 <= risk / pt <= 30:
            return Order(i=int(b - 1), side=side, kind="limit", price=entry, sl=sl, tp=entry + side * risk, ttl=1)
        return None

    def _walk(self, df: pd.DataFrame, probe: bool) -> tuple[list[Order], list[dict], Clock]:
        """Touches on 5m bars, strictly after the 15m candle that created the block. `probe`: the last row is a
        placeholder for the bar that has not happened yet; the blocks still waiting at it are returned."""
        ck, pos, obs = self._blocks(df)
        low5, h5 = df["low"].to_numpy(float), df["high"].to_numpy(float)
        orders: list[Order] = []
        active: list[dict] = []
        q = 0
        n = len(df)
        waiting: list[dict] = []
        for b in np.flatnonzero(pos >= 0):
            k = pos[b]
            while q < len(obs) and obs[q]["k"] < k:
                active.append(obs[q])
                q += 1
                if len(active) > 20:
                    active.pop(0)
            if ck.minute[b] >= 950:
                continue
            if probe and b == n - 1:
                waiting = [ob for ob in active if not ob.get("done")]
                break
            pt = ck.pt[b]
            for ob in active:
                if ob.get("done"):
                    continue
                if not ((ob["bull"] and low5[b] <= ob["top"]) or (not ob["bull"] and h5[b] >= ob["bottom"])):
                    continue
                ob["done"] = True
                od = self._order(ob, b, pt)
                if od is not None:
                    orders.append(od)
        return orders, waiting, ck

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        orders, _, ck = self._walk(df, probe=False)
        n = len(df)
        return Plan(orders=orders, exit_long=no_bars(n), exit_short=no_bars(n), flat=_flat_at(ck, 950))

    def pending(self, data: Data) -> list[Order]:
        """Limit orders to rest during the next 5m bar: every untouched block the backtest would still fill on it.
        `Order.i` is the last closed bar."""
        df = self.frame(data)
        if df.empty:
            return []
        nxt = df.index[-1] + pd.Timedelta(minutes=5)
        last = float(df["close"].iat[-1])
        probe = pd.concat([df, pd.DataFrame({"open": [last], "high": [last], "low": [last], "close": [last],
                                             "volume": [0.0]}, index=[nxt])])
        _, waiting, ck = self._walk(probe, probe=True)
        b = len(probe) - 1
        return [od for ob in waiting if (od := self._order(ob, b, ck.pt[b])) is not None]


class EmaMacdPullback(LabStrategy):
    code = "sa_ema_macd_sr"
    name = "EMA + MACD + S/R pullback"
    source = f"{REPO}/ema_macd_sr/ema_macd_sr_backtest.py"
    license = LICENSE
    timeframe = "5m"
    market = "adapted"
    sides = "both"
    exits = ExitRules(time_stop_bars=12, exit_min_bars=2)
    summary = ("Тренд 15m (EMA20>50>200) и растущая гистограмма MACD; откат в зону EMA20–50 у уровня; вход на "
               "пробое свечи, 1R.")
    original = {
        "entry": "15m bias EMA20>EMA50>EMA200 (short mirror), MACD histogram rising 2 bars; setup candle closes "
                 "in the EMA20-EMA50 zone, closes with the trend, within 20 ticks of prev-day H/L, RTH open or "
                 "opening-range H/L, on the right side of VWAP; buy stop 1 tick above the setup high, next bar only; "
                 "10:00-15:45 ET",
        "exit": "stop 2 ticks under the 10-minute swing low; TP 1R; time stop 60 min; MACD histogram against for "
                "2 bars (after 15 min) or close under EMA20 (after 10 min)",
        "sl_tp": "swing stop, TP 1R", "sizing": "1 MES contract", "data": "MES 1m + 15m, RTH",
    }
    deviations = ["Тики через ADR14.", "5m вместо 1m: свинг за 10 минут = 2 свечи 5m, время в позиции в свечах 5m.",
                  "Позиция закрывается в 16:00 ET (в оригинале данные только RTH, и тайм-стоп мог перейти на "
                  "следующий день)."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        ck = Clock(df)
        o, h, low, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        r = df[ck.rth]
        c15 = r.resample("15min", label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna(subset=["open"])
        cl = c15["close"]
        e20, e50, e200 = (cl.ewm(span=n, adjust=False).mean() for n in (20, 50, 200))
        macd = cl.ewm(span=12, adjust=False).mean() - cl.ewm(span=26, adjust=False).mean()
        hist = macd - macd.ewm(span=9, adjust=False).mean()
        htf = pd.DataFrame({"e20": e20, "e50": e50, "e200": e200, "h0": hist, "h1": hist.shift(1),
                            "h2": hist.shift(2)}).shift(1)  # one more completed bar back, as the original
        a = I.align_htf(df, "5m", htf, "15m", list(htf.columns))
        e20v, e50v, e200v = a["e20"].to_numpy(), a["e50"].to_numpy(), a["e200"].to_numpy()
        h0, h1, h2 = a["h0"].to_numpy(), a["h1"].to_numpy(), a["h2"].to_numpy()
        sess = np.where(ck.rth, ck.dcode, -1)
        vwap = I.session_vwap(df, sess)
        ema5 = df["close"].ewm(span=20, adjust=False).mean().to_numpy()
        # S/R levels per day
        levels: dict[int, list[float]] = {}
        prev = None
        for d, ix in ck.days(ck.rth):
            lv = [o[ix[0]]]
            orr = ix[ck.minute[ix] < 600]
            lv += [h[orr].max(), low[orr].min()] if len(orr) else []
            if prev is not None:
                lv += [h[prev].max(), low[prev].min()]
            levels[d] = lv
            prev = ix
        orders = []
        ok = ck.rth & (ck.minute >= 595) & (ck.minute < 940) & (ck.pt > 0)
        for s in np.flatnonzero(ok):
            if not (e200v[s] == e200v[s]):
                continue
            if e20v[s] > e50v[s] > e200v[s]:
                side = 1
            elif e20v[s] < e50v[s] < e200v[s]:
                side = -1
            else:
                continue
            buf = abs(e20v[s] - e50v[s]) * 0.1
            if side > 0 and not (e50v[s] <= c[s] <= e20v[s] + buf):
                continue
            if side < 0 and not (e20v[s] - buf <= c[s] <= e50v[s]):
                continue
            if side * (c[s] - o[s]) <= 0:
                continue
            if not ((side > 0 and h0[s] > h1[s] > h2[s]) or (side < 0 and h0[s] < h1[s] < h2[s])):
                continue
            pt = ck.pt[s]
            if not any(abs(c[s] - lv) <= 5 * pt for lv in levels.get(int(ck.dcode[s]), [])):
                continue
            if vwap[s] == vwap[s] and side * (c[s] - vwap[s]) < 0:
                continue
            tick = 0.25 * pt
            if side > 0:
                trig = h[s] + tick
                sl = min(low[s - 1], low[s]) - 2 * tick
            else:
                trig = low[s] - tick
                sl = max(h[s - 1], h[s]) + 2 * tick
            if side * (trig - sl) <= 0:
                continue
            orders.append(Order(i=int(s), side=side, kind="stop", price=trig, sl=sl,
                                tp=trig + side * abs(trig - sl), ttl=1))
        hist_l = (h0 < 0) & (h1 < 0)
        hist_s = (h0 > 0) & (h1 > 0)
        return Plan(orders=orders, exit_long=np.nan_to_num(hist_l | (c < ema5)).astype(bool),
                    exit_short=np.nan_to_num(hist_s | (c > ema5)).astype(bool), flat=_flat_at(ck, 955))


STRATEGIES = [ORB, VWAPReversion, OvernightFade, GapFill, MSBOrderBlock, EmaMacdPullback]
