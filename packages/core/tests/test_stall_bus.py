"""Services outlive a lost link to Redis, and a loop that stands still says so."""

import asyncio
import time

import pytest
from redis.exceptions import ConnectionError as RedisDown
from redis.exceptions import TimeoutError as RedisTimeout
from structlog.testing import capture_logs
from swarm_core import stall
from swarm_core.bus import streams
from swarm_core.bus.streams import Bus


class FakeRedis:
    """One stream and one consumer; ``lose``: answers that are lost after Redis has done the work."""

    def __init__(self, msgs, lose=0, bad_acks=0):
        self.new, self.pending, self.lose, self.bad_acks, self.reads = list(msgs), [], lose, bad_acks, []

    async def xgroup_create(self, *a, **kw):
        pass

    async def xreadgroup(self, group, consumer, where, count, block):
        await asyncio.sleep(0)
        start = where["s"]
        self.reads.append(start)
        if start == ">":
            out, self.new = self.new[:1], self.new[1:]
            self.pending += out
            if out and self.lose:
                self.lose -= 1
                raise RedisTimeout("Timeout reading from redis:6379")
        else:
            out = list(self.pending)
        return [(b"s", [(i, {b"kind": b"k", b"data": b'{"n":' + i + b"}"}) for i in out])] if out else []

    async def xack(self, stream, group, msg_id):
        if self.bad_acks:
            self.bad_acks -= 1
            raise RedisDown("refused")
        self.pending.remove(msg_id.encode())


@pytest.mark.parametrize(("lose", "bad_acks"), [(0, 0), (1, 0), (0, 2), (2, 1)])
def test_consume_survives_and_loses_or_repeats_nothing(monkeypatch, lose, bad_acks):
    real = asyncio.sleep
    monkeypatch.setattr(streams.asyncio, "sleep", lambda s: real(0))
    bus = Bus("redis://localhost:1/0")
    bus.r = FakeRedis([b"1", b"2", b"3"], lose, bad_acks)

    async def go():
        seen = []
        async for stream, msg_id, _, data in bus.consume(["s"], "g", "c"):
            seen.append(data["n"])
            await bus.ack(stream, "g", msg_id)
            if len(seen) == 3:
                return seen

    assert asyncio.run(go()) == [1, 2, 3]
    assert bus.r.pending == [] and bus.r.reads[0] == "0"


def test_socket_timeout_is_longer_than_blocking_reads():
    assert Bus("redis://localhost:1/0").r.connection_pool.connection_kwargs["socket_timeout"] == 20


def stalled(block) -> list[dict]:
    async def go():
        async with stall.watched(limit=0.3, beat=0.05):
            await asyncio.sleep(0.2)
            block()
            await asyncio.sleep(0.3)

    with capture_logs() as logs:
        asyncio.run(go())
    return [x for x in logs if x["event"] == "loop_stalled"]


def test_stall_names_the_blocking_line():
    def waits():
        time.sleep(0.8)

    def computes():
        end = time.monotonic() + 0.8
        while time.monotonic() < end:
            pass

    [x] = stalled(waits)
    assert 0.7 < x["stalled_s"] < 1.3 and "time.sleep(0.8)" in x["stack"]
    assert x["cpu_s"] < 0.4 and x["watcher_gap_s"] < 0.4
    [y] = stalled(computes)
    assert y["cpu_s"] > 0.5 and "computes" in y["stack"]
    assert stalled(lambda: time.sleep(0.1)) == []
