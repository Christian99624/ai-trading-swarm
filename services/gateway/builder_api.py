"""REST for the strategy builder: the user's own strategies from rule blocks (swarm_core.lab.builder).

Save, test in the lab (the lab service runs the test), put into trading through the same live set as the lab's
strategies, delete. «Опиши словами» asks Claude to fill the form from a description; the user checks the rules
before anything is tested or traded.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from swarm_core.agents.llm import LLMClient
from swarm_core.bus import streams as S
from swarm_core.config.settings import get_settings
from swarm_core.db.models import AuditLogRow, SystemState
from swarm_core.lab import builder as B
from swarm_core.lab import live_set
from swarm_core.lab import run_state as lab_run

from services.gateway.deps import Session, api, bus

router = APIRouter(prefix=f"{api}/builder")


class SpecBody(BaseModel):
    spec: B.Spec


class LiveBody(BaseModel):
    symbols: list[str] | None = None


class DraftBody(BaseModel):
    text: str
    current: B.Spec | None = None  # the form as it is: Claude changes it instead of starting over


class Draft(BaseModel):
    spec: B.Spec
    notes: list[str]  # what the description asked for that the builder cannot do, or what Claude assumed


def _row(code: str) -> dict[str, Any] | None:
    doc = live_set.load_results(None) or {}
    return next((x for x in doc.get("strategies", []) if x["code"] == code), None)


def _summary(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    o = row.get("out_of_sample") or {}
    val = row.get("validation") or {}
    return {"verdict": row["verdict"], "verdict_basic": row.get("verdict_basic"),
            "reasons": row.get("verdict_reasons") or [], "trades": o.get("trades"), "win_rate": o.get("win_rate"),
            "profit_factor": o.get("profit_factor"), "avg_r": o.get("avg_r"), "return_pct": o.get("return_pct"),
            "max_drawdown": o.get("max_drawdown"), "sharpe": o.get("sharpe"),
            "in_sample_return_pct": (row.get("in_sample") or {}).get("return_pct"),
            "dsr": (val.get("deflated") or {}).get("dsr"), "wf_positive": (val.get("walk_forward") or {}).get(
                "positive_share"), "n_trials": (row.get("builder") or {}).get("n_trials"),
            "version": (row.get("builder") or {}).get("version"), "equity": row.get("equity") or [],
            "per_symbol": {s: v["out_of_sample"] for s, v in (row.get("per_symbol") or {}).items()}}


async def _status(sid: str) -> dict[str, Any] | None:
    return await bus.get_json(lab_run.BUILDER_STATUS + sid)


async def _view(sid: str, rec: dict[str, Any], live: dict[str, dict[str, Any]], full: bool = False) -> dict[str, Any]:
    code = B.code_of(sid)
    res = _summary(_row(code))
    if res and not full:
        res.pop("equity", None)
        res.pop("per_symbol", None)
    spec = B.Spec.model_validate(rec["spec"])
    return {"id": sid, "code": code, "name": spec.name, "spec": spec.model_dump(), "summary": B.describe(spec),
            "created_at": rec.get("created_at"), "updated_at": rec.get("updated_at"), "tests": rec.get("tests", 0),
            "result": res, "result_fresh": bool(res and res.get("version") == rec.get("updated_at")),
            "test": await _status(sid), "live": live.get(code)}


async def _get(s: Any, sid: str, lock: bool = False) -> tuple[SystemState, dict[str, Any]]:
    row = await s.get(SystemState, B.KEY + sid, with_for_update=lock, populate_existing=True)
    if row is None or row.value.get("deleted"):
        raise HTTPException(404, "стратегии нет")
    return row, dict(row.value)


def _check(spec: B.Spec) -> None:
    try:
        B.check(spec, get_settings().lab_symbols)
    except B.SpecError as e:
        raise HTTPException(422, str(e)) from None


@router.get("/meta")
async def meta() -> dict[str, Any]:
    cfg = get_settings()
    return {"indicators": [{"kind": k, "label": v[0], "period": v[2] if v[1] else None, "mult": v[4] if v[3] else None}
                           for k, v in B.INDICATORS.items()],
            "ops": [{"op": k, "label": v} for k, v in B.OPS.items()],
            "timeframes": list(B.TIMEFRAMES), "risks": list(B.RISKS), "symbols": cfg.lab_symbols,
            "templates": B.TEMPLATES,
            "llm": bool(cfg.anthropic_api_key) and cfg.llm_daily_budget_usd > 0}


@router.get("")
async def list_all() -> list[dict[str, Any]]:
    async with Session() as s:
        recs = await B.records(s, include_deleted=False)
        live = await live_set.entries(s, get_settings())
    out = [await _view(sid, rec, live) for sid, rec in recs.items()]
    return sorted(out, key=lambda x: x["updated_at"] or "", reverse=True)


@router.get("/{sid}")
async def one(sid: str) -> dict[str, Any]:
    async with Session() as s:
        _, rec = await _get(s, sid)
        live = await live_set.entries(s, get_settings())
    return await _view(sid, rec, live, full=True)


@router.post("", status_code=201)
async def create(body: SpecBody) -> dict[str, Any]:
    _check(body.spec)
    sid = B.new_id()
    now = B.stamp()
    rec = {"spec": body.spec.model_dump(), "created_at": now, "updated_at": now, "tests": 0}
    async with Session() as s:
        await live_set.set_state(s, B.KEY + sid, rec)
        s.add(AuditLogRow(actor="user", action="builder_create", target=B.code_of(sid), before={}, after=rec))
        await s.commit()
    return await _view(sid, rec, {})


@router.put("/{sid}")
async def update(sid: str, body: SpecBody) -> dict[str, Any]:
    _check(body.spec)
    cfg = get_settings()
    async with Session() as s:
        row, rec = await _get(s, sid, lock=True)
        live = await live_set.entries(s, cfg)
        if B.code_of(sid) in live:
            raise HTTPException(409, "стратегия в торговле: сначала уберите её из торговли, потом меняйте правила")
        before = dict(rec)
        rec |= {"spec": body.spec.model_dump(), "updated_at": B.stamp()}
        row.value = rec
        s.add(AuditLogRow(actor="user", action="builder_update", target=B.code_of(sid), before=before, after=rec))
        await s.commit()
    return await _view(sid, rec, live)


@router.delete("/{sid}")
async def delete(sid: str) -> dict[str, Any]:
    """Out of trading first (open positions keep their stop, target and exit rules), then hidden. The record stays,
    so the history of its trades keeps a name."""
    cfg = get_settings()
    code = B.code_of(sid)
    async with Session() as s:
        row, rec = await _get(s, sid, lock=True)
        was_live = code in await live_set.entries(s, cfg)
        if was_live:
            await live_set.update_live(s, cfg, code, actor="user", remove=True)
        row.value = rec | {"deleted": True, "deleted_at": B.stamp()}
        s.add(AuditLogRow(actor="user", action="builder_delete", target=code, before={}, after={"was_live": was_live}))
        await s.commit()
    if was_live:
        await bus.publish(S.AGENT_ACTIONS, {"action": "removed", "auto": False, "code": code}, kind="lab_set")
    await bus.r.delete(lab_run.BUILDER_STATUS + sid)
    return {"id": sid, "deleted": True, "was_live": was_live}


@router.post("/{sid}/test", status_code=202)
async def test(sid: str) -> dict[str, Any]:
    st = await _status(sid)
    if st and st.get("state") in ("queued", "running"):
        raise HTTPException(409, "тест уже идёт")
    if not await bus.r.exists(lab_run.ALIVE):
        raise HTTPException(503, "сервис лаборатории не отвечает")
    async with Session() as s:
        row, rec = await _get(s, sid, lock=True)
        rec["tests"] = int(rec.get("tests", 0)) + 1
        row.value = rec
        # every builder test so far is one more try: the Deflated Sharpe bar rises with them
        n_trials = sum(int(r.get("tests", 0)) for r in (await B.records(s)).values() if r is not rec) + rec["tests"]
        await s.commit()
    running = (await bus.get_json(lab_run.STATUS) or {}).get("state") == "running"
    st = {"state": "queued", "progress": 0, "step": "ждёт ночной прогон лаборатории" if running else "в очереди",
          "version": rec["updated_at"]}
    await bus.set_json(lab_run.BUILDER_STATUS + sid, st)
    await bus.r.lpush(lab_run.BUILDER_QUEUE, json.dumps({"id": sid, "n_trials": n_trials}))
    return st | {"n_trials": n_trials}


@router.post("/{sid}/live", status_code=201)
async def to_live(sid: str, body: LiveBody) -> dict[str, Any]:
    cfg = get_settings()
    code = B.code_of(sid)
    async with Session() as s:
        _, rec = await _get(s, sid)
        spec = B.Spec.model_validate(rec["spec"])
        row = _row(code)
        res = _summary(row)
        if row is None or res is None or res.get("version") != rec.get("updated_at"):
            raise HTTPException(409, "сначала протестируйте стратегию с текущими правилами")
        if row["verdict"] == "REJECT":
            raise HTTPException(409, "вердикт лаборатории REJECT: в торговлю идут только PASS и WATCH")
        await B.sync(s)
        try:
            e = await live_set.add(s, cfg, code, row, timeframe=None, actor="user",
                                   symbols=body.symbols or spec.symbols, risk_mult=spec.risk_pct / 1.0)
        except live_set.LiveSetError as err:
            raise HTTPException(409, str(err)) from None
        await s.commit()
    await bus.publish(S.AGENT_ACTIONS, {"action": "added", "auto": False, "code": code} | e, kind="lab_set")
    return e


@router.delete("/{sid}/live")
async def from_live(sid: str) -> dict[str, Any]:
    code = B.code_of(sid)
    try:
        async with Session() as s:
            await live_set.update_live(s, get_settings(), code, actor="user", remove=True)
            await s.commit()
    except live_set.LiveSetError as err:
        raise HTTPException(404, str(err)) from None
    await bus.publish(S.AGENT_ACTIONS, {"action": "removed", "auto": False, "code": code}, kind="lab_set")
    return {"code": code, "removed": True}


SYSTEM = """Ты переводишь описание торговой стратегии на русском (или английском) в правила конструктора стратегий \
для крипто-фьючерсов Bybit. Верни ровно схему Spec и список notes.

Словарь конструктора:
- Индикаторы (Operand.kind): close, open, high, low (цена свечи), value (число в поле value), ema, sma, rsi, atr, adx \
(period), bb_upper / bb_mid / bb_lower (period, mult = число стандартных отклонений), donchian_high / donchian_low \
(максимум / минимум ПРЕДЫДУЩИХ period свечей, для пробоя: close cross_up donchian_high), supertrend (period, mult; \
значение 1 при восходящем тренде и -1 при нисходящем), macd / macd_signal / macd_hist (12/26/9), vwap (VWAP дня), \
volume, volume_sma (period).
- Условия (Cond.op): gt (выше), lt (ниже), cross_up (пересёк вверх на этой свече), cross_down, was_above / was_below \
(хотя бы раз за последние bars свечей).
- Вход long: список групп; группы соединяются ИЛИ, условия внутри группы И. short = null значит зеркально от long \
(выше↔ниже, верхняя полоса↔нижняя, уровень RSI x↔100-x, уровень MACD x↔-x). Пиши short явно, только если шорт \
описан не зеркально.
- sides: long, short или both. timeframe: 5m, 15m, 30m, 1h, 4h. trend_filter = true: лонги только когда дневное \
закрытие выше SMA100, шорты только ниже.
- exit: stop_kind atr (stop_value = множитель ATR14), swing (stop_value = число свечей, стоп за их минимумом / \
максимумом) или pct (stop_value в процентах). target_r = цель в R (риск до стопа), null если без цели. exit_long = \
выход по сигналу для лонга (для шорта зеркально). time_stop_bars = максимум свечей в сделке или null.
- risk_pct: 0.25, 0.5 или 1. symbols: только из списка разрешённых монет.
- Всё оценивается на закрытой свече, вход по рынку на открытии следующей.

Если чего-то не сказано, бери разумные значения: таймфрейм 15m, оба направления, стоп 2 ATR, цель 2R, риск 0.25%, \
монеты BTCUSDT, ETHUSDT, SOLUSDT. В notes по-русски коротко перечисли, что ты предположил сам, и что из описания \
конструктор не умеет (трейлинг-стоп, усреднение, частичное закрытие, лимитные входы, новости, стакан и т. п.) и чем \
ты это заменил. Название стратегии короткое, по-русски."""


@router.post("/draft")
async def draft(body: DraftBody) -> dict[str, Any]:
    cfg = get_settings()
    text = body.text.strip()
    if not 5 <= len(text) <= 3000:
        raise HTTPException(422, "опишите стратегию: от 5 до 3000 символов")
    llm = LLMClient(bus.r, cfg.anthropic_api_key, cfg.llm_model, cfg.llm_daily_budget_usd, cfg.llm_effort)
    if not llm.configured:
        raise HTTPException(503, "Claude не подключён: на сервере нет ключа ANTHROPIC_API_KEY")
    if not await llm.available():
        raise HTTPException(503, "дневной бюджет Claude исчерпан")
    prompt = f"Разрешённые монеты: {', '.join(cfg.lab_symbols)}\n\n"
    if body.current is not None:
        prompt += f"Текущие правила формы (меняй их по описанию):\n{body.current.model_dump_json()}\n\n"
    prompt += f"Описание стратегии:\n{text}"
    out = await llm.structured("builder", SYSTEM, prompt, Draft, max_tokens=6000)
    if out is None:
        raise HTTPException(502, "Claude не ответил, попробуйте ещё раз")
    d, usage = out
    spec = d.spec.model_copy(update={"symbols": [x for x in d.spec.symbols if x in cfg.lab_symbols]})
    if spec.risk_pct not in B.RISKS:
        spec = spec.model_copy(update={"risk_pct": 0.25})
    problem = None
    try:
        B.check(spec, cfg.lab_symbols)
    except B.SpecError as e:
        problem = str(e)
    return {"spec": spec.model_dump(), "summary": B.describe(spec), "notes": d.notes, "problem": problem,
            "cost_usd": float(usage.cost_usd)}


async def deleted_codes(s: Any) -> set[str]:
    return {B.code_of(k) for k, v in (await B.records(s)).items() if v.get("deleted")}
