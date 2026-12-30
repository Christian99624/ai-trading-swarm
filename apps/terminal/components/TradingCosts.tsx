"use client";

import { useEffect, useState } from "react";
import { Tile } from "@/components/DemoVsTest";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import type { CostAccount, CostTotals, TradingCosts as Report } from "@/lib/types";

const ACCOUNTS = [["demo", "Демо", "USDT"], ["prop", "Проп", "USDT"], ["hyperliquid", "Hyperliquid", "USDC"]] as const;
type Key = (typeof ACCOUNTS)[number][0];
const share = (v: number | null) => (v == null ? "—" : `${(v * 100).toFixed(v < 0.1 ? 1 : 0)}%`);
const title = (code: string) => (code === "manual" ? "Без стратегии" : code);

/** «Издержки»: what fees took from each account and strategy, and what slippage would add. */
export function TradingCosts({ days }: { days: number }) {
  const [data, setData] = useState<Report | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [acc, setAcc] = useState<Key>("demo");
  useEffect(() => {
    let live = true;
    const load = () => api.analyticsCosts(days)
      .then((d) => { if (live) { setData(d); setErr(null); } })
      .catch((e: Error) => { if (live) setErr(e.message); });
    void load();
    const t = setInterval(load, 60_000);
    return () => { live = false; clearInterval(t); };
  }, [days]);

  if (!data) return <section className={`panel px-4 py-4 ${err ? "text-down" : "text-dim"}`}>{err ?? "загрузка…"}</section>;
  const a: CostAccount = data.accounts[acc];
  const [, name, unit] = ACCOUNTS.find(([k]) => k === acc)!;
  return (
    <div className="space-y-4 max-md:space-y-3">
      {err && <div className="text-down text-[11px]">{err}</div>}
      <section className="panel min-w-0 overflow-hidden">
        <Head title="По счетам" hint="закрытые сделки роя, нажмите на счёт" />
        <div className="overflow-x-auto">
          <table className="grid-table">
            <thead><tr><th>Счёт</th><Cols /></tr></thead>
            <tbody>
              {ACCOUNTS.map(([k, label, u]) => (
                <tr key={k} className={`cursor-pointer ${k === acc ? "bg-tint2" : ""}`} aria-selected={k === acc} onClick={() => setAcc(k)}>
                  <td><button className="font-bold">{label}</button> <span className="text-dim">{u}</span></td>
                  <Cells r={data.accounts[k]} />
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div className="grid grid-cols-4 gap-4 max-xl:grid-cols-2 max-md:gap-2">
        <Tile label={`Комиссии, ${unit}`} value={num(a.fees)} sub={a.fee_pct != null ? `${a.fee_pct.toFixed(3)}% с оборота ${num(a.turnover, 0)}` : name} />
        <Tile label="Комиссия от риска" value={share(a.fee_r)} sub="в среднем на сделку" />
        <Tile label={`До комиссий, ${unit}`} value={signed(a.gross)} cls={pnlClass(a.gross)} sub={`после ${signed(a.net)}`} />
        <Tile label={`Проскальзывание, ${unit}`} value={`≈ ${num(a.slippage_est)}`}
          sub={acc === "hyperliquid" ? "оценка, уже внутри результата" : "оценка: на демо Bybit его нет"} />
      </div>

      <section className="panel min-w-0 overflow-hidden">
        <Head title={`Стратегии: ${name}`} hint="сначала те, что заплатили больше комиссий" />
        {!a.strategies.length ? <div className="px-4 pb-4 text-dim">За этот период закрытых сделок нет.</div> : (
          <div className="overflow-x-auto">
            <table className="grid-table">
              <thead><tr><th>Стратегия</th><Cols /></tr></thead>
              <tbody>
                {a.strategies.map((r) => (
                  <tr key={r.strategy}>
                    <td><b className="font-bold">{title(r.strategy)}</b>
                      {r.heavy && <span className="pill pill-wait ml-2" title="Комиссии берут от 10% риска сделки или съели половину прибыли и больше">дорогая</span>}</td>
                    <Cells r={r} />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <p className="text-dim text-[11.5px] leading-snug px-1">
        «От риска»: какую часть суммы, которую сделка теряет на стопе, забрала комиссия. Проскальзывание оценено
        как {num(data.slippage_pct)}% от рыночных ордеров, столько же заложено в тестах лаборатории. Комиссии пропа и Hyperliquid посчитаны
        по тарифу биржи. Фандинг сюда не входит.
        {!!a.no_result && ` Без результата от биржи: ${a.no_result}, в расчёт не вошли.`}
      </p>
    </div>
  );
}

const Head = ({ title: t, hint }: { title: string; hint: string }) => (
  <div className="flex items-center gap-2 px-4 pt-3 pb-2 flex-wrap">
    <span className="font-bold text-[13px]">{t}</span><span className="text-dim text-[11.5px] font-semibold">{hint}</span>
  </div>
);

const Cols = () => <>
  {["Сделок", "До комиссий", "Комиссии", "Итог", "От риска", "Проскальз."].map((c, i) => (
    <th key={c} className={`!text-right ${i < 2 || i === 5 ? "max-md:hidden" : ""}`}>{c}</th>))}
</>;

const Cells = ({ r }: { r: CostTotals }) => <>
  <td className="text-right tabular-nums max-md:hidden">{r.trades}</td>
  <td className={`text-right tabular-nums max-md:hidden ${pnlClass(r.gross)}`}>{r.trades ? signed(r.gross) : "—"}</td>
  <td className="text-right tabular-nums font-bold">{r.trades ? num(r.fees) : "—"}</td>
  <td className={`text-right tabular-nums ${pnlClass(r.net)}`}>{r.trades ? signed(r.net) : "—"}</td>
  <td className="text-right tabular-nums">{share(r.fee_r)}</td>
  <td className="text-right tabular-nums text-dim max-md:hidden">{r.trades ? `≈ ${num(r.slippage_est)}` : "—"}</td>
</>;
