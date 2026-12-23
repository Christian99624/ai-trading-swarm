from datetime import UTC, datetime, timedelta

from swarm_core.accounts.copies import copy_of

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)
OPENED = NOW - timedelta(hours=1)


def iso(minutes: float) -> str:
    return (OPENED + timedelta(minutes=minutes)).isoformat()


def ask(opened=(), closed=(), skips=(), actions=(), since=None, now=NOW):
    return copy_of("m1", "SOLUSDT", OPENED, now, opened=list(opened), closed=list(closed), skips=list(skips),
                   actions=list(actions), since=since)


def test_copied_trade_open_and_closed():
    t = {"position_id": "m1", "symbol": "SOLUSDT", "qty": "3", "opened_at": iso(0.1)}
    assert ask(opened=[t])["state"] == "open"
    # both services name the main position differently; a trade settled in two records adds up
    done = [{"main_id": "m1", "symbol": "SOLUSDT", "opened_at": iso(0.1), "closed_at": iso(9), "pnl": p}
            for p in ("2.5", "-1")]
    r = ask(closed=done)
    assert r["state"] == "closed" and r["pnl"] == "1.5"
    assert ask(closed=[done[0], done[1] | {"pnl": None}])["pnl"] is None


def test_written_reason_wins_and_belongs_to_this_trade():
    skips = [{"main_id": "other", "symbol": "SOLUSDT", "reason": "x", "ts": iso(1)},
             {"main_id": "m1", "symbol": "SOLUSDT", "reason": "новые сделки выключены", "ts": iso(0)}]
    assert ask(skips=skips) == {"state": "skipped", "reason": "новые сделки выключены"}


def test_reason_of_an_older_trade_is_found_in_the_logs():
    a = {"symbol": "SOLUSDT", "kind": "skip", "ok": True, "detail": "меньше минимума", "ts": iso(0.2)}
    assert ask(actions=[a])["reason"] == "меньше минимума"
    assert ask(actions=[a | {"ts": iso(40)}])["state"] == "unknown"  # that skip was about a later trade
    assert ask(actions=[a | {"symbol": "BTCUSDT"}])["state"] == "unknown"
    assert "не приняла" in ask(actions=[a | {"kind": "open", "ok": False, "detail": "no margin"}])["reason"]
    held = {"main_id": "m0", "symbol": "SOLUSDT", "opened_at": iso(-30), "closed_at": iso(5), "pnl": "1"}
    assert "прежняя" in ask(closed=[held])["reason"]
    assert ask(closed=[held | {"closed_at": iso(-5)}])["state"] == "unknown"


def test_before_the_account_and_just_opened():
    assert "до подключения" in ask(since=NOW)["reason"]
    assert ask(now=OPENED + timedelta(seconds=5))["state"] == "wait"
