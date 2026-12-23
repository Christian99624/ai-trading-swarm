"use client";

import { type ReactNode, useEffect, useState } from "react";
import { PageHero } from "@/components/Brand";
import { CoinLink } from "@/components/CoinLink";
import { ago, Select, sideCls, sideLabel } from "@/components/HomePage";
import { hlState } from "@/components/Hyperliquid";
import { StopsSummary, unitOf, useStops } from "@/components/Stops";
import { type AccountView, hlFigures, hyroFigures, noLink, useAccount } from "@/lib/account";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import { ACCOUNT_NAME, followerLeg, legLoss, type StopsRisk } from "@/lib/stops";
import { useStore } from "@/lib/store";
import type { CopiedTrade, TradeCopy } from "@/lib/types";

interface Line { symbol: string; side: "buy" | "sell"; pnl: number | null; loss: number | null }
interface Card {
  account: AccountView; title: string; state: string; good: boolean; equity: number | null; dayPnl: number | null;
  dayPct: number | null; facts: [string, string][]; lines: Line[] | null; note?: string | null;
}

/** «Счета»: the demo, the prop and Hyperliquid side by side, then every demo trade next to its copies. */
export function AccountsPage({ openHome }: { openHome: () => void }) {
  const stops = useStops();
  const cards = useCards();
  const setView = useAccount((s) => s.setView);
  return (
    <div className="flex flex-col min-h-full">
      <PageHero crumb="СЧЕТА / ДЕМО / ПРОП / HYPERLIQUID" title="Счета" tail=" · баланс, риск и копии сделок" />
      <div className="grid grid-cols-3 gap-4 px-6 pt-4 max-xl:grid-cols-1 max-md:px-2 max-md:gap-3">
        {cards.map((c) => <AccountCard key={c.account} c={c} r={stops[c.account]} open={() => { setView(c.account); openHome(); }} />)}
      </div>
      <Copies />
    </div>
  );
}

function useCards(): Card[] {
  const pf = useStore((s) => s.portfolio), positions = useStore((s) => s.positions), risk = useStore((s) => s.risk), kill = useStore((s) => s.kill);
  const hyro = useAccount((s) => s.hyro), hl = useAccount((s) => s.hl);
  const equity = pf ? Number(pf.equity) : null, start = pf ? Number(pf.day_start_equity) : 0;
  const most = risk?.gauges.find((g) => g.name === "open_positions")?.limit;
  const dd = Number(risk?.gauges.find((g) => g.name === "drawdown")?.limit ?? 0);
  const floor = pf && dd ? Number(pf.equity_peak) * (1 - dd) : null; // the drawdown limit counts from the peak
  const out: Card[] = [{
    account: "main", title: pf?.mode === "demo" ? "Bybit демо" : "Основной счёт", good: !kill?.on, equity,
    state: kill?.on ? "«Стоп всё» включён" : "торгует",
    dayPnl: equity === null ? null : equity - start, dayPct: equity !== null && start ? ((equity - start) / start) * 100 : null,
    facts: [["Позиции", `${pf?.open_positions ?? "—"}${most ? ` из ${num(most, 0)}` : ""}`],
      ["Объём к балансу", pf && equity ? `${(Number(pf.gross_exposure) / equity).toFixed(1)}×` : "—"],
      ["До общего лимита", equity !== null && floor ? `${num(equity - floor)} USDT` : "—"]],
    lines: positions.map((p) => {
      const live = pf?.positions[`${p.venue}:${p.symbol}`];
      const mark = Number(live?.mark ?? p.mark ?? p.avg_entry), stop = Number(p.stop_loss) || null;
      return { symbol: p.symbol, side: p.side, pnl: Number(live?.unrealized_pnl ?? p.unrealized_pnl ?? 0),
        loss: stop && legLoss({ long: p.side === "buy", qty: Number(live?.qty ? Math.abs(Number(live.qty)) : p.qty), mark, stop }) };
    }),
  }];
  const linesOf = (rows: NonNullable<typeof hyro>["positions"]): Line[] => (rows ?? []).map((p) => ({ symbol: p.symbol,
    side: p.side === "Buy" ? "buy" : "sell", pnl: p.unrealized_pnl ? Number(p.unrealized_pnl) : null,
    loss: followerLeg(p).stop ? legLoss(followerLeg(p)) : null }));
  if (hyro?.enabled) {
    const f = hyroFigures(hyro), lost = noLink("hyro", hyro);
    const trading = !lost && !hyro.halt && !hyro.paused && !hyro.kill_switch && hyro.guard === "ok";
    out.push({ account: "hyro", title: "Проп HyroTrader", good: trading, equity: lost ? null : f.equity,
      state: lost ?? (hyro.halt ? "остановлен" : hyro.kill_switch ? "«Стоп всё» включён" : hyro.paused ? "новые сделки выключены вами"
        : hyro.guard !== "ok" ? "новые сделки на паузе" : hyro.dry_run ? "проверка без ордеров" : "торгует"),
      dayPnl: lost ? null : f.dayPnl, dayPct: lost ? null : f.dayPct,
      facts: [["Позиции", lost ? "—" : String(hyro.positions?.length ?? 0)],
        ["Объём к балансу", !lost && f.equity ? `${(Number(hyro.gross_notional ?? 0) / f.equity).toFixed(1)}×` : "—"],
        ["До общего лимита", !lost && hyro.floors ? `${num(f.equity - Number(hyro.floors.max))} USDT` : "—"]],
      lines: lost ? null : linesOf(hyro.positions), note: hyro.halt?.reason ?? hyro.guard_reason ?? hyro.error });
  }
  if (hl?.enabled) {
    const f = hlFigures(hl), lost = noLink("hl", hl), [state, good] = hlState(hl);
    const size = (hl.positions ?? []).reduce((s, p) => s + Number(p.value ?? 0), 0);
    out.push({ account: "hl", title: "Hyperliquid", state, good, equity: lost ? null : f.equity, dayPnl: lost ? null : f.dayPnl, dayPct: lost ? null : f.dayPct,
      facts: [["Позиции", lost ? "—" : `${hl.positions?.length ?? 0} из ${hl.max_positions ?? "—"}`],
        ["Объём к балансу", !lost && f.equity ? `${(size / f.equity).toFixed(1)}×` : "—"],
        ["До общего лимита", !lost && hl.floor ? `${num(f.equity - Number(hl.floor))} USDC` : "—"]],
      lines: lost ? null : linesOf(hl.positions), note: hl.halt?.reason ?? hl.error });
  }
  return out;
}

function AccountCard({ c, r, open }: { c: Card; r: StopsRisk | null; open: () => void }) {
  const unit = unitOf(c.account);
  return (
    <section className="panel p-5 max-md:p-4 flex flex-col gap-4 min-w-0">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-[15px] font-extrabold whitespace-nowrap">{c.title}</h2>
        <span className={`pill ${c.good ? "pill-ok" : "pill-wait"} !whitespace-normal text-right`}>{c.state}</span>
      </div>
      <div>
        <div className="flex items-baseline gap-2"><span className="text-[26px] font-extrabold tracking-[-0.02em] tabular-nums">{num(c.equity)}</span><span className="text-dim font-semibold">{unit}</span></div>
        <div className={`tabular-nums font-bold ${pnlClass(c.dayPnl)}`}>{signed(c.dayPnl)}{c.dayPct !== null && ` (${signed(c.dayPct)}%)`} <span className="font-sans text-dim font-medium">за день</span></div>
      </div>
      <div className="rounded-[11px] bg-panel2 p-3">
        <div className="text-[11.5px] text-muted font-semibold mb-1">Если сработают все стопы</div>
        {r ? <StopsSummary account={c.account} r={r} /> : <div className="text-warn text-[12px]">Риск не виден: {c.equity === null ? c.state : "данных пока нет"}. Стопы остаются на бирже.</div>}
      </div>
      <dl className="grid gap-1.5">
        {c.facts.map(([k, v]) => <div key={k} className="flex justify-between gap-3"><dt className="text-dim">{k}</dt><dd className="tabular-nums font-semibold">{v}</dd></div>)}
      </dl>
      {!!c.lines?.length && (
        <div className="border-t border-line pt-3">
          <div className="grid grid-cols-[1fr_auto_auto] gap-x-4 gap-y-1.5 items-baseline">
            <span className="text-[11px] text-dim font-semibold">Позиция</span><span className="text-[11px] text-dim font-semibold text-right">Сейчас</span><span className="text-[11px] text-dim font-semibold text-right">До стопа</span>
            {c.lines.map((l) => <PositionLine key={l.symbol} l={l} />)}
          </div>
        </div>
      )}
      {c.note && <div className="text-warn text-[11.5px] break-words">{c.note}</div>}
      <button className="btn border border-edge bg-panel mt-auto" onClick={open}>Открыть этот счёт</button>
    </section>
  );
}

function PositionLine({ l }: { l: Line }) {
  return (
    <>
      <span className="truncate"><CoinLink symbol={l.symbol}>{l.symbol.replace("USDT", "")}</CoinLink><span className={`ml-2 text-[10.5px] font-bold ${sideCls(l.side)}`}>{sideLabel(l.side)}</span></span>
      <span className={`tabular-nums text-right ${pnlClass(l.pnl)}`}>{signed(l.pnl)}</span>
      <span className={`tabular-nums text-right ${l.loss === null ? "text-down font-semibold" : "text-ink2"}`}>{l.loss === null ? "нет стопа" : `${l.loss > 0 ? "−" : ""}${num(l.loss)}`}</span>
    </>
  );
}

const HOURS: [string, string][] = [["24", "24ч"], ["168", "7д"], ["720", "30д"]];

/** Every demo trade with its copies, and in words why a copy is missing. */
function Copies() {
  const [hours, setHours] = useState("24");
  const [trades, setTrades] = useState<CopiedTrade[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [missing, setMissing] = useState(false);
  const pf = useStore((s) => s.portfolio);
  const hyro = useAccount((s) => s.hyro), hl = useAccount((s) => s.hl);
  useEffect(() => {
    let alive = true;
    const load = () => api.copies(Number(hours)).then((r) => { if (alive) { setTrades(r.trades); setFailed(false); } }, () => alive && setFailed(true));
    void load();
    const t = setInterval(load, 10_000);
    return () => { alive = false; clearInterval(t); };
  }, [hours]);
  const accounts = ([["hyro", hyro], ["hl", hl]] as const).filter(([, h]) => h?.enabled);
  const all = trades ?? [];
  const isMissing = (c: TradeCopy | null) => c?.state === "skipped" || c?.state === "unknown";
  const rows = missing ? all.filter((t) => accounts.some(([a]) => isMissing(t[a]))) : all;
  const livePnl = (a: "hyro" | "hl", symbol: string) => (a === "hyro" ? hyro : hl)?.positions?.find((p) => p.symbol === symbol)?.unrealized_pnl;
  const demo = (t: CopiedTrade): ReactNode => t.closed_at ? <Done pnl={t.net_pnl} /> : <Open pnl={pf?.positions[`${t.venue}:${t.symbol}`]?.unrealized_pnl} />;
  const copy = (t: CopiedTrade, a: "hyro" | "hl"): ReactNode => {
    const c = t[a];
    if (!c) return <span className="text-dim">—</span>;
    if (c.state === "open") return <Open pnl={livePnl(a, t.symbol)} own={c.manual} />;
    if (c.state === "closed") return <Done pnl={c.pnl} />;
    if (c.state === "wait") return <span className="text-dim">копируется…</span>;
    return <span className="leading-snug"><span className="text-warn font-semibold">{c.state === "unknown" ? "Копия не найдена" : "Не скопирована"}</span><span className="block text-[11.5px] text-dim whitespace-normal">{c.reason}</span></span>;
  };
  return (
    <section className="panel overflow-hidden mx-6 my-4 max-md:mx-2 max-md:my-3">
      <div className="flex items-center gap-x-5 gap-y-2 flex-wrap px-4 py-3">
        <h2 className="text-[14px] font-bold">Сделки демо и их копии</h2>
        <span className="text-dim text-[11.5px]">{trades && accounts.map(([a]) => `${ACCOUNT_NAME[a]}: ${all.filter((t) => t[a]?.state === "open" || t[a]?.state === "closed").length} из ${all.length}`).join(" · ")}</span>
        <div className="ml-auto flex items-center gap-4 text-[11.5px] text-dim font-semibold">
          <label className="flex items-center gap-1.5 cursor-pointer"><input type="checkbox" checked={missing} onChange={(e) => setMissing(e.target.checked)} />Только не скопированные</label>
          <Select label="Период" value={hours} onChange={setHours} items={HOURS} />
        </div>
      </div>
      {!rows.length ? <div className="py-10 text-center text-dim">{failed ? "список не загрузился, пробую ещё раз" : !trades ? "загружаю…" : missing ? "все сделки скопированы" : "за этот период сделок не было"}</div> : <>
        <table className="grid-table text-[12.5px] max-md:!hidden">
          <thead><tr><th>Инструмент</th><th>Стратегия</th><th>Открыта</th><th>Демо</th>{accounts.map(([a]) => <th key={a} className="w-[27%]">{ACCOUNT_NAME[a]}</th>)}</tr></thead>
          <tbody>{rows.map((t) => (
            <tr key={t.id}>
              <td><Coin t={t} /></td><td><span className="chip">{t.strategy}</span></td><td className="text-dim">{ago(t.opened_at)}</td>
              <td>{demo(t)}</td>{accounts.map(([a]) => <td key={a}>{copy(t, a)}</td>)}
            </tr>
          ))}</tbody>
        </table>
        <ul className="md:hidden border-t border-line">{rows.map((t) => (
          <li key={t.id} className="px-4 py-3 border-b border-row grid gap-2">
            <div className="flex items-center justify-between gap-2"><Coin t={t} /><span className="text-dim text-[11.5px]">{ago(t.opened_at)}</span></div>
            <div className="grid grid-cols-[84px_1fr] gap-x-3 gap-y-1.5">
              <span className="text-dim">Демо</span><span>{demo(t)}</span>
              {accounts.map(([a]) => [<span key={`${a}-name`} className="text-dim">{ACCOUNT_NAME[a]}</span>, <span key={a}>{copy(t, a)}</span>])}
            </div>
          </li>
        ))}</ul>
      </>}
    </section>
  );
}

function Coin({ t }: { t: CopiedTrade }) {
  return <span><CoinLink symbol={t.symbol} venue={t.venue} /><span className={`ml-2 text-[11px] font-bold ${sideCls(t.side)}`}>{sideLabel(t.side)}</span></span>;
}

function Open({ pnl, own }: { pnl?: string | null; own?: boolean }) {
  return <span className="whitespace-nowrap"><span className="text-accent font-semibold">Открыта</span> <span className={`tabular-nums ${pnlClass(pnl)}`}>{pnl == null ? "" : signed(pnl)}</span>
    {own && <span className="text-dim text-[11px]" title="стоп, тейк или размер меняли вручную"> · отдельно от демо</span>}</span>;
}

function Done({ pnl }: { pnl?: string | null }) {
  return <span className="whitespace-nowrap"><span className="text-muted font-semibold">Закрыта</span> <span className={`tabular-nums ${pnlClass(pnl)}`}>{pnl == null ? <span className="text-dim">итог неизвестен</span> : signed(pnl)}</span></span>;
}
