"""Pure decision logic for the Bybit demo follower (no I/O, unit-tested).

The demo account copies the **paper** account position by position: for each coin, the net paper position
(summed over venues) is scaled by ``demo_equity / paper_equity * size_mult`` and rounded down to Bybit's lot
step. The follower only ever touches coins it opened itself ("managed"), so manual trades on the demo account
are left alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal


@dataclass(frozen=True)
class Action:
    kind: str  # open | add | reduce | close
    symbol: str
    side: str  # Buy | Sell
    qty: Decimal
    reduce_only: bool


def round_lot(qty: Decimal, lot: Decimal) -> Decimal:
    if lot <= 0:
        return qty
    return (qty / lot).to_integral_value(rounding=ROUND_DOWN) * lot


def target_qty(paper_net: Decimal, ratio: Decimal, lot: Decimal, min_qty: Decimal) -> Decimal:
    """Signed demo target, 0 when the scaled size is below Bybit's minimum order."""
    q = round_lot(abs(paper_net) * ratio, lot)
    if q < min_qty or q <= 0:
        return Decimal(0)
    return q if paper_net > 0 else -q


def _side(signed_qty: Decimal) -> str:
    return "Buy" if signed_qty > 0 else "Sell"


def plan(symbol: str, paper_net: Decimal, last_paper_net: Decimal | None, demo_size: Decimal, managed: bool,
         ratio: Decimal, lot: Decimal, min_qty: Decimal, allow_open: bool,
         resize_tolerance: Decimal = Decimal("0.2")) -> list[Action]:
    """Actions that bring the demo position for ``symbol`` in line with the paper position.

    * ``demo_size`` is signed (long > 0). ``managed``: the follower opened the current demo position.
    * ``last_paper_net``: paper position at the last sync; a same-direction resize happens only when the paper
      position itself changed (partial close / add), never because equity drifted.
    * A managed coin whose demo position is gone while the paper one is unchanged was closed on Bybit (its own
      stop/take-profit or by hand); it is not re-opened until the paper position closes or flips.
    * ``allow_open`` is false while the kill switch is on: closes still go through, opens and adds don't.
    """
    if demo_size != 0 and not managed:
        return []  # someone else's position on the demo account: hands off
    if paper_net == 0:
        return [Action("close", symbol, _side(-demo_size), abs(demo_size), True)] if demo_size != 0 else []
    tgt = target_qty(paper_net, ratio, lot, min_qty)
    out: list[Action] = []
    if demo_size != 0 and (demo_size > 0) != (paper_net > 0):  # flipped
        out.append(Action("close", symbol, _side(-demo_size), abs(demo_size), True))
        demo_size = Decimal(0)
    if demo_size == 0:
        if managed and last_paper_net is not None and last_paper_net != 0 and (last_paper_net > 0) == (paper_net > 0):
            return out  # demo position was closed on Bybit (its own SL/TP or by hand): don't re-enter mid-trade
        if tgt != 0 and allow_open:
            out.append(Action("open", symbol, _side(tgt), abs(tgt), False))
        return out
    if last_paper_net is None or last_paper_net == paper_net or tgt == 0:
        return out
    diff = abs(tgt) - abs(demo_size)
    if abs(diff) < abs(demo_size) * resize_tolerance:
        return out
    step = round_lot(abs(diff), lot)
    if step < min_qty:
        return out
    if diff < 0:
        out.append(Action("reduce", symbol, _side(-demo_size), step, True))
    elif allow_open:
        out.append(Action("add", symbol, _side(demo_size), step, False))
    return out


def paper_net_by_symbol(positions: dict[str, dict], eligible: set[str] | None = None) -> dict[str, Decimal]:
    """{"binance:BTCUSDT": {"qty": "-0.1"}, ...} -> {"BTCUSDT": Decimal("-0.1")}; ``eligible`` filters keys."""
    out: dict[str, Decimal] = {}
    for key, p in positions.items():
        if eligible is not None and key not in eligible:
            continue
        sym = key.split(":", 1)[1]
        out[sym] = out.get(sym, Decimal(0)) + Decimal(str(p["qty"]))
    return out
