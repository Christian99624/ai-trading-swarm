"""One-off: correct a position that Bybit closed on its own but was booked at the mark price.

Looks up Bybit's own executions for the close, then rewrites the close fill, the position row and the
ledger state. STOP THE EXECUTION SERVICE FIRST (it keeps the ledger in memory and would overwrite it):

    docker compose stop execution
    docker compose run --rm execution python -m services.execution.fix_close <position_id> [--apply]
    docker compose start execution

Without --apply it only prints what it would change.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from swarm_core.adapters.bybit.demo import BybitDemoClient
from swarm_core.config.settings import get_settings
from swarm_core.db.models import FillRow, OrderRow, PositionRow, SystemState
from swarm_core.db.session import make_engine, make_sessionmaker


async def main(position_id: str, apply: bool) -> None:
    cfg = get_settings()
    Session = make_sessionmaker(make_engine(cfg.database_url))
    ex = BybitDemoClient(cfg.bybit_demo_api_key or "", cfg.bybit_demo_api_secret or "")
    async with Session() as s:
        p = await s.get(PositionRow, uuid.UUID(position_id))
        if p is None or p.closed_at is None:
            raise SystemExit("position not found or still open")
        close_side = "sell" if p.side == "buy" else "buy"
        order = await s.scalar(select(OrderRow).where(
            OrderRow.account_id == p.account_id, OrderRow.symbol == p.symbol, OrderRow.side == close_side,
            OrderRow.client_order_id.like("ats-ex-%"), OrderRow.created_at >= p.opened_at)
            .order_by(OrderRow.created_at))
        if order is None:
            raise SystemExit("no exchange-side close order (ats-ex-*) found for this position")
        fill = await s.scalar(select(FillRow).where(FillRow.order_id == order.id))
        want = "Sell" if close_side == "sell" else "Buy"
        execs = [e for e in await ex.executions(p.symbol, start_ms=int(p.opened_at.timestamp() * 1000))
                 if e.get("side") == want and not str(e.get("orderLinkId") or "").startswith("ats-")]
        qty = fill.qty
        total = value = fee = Decimal(0)
        kind = ""
        for e in sorted(execs, key=lambda e: int(e.get("execTime") or 0)):
            q = Decimal(e["execQty"])
            total += q
            value += q * Decimal(e["execPrice"])
            fee += Decimal(e.get("execFee") or "0")
            kind = kind or str(e.get("stopOrderType") or "")
            if total >= qty:
                break
        if total < qty:
            raise SystemExit(f"Bybit lists only {total} of {qty} for the close")
        price = value / total
        direction = Decimal(1) if p.side == "buy" else Decimal(-1)
        d_realized = (price - fill.price) * qty * direction
        d_fee = fee - fill.fee
        reason = "stop_loss" if "StopLoss" in kind else "take_profit" if "TakeProfit" in kind else p.close_reason
        print(f"{p.symbol} {p.side} {qty}: exit {fill.price} -> {price}, close fee {fill.fee} -> {fee}, "
              f"realized {p.realized_pnl} -> {p.realized_pnl + d_realized}, reason {p.close_reason} -> {reason}")
        if not apply:
            print("dry run: nothing changed (add --apply)")
            return
        fill.price, fill.fee, fill.realized_pnl = price, fee, fill.realized_pnl + d_realized
        order.avg_price, order.source = price, f"system:{reason}"
        p.exit_price, p.close_reason = price, reason
        p.realized_pnl, p.fees = p.realized_pnl + d_realized, p.fees + d_fee
        st = await s.get(SystemState, f"ledger:{p.account_id}")
        if st is not None:
            v = dict(st.value)
            key = f"{p.venue}:{p.symbol}"
            pos = dict(v["positions"].get(key, {}))
            if pos:
                pos["realized_pnl"] = str(Decimal(pos["realized_pnl"]) + d_realized)
                pos["fees"] = str(Decimal(pos["fees"]) + d_fee)
                v["positions"] = v["positions"] | {key: pos}
            v["total_fees"] = str(Decimal(v["total_fees"]) + d_fee)
            v["balance"] = str(Decimal(v["balance"]) + d_realized - d_fee)
            await s.execute(insert(SystemState).values(key=st.key, value=v)
                            .on_conflict_do_update(index_elements=["key"], set_={"value": v}))
        await s.commit()
        print("applied")
    await ex.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    asyncio.run(main(sys.argv[1], "--apply" in sys.argv[2:]))
