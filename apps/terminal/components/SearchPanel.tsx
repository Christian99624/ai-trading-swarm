"use client";

import { useEffect, useState } from "react";
import { Tile } from "@/components/DemoVsTest";
import { LabLiveDialog, RemoveLabDialog } from "@/components/LabLive";
import { api } from "@/lib/api";
import { plural } from "@/lib/propSim";
import { count, found, searchMap } from "@/lib/search";
import type { LabSearch, SearchCell, SearchReport, SearchRow } from "@/lib/types";

const pct = (v: number, d = 0) => `${(v * 100).toFixed(d)}%`;
const n2 = (v: number | null) => (v == null ? "—" : v.toFixed(2));
const when = (s: string) => new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const day = (s: string) => new Date(s).toLocaleDateString("ru-RU", { day: "numeric", month: "long" });
const LEVEL = { passed: ["Прошла всё", "pill-ok"], candidate: ["Кандидат", "pill-wait"], failed: ["Не прошла", "bg-soft text-muted"] } as const;

/** «Автопоиск»: what the night search tried, what held on data it had not seen, and the user's own «+ В торговлю». */
export function SearchPanel() {
  const [data, setData] = useState<LabSearch | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [adding, setAdding] = useState<SearchRow | null>(null);
  const [removing, setRemoving] = useState<SearchRow | null>(null);
  const load = () => api.labSearch().then((d) => { setData(d); setErr(null); }).catch((e: Error) => setErr(e.message));
  const busy = data?.run.state === "running" || !!data?.run.requested;
  useEffect(() => {
    void load();
    const t = setInterval(load, busy ? 5_000 : 60_000);
    return () => clearInterval(t);
  }, [busy]);

  if (!data) return <div className={`panel px-4 py-4 text-[12px] ${err ? "text-down" : "text-dim"}`}>{err ?? "загрузка…"}</div>;
  const r = data.report;
  const start = () => api.labSearchRun().then(load).catch((e: Error) => setErr(e.message));
  return (
    <div className="space-y-4 text-[12px] max-md:space-y-3">
      <RunBar data={data} busy={busy} onStart={start} />
      {err && <div className="panel px-4 py-3 text-down">{err}</div>}
      {r ? <Report r={r} live={data.live} onAdd={setAdding} onRemove={setRemoving} /> : (
        <div className="panel px-4 py-5 text-muted leading-relaxed">
          Поиск ещё не запускался. Он начнётся сам после ночного прогона Лаборатории.
        </div>
      )}
      {adding && r && <LabLiveDialog code={adding.code} name={adding.name}
        verdict={adding.level === "failed" ? "REJECT" : adding.level === "candidate" ? "WATCH" : "PASS"} reasons={adding.reasons}
        timeframe={adding.timeframe} all={r.symbols}
        initial={r.symbols.filter((s) => (adding.per_symbol[s] ?? 0) > 0)}
        note={`Начнёт с ${pct(data.trial_risk)} обычного риска на сделку, на Hyperliquid тоже.`}
        onSave={(syms) => api.labAdd(adding.code, undefined, syms)} onDone={load} onClose={() => setAdding(null)} />}
      {removing && <RemoveLabDialog code={removing.code} name={removing.name} onDone={load} onClose={() => setRemoving(null)} />}
    </div>
  );
}

function RunBar({ data: { run, report }, busy, onStart }: { data: LabSearch; busy: boolean; onStart: () => void }) {
  const last = report?.nights.at(-1);
  return (
    <div className="panel px-4 py-2.5 flex flex-wrap items-center gap-x-4 gap-y-1.5">
      <button className="btn bg-accent text-white" disabled={busy || !run.available} onClick={onStart}
        title={run.available ? "До часа работы, торговле не мешает" : "Сервис лаборатории не запущен"}>
        {busy ? "Ищу…" : "▶ Искать сейчас"}</button>
      {run.state === "running" ? (
        <span className="flex items-center gap-2" role="status">
          <span className="inline-block w-40 h-2 bg-soft rounded-full overflow-hidden">
            <span className="block h-full bg-accent" style={{ width: `${run.progress ?? 0}%` }} /></span>
          {run.step}
        </span>
      ) : run.requested ? <span role="status">в очереди: начнётся, когда лаборатория освободится</span>
        : run.state === "error" ? <span className="text-down">ошибка: {run.error}</span>
          : last && report && <span><span className="text-up">✓</span> {when(report.generated_at)} · {day(last.day)} испытано {last.tried}{" "}
            {plural(last.tried, "вариант", "варианта", "вариантов")}</span>}
      <span className="text-dim ml-auto">{run.available ? "каждую ночь после прогона Лаборатории" : "сервис лаборатории не отвечает"}</span>
    </div>
  );
}

function Report({ r, live, onAdd, onRemove }: {
  r: SearchReport; live: string[]; onAdd: (x: SearchRow) => void; onRemove: (x: SearchRow) => void;
}) {
  const finds = found(r);
  const rest = r.rows.filter((x) => !x.ever_found);
  const tries = r.exams + r.lab_trials;
  return (
    <>
      <div className="grid grid-cols-4 gap-4 max-xl:grid-cols-2 max-md:gap-2">
        <Tile label="Испытано вариантов" value={`${r.tried}`} sub={r.finished ? "весь список пройден" : `из ${r.total}, поиск продолжится ночью`} />
        <Tile label="Допущены к проверке" value={`${r.exams}`} sub={`лучшие по 2021–23 из ${r.qualified} годных`} />
        <Tile label="Кандидаты" value={`${count(r, "candidate")}`} sub="хороши, но могут быть удачей" />
        <Tile label="Прошли всё" value={`${count(r, "passed")}`} cls={count(r, "passed") ? "text-up" : ""} sub={`с поправкой на ${tries} ${plural(tries, "попытку", "попытки", "попыток")}`} />
      </div>

      <div className="panel px-4 py-3 text-muted leading-relaxed">
        <b className="text-text">Как отбирает.</b> Настройки выбираются только по 2021–23 годам, потом лучшие один раз проверяются на
        свечах с 2024 года. Чем больше попыток, тем выше планка: из {tries} бесполезных стратегий лучшая случайно показала бы
        Sharpe около {n2(r.rows[0]?.bar_sharpe ?? null)}. В торговлю поиск ничего не включает, это делаете вы.
      </div>

      {finds.length ? (
        <div className="grid grid-cols-2 gap-4 max-xl:grid-cols-1">
          {finds.map((x) => <Find key={x.id} x={x} r={r} live={live.includes(x.code)} onAdd={() => onAdd(x)} onRemove={() => onRemove(x)} />)}
        </div>
      ) : <div className="panel px-4 py-5 text-muted">Пока ни один вариант не удержался на новых данных. Это нормальный исход поиска.</div>}

      <SearchMap cells={r.cells} />

      {rest.length > 0 && (
        <details className="panel overflow-hidden">
          <summary className="cursor-pointer px-4 py-3 font-bold text-[13px]">Не прошли проверку: {rest.length}</summary>
          <div className="overflow-x-auto">
            <table className="grid-table">
              <thead><tr><th>Вариант</th><th>Сделок</th><th>PF</th><th>Sharpe</th><th>Просадка</th><th>Почему</th></tr></thead>
              <tbody>{rest.map((x) => (
                <tr key={x.id}><td className="font-semibold !whitespace-normal min-w-[220px]">{x.name}</td>
                  <td className="tabular-nums">{x.exam.trades}</td><td className="tabular-nums">{n2(x.exam.profit_factor)}</td>
                  <td className="tabular-nums">{n2(x.exam.sharpe)}</td><td className="tabular-nums">{pct(x.exam.max_drawdown)}</td>
                  <td className="text-muted !whitespace-normal min-w-[260px]">{x.reasons[0]}</td></tr>))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </>
  );
}

function Find({ x, r, live, onAdd, onRemove }: { x: SearchRow; r: SearchReport; live: boolean; onAdd: () => void; onRemove: () => void }) {
  const [label, cls] = LEVEL[x.level];
  const f = x.fresh;
  const facts: [string, string, string][] = [
    ["Profit factor", n2(x.exam.profit_factor), `2021–23: ${n2(x.train.profit_factor)}`],
    ["Sharpe", n2(x.exam.sharpe), `2021–23: ${n2(x.train.sharpe)}`],
    ["Просадка", pct(x.exam.max_drawdown), "при риске 1%"],
    ["Сделок", `${x.exam.trades}`, `в плюсе ${x.exam.win_rate == null ? "—" : pct(x.exam.win_rate)}`],
  ];
  return (
    <section className="panel min-w-0 flex flex-col">
      <div className="flex items-start gap-3 px-4 pt-3">
        <div className="min-w-0">
          <div className="font-bold text-[13px]">{x.name}</div>
          <div className="text-dim text-[11.5px] font-semibold mt-0.5">найдена {day(x.found_at)}</div>
        </div>
        <span className={`pill ml-auto shrink-0 ${cls}`}>{live ? "В торговле" : label}</span>
      </div>
      <Curve points={x.equity} exam={r.exam_from} />
      <div className="grid grid-cols-4 gap-2 px-4 max-md:grid-cols-2">
        {facts.map(([k, v, sub]) => <div key={k}>
          <div className="text-dim text-[11.5px] font-semibold">{k}</div>
          <div className="tabular-nums font-bold text-[15px]">{v}</div>
          <div className="text-dim text-[11px]">{sub}</div></div>)}
      </div>
      <ul className="px-4 pt-3 space-y-1 text-ink2 leading-relaxed">
        <li>Надёжность с поправкой на число попыток: <b>{x.dsr == null ? "—" : pct(x.dsr)}</b>, нужно {pct(r.min_dsr)}.</li>
        <li>В плюсе {pct(x.breadth.coins_positive)} монет; лучшая дала {pct(x.breadth.top_coin)} прибыли.</li>
        {x.twin && x.twin.corr >= 0.5 && <li>Ходит вместе с «{x.twin.name}» (связь {x.twin.corr.toFixed(2)}): риск складывается.</li>}
        <li>После находки: {f && f.trades ? <><b>{f.net_r >= 0 ? "+" : ""}{f.net_r.toFixed(1)}R</b> за {f.trades} {plural(f.trades, "сделку", "сделки", "сделок")}</>
          : "сделок ещё не было"}.</li>
        {x.level === "failed" && <li className="text-down">Потеряла место: {x.reasons[0]}.</li>}
      </ul>
      <div className="px-4 py-3 mt-auto flex justify-end">
        {live ? <button className="btn bg-panel2 border border-line" onClick={onRemove}>Убрать из торговли</button>
          : <button className="btn bg-tint text-accent" onClick={onAdd}>+ В торговлю</button>}
      </div>
    </section>
  );
}

/** Account curve by weeks: the years the settings were chosen on are grey, the exam years are coloured. */
function Curve({ points, exam }: { points: [string, number][]; exam: string }) {
  const [at, setAt] = useState<number | null>(null);
  if (points.length < 2) return null;
  const W = 560, H = 130, vals = points.map((p) => p[1]), lo = Math.min(...vals), hi = Math.max(...vals);
  const px = (i: number) => (i / (points.length - 1)) * W;
  const py = (v: number) => H - 8 - ((v - lo) / (hi - lo || 1)) * (H - 16);
  const cut = Math.max(1, points.findIndex((p) => p[0] >= exam.slice(0, 10)));
  const path = (a: number, b: number) => points.slice(a, b).map((p, i) => `${i ? "L" : "M"}${px(a + i).toFixed(1)},${py(p[1]).toFixed(1)}`).join("");
  const h = at == null ? null : points[at];
  const gain = (v: number) => { const g = v / vals[0] - 1; return `${g > 0 ? "+" : ""}${pct(g)}`; };
  return (
    <div className="px-4 pt-2 pb-1">
      <div className="flex gap-4 text-[11px] font-semibold text-muted min-h-[18px]">
        <span className="flex items-center gap-1.5"><i className="w-3 h-[2px]" style={{ background: "var(--color-faint)" }} />выбор настроек</span>
        <span className="flex items-center gap-1.5"><i className="w-3 h-[2px]" style={{ background: "var(--color-accent)" }} />проверка</span>
        <span className="ml-auto tabular-nums" aria-live="polite">{h ? `${h[0]}: ${gain(h[1])}` : `всего ${gain(vals.at(-1)!)}`}</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="w-full h-[130px]" role="img"
        aria-label={`Кривая счёта с ${points[0][0]} по ${points.at(-1)![0]}`}
        onPointerMove={(e) => { const b = e.currentTarget.getBoundingClientRect(); setAt(Math.min(points.length - 1, Math.max(0, Math.round(((e.clientX - b.left) / b.width) * (points.length - 1))))); }}
        onPointerLeave={() => setAt(null)}>
        <line x1={0} x2={W} y1={py(vals[0])} y2={py(vals[0])} stroke="var(--color-line)" vectorEffect="non-scaling-stroke" />
        <path d={path(0, cut + 1)} fill="none" stroke="var(--color-faint)" strokeWidth={2} strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
        <path d={path(cut, points.length)} fill="none" stroke="var(--color-accent)" strokeWidth={2} strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
        {at != null && <line x1={px(at)} x2={px(at)} y1={0} y2={H} stroke="var(--color-dim)" vectorEffect="non-scaling-stroke" />}
      </svg>
      <div className="flex justify-between text-[10.5px] text-dim"><span>{points[0][0].slice(0, 4)}</span><span>{points.at(-1)![0].slice(0, 4)}</span></div>
    </div>
  );
}

/** Where the search looked: the share of variants with a profit in 2021-23, per family and timeframe. */
function SearchMap({ cells }: { cells: SearchCell[] }) {
  const m = searchMap(cells);
  return (
    <section className="panel min-w-0 overflow-hidden">
      <div className="flex flex-wrap items-baseline gap-x-2 px-4 pt-3 pb-2">
        <span className="font-bold text-[13px]">Где искали</span>
        <span className="text-dim text-[11.5px] font-semibold">доля вариантов с прибылью в 2021–23; ★ есть находка</span>
      </div>
      <div className="overflow-x-auto px-4 pb-4">
        <table className="w-full border-separate border-spacing-[2px]">
          <thead><tr className="text-dim text-[11.5px]"><th className="text-left font-semibold">Семейство</th>
            {m.tfs.map((t) => <th key={t} className="font-semibold min-w-[62px]">{t}</th>)}</tr></thead>
          <tbody>{m.rows.map((row) => (
            <tr key={row.title}><td className="font-semibold pr-3 whitespace-nowrap">{row.title}</td>
              {row.cells.map((c, i) => {
                if (!c) return <td key={i} />;
                if (!c.tried) return <td key={i} className="text-center text-dim bg-soft rounded-[4px] h-7" title={`${c.variants} вариантов в очереди`}>…</td>;
                const share = (c.profitable ?? 0) / c.variants;
                return (
                  <td key={i} className="text-center tabular-nums font-semibold rounded-[4px] h-7"
                    title={`${c.title} ${c.timeframe}: в плюсе ${c.profitable} из ${c.variants}, годных ${c.qualified}, проверено ${c.exams}, находок ${c.found}`}
                    style={{ background: `color-mix(in srgb, var(--color-accent) ${Math.round(4 + share * 36)}%, var(--color-panel))` }}>
                    {pct(share)}{c.found ? " ★" : ""}</td>);
              })}
            </tr>))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
