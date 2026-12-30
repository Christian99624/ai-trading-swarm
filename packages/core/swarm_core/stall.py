"""Says in the log when a service's event loop stands still, for how long and on which line of code.

A loop that does not turn cannot read an answer that has already arrived, so its timeouts then blame Redis or the
exchange. A small thread looks at a heartbeat of the loop: past ``LIMIT_S`` it takes the loop's stack, and when the loop
turns again it logs ``loop_stalled`` with figures that tell the causes apart:

* ``watcher_gap_s`` close to ``stalled_s``: the whole process stood still (machine, swap, C code with the GIL);
* ``cpu_s`` close to ``stalled_s``: our own code was computing; ``sys_s`` is the part of it spent in the kernel (memory
  being reclaimed, page faults);
* neither: the loop waited inside one blocking call, which ``stack`` shows. ``major_faults`` counts reads from disk
  for memory that was swapped out or dropped from the page cache.
"""

from __future__ import annotations

import asyncio
import contextlib
import resource
import sys
import threading
import time
import traceback
from collections.abc import AsyncIterator, Coroutine
from typing import Any

import structlog

log = structlog.get_logger("stall")

LIMIT_S = 2.0
BEAT_S = 0.25
Sample = tuple[float, float, int, float]


class StallWatch:
    def __init__(self, limit: float = LIMIT_S, beat: float = BEAT_S) -> None:
        self.limit, self.beat = limit, beat
        self.last: Sample = (0.0, 0.0, 0, 0.0)  # of one beat: time, CPU used, major page faults, CPU in the kernel
        self.stop = threading.Event()

    @staticmethod
    def sample() -> Sample:
        used = resource.getrusage(resource.RUSAGE_SELF)
        return time.monotonic(), time.process_time(), used.ru_majflt, used.ru_stime

    async def pulse(self) -> None:
        while True:
            self.last = self.sample()
            await asyncio.sleep(self.beat)

    def watch(self, loop_thread: int) -> None:
        began: Sample | None = None
        stack, gap, woke = "", 0.0, time.monotonic()
        while not self.stop.wait(self.beat):
            now = time.monotonic()
            late, woke = now - woke, now
            last = self.last
            if began is None:
                if now - last[0] < self.limit:
                    gap = late if now - last[0] > 2 * self.beat else 0.0
                    continue
                began, gap = last, max(gap, late)
                frame = sys._current_frames().get(loop_thread)
                stack = "".join(traceback.format_stack(frame)[-12:]) if frame else ""
            elif last[0] == began[0]:
                gap = max(gap, late)
            else:
                log.warning("loop_stalled", stalled_s=round(last[0] - began[0], 2), watcher_gap_s=round(gap, 2),
                            cpu_s=round(last[1] - began[1], 2), sys_s=round(last[3] - began[3], 2),
                            major_faults=last[2] - began[2], stack=stack)
                began, gap = None, 0.0


@contextlib.asynccontextmanager
async def watched(limit: float = LIMIT_S, beat: float = BEAT_S) -> AsyncIterator[None]:
    w = StallWatch(limit, beat)
    w.last = w.sample()
    pulse = asyncio.create_task(w.pulse())
    threading.Thread(target=w.watch, args=(threading.get_ident(),), name="stall-watch", daemon=True).start()
    try:
        yield
    finally:
        w.stop.set()
        pulse.cancel()


def run(service: Coroutine[Any, Any, None]) -> None:
    """asyncio.run() for a service, with the watch on."""
    async def main() -> None:
        async with watched():
            await service

    asyncio.run(main())
