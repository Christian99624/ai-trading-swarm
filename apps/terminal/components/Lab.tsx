"use client";

import { ColorType, LineSeries, createChart, type IChartApi, type UTCTimestamp } from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { CHART_FONT, applyChartFont } from "@/lib/chartFont";
import { AutoAddSwitch, LabLiveDialog, RemoveLabDialog } from "@/components/LabLive";
import { LabRunBar } from "@/components/LabRunBar";
import { pnlClass, signed } from "@/lib/format";
import type { LabPaperTrade, LabResults, LabStats, LabStrategy } from "@/lib/types";
import { C, useTheme } from "@/lib/theme";
import { leaving, slide } from "@/lib/motion";

const VERDICTS = [["all", "все"], ["PASS", "PASS"], ["WATCH", "WATCH"], ["REJECT", "REJECT"]] as const;
const SOURCES = [["all", "все"], ["freqtrade", "freqtrade"], ["jesse", "jesse"], ["spagnola", "intraday"],
  ["noah", "SMC"], ["variant", "улучшения"]] as const;
type SortKey = "verdict" | "oos_pf" | "oos_sharpe" | "oos_ret" | "oos_dd" | "is_pf" | "trades";
const SORTS: Record<SortKey, (s: LabStrategy) => number> = {
  verdict: (s) => ({ PASS: 3, WATCH: 2, REJECT: 1 })[s.verdict] * 1000 + (s.out_of_sample.sharpe ?? -99),
  oos_pf: (s) => s.out_of_sample.profit_factor ?? -1,
  oos_sharpe: (s) => s.out_of_sample.sharpe ?? -99,
  oos_ret: (s) => s.out_of_sample.return_pct,
  oos_dd: (s) => -s.out_of_sample.max_drawdown,
  is_pf: (s) => s.in_sample.profit_factor ?? -1,
  trades: (s) => s.out_of_sample.trades,
};
const EXIT_NAMES: Record<string, string> = {
  stop_loss: "стоп", take_profit: "тейк", exit_signal: "сигнал", roi: "ROI", trailing_stop: "трейлинг",
  time_stop: "по времени", flat: "конец сессии", end_of_data: "конец данных", expired: "истёк",
};

const pct = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);
const ratio = (v: number | null | undefined) => (v == null ? "—" : !Number.isFinite(v) ? "∞" : v.toFixed(2));
/** Verdict as a pill: green PASS, white WATCH, red REJECT. */
export const verdictPill = (v: string) => `pill ${v === "PASS" ? "pill-ok" : v === "WATCH" ? "pill-wait" : "pill-no"}`;

const day = (d: string) => d.slice(0, 10);
const srcName = (src: string) => {
  const parts = src.split("/");
  const file = parts[parts.length - 1];
  return file === "__init__.py" ? parts[parts.length - 2] : file.replace(/\.py$/, "");
};

function sourceOf(s: LabStrategy) {
  if (s.variant_of) return "variant";
  if (s.source.includes("freqtrade")) return "freqtrade";
  if (s.source.includes("jesse")) return "jesse";
  if (s.source.includes("spagnola")) return "spagnola";
  return "noah";
}

export function LabPanel({ tf, onFresh }: { tf?: string; onFresh?: () => void } = {}) {
  const [doc, setDoc] = useState<LabResults | null>(null);
  const [paper, setPaper] = useState<LabPaperTrade[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [verdict, setVerdict] = useState<string>("all");
  const [source, setSource] = useState<string>("all");
  const [sort, setSort] = useState<SortKey>("verdict");
  const [sel, setSel] = useState<string | null>(null);
  const [adding, setAdding] = useState<LabStrategy | null>(null);
  const [removing, setRemoving] = useState<LabStrategy | null>(null);
  const [query, setQuery] = useState("");
  const [wide, setWide] = useState(false);
  const reload = () => api.labResults(tf).then((d) => { setDoc(d); setErr(null); }).catch((e) => setErr((e as Error).message));

  useEffect(() => {
    setDoc(null);
    api.labResults(tf).then((d) => { setDoc(d); setErr(null); }).catch((e) => setErr((e as Error).message));
    if (!tf) api.labPaper().then(setPaper).catch(() => setPaper([]));
  }, [tf]);

  const rows = useMemo(() => {
    if (!doc) return [];
    return doc.strategies
      .filter((s) => (verdict === "all" || (verdict === "live" ? !!doc.live.entries[s.code] : s.verdict === verdict))
        && (source === "all" || sourceOf(s) === source)
        && (!query.trim() || `${s.code} ${s.name}`.toLowerCase().includes(query.trim().toLowerCase())))
      .sort((a, b) => SORTS[sort](b) - SORTS[sort](a));
  }, [doc, verdict, source, sort, query]);

  if (err) return <div className="space-y-3"><LabRunBar onDone={reload} /><div className="text-down">{err}</div></div>;
  if (!doc) return <div className="p-3 text-dim">загрузка…</div>;
  const chosen = doc.strategies.find((s) => s.code === sel) ?? null;
  const counts = { PASS: 0, WATCH: 0, REJECT: 0 } as Record<string, number>;
  doc.strategies.forEach((s) => { counts[s.verdict] += 1; });

  const liveCount = Object.keys(doc.live.entries).length;
  const verdicts: [string, string][] = [["all", `Все ${doc.strategies.length}`], ["PASS", `PASS ${counts.PASS}`],
    ["WATCH", `WATCH ${counts.WATCH}`], ["REJECT", `REJECT ${counts.REJECT}`], ["live", `В торговле ${liveCount}`]];

  return (
    <div className="space-y-4 text-[12px]">
      <div className="panel px-4 py-3 flex flex-wrap items-center gap-x-6 gap-y-2">
        <div className="min-w-0">
          <div className="font-bold text-[13px]">{doc.symbols.length} монет · {doc.venue}{tf ? ` · тест ${tf}` : ""}</div>
          <div className="text-dim font-semibold text-[11.5px]">обучение {day(doc.start).slice(0, 4)}–{day(doc.oos_start).slice(0, 4)} · проверка {day(doc.oos_start).slice(0, 4)}–{day(doc.end).slice(0, 4)} · с издержками</div>
        </div>
        <Count label="PASS" value={counts.PASS} cls="text-up" />
        <Count label="WATCH" value={counts.WATCH} cls="text-warn" />
        <Count label="REJECT" value={counts.REJECT} cls="text-down" />
        <Count label="В торговле" value={liveCount} cls="text-accent" />
        <div className="ml-auto"><AutoAddSwitch on={doc.live.auto_add} onChange={reload} /></div>
      </div>
      <LabRunBar onDone={() => { void reload(); onFresh?.(); }} />

      <div className="panel overflow-hidden">
        <div className="flex flex-wrap items-center gap-2 px-3 py-2.5">
          <Seg items={verdicts} value={verdict} onChange={setVerdict} />
          <Seg items={SOURCES} value={source} onChange={setSource} />
          <input className="input !w-52 ml-auto max-md:ml-0 max-md:!w-full" placeholder="Поиск стратегии" value={query}
            onChange={(e) => setQuery(e.target.value)} />
          <button className="btn border border-edge bg-panel text-[12px]" onClick={() => setWide((w) => !w)}>
            {wide ? "Меньше колонок" : "Все колонки"}</button>
        </div>
        <details className="px-4 pb-2.5 text-[11.5px] text-muted">
          <summary className="cursor-pointer font-semibold text-accent">Как отбираем стратегии</summary>
          <div className="mt-1.5 leading-relaxed">
            {doc.symbols.join(", ")} · комиссия {pct(doc.costs.taker, 2)} + проскальзывание {pct(doc.costs.slippage, 2)} · риск {pct(doc.risk_per_trade, 0)}.{" "}
            Отбор только по проверочному периоду ({day(doc.oos_start).slice(0, 4)}+): ≥ {doc.acceptance.min_trades} сделок, PF ≥ {doc.acceptance.min_profit_factor},
            Sharpe ≥ {doc.acceptance.min_sharpe}, просадка ≤ {pct(doc.acceptance.max_drawdown, 0)}. PASS дополнительно требует
            прибыль на обучении и просадку ≤ 10% (лимит риска)
            {doc.validation && <>, а также проверку на переобучение: walk-forward в плюсе ≥ {pct(doc.validation.thresholds.min_wf_positive, 0)} окон,
              Deflated Sharpe ≥ {doc.validation.thresholds.min_dsr} с учётом {doc.validation.n_trials} проверенных вариантов,
              PBO ≤ {pct(doc.validation.thresholds.max_pbo, 0)}, прибыль при издержках ×{doc.validation.thresholds.cost_stress}
              {doc.validation.lab_pbo && <> (PBO всей лаборатории: {pct(doc.validation.lab_pbo.pbo, 0)})</>}</>}
            . Режим торговли: {doc.live.mode}.
          </div>
        </details>
        <div className="overflow-x-auto">
      <table className="grid-table">
        <thead><tr>
          <th>Торговля</th><th>Стратегия</th>{wide && <th>Источник</th>}<th>TF</th>
          <Th k="verdict" sort={sort} setSort={setSort}>Вердикт</Th>
          {wide && <><Th k="is_pf" sort={sort} setSort={setSort}>IS PF</Th><th>IS доход</th></>}
          <Th k="trades" sort={sort} setSort={setSort}>Сделок</Th>{wide && <th>Винрейт</th>}
          <Th k="oos_pf" sort={sort} setSort={setSort}>PF</Th><Th k="oos_ret" sort={sort} setSort={setSort}>Доход</Th>
          <Th k="oos_dd" sort={sort} setSort={setSort}>Макс. DD</Th><Th k="oos_sharpe" sort={sort} setSort={setSort}>Sharpe</Th>
          {wide && <><th title="средний выигрыш / средний проигрыш">R:R</th><th title="PF без комиссий и проскальзывания">PF до издержек</th></>}
          <th title="доля 3-месячных окон walk-forward в плюсе">WF+</th>
          <th title="Deflated Sharpe: вероятность, что Sharpe не случайность среди всех проверенных вариантов">DSR</th>
          <th title="вероятность переобучения внутри семейства вариантов (меньше — лучше)">PBO</th>
        </tr></thead>
        <tbody>
          {rows.map((s) => {
            const o = s.out_of_sample;
            return (
              <tr key={s.code} onClick={() => setSel(sel === s.code ? null : s.code)}
                className={`cursor-pointer ${sel === s.code ? "[&>td]:!bg-tint2" : ""}`}>
                <td onClick={(e) => e.stopPropagation()}>
                  <LiveButton s={s} live={doc.live} onAdd={() => setAdding(s)} onRemove={() => setRemoving(s)} />
                </td>
                <td><b className="font-bold">{s.code}</b><div className="text-dim text-[11px] font-semibold max-w-[260px] truncate">{s.name}</div></td>
                {wide && <td className="text-dim">{sourceOf(s) === "variant" ? `улучш. ${s.variant_of}` : srcName(s.source)}</td>}
                <td className="mono">{s.timeframe}{tf && s.native_timeframe && s.native_timeframe !== tf
                  ? <span className="text-dim" title="родной таймфрейм стратегии"> ({s.native_timeframe})</span> : null}</td>
                <td title={s.verdict_reasons.join("; ")}><span className={verdictPill(s.verdict)}>{s.verdict}</span></td>
                {wide && <><td className="tabular-nums">{ratio(s.in_sample.profit_factor)}</td>
                  <td className={`tabular-nums ${pnlClass(s.in_sample.return_pct)}`}>{pct(s.in_sample.return_pct)}</td></>}
                <td className="tabular-nums">{o.trades}</td>
                {wide && <td className="tabular-nums">{pct(o.win_rate, 0)}</td>}
                <td className="tabular-nums font-bold">{ratio(o.profit_factor)}</td>
                <td className={`tabular-nums ${pnlClass(o.return_pct)}`}>{pct(o.return_pct)}</td>
                <td className="tabular-nums text-down">{pct(o.max_drawdown)}</td>
                <td className="tabular-nums">{ratio(o.sharpe)}</td>
                {wide && <><td className="tabular-nums">{ratio(o.avg_rr)}</td>
                  <td className="tabular-nums text-dim">{ratio(s.out_of_sample_before_costs.profit_factor)}</td></>}
                <ValCells s={s} th={doc.validation?.thresholds} />
              </tr>
            );
          })}
          {rows.length === 0 && <tr><td colSpan={20} className="text-dim text-center !py-6">по фильтру ничего не найдено</td></tr>}
        </tbody>
      </table>
        </div>
      </div>

      {adding && <LabLiveDialog code={adding.code} name={adding.name} verdict={adding.verdict} noStop={adding.sizing !== "risk"}
        reasons={adding.verdict_reasons} timeframe={tf ?? adding.timeframe} all={Object.keys(adding.per_symbol)}
        initial={doc.live.suggested[adding.code] ?? []} risk={doc.risk_per_trade}
        perSymbol={adding.per_symbol} onClose={() => setAdding(null)}
        onSave={(syms) => api.labAdd(adding.code, tf, syms)} onDone={reload} />}
      {removing && <RemoveLabDialog code={removing.code} name={removing.name}
        onClose={() => setRemoving(null)} onDone={reload} />}
      {chosen && <Drawer onClose={() => setSel(null)}><Detail s={chosen} oosStart={doc.oos_start} /></Drawer>}

      <div className="panel overflow-x-auto">
        <div className="px-4 pt-3 pb-2 font-bold text-[13px]">Портфели <span className="text-dim font-semibold text-[11.5px]">риск {pct(doc.risk_per_trade, 0)} на сделку каждой стратегии</span></div>
        <table className="grid-table">
          <thead><tr><th>Портфель</th><th>Состав</th><th>IS PF</th><th>OOS сделок</th><th>PF</th><th>Доход</th>
            <th>CAGR</th><th>Макс. DD</th><th>Sharpe</th></tr></thead>
          <tbody>
            {doc.portfolios.map((p) => (
              <tr key={p.name}>
                <td title={p.rule}>{p.name}<div className="text-dim">{p.rule}</div></td>
                <td className="text-dim">{p.members.join(", ") || "ни одна стратегия не прошла отбор"}</td>
                {p.in_sample && p.out_of_sample ? (<>
                  <td className="tabular-nums">{ratio(p.in_sample.profit_factor)}</td>
                  <td className="tabular-nums">{p.out_of_sample.trades}</td>
                  <td className="tabular-nums">{ratio(p.out_of_sample.profit_factor)}</td>
                  <td className={`tabular-nums ${pnlClass(p.out_of_sample.return_pct)}`}>{pct(p.out_of_sample.return_pct)}</td>
                  <td className="tabular-nums">{pct(p.out_of_sample.cagr)}</td>
                  <td className="tabular-nums text-down">{pct(p.out_of_sample.max_drawdown)}</td>
                  <td className="tabular-nums">{ratio(p.out_of_sample.sharpe)}</td>
                </>) : <td colSpan={7} className="text-dim">—</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {!tf && <div className="panel overflow-x-auto">
        <div className="px-4 pt-3 pb-2 font-bold text-[13px]">Сделки стратегий лаборатории</div>
        {paper.length === 0 ? <div className="px-4 pb-4 text-dim">закрытых сделок пока нет</div> : (
          <table className="grid-table">
            <thead><tr><th>Стратегия</th><th>Инструмент</th><th>Сторона</th><th>Открыта</th><th>Закрыта</th>
              <th>Причина</th><th>PnL, USDT</th></tr></thead>
            <tbody>
              {paper.slice(0, 50).map((t, i) => (
                <tr key={i}>
                  <td>{t.strategy.replace("lab:", "")}</td><td>{t.symbol}</td>
                  <td className={t.side === "buy" ? "text-up" : "text-down"}>{t.side === "buy" ? "LONG" : "SHORT"}</td>
                  <td className="text-dim">{t.opened_at.slice(0, 16).replace("T", " ")}</td>
                  <td className="text-dim">{t.closed_at?.slice(0, 16).replace("T", " ") ?? "открыта"}</td>
                  <td className="text-dim">{t.close_reason ?? "—"}</td>
                  <td className={`tabular-nums ${pnlClass(t.net_pnl)}`}>{signed(t.net_pnl)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>}
    </div>
  );
}

function LiveButton({ s, live, onAdd, onRemove }: {
  s: LabStrategy; live: LabResults["live"]; onAdd: () => void; onRemove: () => void;
}) {
  const e = live.entries[s.code];
  if (e) {
    return (
      <span className="whitespace-nowrap">
        <span className={`pill ${e.enabled ? "pill-run" : "pill-wait"}`}
          title={`${e.symbols.join(", ")} · ${e.timeframe}`}>{e.enabled ? "● торгует" : "выключена"} {e.timeframe}</span>{" "}
        <button className="btn bg-panel border border-edge !py-0 !px-2 text-dim hover:text-down" title="Убрать из торговли"
          aria-label={`Убрать ${s.code} из торговли`} onClick={onRemove}>−</button>
      </span>
    );
  }
  const why = live.blocked[s.code];
  return (
    <span title={why ? `Добавить нельзя: ${why}` : "Добавить в торговлю"}>
      <button className={`btn border !py-0.5 !px-2.5 text-[11.5px] ${why ? "bg-panel2 border-line text-dim" : "bg-panel border-edge hover:border-accent hover:text-accent"}`} disabled={!!why}
        aria-label={`Добавить ${s.code} в торговлю`} onClick={onAdd}>+ В торговлю</button>
    </span>
  );
}

function Detail({ s, oosStart }: { s: LabStrategy; oosStart: string }) {
  const statRow = (label: string, st: LabStats, before: LabStats) => (
    <tr>
      <td>{label}</td><td className="tabular-nums">{st.trades}</td><td className="tabular-nums">{pct(st.win_rate, 0)}</td>
      <td className="tabular-nums">{ratio(st.profit_factor)}</td>
      <td className={`tabular-nums ${pnlClass(st.net_pnl)}`}>{signed(st.net_pnl)}</td>
      <td className="tabular-nums">{pct(st.cagr)}</td><td className="tabular-nums text-down">{pct(st.max_drawdown)}</td>
      <td className="tabular-nums">{ratio(st.sharpe)}</td><td className="tabular-nums">{ratio(st.avg_rr)}</td>
      <td className="tabular-nums text-dim">{st.fees == null ? "—" : st.fees.toFixed(0)}</td>
      <td className="tabular-nums text-dim">{ratio(before.profit_factor)}</td>
      <td className="text-dim">
        {Object.entries(st.exit_reasons ?? {}).map(([k, v]) => `${EXIT_NAMES[k] ?? k} ${v}`).join(" · ")}
      </td>
    </tr>
  );
  return (
    <div className="space-y-3 text-[12px]">
      <div className="flex flex-wrap gap-2 items-baseline">
        <span className="text-[16px] font-extrabold">{s.name}</span><span className="text-dim">{s.code}</span>
        <span className={verdictPill(s.verdict)}>{s.verdict}</span>
        <span className="text-dim">{s.source} · лицензия {s.license} · {s.market} · {s.timeframe} · {s.sides} · {s.sizing}</span>
      </div>
      <div>{s.summary}</div>
      {s.verdict_reasons.length > 0 && <div className="text-dim">Причины: {s.verdict_reasons.join("; ")}</div>}
      <div className="grid grid-cols-1 gap-3">
        <div>
          <Title>Equity, USDT (линия — начало out-of-sample)</Title>
          <Equity points={s.equity} oosStart={oosStart} />
        </div>
        <div className="space-y-1">
          <Title>Оригинальные правила</Title>
          {Object.entries(s.original).map(([k, v]) => <div key={k}><span className="text-dim">{k}:</span> {v}</div>)}
          {s.improvement && <div><span className="text-dim">улучшение:</span> {s.improvement}</div>}
          {s.deviations.length > 0 && (<>
            <Title>Отличия от оригинала</Title>
            <ul className="list-disc pl-4">{s.deviations.map((d) => <li key={d}>{d}</li>)}</ul>
          </>)}
        </div>
      </div>
      <table className="grid-table">
        <thead><tr><th>Период</th><th>Сделок</th><th>Винрейт</th><th>PF</th><th>PnL</th><th>CAGR</th><th>Макс. DD</th>
          <th>Sharpe</th><th>R:R</th><th>Издержки</th><th>PF до издержек</th><th>Выходы</th></tr></thead>
        <tbody>
          {statRow("In-sample 2021–2023", s.in_sample, s.in_sample_before_costs)}
          {statRow("Out-of-sample 2024+", s.out_of_sample, s.out_of_sample_before_costs)}
        </tbody>
      </table>
      <div className="grid grid-cols-1 gap-3">
        <div>
          <Title>По инструментам (OOS)</Title>
          <table className="grid-table">
            <thead><tr><th></th><th>Сделок</th><th>PF</th><th>Доход</th><th>DD</th><th>IS PF</th></tr></thead>
            <tbody>
              {Object.entries(s.per_symbol).map(([sym, v]) => (
                <tr key={sym}><td>{sym}</td><td className="tabular-nums">{v.out_of_sample.trades}</td>
                  <td className="tabular-nums">{ratio(v.out_of_sample.profit_factor)}</td>
                  <td className={`tabular-nums ${pnlClass(v.out_of_sample.return_pct)}`}>{pct(v.out_of_sample.return_pct)}</td>
                  <td className="tabular-nums text-down">{pct(v.out_of_sample.max_drawdown)}</td>
                  <td className="tabular-nums text-dim">{ratio(v.in_sample.profit_factor)}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <div>
          <Title>По годам</Title>
          <table className="grid-table">
            <thead><tr><th></th><th>Сделок</th><th>Винрейт</th><th>PF</th><th>Доход</th><th>DD</th></tr></thead>
            <tbody>
              {Object.entries(s.by_year).map(([y, v]) => (
                <tr key={y}><td>{y}{y >= oosStart.slice(0, 4) ? " (OOS)" : ""}</td><td className="tabular-nums">{v.trades}</td>
                  <td className="tabular-nums">{pct(v.win_rate, 0)}</td><td className="tabular-nums">{ratio(v.profit_factor)}</td>
                  <td className={`tabular-nums ${pnlClass(v.return_pct)}`}>{pct(v.return_pct)}</td>
                  <td className="tabular-nums text-down">{pct(v.max_drawdown)}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function Equity({ points, oosStart }: { points: [string, number][]; oosStart: string }) {
  const box = useRef<HTMLDivElement>(null);
  const theme = useTheme((s) => s.theme);
  useEffect(() => {
    if (!box.current) return;
    const c: IChartApi = createChart(box.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: C.chart }, textColor: C.dim, fontSize: 10,
        fontFamily: CHART_FONT, attributionLogo: false },
      grid: { vertLines: { visible: false }, horzLines: { color: C.grid } },
      rightPriceScale: { borderColor: C.line }, timeScale: { borderColor: C.line },
    });
    const ts = (d: string) => (Date.parse(d) / 1000) as UTCTimestamp;
    const cut = ts(oosStart);
    const is = points.filter(([d]) => ts(d) <= cut);
    const oos = points.filter(([d]) => ts(d) >= cut);
    if (is.length && oos.length && ts(oos[0][0]) > cut) oos.unshift(is[is.length - 1]);
    c.addSeries(LineSeries, { color: C.dim, lineWidth: 2, priceLineVisible: false })
      .setData(is.map(([d, v]) => ({ time: ts(d), value: v })));
    c.addSeries(LineSeries, { color: C.accent, lineWidth: 2, priceLineVisible: false })
      .setData(oos.map(([d, v]) => ({ time: ts(d), value: v })));
    c.timeScale().fitContent();
    const cancelFont = applyChartFont(c);
    return () => { cancelFont(); c.remove(); };
  }, [points, oosStart, theme]);
  return <div ref={box} className="h-48 border border-line rounded" />;
}

function Th({ k, sort, setSort, children }: {
  k: SortKey; sort: SortKey; setSort: (k: SortKey) => void; children: React.ReactNode;
}) {
  return (
    <th className={`cursor-pointer ${sort === k ? "text-text" : ""}`} onClick={() => setSort(k)}>
      {children}{sort === k ? " ↓" : ""}
    </th>
  );
}

export function Seg({ items, value, onChange }: {
  items: readonly (readonly [string, string])[]; value: string; onChange: (v: string) => void;
}) {
  return (
    <div className="flex bg-soft rounded-[9px] p-[3px] font-semibold">
      {items.map(([v, label]) => (
        <button key={v} onClick={() => onChange(v)}
          ref={v === value ? slide : undefined} className={`px-2.5 py-1 rounded-[7px] ${v === value ? "seg-on" : "text-muted hover:text-text"}`}>
          {label}
        </button>
      ))}
    </div>
  );
}

function Title({ children }: { children: React.ReactNode }) {
  return <div className="text-muted text-[11.5px] font-bold mb-1">{children}</div>;
}

function Count({ label, value, cls }: { label: string; value: number; cls: string }) {
  return (
    <div className="pl-5 border-l border-line">
      <div className="text-[11px] text-dim font-semibold">{label}</div>
      <div className={`text-[16px] font-extrabold ${cls}`}>{value}</div>
    </div>
  );
}

/** Strategy report as a side drawer, so the table keeps its place. */
function Drawer({ onClose, children }: { onClose: () => void; children: React.ReactNode }) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);
  return (
    <div ref={leaving} className="overlay overlay-side fixed inset-0 z-40 bg-[#0f172930] flex justify-end" onClick={onClose}>
      <div className="w-[640px] max-w-full h-screen bg-panel shadow-2xl overflow-y-auto overflow-x-hidden p-5 [&_table]:block [&_table]:overflow-x-auto [&_table]:max-w-full" onClick={(e) => e.stopPropagation()}>
        <button className="float-right text-dim hover:text-text text-[18px] leading-none" aria-label="Закрыть" onClick={onClose}>×</button>
        {children}
      </div>
    </div>
  );
}

function ValCells({ s, th }: { s: LabStrategy; th?: { max_pbo: number; min_dsr: number; min_wf_positive: number } }) {
  const v = s.validation;
  if (!v || !th) return <><td className="text-dim">—</td><td className="text-dim">—</td><td className="text-dim">—</td></>;
  const wf = v.walk_forward?.positive_share ?? null;
  const dsr = v.deflated?.dsr ?? null;
  const pbo = v.pbo?.pbo ?? null;
  const cls = (ok: boolean | null) => (ok === null ? "text-dim" : ok ? "text-up" : "text-down");
  return (
    <>
      <td className={`tabular-nums ${cls(wf === null ? null : wf >= th.min_wf_positive)}`}
        title={v.walk_forward ? `${v.walk_forward.n_traded} из ${v.walk_forward.n_windows} окон со сделками` : ""}>
        {wf === null ? "—" : pct(wf, 0)}</td>
      <td className={`tabular-nums ${cls(dsr === null ? null : dsr >= th.min_dsr)}`}
        title={v.deflated ? `Sharpe ${ratio(v.deflated.sharpe_annual)} против планки ${ratio(v.deflated.bar_sharpe_annual)} из ${v.deflated.n_trials} попыток` : ""}>
        {dsr === null ? "—" : ratio(dsr)}</td>
      <td className={`tabular-nums ${cls(pbo === null ? null : pbo <= th.max_pbo)}`}
        title={v.pbo ? `семейство: ${v.pbo.family.join(", ")}` : "у стратегии нет вариантов"}>
        {pbo === null ? "—" : pct(pbo, 0)}</td>
    </>
  );
}
