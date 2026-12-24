"""Fifteen published strategies collected from papers, books and open descriptions (December 2026).

Rules and parameters are taken from the source as written; what the source leaves open was fixed before the first
run and is listed in `deviations`. Nothing was tuned on our candles. Two rules hold for all of them:

- entries are market orders on a closed bar, because live trading cannot rest a stop order. Where the source buys a
  breakout with a stop order, the bar has to close beyond the level;
- every strategy has a stop loss. Where the source has none it is 3 x ATR14, as in the `+stop` variants.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import talib

from swarm_core.lab import indicators as I
from swarm_core.lab.base import Data, ExitRules, LabStrategy, Order, Plan, no_bars

RULES = "rules only, own implementation"
STOP_ATR = 3.0
NO_STOP_NOTE = "В источнике нет стопа: добавлен 3 x ATR14, размер по риску 1%."
CLOSE_NOTE = "Вход по закрытию свечи за уровнем вместо стоп-ордера на уровне (стоп-входы в торговле не поддержаны)."


def _b(x) -> np.ndarray:
    return np.nan_to_num(np.asarray(x, dtype=float)).astype(bool)


def _prev(x, n: int = 1) -> np.ndarray:
    return pd.Series(np.asarray(x, dtype=float)).shift(n).to_numpy()


def _first(x) -> np.ndarray:
    """True on the first bar of every run of True."""
    x = _b(x)
    return x & ~np.r_[False, x[:-1]]


def _ohlc(df: pd.DataFrame):
    return tuple(df[k].to_numpy(float) for k in ("open", "high", "low", "close"))


def _plan(df: pd.DataFrame, long, short, exit_long, exit_short, stop_long, stop_short, target_r: float | None = None,
          flat: np.ndarray | None = None) -> Plan:
    """Market orders with absolute stop prices per side; an entry without a usable stop is dropped."""
    n = len(df)
    c = df["close"].to_numpy(float)
    long, short = _b(long), _b(short)
    orders = []
    for i in np.flatnonzero(long | short):
        side = 1 if long[i] else -1
        sl = float((stop_long if side > 0 else stop_short)[i])
        dist = side * (c[i] - sl)
        if not dist > 0 or sl <= 0:
            continue
        tp = float(c[i] + side * target_r * dist) if target_r else None
        if tp is not None and tp <= 0:
            continue
        orders.append(Order(i=int(i), side=side, sl=sl, tp=tp))
    return Plan(orders=orders, exit_long=_b(exit_long), exit_short=_b(exit_short),
                flat=no_bars(n) if flat is None else flat, entry_long=long, entry_short=short)


def _atr_stops(df: pd.DataFrame, k: float = STOP_ATR) -> tuple[np.ndarray, np.ndarray]:
    c, a = df["close"].to_numpy(float), I.atr(df, 14)
    return c - k * a, c + k * a


def _bar_end(df: pd.DataFrame, tf: str) -> pd.DatetimeIndex:
    return df.index + pd.Timedelta(seconds=I.TF_SECONDS[tf])


def _day_last(df: pd.DataFrame, tf: str) -> np.ndarray:
    """The bar that closes at midnight UTC."""
    end = _bar_end(df, tf)
    return np.asarray(end == end.normalize())


def _prev_day(df: pd.DataFrame, day: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Values of the previous calendar day on every bar of a day."""
    out = day[cols].shift(1).reindex(df.index.normalize())
    out.index = df.index
    return out


class WebDonchianEnsemble(LabStrategy):
    code = "web_donchian_ens"
    name = "Ансамбль каналов Дончиана"
    source = "Zarattini, Pagani, Barbon (2025), Catching Crypto Trends, SSRN 5209907"
    license = RULES
    timeframe = "1d"
    warmup = 500
    summary = ("Семь каналов от 5 до 150 дней голосуют по отдельности: канал «за», когда закрытие на его максимуме, и "
               "выходит по подтягиваемой середине канала. Лонг, пока «за» не меньше половины.")
    original = {
        "entry": "per lookback: close above the highest close of 5/10/20/30/60/90/150/250/360 days",
        "exit": "trailing stop: the higher of yesterday's stop and the midpoint of the highest and lowest close",
        "sl_tp": "the trailing stop", "sizing": "25% target volatility, equal weight over lookbacks",
        "data": "daily, 2010-2025, liquid coins",
    }
    deviations = ["Одна позиция вместо девяти долей: вход, когда «за» стало не меньше половины каналов, "
                  "выход, когда меньше.",
                  "Без каналов 250 и 360 дней: у части монет нет такой истории.", NO_STOP_NOTE]
    lookbacks = (5, 10, 20, 30, 60, 90, 150)

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        votes = np.zeros(len(c))
        for n in self.lookbacks:
            hi = pd.Series(c).rolling(n).max().to_numpy()
            mid = (hi + pd.Series(c).rolling(n).min().to_numpy()) / 2
            on, stop = False, 0.0
            for i in range(n - 1, len(c)):
                if on:
                    if c[i] < stop:
                        on = False
                    else:
                        stop = max(stop, mid[i])
                elif c[i] >= hi[i]:
                    on, stop = True, mid[i]
                votes[i] += on
        up = votes >= len(self.lookbacks) / 2
        up[: max(self.lookbacks) - 1] = False
        n0 = no_bars(len(c))
        return _plan(df, _first(up), n0, ~up, n0, *_atr_stops(df))


class WebTsmom28(LabStrategy):
    code = "web_tsmom28"
    name = "Импульс 28 дней"
    source = "Han, Kang, Ryu, Time-Series and Cross-Sectional Momentum in the Cryptocurrency Market (acfr.aut.ac.nz)"
    license = RULES
    timeframe = "1d"
    warmup = 450
    exits = ExitRules(time_stop_bars=5)
    summary = "Лонг на 5 дней, когда доходность за 28 дней входит в верхнюю треть своих значений за год."
    original = {
        "entry": "28-day return in the top third of its history, long only", "exit": "after 5 days",
        "sl_tp": "none", "sizing": "whole portfolio in the market, else cash",
        "data": "daily, 2014-2023, 15 bp per trade",
    }
    deviations = ["Каждая монета отдельно, а не рыночный портфель.",
                  "Треть считается по последним 365 дням, а не по всей истории.", NO_STOP_NOTE]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        mom = df["close"].pct_change(28)
        bar = mom.rolling(365, min_periods=90).quantile(2 / 3)
        n0 = no_bars(len(df))
        return _plan(df, mom > bar, n0, n0, n0, *_atr_stops(df))


class WebMomentumAtr(LabStrategy):
    code = "web_mom_atr"
    name = "Импульс со скользящим стопом 2.5 ATR"
    source = "Systematic Trend-Following with Adaptive Portfolio Construction, arXiv 2602.11708"
    license = RULES
    timeframe = "6h"
    sides = "both"
    summary = "Вход по импульсу за 7 дней сильнее 10%, выход по стопу 2.5 ATR, который идёт за ценой."
    original = {
        "entry": "return over L bars above a threshold (long) / below minus the threshold (short)",
        "exit": "trailing stop: max(previous stop, close - 2.5 x ATR)", "sl_tp": "the trailing stop",
        "sizing": "70% long / 30% short, equal weight, coins picked monthly", "data": "6h Binance perps 2021-2024",
    }
    deviations = ["L и порог в статье подбираются каждый месяц и не названы: взяты 28 свечей (7 дней) и 10%.",
                  "Без ежемесячного отбора монет.", "Подтянутый стоп проверяется по закрытию свечи."]
    lookback, threshold, trail = 28, 0.10, 2.5

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c, a = df["close"].to_numpy(float), I.atr(df, 14)
        mom = c / _prev(c, self.lookback) - 1
        exl, exs = _broken(c, a, self.trail, 1), _broken(c, a, self.trail, -1)
        lo, hi = _atr_stops(df, self.trail)
        return _plan(df, _first(mom > self.threshold) & ~exl, _first(mom < -self.threshold) & ~exs, exl, exs, lo, hi)


def _broken(c: np.ndarray, a: np.ndarray, k: float, side: int) -> np.ndarray:
    """Bars whose close breaks a ratcheting stop `k` ATR behind the close; the stop starts again after a break."""
    out = no_bars(len(c))
    stop = np.nan
    for i in range(len(c)):
        if a[i] != a[i]:
            continue
        if side * (c[i] - stop) < 0:
            out[i] = True
            stop = np.nan
        new = c[i] - side * k * a[i]
        stop = new if stop != stop else (max(stop, new) if side > 0 else min(stop, new))
    return out


class WebVolBreakout(LabStrategy):
    code = "web_vol_breakout"
    name = "Пробой волатильности Ларри Вильямса"
    source = "Larry Williams volatility breakout (tradingview ZHInQrDP; SC4RECOIN/simple-crypto-breakout-strategy)"
    license = RULES
    timeframe = "1h"
    sides = "both"
    summary = "Вход, когда цена ушла от открытия дня на половину вчерашнего диапазона; выход в полночь UTC."
    original = {
        "entry": "day open + 0.5 x yesterday's range (long) / minus (short), stop order", "exit": "end of the day",
        "sl_tp": "stop: a multiple of the range", "sizing": "1x", "data": "daily levels; ETH-PERP 2020 in the README",
    }
    deviations = [CLOSE_NOTE, "Множитель стопа в источнике не задан: взята половина диапазона.",
                  "Не больше одного входа в день на сторону."]
    k = 0.5

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        y = _prev_day(df, data.get("1d"), ["high", "low"])
        rng = (y["high"] - y["low"]).to_numpy()
        day = df.index.normalize()
        op = df["open"].groupby(day).transform("first").to_numpy()
        last = _day_last(df, self.timeframe)
        long = _first_of_day(c > op + self.k * rng, day) & ~last
        short = _first_of_day(c < op - self.k * rng, day) & ~last
        n0 = no_bars(len(c))
        return _plan(df, long, short, n0, n0, c - self.k * rng, c + self.k * rng, flat=last)


def _first_of_day(x, day: pd.DatetimeIndex) -> np.ndarray:
    x = pd.Series(_b(x).astype(int))
    return ((x == 1) & (x.groupby(np.asarray(day)).cumsum() == 1)).to_numpy()


class WebNight(LabStrategy):
    code = "web_night"
    name = "Вечерний рост 21:00–23:00 UTC"
    source = "quantpedia.com, Are There Seasonal Intraday or Overnight Anomalies in Bitcoin?"
    license = RULES
    timeframe = "1h"
    summary = "Покупка каждый день в 21:00 UTC, продажа в 23:00 UTC."
    original = {
        "entry": "buy at 21:00 UTC", "exit": "sell at 23:00 UTC", "sl_tp": "none", "sizing": "whole balance",
        "data": "BTC 1h, Gemini, 2015-2022; no costs mentioned",
    }
    deviations = ["Все монеты, а не только BTC.", NO_STOP_NOTE]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        end = _bar_end(df, self.timeframe)
        on_hour = np.asarray(end.minute == 0)
        n0 = no_bars(len(df))
        return _plan(df, np.asarray(end.hour == 21) & on_hour, n0, n0, n0, *_atr_stops(df),
                     flat=np.asarray(end.hour == 23) & on_hour)


class WebAlligator(LabStrategy):
    code = "web_alligator"
    name = "Аллигатор + Awesome Oscillator"
    source = "tradingview u31hDmOU, Momentum Alligator 4h Bitcoin Strategy (doc.stocksharp.com 1064)"
    license = RULES
    timeframe = "4h"
    summary = "Лонг, когда AO пересекает свою среднюю вверх, а цена выше всех линий дневного Аллигатора; стоп 2%."
    original = {
        "entry": "AO crosses above its SMA5 and close above the daily jaw, teeth and lips (SMMA 13/8/5 of hl2)",
        "exit": "the daily jaw", "sl_tp": "the higher of entry - 2% and the jaw", "sizing": "whole balance",
        "data": "BTC 4h 2023-2025",
    }
    deviations = ["Челюсть проверяется по закрытию свечи, стоп всегда 2%.",
                  "Нет правила «после прибыльной сделки пропустить два сигнала»."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        hl2 = ((df["high"] + df["low"]) / 2).to_numpy(float)
        ao = talib.SMA(hl2, 5) - talib.SMA(hl2, 34)
        d = data.get("1d").copy()
        m = (d["high"] + d["low"]) / 2
        cols = []
        for name, n in (("jaw", 13), ("teeth", 8), ("lips", 5)):
            d[name] = m.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
            cols.append(name)
        al = I.align_htf(df, self.timeframe, d, "1d", cols)
        above = (c > al.max(axis=1, skipna=False)).to_numpy()
        n0 = no_bars(len(c))
        # the SMA of a series that starts with NaN stays NaN in TA-Lib, so pandas here
        cross = I.crossed_above(ao, pd.Series(ao).rolling(5).mean().to_numpy())
        return _plan(df, cross & above, n0, c < al["jaw"].to_numpy(), n0, c * 0.98, c * 1.02)


class WebHolyGrail(LabStrategy):
    code = "web_holy_grail"
    name = "Holy Grail Линды Рашке"
    source = "Raschke, Connors, Street Smarts; rules as in mql5.com/en/articles/24280"
    license = RULES
    timeframe = "4h"
    sides = "both"
    summary = "Первый откат к EMA20 в сильном тренде (ADX от 30 и растёт); выход за EMA20 или при ADX ниже 20."
    original = {
        "entry": "ADX14 >= 30 and rising two bars, EMA20 sloping with the trade, first bar that touches EMA20",
        "exit": "ADX < 20 or close beyond EMA20 against the trade", "sl_tp": "stop at the pullback bar's extreme",
        "sizing": "not stated", "data": "timeframe not stated; 4h used",
    }
    deviations = ["Таймфрейм не указан, взят 4h.",
                  "Запас 0.5 ATR за экстремумом отката (в источнике он есть, но равен 0).",
                  "Свеча отката должна закрыться по сторону тренда: иначе выход сработал бы сразу."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c = _ohlc(df)
        adx, e, a = I.adx(df, 14), talib.EMA(c, 20), I.atr(df, 14)
        e1, a1, a2 = _prev(e), _prev(adx), _prev(adx, 2)
        strong = (adx >= 30) & (adx > a1) & (a1 > a2)
        di_up = talib.PLUS_DI(h, low, c, 14) > talib.MINUS_DI(h, low, c, 14)
        long, short = no_bars(len(c)), no_bars(len(c))
        armed = 0
        for i in range(1, len(c)):
            if not adx[i] >= 30:
                armed = 0  # a new setup needs ADX to come back above 30
                continue
            if armed == 0 and strong[i]:
                armed = 1
            elif armed == 1:
                if di_up[i] and e[i] > e1[i] and low[i] <= e[i] < c[i]:
                    long[i], armed = True, 2
                elif not di_up[i] and e[i] < e1[i] and h[i] >= e[i] > c[i]:
                    short[i], armed = True, 2
        weak = adx < 20
        return _plan(df, long, short, weak | (c < e), weak | (c > e), low - 0.5 * a, h + 0.5 * a)


class WebTurtleSoup(LabStrategy):
    code = "web_turtle_soup"
    name = "Turtle Soup (ложный пробой 20 дней)"
    source = "Raschke, Connors, Street Smarts; rules as in luxalgo.com/library/concept/turtle-soup"
    license = RULES
    timeframe = "1d"
    sides = "both"
    exits = ExitRules(time_stop_bars=6)
    summary = "Новый 20-дневный минимум, который в тот же или следующий день выкупили обратно: лонг против пробоя."
    original = {
        "entry": "new 20-day low, the previous one at least 4 sessions old, buy stop back above it (today or the next "
                 "day); mirror for highs",
        "exit": "within 2-6 bars", "sl_tp": "stop below the new low", "sizing": "not stated", "data": "daily",
    }
    deviations = [CLOSE_NOTE, "Выход через 6 дней (в источнике 2–6)."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c = _ohlc(df)
        ll, long = self._side(low, c, 1)
        hh, short = self._side(-h, -c, 1)
        n0 = no_bars(len(c))
        return _plan(df, long, short & ~long, n0, n0, ll, -hh)

    @staticmethod
    def _side(low: np.ndarray, c: np.ndarray, plus: int) -> tuple[np.ndarray, np.ndarray]:
        """(stop price, entry) for the long side; shorts pass negated prices."""
        n = len(low)
        stop, entry = np.full(n, np.nan), no_bars(n)
        fresh = low < pd.Series(low).rolling(20).min().shift(1).to_numpy()  # made a new 20-day low
        near = pd.Series(fresh.astype(float)).rolling(plus + 1, min_periods=1).max().to_numpy() > 0
        for i in np.flatnonzero(near):
            for j in range(i, max(i - plus, 20) - 1, -1):  # j: the bar that made the new low
                w = low[j - 20:j]
                old = w.min()
                age = 20 - int(np.flatnonzero(w == old)[-1])
                if low[j] < old and age >= 4 and c[i] > old and (j == i or c[j] <= old):
                    stop[i], entry[i] = low[j:i + 1].min(), True
                    break
        return stop, entry


class WebSqueeze(LabStrategy):
    code = "web_squeeze"
    name = "TTM Squeeze (выход из сжатия)"
    source = "John Carter TTM Squeeze; parameters from tradingview 9pbRIoJQ"
    license = RULES
    timeframe = "4h"
    sides = "both"
    summary = ("Полосы Боллинджера не меньше 3 свечей внутри канала Кельтнера, затем вышли наружу: вход в сторону "
               "импульса, выход за SMA21.")
    original = {
        "entry": "Bollinger(20, 2) inside Keltner(20, 1.5) for 3 bars; the linked script then buys at once",
        "exit": "close below SMA21", "sl_tp": "none", "sizing": "whole balance", "data": "timeframe not stated",
    }
    deviations = ["Вход на выходе из сжатия в сторону импульса, как у Картера, а не покупка внутри сжатия.",
                  "Таймфрейм не указан, взят 4h.", NO_STOP_NOTE]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c = _ohlc(df)
        mid, sd = talib.SMA(c, 20), talib.STDDEV(c, 20)
        width = 1.5 * pd.Series(talib.TRANGE(h, low, c)).rolling(20).mean().to_numpy()
        on = 2 * sd < width
        run = pd.Series(on.astype(int)).rolling(3).sum().shift(1).to_numpy() == 3
        fired = run & ~on & (sd > 0)
        box = (pd.Series(h).rolling(20).max() + pd.Series(low).rolling(20).min()).to_numpy() / 2
        dev = c - (box + mid) / 2
        start = int(np.argmax(~np.isnan(dev))) if (~np.isnan(dev)).any() else len(dev)
        mom = np.full(len(c), np.nan)
        if len(dev) - start >= 20:
            mom[start:] = talib.LINEARREG(dev[start:], 20)
        s21 = talib.SMA(c, 21)
        return _plan(df, fired & (mom > 0) & (c > s21), fired & (mom < 0) & (c < s21), c < s21, c > s21,
                     *_atr_stops(df))


class WebDouble7(LabStrategy):
    code = "web_double7"
    name = "Double 7 Ларри Коннорса"
    source = "Connors, Short Term Trading Strategies That Work; rules as in strategyquant.com"
    license = RULES
    timeframe = "1d"
    warmup = 450
    summary = "Выше SMA200 покупка на 7-дневном минимуме закрытия, продажа на 7-дневном максимуме закрытия."
    original = {
        "entry": "close > SMA200 and close is the lowest close of 7 days",
        "exit": "close is the highest close of 7 days",
        "sl_tp": "none", "sizing": "whole balance", "data": "SPY daily 1993-2026, no costs",
    }
    deviations = [NO_STOP_NOTE]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        s = pd.Series(c)
        n0 = no_bars(len(c))
        return _plan(df, (c > talib.SMA(c, 200)) & (c <= s.rolling(7).min().to_numpy()), n0,
                     c >= s.rolling(7).max().to_numpy(), n0, *_atr_stops(df))


class WebVortex(LabStrategy):
    code = "web_vortex"
    name = "Vortex по тренду"
    source = "Botes, Siepman, The Vortex Indicator; rules as in tradingview 7wsmEjZa"
    license = RULES
    timeframe = "4h"
    sides = "both"
    summary = "Пересечение +VI и −VI (14) по направлению EMA200; стоп за экстремумом 10 свечей."
    original = {
        "entry": "+VI crosses above -VI in an uptrend; -VI above +VI in a downtrend", "exit": "the opposite crossover",
        "sl_tp": "stop beyond the recent swing", "sizing": "not stated", "data": "timeframe not stated; 4h used",
    }
    deviations = ["Период 14, EMA200 как фильтр тренда и 10 свечей для экстремума: в источнике чисел нет.",
                  "Таймфрейм не указан, взят 4h."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c = _ohlc(df)
        tr = pd.Series(talib.TRANGE(h, low, c)).rolling(14).sum()
        plus = (pd.Series(np.abs(h - _prev(low))).rolling(14).sum() / tr).to_numpy()
        minus = (pd.Series(np.abs(low - _prev(h))).rolling(14).sum() / tr).to_numpy()
        e = talib.EMA(c, 200)
        up, dn = I.crossed_above(plus, minus), I.crossed_above(minus, plus)
        return _plan(df, up & (c > e), dn & (c < e), dn, up, pd.Series(low).rolling(10).min().to_numpy(),
                     pd.Series(h).rolling(10).max().to_numpy())


class WebKama(LabStrategy):
    code = "web_kama"
    name = "Адаптивная средняя Кауфмана"
    source = "Kaufman, Trading Systems and Methods; parameters from tradingview h8cfMnVH"
    license = RULES
    timeframe = "4h"
    sides = "both"
    summary = "Вход, когда KAMA(14) сдвинулась за свечу больше чем на одно стандартное отклонение; выход при развороте."
    original = {
        "entry": "KAMA(14, 2, 20) rises by more than 1 x its filter (long) / falls (short)",
        "exit": "KAMA moves against the trade by more than 0.5 x the filter", "sl_tp": "optional ATR trailing stop",
        "sizing": "not stated", "data": "timeframe not stated; 4h used",
    }
    deviations = ["Фильтр — стандартное отклонение изменений самой KAMA за 14 свечей, как у Кауфмана.",
                  "Таймфрейм не указан, взят 4h.", NO_STOP_NOTE]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        k = _kama(c, 14, 2, 20)
        dk = k - _prev(k)
        sd = pd.Series(dk).rolling(14).std().to_numpy()
        return _plan(df, _first(dk > sd), _first(dk < -sd), dk < -0.5 * sd, dk > 0.5 * sd, *_atr_stops(df))


def _kama(c: np.ndarray, n: int, fast: int, slow: int) -> np.ndarray:
    s = pd.Series(c)
    move, path = (s - s.shift(n)).abs(), s.diff().abs().rolling(n).sum()
    er = (move / path.replace(0, np.nan)).fillna(0.0).to_numpy()
    f, w = 2 / (fast + 1), 2 / (slow + 1)
    sc = (er * (f - w) + w) ** 2
    out = np.full(len(c), np.nan)
    if len(c) > n:
        out[n] = c[n]
        for i in range(n + 1, len(c)):
            out[i] = out[i - 1] + sc[i] * (c[i] - out[i - 1])
    return out


class WebNR7(LabStrategy):
    code = "web_nr7"
    name = "NR7 Тоби Крейбла"
    source = "Crabel NR7; rules as in tradingsetupsreview.com and pineify.app"
    license = RULES
    timeframe = "1h"
    sides = "both"
    summary = "После самого узкого дня из семи вход на пробое его границы по тренду; цель 2R, выход в полночь UTC."
    original = {
        "entry": "stop order beyond the NR7 day's high (low) on the next day; the last 7 days all above (below) EMA20",
        "exit": "end of the next day", "sl_tp": "stop at the other side of the NR7 day, target 2R",
        "sizing": "not stated", "data": "daily bars",
    }
    deviations = [CLOSE_NOTE, "Пробой ищется на часовых свечах, один вход в день."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        d = data.get("1d").copy()
        rng = d["high"] - d["low"]
        e = talib.EMA(d["close"].to_numpy(float), 20)
        nr = (rng <= rng.rolling(7).min()) & (rng > 0)
        d["up"] = (nr & ((d["low"] > e).rolling(7).sum() == 7)).astype(float)
        d["dn"] = (nr & ((d["high"] < e).rolling(7).sum() == 7)).astype(float)
        y = _prev_day(df, d, ["high", "low", "up", "dn"])
        hi, lo = y["high"].to_numpy(), y["low"].to_numpy()
        day, last = df.index.normalize(), _day_last(df, self.timeframe)
        long = _first_of_day((y["up"].to_numpy() == 1) & (c > hi), day) & ~last
        short = _first_of_day((y["dn"].to_numpy() == 1) & (c < lo), day) & ~last
        n0 = no_bars(len(c))
        return _plan(df, long, short, n0, n0, lo, hi, target_r=2.0, flat=last)


class WebTripleScreen(LabStrategy):
    code = "web_triple_screen"
    name = "Три экрана Элдера"
    source = "Elder, Trading for a Living; rules as in takeprofitapp.com"
    license = RULES
    timeframe = "4h"
    sides = "both"
    summary = ("Дневной тренд (EMA13 и MACD), откат Stochastic на 4h ниже 30 и пробой максимума сигнальной свечи; "
               "цель 2R.")
    original = {
        "entry": "weekly EMA13 slope and MACD agree; daily Stochastic(13) back above 30; buy stop above its high",
        "exit": "the higher trend turns", "sl_tp": "stop below the entry bar, target 2R", "sizing": "2% risk",
        "data": "weekly / daily / intraday",
    }
    deviations = ["Экраны 1d и 4h вместо недели и дня: столько же раз разницы, но больше сделок.", CLOSE_NOTE,
                  "Пробой ждём до 6 свечей; стоп за минимумом свечей от сигнала до входа, не ближе 1 ATR.",
                  "Риск 1% вместо 2%."]
    wait = 6

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c = _ohlc(df)
        d = data.get("1d").copy()
        dc = d["close"].to_numpy(float)
        d["slope"] = np.sign(np.diff(talib.EMA(dc, 13), prepend=np.nan))
        d["hist"] = np.sign(talib.MACD(dc, 12, 26, 9)[2])
        al = I.align_htf(df, self.timeframe, d, "1d", ["slope", "hist"])
        slope, hist = al["slope"].to_numpy(), al["hist"].to_numpy()
        up, dn = (slope > 0) & (hist > 0), (slope < 0) & (hist < 0)
        k = talib.STOCHF(h, low, c, fastk_period=13, fastd_period=3, fastd_matype=0)[0]
        a = I.atr(df, 14)
        long, sl_long = self._trigger(I.crossed_above(k, 30) & up, up, h, low, c)
        short, sl_short = self._trigger(I.crossed_below(k, 70) & dn, dn, -low, -h, -c)
        return _plan(df, long, short & ~long, slope < 0, slope > 0, np.minimum(sl_long, c - a),
                     np.maximum(-sl_short, c + a), target_r=2.0)

    def _trigger(self, sig, trend, h, low, c) -> tuple[np.ndarray, np.ndarray]:
        n = len(c)
        out, stop = no_bars(n), np.full(n, np.nan)
        s = -1  # the signal bar being waited on
        for i in range(n):
            if s >= 0 and (i - s > self.wait or not trend[i]):
                s = -1
            if s >= 0 and c[i] > h[s]:
                out[i], stop[i], s = True, low[s:i + 1].min(), -1
            if sig[i]:
                s = i
        return out, stop


class WebIchimoku(LabStrategy):
    code = "web_ichimoku"
    name = "Ишимоку: четыре условия"
    source = "bitsgap.com/academy/indicators/ichimoku-cloud (Hosoda, 9/26/52)"
    license = RULES
    timeframe = "1d"
    sides = "both"
    summary = "Цена выше облака, Tenkan выше Kijun, облако впереди растущее, Chikou выше цены; выход за Kijun."
    original = {
        "entry": "close above the cloud, Tenkan > Kijun, Senkou A > B ahead, Chikou above past prices; mirrored short",
        "exit": "close back beyond Kijun or inside the cloud", "sl_tp": "stop beyond Kijun", "sizing": "not stated",
        "data": "BTC daily",
    }
    deviations = ["Стоп за Kijun, но не ближе 1 ATR."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c = _ohlc(df)

        def mid(n: int) -> np.ndarray:
            return ((pd.Series(h).rolling(n).max() + pd.Series(low).rolling(n).min()) / 2).to_numpy()

        tenkan, kijun, b_now = mid(9), mid(26), mid(52)
        a_now = (tenkan + kijun) / 2
        top = np.maximum(*I.ichimoku_spans(df))
        bot = np.minimum(*I.ichimoku_spans(df))
        up = (c > top) & (tenkan > kijun) & (a_now > b_now) & (c > _prev(h, 26))
        dn = (c < bot) & (tenkan < kijun) & (a_now < b_now) & (c < _prev(low, 26))
        a = I.atr(df, 14)
        return _plan(df, _first(up & (c > kijun)), _first(dn & (c < kijun)), (c < kijun) | (c < top),
                     (c > kijun) | (c > bot), np.minimum(kijun, c - a), np.maximum(kijun, c + a))


STRATEGIES: list[type[LabStrategy]] = [
    WebDonchianEnsemble, WebTsmom28, WebMomentumAtr, WebVolBreakout, WebNight, WebAlligator, WebHolyGrail,
    WebTurtleSoup, WebSqueeze, WebDouble7, WebVortex, WebKama, WebNR7, WebTripleScreen, WebIchimoku]
