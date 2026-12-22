"""The lab service: one run at a time on request, status for the dashboard, PASS strategies added afterwards."""

from __future__ import annotations

import asyncio

import pytest
from swarm_core.config.settings import get_settings
from swarm_core.lab import live_set, run_state

OK_JOB = ["-c", "print('@{\"progress\": 40, \"step\": \"x\"}')"]


def report(gen, verdict="PASS", sharpe=(1.0, 2.0)):
    per = {"BTCUSDT": {"out_of_sample": {"trades": 40, "net_pnl": 5.0}}}

    def load(tf):
        if tf not in ("15m", "4h"):
            return None
        return {"generated_at": gen[0], "strategies": [
            {"code": "ft_cluc", "verdict": verdict, "per_symbol": per,
             "out_of_sample": {"sharpe": sharpe[0 if tf == "15m" else 1]}}]}
    return load


async def wait(client, state):
    for _ in range(100):
        r = (await client.get("/api/v1/lab/run")).json()
        if r["state"] == state and not r["requested"]:
            return r
        await asyncio.sleep(0.1)
    raise AssertionError(r)


@pytest.fixture
async def service(stack):
    from services.lab import main as M
    made = []

    def start(**kw):
        svc = M.LabService(**kw)
        made.append(asyncio.create_task(svc.run()))
        return svc
    M.POLL_S, old = 0.05, M.POLL_S
    yield start, stack[0], stack[1]
    for t in made:
        t.cancel()
    await asyncio.gather(*made, return_exceptions=True)
    M.POLL_S = old


async def test_button_runs_the_lab_and_adds_pass(service):
    start, bus, client = service
    assert (await client.post("/api/v1/lab/run")).status_code == 503  # no lab service, nothing would happen
    gen = ["1"]
    svc = start(job=["-c", "import time; print('@{\"progress\": 40, \"step\": \"x\"}', flush=True); time.sleep(1)"],
                load=report(gen))
    for _ in range(50):
        if await bus.r.exists(run_state.ALIVE):
            break
        await asyncio.sleep(0.05)
    async with svc.Session() as s:
        assert await live_set.entries(s, get_settings()) == {}  # reports that existed before are not added
    gen[0] = "2"
    assert (await client.post("/api/v1/lab/run")).status_code == 202
    assert (await client.post("/api/v1/lab/run")).status_code == 409
    r = await wait(client, "running")
    assert (await client.post("/api/v1/lab/run")).status_code == 409
    r = await wait(client, "ok")
    assert r["progress"] == 100 and r["available"] and r["next_run_at"] and r["trigger"] == "user"
    assert r["added"] == ["ft_cluc 4h"]  # the timeframe with the better Sharpe
    async with svc.Session() as s:
        assert (await live_set.entries(s, get_settings()))["ft_cluc"]["added_by"] == "agent:lab"


async def test_failure_and_timeout_are_reported_and_finished_reports_count(service):
    start, bus, client = service
    gen = ["1"]
    svc = start(job=["-c", "print('boom'); raise SystemExit(3)"], load=report(gen))
    for _ in range(50):
        if await bus.r.exists(run_state.ALIVE):
            break
        await asyncio.sleep(0.05)
    gen[0] = "2"
    await client.post("/api/v1/lab/run")
    r = await wait(client, "error")
    assert "boom" in r["error"] and r["added"] == ["ft_cluc 4h"]  # that report was complete
    svc.job, svc.timeout = ["-c", "import time; time.sleep(60)"], 0.3
    await client.post("/api/v1/lab/run")
    for _ in range(100):
        r = (await client.get("/api/v1/lab/run")).json()
        if "не уложился" in (r["error"] or ""):
            break
        await asyncio.sleep(0.1)
    assert "не уложился" in r["error"] and r["added"] == []


async def test_restart_in_the_middle_of_a_run_is_not_left_running(service):
    start, bus, client = service
    await bus.set_json(run_state.STATUS, {"state": "running", "progress": 30})
    start(job=OK_JOB, load=lambda tf: None)
    r = await wait(client, "error")
    assert "перезапуск" in r["error"]
