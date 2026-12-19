"""REST for the Agent Control Center: agents, settings, decisions with trace, proposals, strategies, news."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import desc, or_, select
from swarm_core.agents.engine import PIPELINE
from swarm_core.agents.llm import spend_key
from swarm_core.bus import streams as S
from swarm_core.db.models import (
    AgentMessageRow,
    AgentRow,
    AuditLogRow,
    DecisionRow,
    DecisionStepRow,
    OrderRow,
    PositionRow,
    StrategyRow,
    TradeProposalRow,
)
from swarm_core.lab import live_set

from services.gateway.deps import Session, _d, api, bus, cfg
from services.gateway.lab_api import result_of

router = APIRouter(prefix=api)
ORDER = {c: i for i, c in enumerate(("orchestrator", *PIPELINE, "exit"))}


# ---- agents & settings -------------------------------------------------------------


async def _llm_spend() -> tuple[Decimal, dict[str, Decimal]]:
    key = spend_key()
    total = await bus.r.get(key)
    per = await bus.r.hgetall(f"{key}:agents")
    return (Decimal(total.decode()) if total else Decimal(0),
            {k.decode(): Decimal(v.decode()) for k, v in per.items()})


@router.get("/agents")
async def agents() -> list[dict[str, Any]]:
    _, per = await _llm_spend()
    async with Session() as s:
        rows = (await s.scalars(select(AgentRow))).all()
        out = []
        for r in sorted(rows, key=lambda r: ORDER.get(r.code, 99)):
            last = await s.scalar(select(DecisionStepRow).where(DecisionStepRow.agent_code == r.code)
                                  .order_by(desc(DecisionStepRow.created_at)).limit(1))
            out.append({
                "code": r.code, "name": r.name, "role": r.role, "enabled": r.is_enabled,
                "llm_enabled": r.llm_enabled, "model": r.model_name or None,
                "llm_spend_today": _d(per.get(r.code, Decimal(0))),
                "last": None if last is None else {
                    "ts": last.created_at.isoformat(), "stance": last.stance, "confidence": float(last.confidence),
                    "rationale": last.rationale, "latency_ms": last.latency_ms, "error": last.error},
            })
    return out


class AgentPatch(BaseModel):
    enabled: bool | None = None
    llm_enabled: bool | None = None


@router.patch("/agents/{code}")
async def patch_agent(code: str, body: AgentPatch) -> dict[str, Any]:
    if code in ("risk_manager", "orchestrator") and body.enabled is False:
        raise HTTPException(400, f"{code} cannot be disabled")
    if code in ("risk_manager", "scalper") and body.llm_enabled:
        raise HTTPException(400, f"{code} runs on code only, no LLM")
    async with Session() as s:
        row = await s.get(AgentRow, code)
        if row is None:
            raise HTTPException(404, "unknown agent")
        before = {"enabled": row.is_enabled, "llm_enabled": row.llm_enabled}
        if body.enabled is not None:
            row.is_enabled = body.enabled
        if body.llm_enabled is not None:
            row.llm_enabled = body.llm_enabled
        row.updated_at = datetime.now(UTC)
        s.add(AuditLogRow(actor="user", action="agent_update", target=code, before=before,
                          after={"enabled": row.is_enabled, "llm_enabled": row.llm_enabled}))
        await s.commit()
    return {"code": code, "enabled": row.is_enabled, "llm_enabled": row.llm_enabled}


@router.get("/agents/settings")
async def agent_settings() -> dict[str, Any]:
    total, _ = await _llm_spend()
    enabled = await bus.r.get(S.AGENTS_ENABLED)
    approval = await bus.r.get(S.AGENTS_APPROVAL)
    return {
        "enabled": enabled == b"1" if enabled is not None else cfg.agents_enabled,
        "approval": approval.decode() if approval else cfg.agents_approval,
        "venue": cfg.agent_venue, "timeframe": cfg.agent_timeframe, "symbols": cfg.symbols,
        "consensus_threshold": cfg.consensus_threshold, "proposal_ttl_s": cfg.proposal_ttl_s,
        "llm": {"configured": bool(cfg.anthropic_api_key) and cfg.llm_daily_budget_usd > 0,
                "model": cfg.llm_model, "daily_budget_usd": _d(cfg.llm_daily_budget_usd),
                "spent_today_usd": _d(total)},
    }


class SettingsIn(BaseModel):
    enabled: bool | None = None
    approval: Literal["auto", "manual"] | None = None


@router.put("/agents/settings")
async def put_agent_settings(body: SettingsIn) -> dict[str, Any]:
    before = await agent_settings()
    if body.enabled is not None:
        await bus.r.set(S.AGENTS_ENABLED, "1" if body.enabled else "0")
    if body.approval is not None:
        await bus.r.set(S.AGENTS_APPROVAL, body.approval)
    async with Session() as s:
        s.add(AuditLogRow(actor="user", action="agents_settings", target="agents",
                          before={"enabled": before["enabled"], "approval": before["approval"]},
                          after=body.model_dump(exclude_none=True)))
        await s.commit()
    return await agent_settings()


# ---- decisions ---------------------------------------------------------------------


def _decision(r: DecisionRow) -> dict[str, Any]:
    return {"id": str(r.id), "ts": r.ts.isoformat(), "venue": r.venue, "symbol": r.symbol,
            "timeframe": r.timeframe, "status": r.status, "side": r.final_side,
            "confidence": float(r.final_confidence) if r.final_confidence is not None else None,
            "summary": r.summary, "strategy": r.strategy_code, "client_order_id": r.client_order_id,
            "closed_at": r.closed_at.isoformat() if r.closed_at else None,
            "realized_pnl": _d(r.realized_pnl), "r_multiple": _d(r.r_multiple)}


def _proposal(p: TradeProposalRow) -> dict[str, Any]:
    return {"id": str(p.id), "decision_id": str(p.decision_id), "venue": p.venue, "symbol": p.symbol,
            "side": p.side, "entry": _d(p.entry), "stop_loss": _d(p.stop_loss), "take_profit": _d(p.take_profit),
            "qty": _d(p.qty), "rr": _d(p.rr), "strategy": p.strategy_code, "status": p.status,
            "expires_at": p.expires_at.isoformat(), "client_order_id": p.client_order_id}


@router.get("/decisions")
async def decisions(symbol: str | None = None, status: str | None = None, trades_only: bool = False,
                    limit: int = Query(100, le=1000)) -> list[dict[str, Any]]:
    q = select(DecisionRow).order_by(desc(DecisionRow.ts)).limit(limit)
    if symbol:
        q = q.where(DecisionRow.symbol == symbol)
    if status:
        q = q.where(DecisionRow.status == status)
    if trades_only:
        q = q.where(DecisionRow.status != "no_trade")
    async with Session() as s:
        rows = (await s.scalars(q)).all()
        steps = (await s.scalars(select(DecisionStepRow).where(
            DecisionStepRow.decision_id.in_([r.id for r in rows])))).all() if rows else []
    by: dict[UUID, list[dict[str, Any]]] = {}
    for st in sorted(steps, key=lambda x: x.step_order):
        by.setdefault(st.decision_id, []).append(
            {"agent": st.agent_code, "stance": st.stance, "confidence": float(st.confidence)})
    return [_decision(r) | {"steps": by.get(r.id, [])} for r in rows]


@router.get("/decisions/{decision_id}")
async def decision(decision_id: UUID) -> dict[str, Any]:
    async with Session() as s:
        r = await s.get(DecisionRow, decision_id)
        if r is None:
            raise HTTPException(404, "unknown decision")
        steps = (await s.scalars(select(DecisionStepRow).where(DecisionStepRow.decision_id == decision_id)
                                 .order_by(DecisionStepRow.step_order))).all()
        msgs = (await s.scalars(select(AgentMessageRow).where(AgentMessageRow.decision_id == decision_id)
                                .order_by(AgentMessageRow.ts))).all()
        prop = await s.scalar(select(TradeProposalRow).where(TradeProposalRow.decision_id == decision_id))
        order = await s.scalar(select(OrderRow).where(OrderRow.client_order_id == r.client_order_id)) \
            if r.client_order_id else None
    return _decision(r) | {
        "trigger": r.trigger_payload,
        "steps": [{"agent": st.agent_code, "order": st.step_order, "stance": st.stance,
                   "confidence": float(st.confidence), "rationale": st.rationale, "output": st.output,
                   "latency_ms": st.latency_ms, "llm_model": st.llm_model, "llm_input_tokens": st.llm_input_tokens,
                   "llm_output_tokens": st.llm_output_tokens, "llm_cost_usd": _d(st.llm_cost_usd),
                   "error": st.error} for st in steps],
        "messages": [{"ts": m.ts.isoformat(), "from": m.from_agent, "to": m.to_agent, "kind": m.kind,
                      "content": m.content} for m in msgs],
        "proposal": _proposal(prop) if prop else None,
        "order": None if order is None else {"status": order.status, "avg_price": _d(order.avg_price),
                                             "filled_qty": _d(order.filled_qty), "reason": order.reject_reason},
    }


@router.get("/agents/markers")
async def markers(venue: str, symbol: str, limit: int = Query(200, le=1000)) -> list[dict[str, Any]]:
    """Entry and exit points of agent trades for the chart."""
    async with Session() as s:
        rows = (await s.execute(
            select(DecisionRow, OrderRow).join(OrderRow, OrderRow.client_order_id == DecisionRow.client_order_id)
            .where(DecisionRow.venue == venue, DecisionRow.symbol == symbol, OrderRow.avg_price.is_not(None))
            .order_by(desc(DecisionRow.ts)).limit(limit))).all()
        out: list[dict[str, Any]] = []
        for d, o in rows:
            out.append({"ts": o.created_at.isoformat(), "kind": "entry", "side": d.final_side,
                        "price": _d(o.avg_price), "strategy": d.strategy_code, "decision_id": str(d.id)})
            if d.closed_at:
                pos = await s.scalar(select(PositionRow).where(
                    PositionRow.venue == venue, PositionRow.symbol == symbol, PositionRow.closed_at == d.closed_at))
                out.append({"ts": d.closed_at.isoformat(), "kind": "exit", "side": d.final_side,
                            "price": _d(pos.exit_price) if pos else None, "r_multiple": _d(d.r_multiple),
                            "reason": pos.close_reason if pos else None, "decision_id": str(d.id)})
    return sorted(out, key=lambda m: m["ts"])


# ---- proposals (Semi-Auto) ---------------------------------------------------------


@router.get("/proposals")
async def proposals(status: str | None = "awaiting_user", limit: int = Query(50, le=500)) -> list[dict[str, Any]]:
    q = select(TradeProposalRow).order_by(desc(TradeProposalRow.created_at)).limit(limit)
    if status:
        q = q.where(TradeProposalRow.status == status)
    async with Session() as s:
        return [_proposal(p) for p in (await s.scalars(q)).all()]


class RejectIn(BaseModel):
    reason: str = "rejected by user"


async def _proposal_cmd(proposal_id: UUID, kind: str, extra: dict[str, Any]) -> dict[str, Any]:
    async with Session() as s:
        p = await s.get(TradeProposalRow, proposal_id)
    if p is None:
        raise HTTPException(404, "unknown proposal")
    if p.status != "awaiting_user":
        raise HTTPException(409, f"proposal is {p.status}")
    if kind == "confirm" and p.expires_at < datetime.now(UTC):
        raise HTTPException(409, "proposal expired")
    await bus.publish(S.AGENT_COMMANDS, {"proposal_id": str(proposal_id), "actor": "user", **extra}, kind=kind)
    return {"id": str(proposal_id), "status": f"{kind}_requested"}


@router.post("/proposals/{proposal_id}/confirm")
async def confirm(proposal_id: UUID) -> dict[str, Any]:
    return await _proposal_cmd(proposal_id, "confirm", {})


@router.post("/proposals/{proposal_id}/reject")
async def reject(proposal_id: UUID, body: RejectIn) -> dict[str, Any]:
    return await _proposal_cmd(proposal_id, "reject", {"reason": body.reason})


# ---- strategies & news --------------------------------------------------------------


@router.get("/strategies")
async def strategies() -> list[dict[str, Any]]:
    async with Session() as s:
        rows = (await s.scalars(select(StrategyRow).order_by(StrategyRow.code))).all()
        done = (await s.scalars(select(DecisionRow).where(DecisionRow.r_multiple.is_not(None)))).all()
        live = await live_set.entries(s, cfg)
    out = []
    for r in rows:
        lab = live.get(r.code.removeprefix("lab:")) if r.code.startswith("lab:") else None
        if r.code.startswith("lab:") and lab is None:
            continue  # taken out of trading: its trades stay in the analysis
        report = result_of(lab["code"], lab["timeframe"]) if lab else None
        rs = [d for d in done if d.strategy_code == r.code]
        n = len(rs)
        out.append({"code": r.code, "name": r.name, "enabled": r.is_enabled, "disabled_reason": r.disabled_reason,
                    "source": "lab" if lab else "agents", "symbols": lab["symbols"] if lab else None,
                    "timeframe": lab["timeframe"] if lab else None, "added_by": lab["added_by"] if lab else None,
                    "verdict": report["verdict"] if report else None,
                    "trades": n, "winrate": sum(1 for d in rs if d.r_multiple > 0) / n if n else None,
                    "avg_r": float(sum(d.r_multiple for d in rs) / n) if n else None,
                    "net_pnl": _d(sum((d.realized_pnl or Decimal(0) for d in rs), Decimal(0)))})
    return out


class StrategyPatch(BaseModel):
    enabled: bool


@router.patch("/strategies/{code}")
async def patch_strategy(code: str, body: StrategyPatch) -> dict[str, Any]:
    async with Session() as s:
        row = await s.get(StrategyRow, code)
        if row is None:
            raise HTTPException(404, "unknown strategy")
        before = {"enabled": row.is_enabled}
        row.is_enabled = body.enabled
        row.disabled_reason = None if body.enabled else "отключена вручную"
        s.add(AuditLogRow(actor="user", action="strategy_update", target=code, before=before,
                          after={"enabled": body.enabled}))
        await s.commit()
    return {"code": code, "enabled": body.enabled}


@router.get("/news")
async def news() -> dict[str, Any]:
    return await bus.get_json(S.NEWS_LATEST) or {"ts": None, "failed": [], "items": []}


@router.get("/agents/activity")
async def activity(limit: int = Query(200, le=500)) -> list[dict[str, Any]]:
    """What the bots did, newest first: one line per 5m bar (coins checked, setups and why they were skipped) and
    the hourly lab strategy report. Kept in Redis by the agents service."""
    raw = await bus.r.lrange("agents:activity", 0, limit - 1)
    out = []
    for x in raw:
        try:
            out.append(json.loads(x))
        except ValueError:
            continue
    return out


@router.get("/agents/limits")
async def limits(hours: int = Query(48, le=24 * 14)) -> list[dict[str, Any]]:
    """Limit orders of the agents: resting ones first, then the recent ones with how they ended, with the strategy
    that placed them and until when a resting one stays in the book."""
    since = datetime.now(UTC) - timedelta(hours=hours)
    async with Session() as s:
        rows = (await s.execute(
            select(OrderRow, DecisionRow.strategy_code)
            .outerjoin(DecisionRow, DecisionRow.client_order_id == OrderRow.client_order_id)
            .where(OrderRow.type == "limit",
                   or_(OrderRow.created_at >= since, OrderRow.status.in_(["new", "partially_filled"])))
            .order_by(desc(OrderRow.created_at)).limit(300))).all()
    out = []
    for o, strategy in rows:
        meta = await bus.get_json(f"agents:limit:{o.client_order_id}") or {}
        out.append({"client_order_id": o.client_order_id, "venue": o.venue, "symbol": o.symbol, "side": o.side,
                    "price": _d(o.price), "qty": _d(o.qty), "filled_qty": _d(o.filled_qty),
                    "avg_price": _d(o.avg_price), "stop_loss": _d(o.stop_loss), "take_profit": _d(o.take_profit),
                    "status": o.status, "reason": o.reject_reason, "strategy": strategy or o.source,
                    "valid_until": meta.get("valid_until"), "created_at": o.created_at.isoformat(),
                    "updated_at": o.updated_at.isoformat() if o.updated_at else None})
    out.sort(key=lambda r: r["status"] not in ("new", "partially_filled"))
    return out
