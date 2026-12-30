"use client";

import { useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import type { BybitDemoPosition, HyroStatus, Portfolio, Position } from "@/lib/types";
import { followerPosition, noLink, useAccount, useAccountPoll, useShown } from "@/lib/account";
import { useStore } from "@/lib/store";
import { HlDetails, hlState } from "./Hyperliquid";
import { leaving } from "@/lib/motion";

const PROGRAM: Record<string, string> = { two_step: "Two-Step", one_step: "One-Step", core: "Core", instant: "Instant" };
const GUARD: Record<string, string> = { ok: "торгует", block: "новые сделки на паузе", flatten: "всё закрыто" };

/** How much of a drawdown allowance is used: 0 at the reference equity, 1 at the floor. */
function Gauge({ label, equity, floor, span }: { label: string; equity: number; floor: number; span: number }) {
  const used = span > 0 ? Math.min(1, Math.max(0, 1 - (equity - floor) / span)) : 0;
  const tone = used > 0.7 ? "bg-down" : used > 0.4 ? "bg-warn" : "bg-up";
  return (
    <div>
      <div className="flex justify-between text-dim"><span>{label}</span>
        <span className="tabular-nums">до лимита {num(equity - floor)} USDT</span></div>
      <div className="h-1.5 rounded bg-line overflow-hidden"><div className={`bar h-full ${tone}`} style={{ width: `${used * 100}%` }} /></div>
    </div>
  );
}

const PHASE: Record<string, string> = { "1": "Этап 1", "2": "Этап 2", funded: "Funded" };

/** Challenge progress: profit vs the phase target (after the 40% one-day rule), trading days, target guard. */
export function ChallengeProgress({ st, compact = false }: { st: HyroStatus; compact?: boolean }) {
  const p = st.progress;
  if (!p) return null;
  const done = p.done !== null ? Number(p.done) : null;
  const target = Number(p.target_amount), counted = Number(p.counted_profit);
  const daysOk = p.days_traded >= p.min_days;
  return (
    <div className={compact ? "space-y-1.5 text-[11px]" : "space-y-2 text-[12.5px]"}>
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">{PHASE[p.phase] ?? p.phase}{target > 0 ? ` · цель ${(Number(p.target_pct) * 100).toFixed(0)}%` : ""}</span>
        {p.passed ? <span className="pill pill-ok">этап пройден</span>
          : done !== null && <span className="tabular-nums text-ink2 font-semibold">{(done * 100).toFixed(0)}%</span>}
      </div>
      {target > 0 && <>
        <div className="h-2 rounded-full bg-soft overflow-hidden">
          <div className={`bar h-full rounded-full ${p.passed ? "bg-up" : "bg-accent"}`} style={{ width: `${Math.max(2, (done ?? 0) * 100)}%` }} />
        </div>
        <div className="flex justify-between text-dim tabular-nums">
          <span>прибыль {signed(counted)} из {num(target, 0)} USDT</span>
          <span className={daysOk ? "text-up" : ""}>дней {p.days_traded} / {p.min_days}</span>
        </div>
      </>}
      {target <= 0 && <div className="text-dim tabular-nums">прибыль {signed(p.profit)} USDT · дней {p.days_traded}{p.min_days ? ` / ${p.min_days}` : ""}</div>}
      {p.consistency_hit && <div className="text-warn">Лучший день {signed(p.best_day)} больше 40% цели ({num(p.consistency_cap ?? 0, 0)}): в зачёт идёт только {num(p.consistency_cap ?? 0, 0)}.</div>}
      {p.risk_reason && <div className="text-accent">Защита цели: {p.risk_reason}.</div>}
    </div>
  );
}

/** Positions of the prop or Hyperliquid: the swarm's own ones and, dimmed, the ones opened by hand.
 *  `actions`: buttons for a row (stop / take, close, breakeven), given the row as a chart position. */
export function FollowerPositionsTable({ account, rows, lost, actions }: {
  account: "hyro" | "hl"; rows: BybitDemoPosition[]; lost: string | null; actions: (p: Position) => ReactNode;
}) {
  return (
    <table className="grid-table">
      <thead><tr>
        <th className="text-left">Монета</th><th>Сторона</th><th>Объём</th><th>Вход</th><th>Mark</th><th>SL</th><th>TP</th><th className="text-right">PnL</th><th />
      </tr></thead>
      <tbody>
        {rows.map((p) => (
          <tr key={p.symbol} className={p.managed ? "" : "text-dim"} title={p.managed ? "открыта роем" : "открыта не роем: рой её не трогает"}>
            <td>{p.symbol}</td>
            <td className={p.side === "Buy" ? "text-up" : "text-down"}>{p.side === "Buy" ? "LONG" : "SHORT"}</td>
            <td className="text-center">{p.size}</td><td className="text-center">{p.avg_price ? num(p.avg_price) : "—"}</td>
            <td className="text-center">{p.mark ? num(p.mark) : "—"}</td>
            <td className="text-center">{p.stop_loss && p.stop_loss !== "0" ? p.stop_loss : "—"}</td>
            <td className="text-center" title={p.take_held ? "тейк слишком мал для ордера на бирже: сделку закроет рой, стоп стоит на бирже" : undefined}>
              {p.take_profit && p.take_profit !== "0" ? p.take_profit : "—"}
              {p.take_held && <span className="text-dim text-[10px] ml-1">рой</span>}</td>
            <td className={`text-right ${pnlClass(p.unrealized_pnl)}`}>{p.unrealized_pnl ? signed(p.unrealized_pnl) : "—"}</td>
            {/* Hyperliquid: only trades the swarm opened can be changed from here */}
            <td className="pl-3">{(account === "hyro" || p.managed) && actions(followerPosition(account, { positions: rows }, p.symbol)!)}
              {p.manual && <span className="text-accent text-[10px] ml-1" title="живёт отдельно от демо: свой стоп и тейк">вручную</span>}</td>
          </tr>
        ))}
        {!rows.length && <tr><td colSpan={9} className={`py-2 ${lost ? "text-warn" : "text-dim"}`}>
          {lost ? `Позиции не видны: ${lost}. Это не значит, что они закрыты, стопы остаются на бирже.` : "На этом счёте нет открытых позиций"}</td></tr>}
      </tbody>
    </table>
  );
}

/** Limits, floors, the trading switch and recent actions of the prop account. */
function HyroDetails({ st }: { st: HyroStatus }) {
  const setHyro = useAccount((s) => s.setHyro);
  const [busy, setBusy] = useState(false);
  const eq = Number(st.equity ?? 0), init = Number(st.rules?.initial ?? 0);
  const trading = !st.paused && !st.halt && st.guard === "ok" && !st.kill_switch;
  async function toggle() {
    setBusy(true);
    try { setHyro(await api.hyroPause(!st.paused)); } finally { setBusy(false); }
  }
  return (
    <div className="space-y-2 text-[11px]">
      <div className="flex items-center justify-between gap-2">
        <span className={trading ? "text-up font-semibold" : "text-warn font-semibold"}>
          {noLink("hyro", st) ?? (st.paused ? "Новые сделки выключены вами" : st.halt ? "остановлен" : GUARD[st.guard ?? ""] ?? "—")}</span>
        <button disabled={busy} onClick={toggle}
          className={`h-7 px-3 rounded-[8px] border font-semibold text-[11.5px] ${st.paused ? "border-up text-up" : "border-edge text-ink2"}`}>
          {st.paused ? "Включить торговлю" : "Пауза"}</button>
      </div>
      {st.progress && <div className="rounded-[9px] bg-soft p-2"><ChallengeProgress st={st} compact /></div>}
      {st.dry_run && <div className="text-warn">Режим проверки: ордера не отправляются, видно только что было бы сделано.</div>}
      {st.halt && <div className="text-warn">{st.halt.reason}. {st.halt.until ? `Новые сделки с ${new Date(st.halt.until).toLocaleString("ru-RU")}` : "Новые сделки остановлены до ручного запуска."}</div>}
      {!st.halt && st.guard_reason && <div className="text-warn">{st.guard_reason}</div>}
      {st.kill_switch && <div className="text-warn">«Стоп всё» включён: новые сделки не открываются.</div>}
      {st.error && <div className="text-warn break-words">{st.error}</div>}
      {st.floors && st.rules && st.day && (
        <div className="space-y-1.5">
          <Gauge label={`Дневная просадка ${(Number(st.rules.daily_pct) * 100).toFixed(0)}% (${st.rules.daily_mode === "swing" ? "от начала дня" : "от максимума дня"})`}
            equity={eq} floor={Number(st.floors.daily)} span={Number(st.rules.daily_pct) * init} />
          <Gauge label={`Общая просадка ${(Number(st.rules.max_pct) * 100).toFixed(0)}%`}
            equity={eq} floor={Number(st.floors.max)} span={Number(st.rules.max_pct) * init} />
          <div className="flex justify-between text-dim tabular-nums">
            <span>Риск открытых стопов: {num(st.open_risk ?? 0)}</span>
            <span>Объём: {num(st.gross_notional ?? 0, 0)} / {num(st.rules.max_notional, 0)}</span>
          </div>
          <div className="text-dim">Сброс дня: {new Date(st.day.reset_at).toLocaleString("ru-RU")} · {st.challenge?.risk_pct ? `свой риск ${st.challenge.risk_pct.replace(".", ",")}% на сделку` : `масштаб как у основного ×${st.ratio ?? "—"}`} · не больше {(Number(st.rules.risk_cap) * 100).toFixed(1)}%</div>
        </div>
      )}
      <div className="text-dim text-[9px] uppercase">Последние действия</div>
      <div className="max-h-32 overflow-auto space-y-0.5">
        {(st.actions ?? []).map((a, i) => (
          <div key={i} className={`flex gap-2 ${a.ok ? "" : "text-down"}`} title={a.detail}>
            <span className="text-dim">{new Date(a.ts).toLocaleTimeString("en-GB")}</span>
            <span>{a.kind === "skip" ? "пропуск" : a.kind}</span><span>{a.symbol}</span><span>{a.side}</span><span>{a.qty}</span>
            {(a.kind === "skip" || !a.ok) && <span className="truncate">{a.detail}</span>}
          </div>
        ))}
        {!(st.actions ?? []).length && <div className="text-dim">Пока ничего</div>}
      </div>
    </div>
  );
}

function Row({ active, title, sub, value, disabled, onClick }:
  { active: boolean; title: string; sub: string; value: string; disabled?: boolean; onClick: () => void }) {
  return (
    <button disabled={disabled} onClick={onClick}
      className={`w-full flex items-center gap-2.5 px-2.5 py-2 rounded-[9px] text-left ${active ? "bg-tint" : "hover:bg-soft"} ${disabled ? "opacity-50" : ""}`}>
      <span className={`w-3.5 h-3.5 rounded-full border-2 shrink-0 ${active ? "border-accent bg-accent" : "border-edge"}`} />
      <span className="flex flex-col leading-tight min-w-0">
        <span className="font-semibold text-[12.5px]">{title}</span>
        <span className="text-[10.5px] text-dim truncate">{sub}</span>
      </span>
      <span className="ml-auto tabular-nums font-semibold text-[12.5px]">{value}</span>
    </button>
  );
}

/** Header switch between the swarm's main Bybit demo account, the HyroTrader prop and Hyperliquid. */
export function AccountSwitch({ pf, short = false }: { pf: Portfolio | null; short?: boolean }) {
  useAccountPoll();
  const { hyro, hl, setView } = useAccount();
  const shown = useShown();
  const kill = useStore((s) => s.kill);
  const [open, setOpen] = useState(false);
  const isHyro = shown === "hyro", isHl = shown === "hl";
  const [hlText, hlOk] = hl ? hlState(hl) : ["", false];
  const mainLabel = pf?.mode === "demo" ? "Bybit демо" : (pf?.mode?.toUpperCase() ?? "Paper");
  const label = isHyro ? (short ? "HYRO" : "HyroTrader") : isHl ? (short ? "HL" : "Hyperliquid") : (short ? (pf?.mode === "demo" ? "DEMO" : "PAPER") : mainLabel.toUpperCase());
  const hyroOk = isHyro && !hyro?.paused && !hyro?.halt && hyro?.guard === "ok" && !kill?.on;
  const tone = isHyro || isHl ? ((isHyro ? hyroOk : hlOk) ? "bg-accent/10 text-accent" : "bg-warn/10 text-warn") : "bg-up/10 text-up";
  return (
    <div className="relative">
      <button onClick={() => setOpen((o) => !o)} title="Переключить счёт"
        className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg font-bold text-[11px] whitespace-nowrap ${tone}`}>
        <span className="w-1.5 h-1.5 rounded-full bg-current" />{label}{(isHyro && hyro?.dry_run) || (isHl && !hl?.live) ? " · ТЕСТ" : ""}
        <svg width="9" height="9" viewBox="0 0 10 10" className="opacity-70"><path d="M1 3l4 4 4-4" stroke="currentColor" strokeWidth="1.6" fill="none" /></svg>
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-30" onClick={() => setOpen(false)} />
          <div ref={leaving} className="pop absolute left-0 top-9 z-40 panel p-2 w-[400px] max-md:fixed max-md:left-3 max-md:right-3 max-md:top-[calc(env(safe-area-inset-top)+52px)] max-md:w-auto max-md:max-h-[80dvh] max-md:overflow-auto shadow-xl space-y-1">
            <div className="px-2 pt-1 pb-1.5 text-[10.5px] text-dim font-semibold uppercase tracking-wider">Счёт</div>
            <Row active={shown === "main"} title={mainLabel} sub="основной счёт роя: все сделки агентов и стратегий"
              value={pf ? num(pf.equity) : "—"} onClick={() => { setView("main"); setOpen(false); }} />
            <Row active={isHyro} disabled={!hyro?.enabled}
              title={`HyroTrader ${hyro?.program ? PROGRAM[hyro.program] ?? hyro.program : ""} ${hyro?.rules ? num(hyro.rules.initial, 0) : ""}`.trim()}
              sub={hyro?.enabled ? noLink("hyro", hyro) ?? "проп-челлендж: повторяет сделки роя с лимитами просадки" : "не подключён: нужны ключи субсчёта (scripts/hyro-keys.sh)"}
              value={hyro?.enabled && hyro.equity ? num(hyro.equity) : "—"} onClick={() => setView("hyro")} />
            <Row active={isHl} disabled={!hl?.enabled} title={`Hyperliquid${hl?.testnet ? " · тестовая сеть" : ""}`}
              sub={hl?.enabled ? hlText : "не подключён"} value={hl?.enabled && hl.address && hl.equity ? num(hl.equity) : "—"}
              onClick={() => setView("hl")} />
            {isHyro && hyro && <div className="border-t border-line mt-1 pt-2 px-1"><HyroDetails st={hyro} /></div>}
            {isHl && hl && <div className="border-t border-line mt-1 pt-2 px-1"><HlDetails st={hl} /></div>}
          </div>
        </>
      )}
    </div>
  );
}
