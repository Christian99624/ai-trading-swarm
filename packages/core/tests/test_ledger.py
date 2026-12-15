from decimal import Decimal as D

from swarm_core.domain.models import Side
from swarm_core.paper.ledger import Ledger

K = "binance:BTCUSDT"


def test_open_add_reduce_close_long():
    lg = Ledger(starting_balance=D("10000"))
    lg.apply_fill(K, Side.BUY, D("1"), D("100"), D("0.05"))
    lg.apply_fill(K, Side.BUY, D("1"), D("110"), D("0.05"))
    pos = lg.position(K)
    assert pos.qty == 2 and pos.avg_entry == D("105")
    r = lg.apply_fill(K, Side.SELL, D("1"), D("120"), D("0.06"))
    assert r.realized_pnl == D("15") and not r.position_closed
    r = lg.apply_fill(K, Side.SELL, D("1"), D("100"), D("0.05"))
    assert r.realized_pnl == D("-5") and r.position_closed
    assert lg.balance == D("10000") + D("10") - D("0.21")
    assert lg.total_fees == D("0.21")


def test_flip_short_to_long():
    lg = Ledger(starting_balance=D("1000"))
    lg.apply_fill(K, Side.SELL, D("2"), D("50"), D("0"))
    r = lg.apply_fill(K, Side.BUY, D("3"), D("40"), D("0"))
    assert r.realized_pnl == D("20") and r.opened_qty == D("1")
    pos = lg.position(K)
    assert pos.qty == D("1") and pos.avg_entry == D("40")


def test_equity_and_exposure_use_marks():
    lg = Ledger(starting_balance=D("1000"))
    lg.apply_fill(K, Side.SELL, D("2"), D("50"), D("0"))
    assert lg.equity({K: D("45")}) == D("1010")
    assert lg.gross_exposure({K: D("45")}) == D("90")
    assert lg.open_position_count() == 1
