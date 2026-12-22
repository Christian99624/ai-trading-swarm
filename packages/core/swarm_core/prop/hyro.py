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


# ---- challenge settings and progress --------------------------------------------------------------------------

PHASES = ("1", "2", "funded")
HYRO_CONFIG = "hyro:config"  # system_state key with the settings from «Настройки профиля»

# profit target (share of the initial balance) by program and phase; funded accounts have none
TARGETS: dict[str, dict[str, Decimal]] = {
    "two_step": {"1": D("0.10"), "2": D("0.05")},
    "one_step": {"1": D("0.10")},
    "core": {"1": D("0.10")},
    "instant": {},
}
MIN_DAYS: dict[str, int] = {"two_step": 4, "one_step": 3, "core": 4, "instant": 3}
CONSISTENCY = D("0.40")  # one day may count for at most this share of the profit target
RISK_CHOICES = (D("0.25"), D("0.5"), D("1"))  # same choices as a user's own account on the site
ROUND_TRIP_FEE = D("0.0011")  # two taker fees, as in accounts/sizing.py
# HyroTrader FAQ «minimum trading days»: a UTC day counts when a trade CLOSED that day was worth at least 5% of the
# initial balance and its result moved at least 1% of the trade's value, up or down, before fees.
DAY_MIN_VALUE = D("0.05")
DAY_MIN_MOVE = D("0.01")


def trading_day(rec: dict, initial: Decimal) -> str | None:
    """UTC date a Bybit closed-pnl record makes a HyroTrader trading day, or None when it is too small."""
    entry, exit_ = D(str(rec.get("cumEntryValue") or 0)), D(str(rec.get("cumExitValue") or 0))
    if entry <= 0 or entry < DAY_MIN_VALUE * initial or abs(exit_ - entry) < DAY_MIN_MOVE * entry:
        return None
    ms = int(rec.get("updatedTime") or rec.get("createdTime") or 0)
    return datetime.fromtimestamp(ms / 1000, UTC).date().isoformat() if ms else None


@dataclass(frozen=True)
class Challenge:
    """What the person picked in «Настройки профиля»: balance, phase and the pass / fail criteria."""
    program: str = "two_step"
    phase: str = "1"
    initial: Decimal = D("0")
    target_pct: Decimal | None = None  # None: program default for the phase
    daily_pct: Decimal | None = None
    max_pct: Decimal | None = None
    daily_mode: str = "trailing"
    min_days: int | None = None
    target_guard: bool = True  # lower the risk as the profit target gets close
    risk_pct: Decimal | None = None  # % of prop equity lost at the stop; None: same share as the main account

    def target(self) -> Decimal:
        if self.target_pct is not None:
            return self.target_pct
        return TARGETS.get(self.program, {}).get(self.phase, D(0))

    def days_needed(self) -> int:
        if self.min_days is not None:
            return self.min_days
        return 0 if self.phase == "funded" else MIN_DAYS.get(self.program, 0)

    def as_dict(self) -> dict:
        d, m = PROGRAMS.get(self.program, (D(0), D(0)))
        return {"program": self.program, "phase": self.phase, "initial": str(self.initial),
                "target_pct": str(self.target()), "daily_pct": str(self.daily_pct or d),
                "max_pct": str(self.max_pct or m),
                "daily_mode": self.daily_mode, "min_days": self.days_needed(), "target_guard": self.target_guard,
                "risk_pct": None if self.risk_pct is None else f"{self.risk_pct.normalize():f}"}


def parse_challenge(raw: dict, fallback: Challenge) -> Challenge:
    """Validate settings sent from the terminal; raises ValueError with a message for the person."""
    def pct(key: str, lo: str, hi: str) -> Decimal | None:
        v = raw.get(key)
        if v in (None, ""):
            return getattr(fallback, key)
        x = D(str(v))
        if not D(lo) <= x <= D(hi):
            raise ValueError(f"{key}: от {D(lo):.0%} до {D(hi):.0%}")
        return x

    program = str(raw.get("program") or fallback.program)
    if program not in PROGRAMS:
        raise ValueError(f"неизвестная программа {program!r}")
    phase = str(raw.get("phase") or fallback.phase)
    if phase not in PHASES:
        raise ValueError("фаза: 1, 2 или funded")
    if (program, phase) != (fallback.program, fallback.phase):
        # another program or phase: its own defaults unless the person typed a figure
        fallback = replace(fallback, target_pct=None, min_days=None,
                           **({"daily_pct": None, "max_pct": None} if program != fallback.program else {}))
    initial = D(str(raw.get("initial") or fallback.initial))
    if not D("100") <= initial <= D("1000000"):
        raise ValueError("баланс: от 100 до 1 000 000 USDT")
    mode = str(raw.get("daily_mode") or fallback.daily_mode)
    if mode not in ("trailing", "swing"):
        raise ValueError("дневной лимит: trailing или swing")
    md = raw.get("min_days", fallback.min_days)
    md = None if md in (None, "") else int(md)
    if md is not None and not 0 <= md <= 60:
        raise ValueError("минимум торговых дней: от 0 до 60")
    guard = raw.get("target_guard", fallback.target_guard)
    guard = guard if isinstance(guard, bool) else str(guard).lower() in ("1", "true", "yes", "on")
    risk = fallback.risk_pct
    if "risk_pct" in raw:
        v = raw["risk_pct"]
        risk = None if v in (None, "", "main") else D(str(v))
        if risk is not None and risk not in RISK_CHOICES:
            raise ValueError("риск на сделку: как основной, 0,25%, 0,5% или 1%")
    return Challenge(program=program, phase=phase, initial=initial, target_pct=pct("target_pct", "0", "0.5"),
                     daily_pct=pct("daily_pct", "0.005", "0.2"), max_pct=pct("max_pct", "0.01", "0.5"),
                     daily_mode=mode, min_days=md, target_guard=guard, risk_pct=risk)


def risk_ratio(equity: Decimal, risk_pct: Decimal, entry: Decimal, stop: Decimal | None,
               main_qty: Decimal) -> Decimal | None:
    """Prop qty / main qty so that the prop loses ``risk_pct`` % of its own equity at the stop (fees included).

    None when the trade has no usable stop: the caller then keeps the main account's share."""
    if stop is None or entry <= 0 or main_qty == 0 or stop == entry:
        return None
    loss = abs(entry - stop) + entry * ROUND_TRIP_FEE
    return equity * risk_pct / 100 / loss / abs(main_qty)


def progress(c: Challenge, equity: Decimal, days_traded: int, day_equity: dict[str, Decimal]) -> dict:
    """Where the challenge stands: profit vs target, trading days, the 40% one-day consistency rule.

    ``day_equity``: last equity of each UTC day (``YYYY-MM-DD``) since the phase started."""
    profit = equity - c.initial
    target_amt = c.target() * c.initial
    best_day, prev = D(0), c.initial
    for day in sorted(day_equity):
        best_day = max(best_day, day_equity[day] - prev)
        prev = day_equity[day]
    cap = CONSISTENCY * target_amt
    counted = profit - max(D(0), best_day - cap) if target_amt > 0 else profit
    need_days = c.days_needed()
    target_ok = target_amt <= 0 or counted >= target_amt
    days_ok = days_traded >= need_days
    mult, why = target_guard_mult(c, counted, target_amt, target_ok, days_ok)
    return {
        "risk_mult": str(mult), "risk_reason": why,
        "phase": c.phase, "target_pct": str(c.target()), "target_amount": str(target_amt),
        "profit": str(profit), "profit_pct": str(profit / c.initial if c.initial else D(0)),
        "counted_profit": str(counted),
        "done": str(min(D(1), max(D(0), counted / target_amt))) if target_amt > 0 else None,
        "days_traded": days_traded, "min_days": need_days,
        "best_day": str(best_day), "consistency_cap": str(cap) if target_amt > 0 else None,
        "consistency_hit": target_amt > 0 and best_day > cap,
        "passed": c.phase != "funded" and target_amt > 0 and target_ok and days_ok,
    }


# share of the profit target reached -> share of the normal size the prop account still trades
GUARD_STEPS: tuple[tuple[Decimal, Decimal], ...] = ((D("0.9"), D("0.25")), (D("0.7"), D("0.5")))


def target_guard_mult(c: Challenge, counted: Decimal, target_amt: Decimal, target_ok: bool,
                      days_ok: bool) -> tuple[Decimal, str]:
    """«Защита цели»: near the target a loss costs more than a win brings, so trade smaller.

    * 70% of the target: half size; 90%: a quarter.
    * Target reached but trading days missing: a quarter, just enough to count the days.
    * Target and days done: nothing new until the next phase is set (the phase is passed)."""
    if not c.target_guard or target_amt <= 0 or c.phase == "funded":
        return D(1), ""
    if target_ok and days_ok:
        return D(0), "цель этапа выполнена: новые сделки остановлены, переходите к следующему этапу"
    if target_ok:
        return D("0.25"), "цель выполнена, добираю торговые дни сделками в четверть размера"
    done = counted / target_amt
    for step, mult in GUARD_STEPS:
        if done >= step:
            return mult, f"цель выполнена на {done:.0%}: размер сделок ×{mult}"
    return D(1), ""
