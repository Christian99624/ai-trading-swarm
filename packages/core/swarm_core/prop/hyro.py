"""HyroTrader prop-account rules (pure logic, no I/O, unit-tested).

HyroTrader challenges run on a Bybit **demo** sub-account that the trader owns. HyroTrader watches the account
through its own API key and fails the challenge when a loss limit is touched, so the swarm must stop well before
any limit, not at it. Sources (checked 21.12.2026): hyrotrader.com FAQ «How is the daily drawdown calculated»,
«Bybit Demo Compliance Rules», «Can I create an API key on Bybit to trade on a different platform».

* Daily drawdown = share of the **initial** balance, counted on equity (open PnL and fees included), reset once
  a day at a fixed UTC hour. Trailing (default): floor = highest equity of the day − limit. Swing (paid
  add-on): floor = equity at the start of the day − limit.
* Max drawdown = static: floor = initial balance × (1 − max share).
* Exposure: open margin ≤ 25% of the initial balance; open notional ≤ 2× the initial balance.
* Low-cap coins (24h turnover below ~5M USDT or Innovation Zone): at most 5% of the initial balance across all
  of them, leverage included.
* Martingale and opposite positions across two accounts are forbidden. The swarm never adds to a losing trade
  and trades only one prop account at a time.

On top of HyroTrader's limits the swarm keeps a safety margin: a new trade is opened only if, with every open
position stopped out at its stop-loss, equity would still stay above the nearest floor plus ``safety`` (share of
the initial balance). If equity gets within ``flatten`` of the floor, every position the swarm opened is closed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal

D = Decimal

# program -> (daily drawdown, max drawdown) as share of the initial balance. One-Step max drawdown is listed as
# 6% or 8% by different sources: the stricter figure is used; check it in the HyroTrader dashboard.
PROGRAMS: dict[str, tuple[Decimal, Decimal]] = {
    "two_step": (D("0.05"), D("0.10")),
    "one_step": (D("0.04"), D("0.06")),
    "core": (D("0.03"), D("0.05")),
    "instant": (D("0.03"), D("0.05")),
}


@dataclass(frozen=True)
class Rules:
    initial: Decimal  # initial challenge balance, USDT
    daily_pct: Decimal
    max_pct: Decimal
    daily_mode: str = "trailing"  # trailing | swing
    reset_hour_utc: int = 0
    safety: Decimal = D("0.01")  # keep this share of the initial balance between worst case and the floor
    flatten: Decimal = D("0.005")  # close everything when equity is this close to the floor
    risk_cap: Decimal = D("0.01")  # max loss to stop-loss of one trade, share of initial
    max_notional_x: Decimal = D("2")  # open notional ≤ this × initial
    max_margin_pct: Decimal = D("0.25")  # open margin ≤ this share of initial
    leverage: int = 5
    lowcap_pct: Decimal = D("0.05")
    lowcap_turnover: Decimal = D("5000000")  # 24h turnover (USDT) below this = low-cap coin

    @property
    def max_notional(self) -> Decimal:
        return min(self.initial * self.max_notional_x, self.initial * self.max_margin_pct * self.leverage)


def make_rules(program: str, initial: Decimal, daily_pct: Decimal | None = None, max_pct: Decimal | None = None,
               **kw) -> Rules:
    if program not in PROGRAMS:
        raise ValueError(f"unknown HyroTrader program {program!r} ({' | '.join(PROGRAMS)})")
    if initial <= 0:
        raise ValueError("HYRO_INITIAL_BALANCE must be set (challenge size in USDT)")
    d, m = PROGRAMS[program]
    r = Rules(initial=initial, daily_pct=daily_pct or d, max_pct=max_pct or m)
    return replace(r, **{k: v for k, v in kw.items() if v is not None})


def day_start(now: datetime, reset_hour_utc: int) -> datetime:
    now = now.astimezone(UTC)
    start = now.replace(hour=reset_hour_utc, minute=0, second=0, microsecond=0)
    return start if now >= start else start - timedelta(days=1)


@dataclass(frozen=True)
class Floors:
    daily: Decimal
    max: Decimal

    @property
    def nearest(self) -> Decimal:
        return max(self.daily, self.max)


def floors(r: Rules, day_start_equity: Decimal, day_peak_equity: Decimal) -> Floors:
    base = day_peak_equity if r.daily_mode == "trailing" else day_start_equity
    return Floors(daily=base - r.daily_pct * r.initial, max=r.initial * (1 - r.max_pct))


def position_risk(long: bool, qty: Decimal, mark: Decimal, stop: Decimal | None) -> Decimal:
    """Loss from the current mark to the stop (0 if the stop already locks in profit). No stop: the whole value."""
    qty = abs(qty)
    if stop is None or stop <= 0:
        return qty * mark
    return max(D(0), qty * ((mark - stop) if long else (stop - mark)))


@dataclass(frozen=True)
class AccountCheck:
    state: str  # ok | block | flatten
    reason: str
    floor: Decimal
    room: Decimal  # equity − floor − safety − open risk: what a new trade may still lose


def check_account(r: Rules, equity: Decimal, fl: Floors, open_risk: Decimal) -> AccountCheck:
    floor = fl.nearest
    which = "дневной" if fl.daily >= fl.max else "общей"
    room = equity - floor - r.safety * r.initial - open_risk
    if equity <= floor + r.flatten * r.initial:
        return AccountCheck("flatten", f"до {which} просадки осталось меньше {r.flatten:.1%}: закрываю всё",
                            floor, room)
    if room <= 0:
        return AccountCheck("block", f"запас до {which} просадки занят открытыми стопами: новые сделки не открываю",
                            floor, room)
    return AccountCheck("ok", "", floor, room)


@dataclass(frozen=True)
class EntryDecision:
    qty: Decimal
    reason: str  # empty when the full quantity passed


def _lot(q: Decimal, lot: Decimal) -> Decimal:
    return (q / lot).to_integral_value(rounding=ROUND_DOWN) * lot if lot > 0 else q


def size_entry(r: Rules, acc: AccountCheck, qty: Decimal, price: Decimal, stop: Decimal | None,
               gross_notional: Decimal, lowcap: bool, lowcap_notional: Decimal, lot: Decimal,
               min_qty: Decimal) -> EntryDecision:
    """Largest quantity ≤ ``qty`` that keeps every HyroTrader limit and our safety margin; 0 = skip the trade."""
    if acc.state != "ok":
        return EntryDecision(D(0), acc.reason)
    if stop is None or stop <= 0 or price <= 0:
        return EntryDecision(D(0), "у сделки нет стоп-лосса: на проп-счёте не открываю")
    dist = abs(price - stop)
    if dist <= 0:
        return EntryDecision(D(0), "стоп-лосс на цене входа")
    caps: list[tuple[Decimal, str]] = [
        (qty, ""),
        (r.risk_cap * r.initial / dist, f"риск сделки ограничен {r.risk_cap:.1%} счёта"),
        (acc.room / dist, "уменьшено: не хватает запаса до просадки"),
        ((r.max_notional - gross_notional) / price, "уменьшено: лимит объёма позиций HyroTrader"),
    ]
    if lowcap:
        caps.append(((r.lowcap_pct * r.initial - lowcap_notional) / price,
                     f"малоликвидная монета: не больше {r.lowcap_pct:.0%} счёта"))
    q, why = min(caps, key=lambda c: c[0])
    q = _lot(max(q, D(0)), lot)
    if q < min_qty or q <= 0:
        return EntryDecision(D(0), why or "объём меньше минимального на Bybit")
    return EntryDecision(q, why if q < _lot(qty, lot) else "")
