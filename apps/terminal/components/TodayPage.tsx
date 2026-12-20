"use client";

import { useEffect, useMemo, useState } from "react";
import { StatusPill } from "@/components/Agents";
import { CoinLink } from "@/components/CoinLink";
import { api } from "@/lib/api";
import { num, pnlClass, price as fmtPrice, signed } from "@/lib/format";
import { reconcile } from "@/lib/reconcile";
import { useStore } from "@/lib/store";
import type { DecisionSummary, Position } from "@/lib/types";

/** Start of the trading day: the account resets its daily PnL at 00:00 UTC. */
const dayStart = () => { const d = new Date(); d.setUTCHours(0, 0, 0, 0); return d.getTime(); };
const hm = (iso: string) => new Date(iso).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
const coin = (s: string) => s.replace(/USDT$/, "");
const strat = (src: string) => (src.startsWith("agent:") ? src.slice(6) : src === "manual" ? "вручную" : src);
const net = (p: Position) => Number(p.net_pnl ?? Number(p.realized_pnl) - Number(p.fees));
const isLong = (s: string | null) => s === "buy" || s === "long";

/**
 * «Сегодня»: the phone screen. Capital and today's result, the open positions with how far each is between its
 * stop and target, today's closed trades, and the agents' latest decisions. Everything is tappable: a coin opens
 * its chart, a decision opens its full path.
 */
export function TodayPage() {
  const pf = useStore((s) => s.portfolio);
  const positions = useStore((s) => s.positions);
  const trades = useStore((s) => s.trades);
  const decisions = useStore((s) => s.decisions);
  const kill = useStore((s) => s.kill);
  const agents = useStore((s) => s.agents);
  const venues = useStore((s) => s.venues);
  const openTrace = useStore((s) => s.setOpenDecision);

  // Trade decisions are a small share of the 200 the store keeps: fetch them on their own, like «Главная».
  const [fetched, setFetched] = useState<DecisionSummary[]>([]);
  useEffect(() => {
    const load = () => Promise.all(["submitted", "executed", "closed", "rejected"].map((st) => api.decisions({ status: st, limit: 50 })))
      .then((ls) => setFetched(ls.flat())).catch(() => {});
    void load();
    const t = setInterval(load, 30_000);
    return () => clearInterval(t);
  }, []);

  const start = dayStart();
  const closedToday = trades.filter((p) => p.closed_at && new Date(p.closed_at).getTime() >= start)
    .sort((a, b) => b.closed_at!.localeCompare(a.closed_at!));
  const wins = closedToday.filter((p) => net(p) > 0).length;
  const realizedToday = closedToday.reduce((s, p) => s + net(p), 0);

  const latest = useMemo(() => {
    const by = new Map<string, DecisionSummary>();
    for (const d of fetched) by.set(d.id, d);
    for (const d of decisions) if (d.status !== "no_trade") by.set(d.id, d);
    return reconcile([...by.values()], positions, trades).sort((a, b) => b.ts.localeCompare(a.ts)).slice(0, 8);
  }, [fetched, decisions, positions, trades]);
  const lastHour = decisions.filter((d) => d.status === "no_trade" && Date.now() - new Date(d.ts).getTime() < 3600_000).length;

  const equity = pf ? Number(pf.equity) : null;
  const dayPnl = pf ? Number(pf.equity) - Number(pf.day_start_equity) : null;
  const dayPct = pf && Number(pf.day_start_equity) > 0 ? (dayPnl! / Number(pf.day_start_equity)) * 100 : null;
  const dd = pf ? ((Number(pf.equity_peak) - Number(pf.equity)) / Number(pf.equity_peak)) * 100 : null;
  const agentsOk = agents.filter((a) => a.enabled && !a.last?.error).length;
  const agentsOn = agents.filter((a) => a.enabled).length;
  const venuesOk = venues.filter((v) => v.connected).length;

  return (
    <div className="max-w-[560px] mx-auto px-4 py-4 space-y-3 max-md:px-2 max-md:py-2">
      {/* capital */}
      <section className="panel p-4">
        <div className="flex items-center gap-2 text-[12px] text-dim font-semibold">
          Капитал, USDT
          <span className="ml-auto pill pill-ok">{pf?.mode === "demo" ? "BYBIT DEMO" : (pf?.mode?.toUpperCase() ?? "—")}</span>
        </div>
        <div className="text-[34px] font-extrabold tracking-[-0.03em] tabular-nums leading-tight mt-1">{equity !== null ? num(equity) : "—"}</div>
        <div className={`text-[15px] font-bold tabular-nums ${pnlClass(dayPnl)}`}>
          {dayPnl !== null ? `${signed(dayPnl)} за день` : "—"}{dayPct !== null && <span className="ml-1.5">({signed(dayPct)}%)</span>}
        </div>
        <div className="grid grid-cols-3 gap-2 mt-3">
          <Mini label="Нереализ." value={pf ? signed(pf.unrealized_pnl) : "—"} cls={pnlClass(pf?.unrealized_pnl)} />
          <Mini label="Закрыто" value={closedToday.length ? `${closedToday.length} · ${wins}/${closedToday.length - wins}` : "0"}
            sub={closedToday.length ? <span className={pnlClass(realizedToday)}>{signed(realizedToday)}</span> : null} />
          <Mini label="Просадка" value={dd !== null ? `${dd.toFixed(2)}%` : "—"} cls={dd !== null && dd > 5 ? "text-warn" : ""} />
        </div>
        <div className="flex flex-wrap gap-1.5 mt-3 text-[11px]">
          {kill?.on ? <span className="pill pill-no" title={kill.reason}>■ торговля остановлена</span>
            : <span className="pill pill-ok">▶ торговля идёт</span>}
          <span className={`pill ${agentsOn && agentsOk === agentsOn ? "pill-ok" : "pill-wait"}`}>агенты {agentsOk}/{agentsOn || "—"}</span>
          <span className={`pill ${venues.length && venuesOk === venues.length ? "pill-ok" : "pill-wait"}`}>биржи {venuesOk}/{venues.length || "—"}</span>
        </div>
      </section>

      {/* open positions */}
      <section className="panel overflow-hidden">
        <Title text="Открытые позиции" count={positions.length} />
        {positions.length === 0 ? <Empty text="Открытых позиций нет" /> : positions.map((p) => <PositionRow key={p.id} p={p} />)}
      </section>

      {/* closed today */}
      {closedToday.length > 0 && (
        <section className="panel overflow-hidden">
          <Title text="Закрыто сегодня" count={closedToday.length} tail={<span className={`tabular-nums ${pnlClass(realizedToday)}`}>{signed(realizedToday)}</span>} />
          {closedToday.slice(0, 8).map((p) => (
            <div key={p.id} className="flex items-center gap-2 px-4 py-2 border-t border-line text-[12.5px] max-md:px-3">
              <span className={`w-1.5 h-1.5 rounded-full ${net(p) >= 0 ? "bg-up" : "bg-down"}`} />
              <CoinLink symbol={p.symbol} venue={p.venue}>{coin(p.symbol)}</CoinLink>
              <span className={`text-[11px] font-bold ${isLong(p.side) ? "text-up" : "text-down"}`}>{isLong(p.side) ? "L" : "S"}</span>
              <span className="text-dim text-[11.5px] truncate">{strat(p.source)} · {(p.close_reason ?? "").replace(/_/g, " ")}</span>
              <span className="ml-auto text-dim tabular-nums text-[11px]">{hm(p.closed_at!)}</span>
              <b className={`tabular-nums w-[72px] text-right ${pnlClass(net(p))}`}>{signed(net(p))}</b>
            </div>
          ))}
        </section>
      )}

      {/* latest decisions */}
      <section className="panel overflow-hidden">
        <Title text="Последние решения" tail={lastHour > 0 ? <span className="text-dim font-semibold text-[11px]">+{lastHour} проверок без сделки за час</span> : null} />
        {latest.length === 0 ? <Empty text="Решений со сделкой пока нет" /> : latest.map((d) => (
          <button key={d.id} onClick={() => openTrace(d.id)}
            className="w-full text-left px-4 py-2.5 border-t border-line hover:bg-hover max-md:px-3">
            <div className="flex items-center gap-2 text-[12.5px]">
              <b>{coin(d.symbol)}</b>
              {d.side && <span className={`text-[11px] font-bold ${isLong(d.side) ? "text-up" : "text-down"}`}>{isLong(d.side) ? "LONG" : "SHORT"}</span>}
              <span className="text-dim text-[11px] truncate">{d.strategy ?? ""}</span>
              <span className="ml-auto text-dim tabular-nums text-[11px]">{hm(d.ts)}</span>
              <StatusPill status={d.status} />
            </div>
            <div className="text-[11.5px] text-ink2 mt-1 line-clamp-2 leading-snug">{d.summary}</div>
            {d.r_multiple && <div className={`text-[11.5px] font-bold tabular-nums mt-0.5 ${pnlClass(d.r_multiple)}`}>{signed(d.r_multiple, 2)}R · {signed(d.realized_pnl)} USDT</div>}
          </button>
        ))}
      </section>
      <div className="text-center text-[10.5px] text-dim pb-2">день считается с 00:00 UTC · обновляется вживую</div>
    </div>
  );
}

function PositionRow({ p }: { p: Position }) {
  const long = isLong(p.side);
  const entry = Number(p.avg_entry), mark = Number(p.mark ?? p.avg_entry);
  const sl = p.stop_loss ? Number(p.stop_loss) : null, tp = p.take_profit ? Number(p.take_profit) : null;
  const pnl = Number(p.unrealized_pnl ?? 0);
  // where the price is on the way from the stop (0) to the target (1)
  const prog = sl !== null && tp !== null && tp !== sl ? Math.min(1, Math.max(0, (mark - sl) / (tp - sl))) : null;
  const atEntry = sl !== null && tp !== null && tp !== sl ? Math.min(1, Math.max(0, (entry - sl) / (tp - sl))) : null;
  const r = sl !== null && entry !== sl ? ((mark - entry) / Math.abs(entry - sl)) * (long ? 1 : -1) : null;
  return (
    <div className="px-4 py-3 border-t border-line max-md:px-3">
      <div className="flex items-center gap-2">
        <CoinLink symbol={p.symbol} venue={p.venue} className="text-[15px]">{coin(p.symbol)}</CoinLink>
        <span className={`pill ${long ? "pill-ok" : "pill-no"}`}>{long ? "LONG" : "SHORT"}</span>
        <span className="text-dim text-[11.5px] truncate">{strat(p.source)}</span>
        <div className="ml-auto text-right">
          <div className={`text-[15px] font-extrabold tabular-nums ${pnlClass(pnl)}`}>{signed(pnl)}</div>
          {r !== null && <div className={`text-[11px] font-bold tabular-nums ${pnlClass(r)}`}>{signed(r, 2)}R</div>}
        </div>
      </div>
      {prog !== null && atEntry !== null && (
        <div className="mt-2">
          <div className="relative h-1.5 rounded-full bg-soft">
            <div className="absolute inset-y-0 left-0 rounded-l-full bg-down/25" style={{ width: `${atEntry * 100}%` }} />
            <div className="absolute inset-y-0 right-0 rounded-r-full bg-up/25" style={{ width: `${(1 - atEntry) * 100}%` }} />
            <div className="absolute top-1/2 w-0.5 h-3 -translate-y-1/2 bg-text/60" style={{ left: `${atEntry * 100}%` }} title={`вход ${fmtPrice(entry)}`} />
            <div className="absolute top-1/2 w-3 h-3 -translate-y-1/2 -translate-x-1/2 rounded-full bg-accent border-2 border-panel" style={{ left: `${prog * 100}%` }} />
          </div>
          <div className="flex justify-between text-[10.5px] tabular-nums mt-1">
            <span className="text-down">стоп {fmtPrice(sl)}</span>
            <span className="text-dim">сейчас {fmtPrice(mark)}</span>
            <span className="text-up">тейк {fmtPrice(tp)}</span>
          </div>
        </div>
      )}
      {prog === null && (
        <div className="text-[11px] text-dim tabular-nums mt-1">вход {fmtPrice(entry)} · сейчас {fmtPrice(mark)} · объём {p.qty}</div>
      )}
    </div>
  );
}

function Mini({ label, value, cls = "", sub }: { label: string; value: string; cls?: string; sub?: React.ReactNode }) {
  return (
    <div className="rounded-[10px] bg-panel2 px-2.5 py-2 min-w-0">
      <div className="text-[10.5px] text-dim font-semibold truncate">{label}</div>
      <div className={`text-[13.5px] font-bold tabular-nums truncate ${cls}`}>{value}</div>
      {sub && <div className="text-[11px] font-bold tabular-nums">{sub}</div>}
    </div>
  );
}

function Title({ text, count, tail }: { text: string; count?: number; tail?: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2 px-4 py-3 text-[14px] font-bold max-md:px-3">
      {text}{count !== undefined && <span className="text-[11px] rounded-full px-1.5 bg-soft text-dim">{count}</span>}
      {tail && <span className="ml-auto">{tail}</span>}
    </div>
  );
}

const Empty = ({ text }: { text: string }) => <div className="px-4 pb-4 text-dim text-[12.5px]">{text}</div>;
