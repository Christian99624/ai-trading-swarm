"""Lab service: runs the Strategy Lab every night and when the dashboard asks, one run at a time.

The run itself is a child process with the lowest CPU and disk priority (services.lab.job); this process keeps the
schedule, the status in Redis and the time limit, and adds new PASS strategies to the live set afterwards.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import sys
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.lab import builder, live_set, monitor, quality, run_state
from swarm_core.lab import search as lab_search
from swarm_core.log import setup_logging

log = structlog.get_logger("lab")
ZONE = ZoneInfo("Europe/Amsterdam")
HOUR = 3
TIMEOUT_S = 8 * 3600  # per stage
POLL_S = 2
MONITOR_S = 1800  # how often live lab strategies are compared with their lab test
JOB = ["-m", "services.lab.job"]
BUILDER_JOB = ["-m", "services.lab.builder_job"]
BUILDER_TIMEOUT_S = 1800
PROP_JOB = ["-m", "services.lab.prop_job"]
PROP_TIMEOUT_S = 3600
SEARCH_JOB = ["-m", "services.lab.search_job"]
SEARCH_BUDGET_S = 3600  # of work per night, after the nightly run
SEARCH_SLICE_S = 600  # one child process; between slices the dashboard's requests get their turn
SEARCH_WINDOW = timedelta(hours=6)  # a busy server postpones slices, but not into the next night
SEARCH_MAX_LOAD = 1.5  # per CPU core, 5 min average: above it the search waits, trading needs the server
HISTORY_JOB = ["-m", "services.lab.history_job"]
HISTORY_TIMEOUT_S = 1800
HISTORY_EVERY_S = 6 * 3600
HISTORY_FIRST_S = 120  # after a start
PARTS = ["1", "2"]  # each stage of the nightly run gets its own TIMEOUT_S


def next_run(now: datetime) -> datetime:
    """Next 03:00 in Amsterdam, as UTC."""
    local = now.astimezone(ZONE)
    at = local.replace(hour=HOUR, minute=0, second=0, microsecond=0)
    if at <= local:
        at = (local + timedelta(days=1)).replace(hour=HOUR, minute=0, second=0, microsecond=0)
    return at.astimezone(UTC)


class LabService:
    def __init__(self, job: list[str] | None = None, timeout: float = TIMEOUT_S, load: Any = None) -> None:
        self.cfg = get_settings()
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.job = job or JOB
        self.prop_job = PROP_JOB
        self.search_job = SEARCH_JOB
        self.history_job = HISTORY_JOB
        self.search_left = 0.0  # seconds of search still to do
        self.search_until = datetime.now(UTC)
        self.timeout = timeout
        self.load = load or live_set.load_results
        self.status: dict[str, Any] = {}

    async def put(self, **kw: Any) -> None:
        self.status |= kw
        await self.bus.set_json(run_state.STATUS, self.status)

    async def beat(self) -> None:
        while True:
            with contextlib.suppress(Exception):
                await self.bus.r.set(run_state.ALIVE, "1", ex=60)
            await asyncio.sleep(15)

    async def watch_live(self) -> None:
        """Pause live lab strategies that trade clearly worse on the demo than in the lab (swarm_core.lab.monitor)."""
        while True:
            try:
                async with self.Session() as s:
                    await quality.store_tests(s, self.cfg, self.load)  # the agents size trades by them
                    paused = await monitor.check(s, self.cfg, self.load)
                    await s.commit()
                for p in paused:
                    log.warning("lab_strategy_paused", **p)
                    await self.bus.publish(S.AGENT_ACTIONS, {"action": "paused", "auto": True, **p}, kind="lab_monitor")
            except Exception as e:
                log.error("lab_monitor_failed", error=str(e))
            await asyncio.sleep(MONITOR_S)

    async def add_passed(self) -> list[dict[str, Any]]:
        async with self.Session() as s:
            added = await live_set.auto_add(s, self.cfg, self.load)
            await s.commit()
        for e in added:
            log.info("lab_auto_added", **e)
            await self.bus.publish(S.AGENT_ACTIONS, e | {"action": "added", "auto": True}, kind="lab_set")
        return added

    async def run_once(self, trigger: str) -> None:
        """Two stages, one after the other, each a child process with its own time limit (services.lab.job):
        1) candles + the lab strategies' main report, 2) the agents' setups + the timeframe tests."""
        t0 = datetime.now(UTC)
        log.info("lab_run_started", trigger=trigger)
        await self.put(state="running", trigger=trigger, started_at=t0.isoformat(), progress=0, step="запуск",
                       error=None, added=[], stage=1, stages=len(PARTS), stage_errors=[])
        # only now: between «request gone» and «running» a second press would be accepted
        await self.bus.r.delete(run_state.REQUEST)
        errors: list[str] = []
        added: list[dict[str, Any]] = []
        for k, part in enumerate(PARTS):
            error = await self.run_part(k, part)
            if error:
                errors.append(f"этап {k + 1}: {error}")
                log.error("lab_stage_failed", stage=k + 1, error=error)
            try:  # also after a failure: a report is written only when complete; unfinished ones keep the old file
                added += await self.add_passed()
            except Exception as e:
                log.error("lab_auto_add_failed", error=str(e))
                errors.append(f"результаты готовы, но автодобавление не сработало: {e}")
        error = "; ".join(errors) or None
        now = datetime.now(UTC)
        done = {"finished_at": now.isoformat(), "duration_s": round((now - t0).total_seconds())}
        if error is None:
            done |= {"progress": 100, "last_ok_at": now.isoformat()}
        await self.put(state="error" if error else "ok", error=error and error[:400], step=None,
                       added=[f"{e['code']} {e['timeframe']}" for e in added], **done)
        log.info("lab_run_finished", ok=error is None, added=len(added), **done)

    async def run_part(self, k: int, part: str) -> str | None:
        n = len(PARTS)
        await self.put(stage=k + 1, step=f"этап {k + 1} из {n}: запуск")
        low = [*(["ionice", "-c", "3"] if shutil.which("ionice") else []), "nice", "-n", "15"]
        tail: list[str] = []
        proc = await asyncio.create_subprocess_exec(*low, sys.executable, *self.job, part,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                    start_new_session=True, limit=2**20)
        error = None
        t0 = datetime.now(UTC)
        try:
            async with asyncio.timeout(self.timeout):
                async for raw in proc.stdout:
                    line = raw.decode(errors="replace").rstrip()
                    if line.startswith("@"):
                        msg = json.loads(line[1:])
                        if "progress" in msg:
                            msg["progress"] = round((k * 100 + float(msg["progress"])) / n)
                        if msg.get("step"):
                            msg["step"] = f"этап {k + 1} из {n}: {msg['step']}"
                        await self.put(**msg)
                    elif line:
                        tail = [*tail, line][-25:]
                code = await proc.wait()
            if code:
                error = f"завершился с ошибкой: {tail[-1] if tail else f'код {code}'}"
        except TimeoutError:
            error = f"не уложился в {self.timeout / 3600:g} ч и остановлен"
        finally:
            self.kill(proc)
            await proc.wait()
        if error:
            log.error("lab_run_failed", stage=k + 1, error=error, output=tail)
        log.info("lab_stage_finished", stage=k + 1, ok=error is None,
                 duration_s=round((datetime.now(UTC) - t0).total_seconds()))
        return error

    async def builder_tests(self) -> None:
        """Lab tests of builder strategies the dashboard asked for, one at a time, never during the nightly run
        (both write the main report)."""
        while raw := await self.bus.r.rpop(run_state.BUILDER_QUEUE):
            req = json.loads(raw)
            sid = req["id"]
            key = run_state.BUILDER_STATUS + sid
            async with self.Session() as s:
                rec = (await builder.records(s)).get(sid)
            if rec is None or rec.get("deleted"):
                await self.bus.r.delete(key)
                continue
            st: dict[str, Any] = {"state": "running", "progress": 0, "step": "запуск",
                                  "started_at": datetime.now(UTC).isoformat(), "version": rec.get("updated_at")}
            await self.bus.set_json(key, st)
            try:
                st |= await self.run_builder(sid, rec, int(req.get("n_trials") or 1), key, st)
            except Exception as e:
                st |= {"state": "error", "error": str(e)[:300]}
            st["finished_at"] = datetime.now(UTC).isoformat()
            await self.bus.set_json(key, st)
            log.info("builder_test_finished", id=sid, state=st["state"], verdict=st.get("verdict"),
                     error=st.get("error"))

    async def run_builder(self, sid: str, rec: dict[str, Any], n_trials: int, key: str,
                          st: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps({"id": sid, "record": rec, "n_trials": n_trials}).encode()
        return await self.run_small(BUILDER_JOB, BUILDER_TIMEOUT_S, key, st, payload)

    async def prop_simulation(self) -> None:
        """Would the swarm pass the prop challenge: after the nightly run and when the dashboard asks."""
        st: dict[str, Any] = {"state": "running", "progress": 0, "step": "запуск",
                              "started_at": datetime.now(UTC).isoformat()}
        await self.bus.set_json(run_state.PROP_STATUS, st)
        await self.bus.r.delete(run_state.PROP_REQUEST)
        try:
            st |= await self.run_small(self.prop_job, PROP_TIMEOUT_S, run_state.PROP_STATUS, st)
        except Exception as e:
            st |= {"state": "error", "error": str(e)[:300]}
        st["finished_at"] = datetime.now(UTC).isoformat()
        await self.bus.set_json(run_state.PROP_STATUS, st)
        await self.bus.r.delete(run_state.PROP_REQUEST)  # pressed again while it ran
        log.info("prop_simulation_finished", state=st["state"], error=st.get("error"))

    def plan_search(self) -> None:
        self.search_left, self.search_until = float(SEARCH_BUDGET_S), datetime.now(UTC) + SEARCH_WINDOW

    async def search_slice(self) -> None:
        """One slice of the night search; it goes on from the last one. Finds are only stored and shown."""
        if datetime.now(UTC) >= self.search_until:
            self.search_left = 0
            return
        if os.getloadavg()[1] > SEARCH_MAX_LOAD * (os.cpu_count() or 1):
            return
        t0 = datetime.now(UTC)
        st: dict[str, Any] = {"state": "running", "progress": 0, "step": "запуск", "started_at": t0.isoformat()}
        await self.bus.set_json(run_state.SEARCH_STATUS, st)
        budget = min(self.search_left, SEARCH_SLICE_S)
        try:
            # a slice finishes the cell it started; the limit is there for a job that hangs
            st |= await self.run_small(self.search_job, budget * 3 + 600, run_state.SEARCH_STATUS, st,
                                       json.dumps({"budget_s": budget}).encode())
            finds = st.pop("finds", [])
            if finds:
                async with self.Session() as s:
                    await lab_search.remember(s, finds)
                    await s.commit()
        except Exception as e:
            st |= {"state": "error", "error": str(e)[:300]}
        now = datetime.now(UTC)
        self.search_left -= max((now - t0).total_seconds(), 1.0)
        if st["state"] == "error" or st.get("finished"):
            self.search_left = 0
        st["finished_at"] = now.isoformat()
        await self.bus.set_json(run_state.SEARCH_STATUS, st)
        log.info("search_slice_finished", state=st["state"], tried=st.get("tried"), error=st.get("error"))

    async def keep_history(self) -> None:
        """Beside the tests, not between them: it mostly waits for the exchange, and the first round takes minutes."""
        await asyncio.sleep(HISTORY_FIRST_S)
        while True:
            try:
                await self.update_history()
            except Exception as e:
                log.error("market_history_failed", error=str(e))
            await asyncio.sleep(HISTORY_EVERY_S)

    async def update_history(self) -> None:
        """Funding and liquidations for future strategies (swarm_core.lab.market_history)."""
        st: dict[str, Any] = {"state": "running", "started_at": datetime.now(UTC).isoformat()}
        await self.bus.set_json(run_state.HISTORY_STATUS, st)
        try:
            st |= await self.run_small(self.history_job, HISTORY_TIMEOUT_S, run_state.HISTORY_STATUS, st)
        except Exception as e:
            st |= {"state": "error", "error": str(e)[:300]}
        st["finished_at"] = datetime.now(UTC).isoformat()
        await self.bus.set_json(run_state.HISTORY_STATUS, st)
        log.info("market_history_updated", state=st["state"], error=st.get("error"))

    async def run_small(self, job: list[str], limit_s: float, key: str, st: dict[str, Any],
                        payload: bytes = b"") -> dict[str, Any]:
        """A short job in a low-priority child process; its `@{json}` lines go into the status under `key`."""
        low = [*(["ionice", "-c", "3"] if shutil.which("ionice") else []), "nice", "-n", "10"]
        proc = await asyncio.create_subprocess_exec(*low, sys.executable, *job, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                    start_new_session=True, limit=2**20)
        assert proc.stdin and proc.stdout
        proc.stdin.write(payload)
        await proc.stdin.drain()
        proc.stdin.close()
        tail: list[str] = []
        res: dict[str, Any] = {}
        try:
            async with asyncio.timeout(limit_s):
                async for raw in proc.stdout:
                    line = raw.decode(errors="replace").rstrip()
                    if line.startswith("@"):
                        res |= json.loads(line[1:])
                        await self.bus.set_json(key, st | res)
                    elif line:
                        tail = [*tail, line][-25:]
                code = await proc.wait()
        except TimeoutError:
            return {"state": "error", "error": f"тест не уложился в {limit_s / 60:g} мин"}
        finally:
            self.kill(proc)
            await proc.wait()
        if code:
            log.error("small_job_failed", job=job[-1], output=tail)
            return {"state": "error", "error": tail[-1][:300] if tail else f"код {code}"}
        return res | {"state": "ok"}

    @staticmethod
    def kill(proc: asyncio.subprocess.Process) -> None:
        """The job and its workers: they share the job's process group."""
        import signal
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)

    async def run(self) -> None:
        self.status = await self.bus.get_json(run_state.STATUS) or {"state": "never"}
        if self.status.get("state") == "running":
            await self.put(state="error", error="прогон прерван перезапуском сервиса", step=None)
        for key in (run_state.SEARCH_STATUS, run_state.HISTORY_STATUS):
            st = await self.bus.get_json(key)
            if st and st.get("state") == "running":  # cut off by a restart
                await self.bus.set_json(key, st | {"state": "error", "error": "прервано перезапуском сервиса"})
        await self.add_passed()  # first start: remembers the reports that exist; later: a run that was not finished
        due = next_run(datetime.now(UTC))
        await self.put(next_run_at=due.isoformat())
        beat = asyncio.create_task(self.beat())
        watch = asyncio.create_task(self.watch_live())
        history = asyncio.create_task(self.keep_history())
        log.info("lab_ready", next_run=due.isoformat())
        try:
            while True:
                trigger = None
                await self.builder_tests()
                if await self.bus.r.exists(run_state.PROP_REQUEST):
                    await self.prop_simulation()
                if await self.bus.r.exists(run_state.REQUEST):
                    trigger = "user"
                elif datetime.now(UTC) >= due:
                    trigger = "schedule"
                if trigger:
                    try:
                        await self.run_once(trigger)
                    except Exception as e:
                        log.error("lab_run_crashed", error=str(e))
                        await self.put(state="error", error=str(e)[:400], step=None)
                    await self.bus.r.delete(run_state.REQUEST)  # pressed again while it ran
                    await self.prop_simulation()
                    self.plan_search()
                    due = next_run(datetime.now(UTC))
                    await self.put(next_run_at=due.isoformat())
                elif await self.bus.r.getdel(run_state.SEARCH_REQUEST):
                    self.plan_search()
                elif self.search_left > 0:
                    await self.search_slice()
                await asyncio.sleep(POLL_S)
        finally:
            beat.cancel()
            watch.cancel()
            history.cancel()


def main() -> None:
    setup_logging("lab")
    asyncio.run(LabService().run())


if __name__ == "__main__":
    main()
