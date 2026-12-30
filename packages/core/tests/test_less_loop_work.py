"""Work that used to hold up a service's event loop is done once, not for every question."""

import os
from datetime import UTC, datetime, timedelta

from swarm_core.lab.results import read_doc


def test_a_result_file_is_parsed_again_only_when_it_changes(tmp_path):
    p = tmp_path / "results.json"
    p.write_text('{"a": 1}')
    first = read_doc(p)
    assert first == {"a": 1} and read_doc(p) is first
    p.write_text('{"a": NaN}')  # json.dumps writes it, orjson alone refuses it
    os.utime(p, (1, 1))
    assert read_doc(p)["a"] != read_doc(p)["a"]


async def test_positioning_is_kept_for_a_minute_and_never_into_the_next_period():
    from services.agents.main import AgentsService

    svc, asked = AgentsService.__new__(AgentsService), []
    svc._positioning = {}

    async def read(s, symbol, now):
        asked.append((symbol, now.minute, now.second))
        return {"n": len(asked)}

    svc.read_positioning = read
    t = datetime(2026, 12, 30, 10, 13, 30, tzinfo=UTC)
    assert [(await svc.positioning(None, "BTCUSDT", t + timedelta(seconds=x)))["n"] for x in (0, 15, 59, 60)] \
        == [1, 1, 1, 2]
    assert (await svc.positioning(None, "ETHUSDT", t))["n"] == 3
    assert (await svc.positioning(None, "BTCUSDT", t + timedelta(seconds=91)))["n"] == 4  # 10:15:01, a new period
