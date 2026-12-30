"use client";

import { useEffect, useMemo, useState } from "react";
import { StatusPill } from "@/components/Agents";
import { PageHero } from "@/components/Brand";
import { CoinLink } from "@/components/CoinLink";
import { ChallengeProgress } from "@/components/Hyro";
import { ActionLog, hlState } from "@/components/Hyperliquid";
import { DecisionPath, PERIODS, STATUS_FILTER, Select, ago, sideCls, sideLabel } from "@/components/HomePage";
import { hlFigures, hyroFigures, noLink, useAccount } from "@/lib/account";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import type { BybitDemoPosition, FollowerTrade, HlStatus } from "@/lib/types";

/** One row of a copying account's trade list: a journaled trade, or a position opened before the journal existed. */
interface Row {
  key: string; symbol: string; side: "buy" | "sell"; qty: string; open: boolean; ts: string;
  pnl: number | null; strategy: string | null; decision_id: string | null;
}

/** `positions` null: the exchange does not answer, so the journal says what was open last. */
function rowsOf(positions: BybitDemoPosition[] | null, open: FollowerTrade[], closed: FollowerTrade[]): Row[] {
  const bySym = new Map(open.map((t) => [t.symbol, t]));
  const live: Row[] = !positions ? open.map((t) => ({ key: `open:${t.symbol}`, symbol: t.symbol, side: t.side, qty: t.qty, open: true,
    ts: t.opened_at, pnl: null, strategy: t.strategy, decision_id: t.decision_id })) : positions.map((p) => {
    const t = bySym.get(p.symbol);
    return { key: `open:${p.symbol}`, symbol: p.symbol, side: p.side === "Buy" ? "buy" : "sell", qty: p.size, open: true,
      ts: t?.opened_at ?? "", pnl: p.unrealized_pnl != null ? Number(p.unrealized_pnl) : null,
      strategy: t?.strategy ?? null, decision_id: t?.decision_id ?? null };
  });
  const done: Row[] = closed.map((t, i) => ({ key: `closed:${i}:${t.symbol}:${t.closed_at}`, symbol: t.symbol, side: t.side,
    qty: t.qty, open: false, ts: t.closed_at ?? t.opened_at, pnl: t.pnl != null ? Number(t.pnl) : null,
    strategy: t.strategy, decision_id: t.decision_id }));
  return [...live, ...done];
}

/** «Главная» for the HyroTrader prop: its own equity, challenge progress and trades. */
export function PropHome() {
  const h = useAccount((s) => s.hyro);
  if (!h) return null;
  const f = hyroFigures(h);
  const done = h.progress?.done != null ? Number(h.progress.done) : null;
  const lost = noLink("hyro", h);
  const state = lost ? lost : h.halt ? "стоп до сброса дня" : h.paused ? "пауза" : h.dry_run ? "проверка без ордеров" : "торгует";
  return (
    <FollowerHome load={api.hyroTrades} positions={lost ? null : h.positions ?? []} figures={f} unit="USDT" crumb="ПРОП HYROTRADER"
      tail=" · сделки на проп-счёте" title="Сделки на пропе" status={`HyroTrader · ${state}`} ok={h.ok && !h.halt}
      third={["Цель этапа", done == null ? "—" : `${Math.round(done * 100)}%`, h.progress ? `дней ${h.progress.days_traded} / ${h.progress.min_days}` : ""]}
      empty="сделок на пропе пока нет: здесь появятся сделки, которые рой повторил на проп-счёте"
      noDecision="Эта сделка открыта до того, как проп начал вести журнал: путь решения для неё недоступен."
      foot="Лимитные ордера роя ставятся только на основном счёте: на проп сделка повторяется после их исполнения.">
      {h.progress && <section className="panel px-4 py-3.5 max-md:px-3"><ChallengeProgress st={h} /></section>}
    </FollowerHome>
  );
}

/** «Главная» for the real-money Hyperliquid account: its own equity, limits, trades and latest actions. */
export function HlHome() {
  const h: HlStatus | null = useAccount((s) => s.hl);
  if (!h) return null;
  const f = hlFigures(h);
  const [state, good] = hlState(h);
  return (
    <FollowerHome load={api.hyperliquidTrades} positions={noLink("hl", h) ? null : h.positions ?? []} figures={f} unit="USDC" crumb="HYPERLIQUID"
      tail=" · сделки на Hyperliquid" title="Сделки на Hyperliquid" status={`Hyperliquid · ${state}`} ok={good}
      third={["Итог", <span key="t" className={pnlClass(f.total)}>{signed(f.total)}</span>, f.totalPct == null ? "" : `${signed(f.totalPct)}%`]}
      empty={h.live ? "сделок на Hyperliquid пока нет: рой повторит здесь следующую новую сделку"
        : "сделок на Hyperliquid пока нет: реальные ордера выключены (Настройки профиля → Hyperliquid)"}
      noDecision="Для этой сделки путь решения недоступен."
      foot="Рой повторяет только новые сделки основного счёта, со своим риском. Если закрыть сделку на демо вручную, здесь она останется.">
      <section className="panel px-4 py-3.5 max-md:px-3 text-[12.5px] space-y-2">
        <div className="flex justify-between gap-3"><span className="font-bold text-[14px]">Последние действия</span>
          <span className="text-dim tabular-nums text-right">риск {h.risk_pct}% на сделку · до {h.max_positions ?? "—"} позиций · стоп торговли на {num(h.floor ?? 0)} USDC</span></div>
        {h.halt && <div className="text-warn">{h.halt.reason}</div>}
        {h.error && <div className="text-warn break-words">{h.error}</div>}
        <ActionLog actions={h.actions ?? []} />
      </section>
    </FollowerHome>
  );
}

type Journal = { open: FollowerTrade[]; closed: FollowerTrade[] };
type Stat = [string, React.ReactNode, string];

/** The page both copying accounts share: figures, their own trade list, and the decision each trade follows. */
function FollowerHome({ load: fetchTrades, positions, figures: f, unit, crumb, tail, title, status: state, ok, third, empty, noDecision, foot, children }: {
  load: (limit: number) => Promise<Journal>; positions: BybitDemoPosition[] | null; figures: ReturnType<typeof hyroFigures>;
  unit: string; crumb: string; tail: string; title: string; status: string; ok: boolean; third: Stat;
  empty: string; noDecision: string; foot: string; children?: React.ReactNode;
}) {
  const [journal, setJournal] = useState<Journal>({ open: [], closed: [] });
  const [sel, setSel] = useState<string | null>(null);
  const [status, setStatus] = useState("trades");
  const [days, setDays] = useState(1);
  useEffect(() => {
    const load = () => fetchTrades(300).then(setJournal).catch(() => {});
    load();
    const t = setInterval(load, 15_000);
    return () => clearInterval(t);
  }, [fetchTrades]);
  const all = useMemo(() => rowsOf(positions, journal.open, journal.closed), [positions, journal]);
  const since = Date.now() - days * 86400_000;
  const rows = all.filter((r) => {
    if (status === "open" && !r.open) return false;
    if (status === "closed" && r.open) return false;
    return r.open || new Date(r.ts).getTime() >= since;
  });
  const current = rows.find((r) => r.key === sel) ?? rows[0] ?? null;

  return (
    <div className="flex flex-col min-h-full">
      <PageHero index="I.01" crumb={`ГЛАВНАЯ / ${crumb} / LIVE`} title="Главная" tail={tail} />
      <Stats f={f} unit={unit} third={third} open={positions?.length ?? null} closed={journal.closed} />
      <div className="flex-1 grid grid-cols-[minmax(0,1fr)_minmax(440px,0.55fr)] gap-5 px-6 pb-5 items-start max-xl:grid-cols-1 max-md:px-2 max-md:gap-3">
        <div className="flex flex-col gap-5 min-w-0 max-md:gap-3">
          {children}
          <section className="panel overflow-hidden min-w-0">
            <div className="flex items-center gap-x-5 gap-y-2 flex-wrap px-4 py-3 max-md:px-2">
              <span className="flex items-center gap-2 text-[14px] font-bold"><span className="w-1.5 h-1.5 rounded-full bg-up live-dot" />{title}</span>
              <div className="ml-auto flex items-center gap-4 text-[11.5px] text-dim font-semibold max-md:ml-0 max-md:flex-wrap max-md:gap-2">
                <Select label="Период" value={String(days)} onChange={(v) => setDays(Number(v))}
                  items={PERIODS.map(([v, l]) => [String(v), l])} />
                <Select label="Статус" value={status} onChange={setStatus} items={STATUS_FILTER} />
              </div>
            </div>
            {rows.length === 0 ? (
              <div className="py-10 text-center text-dim">
                {all.length === 0 ? empty : "по фильтру ничего не найдено"}
              </div>
            ) : (
              <table className="grid-table text-[12.5px]">
                <thead><tr><th>Статус</th><th>Инструмент</th><th>Стратегия</th><th>Объём</th><th>PnL</th><th className="!text-right">Время</th></tr></thead>
                <tbody>
                  {rows.slice(0, 120).map((r) => (
                    <tr key={r.key} onClick={() => setSel(r.key)} className={`cursor-pointer ${r.key === current?.key ? "[&>td]:!bg-tint2" : ""}`}>
                      <td><StatusPill status={r.open ? "executed" : "closed"} /></td>
                      <td className="!py-2">
                        <span className="inline-flex items-center justify-center w-5 h-5 rounded-full bg-tint text-[10px] font-extrabold text-accent mr-2 align-[-5px]">{r.symbol[0]}</span>
                        <CoinLink symbol={r.symbol} venue="bybit" /><span className={`ml-2 text-[11px] font-bold ${sideCls(r.side)}`}>{sideLabel(r.side)}</span>
                      </td>
                      <td>{r.strategy ? <span className="chip">{r.strategy}</span> : <span className="text-dim">—</span>}</td>
                      <td className="tabular-nums">{r.qty}</td>
                      <td className={`tabular-nums ${pnlClass(r.pnl)}`}>{r.pnl == null ? <span className="text-dim">—</span> : signed(r.pnl)}{r.open && r.pnl != null && <span className="text-dim text-[10.5px] ml-1">откр.</span>}</td>
                      <td className="text-right text-dim">{r.ts ? ago(r.ts) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <div className="px-4 py-2.5 text-[11.5px] text-dim">{foot}</div>
          </section>
        </div>
        <aside className="panel px-4 py-4 min-w-0 max-md:px-2">
          {current?.decision_id ? <DecisionPath id={current.decision_id} />
            : <div className="text-dim">{current ? noDecision : "Путь решения: выбери сделку"}</div>}
        </aside>
      </div>
      <div className="h-9 border-t border-line bg-panel flex items-center gap-8 px-6 text-[11.5px] font-semibold text-dim shrink-0 max-md:flex-wrap max-md:h-auto max-md:py-2 max-md:gap-x-4 max-md:gap-y-1 max-md:px-2">
        <span className="flex items-center gap-1.5"><span className={`w-1.5 h-1.5 rounded-full ${ok ? "bg-up" : "bg-down"}`} />{state}</span>
        <span>PnL за день <span className={pnlClass(f.dayPnl)}>{signed(f.dayPnl)}</span></span>
        <span>Позиции {positions?.length ?? "—"}</span>
        <span className="ml-auto max-md:ml-0">© SWARM</span>
      </div>
    </div>
  );
}

function Stats({ f, unit, third, open, closed }: {
  f: ReturnType<typeof hyroFigures>; unit: string; third: Stat; open: number | null; closed: FollowerTrade[];
}) {
  const month = closed.filter((t) => t.pnl != null && Date.now() - new Date(t.closed_at ?? t.opened_at).getTime() < 30 * 86400_000);
  const wins = month.filter((t) => Number(t.pnl) > 0).length;
  const day = closed.filter((t) => Date.now() - new Date(t.closed_at ?? t.opened_at).getTime() < 86400_000).length;
  const items: Stat[] = [
    [`Equity, ${unit}`, num(f.equity), `старт ${num(f.initial, 0)}`],
    ["PnL за день", <span key="d" className={pnlClass(f.dayPnl)}>{signed(f.dayPnl)}</span>, f.dayPct == null ? "" : `${f.dayPct >= 0 ? "+" : ""}${f.dayPct.toFixed(2)}%`],
    third,
    ["Закрыто за 24ч", String(day), `открыто сейчас ${open ?? "—"}`],
    ["Win rate 30д", month.length ? `${((wins / month.length) * 100).toFixed(1)}%` : "—", `${month.length} сделок`],
  ];
  return (
    <div className="grid grid-cols-5 gap-4 mx-6 my-4 max-lg:grid-cols-3 max-md:grid-cols-2 max-md:mx-2 max-md:gap-2">
      {items.map(([label, value, sub]) => (
        <div key={label} className="panel px-4 py-3.5 max-md:px-3 min-w-0">
          <div className="text-[12px] text-muted font-semibold whitespace-nowrap">{label}</div>
          <div className="text-[22px] font-extrabold tracking-[-0.02em] mt-1 max-md:text-[18px] tabular-nums">{value}</div>
          {sub && <div className="text-[11.5px] text-dim mt-0.5">{sub}</div>}
        </div>
      ))}
    </div>
  );
}
