"use client";

import {
  CandlestickSeries, ColorType, CrosshairMode, LineSeries, LineStyle, LineType, createChart, createSeriesMarkers,
  type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type Time, type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { CHART_FONT, applyChartFont } from "@/lib/chartFont";
import { pnlClass, price as fmtPrice, signed } from "@/lib/format";
import { useNotes } from "@/lib/notes";
import { barOf, levelsByBar, resultAt, startBar } from "@/lib/replay";
import { useStore } from "@/lib/store";
import { C, chartColors, useTheme } from "@/lib/theme";
import type { ReplayEvent, ReplayReason, TradeReplay as Replay } from "@/lib/types";
import { NoteEditor } from "./TradeNote";
import { leaving, slide } from "@/lib/motion";

const SPEEDS = [1, 2, 4] as const;
const BARS_PER_S = 4;
const AGENT_NAME: Record<string, string> = {
  market_analyst: "Market Analyst", entry: "Entry", scalper: "Scalper", news: "News", hedge: "Hedge", strategy: "Strategy",
  positioning: "Positioning", session: "Session", portfolio: "Portfolio",
};
const DOT: Record<ReplayEvent["kind"], string> = {
  signal: "bg-accent", entry: "bg-accent", add: "bg-accent", reduce: "bg-warn", stop: "bg-down", target: "bg-up", exit: "bg-text",
};
const pad = (n: number) => String(n).padStart(2, "0");
const local = (s: number) => { const d = new Date(s * 1000); return `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const when = (iso: string) => local(new Date(iso).getTime() / 1000);
const rText = (r: number | null) => (r === null ? "" : `${signed(r, 2)}R`);
const lasted = (from: string, to: string | null) => {
  const m = Math.round(((to ? new Date(to).getTime() : Date.now()) - new Date(from).getTime()) / 60_000);
  return m < 60 ? `${m} мин` : m < 2880 ? `${Math.floor(m / 60)} ч ${m % 60} мин` : `${(m / 1440).toFixed(1)} дн`;
};

/** One trade played back candle by candle, with the reasons for the entry and the exit and the owner's note. */
export function TradeReplay() {
  const id = useNotes((s) => s.replay);
  return id ? <Dialog key={id} id={id} /> : null;
}

function Dialog({ id }: { id: string }) {
  const close = () => useNotes.getState().openReplay(null);
  const [d, setD] = useState<Replay | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tf, setTf] = useState<string | undefined>();
  const [cursor, setCursor] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1);
  const last = d ? d.candles.length - 1 : 0;

  useEffect(() => {
    let live = true;
    setErr(null); setPlaying(false);
    api.tradeReplay(id, tf).then((x) => { if (live) { setD(x); setCursor(Math.max(0, x.candles.length - 1)); } })
      .catch((e) => { if (live) setErr((e as Error).message); });
    return () => { live = false; };
  }, [id, tf]);

  useEffect(() => {
    if (!playing) return;
    const t = setInterval(() => setCursor((c) => Math.min(last, c + 1)), 1000 / (BARS_PER_S * speed));
    return () => clearInterval(t);
  }, [playing, speed, last]);
  useEffect(() => { if (playing && cursor >= last) setPlaying(false); }, [playing, cursor, last]);

  const play = () => {
    if (!d?.candles.length) return;
    if (!playing && cursor >= last) setCursor(startBar(d));
    setPlaying(!playing);
  };
  const go = (to: number) => { setPlaying(false); setCursor(Math.max(0, Math.min(last, to))); };

  const keys = useRef<(e: KeyboardEvent) => void>(() => {});
  keys.current = (e) => {
    if (useStore.getState().openDecision) return;  // the decision trace is open on top
    if (e.key === "Escape") return close();
    if ((e.target as HTMLElement).closest?.("input, textarea, select, button")) return;
    if (e.key === " ") { e.preventDefault(); play(); }
    else if (e.key === "ArrowRight") { e.preventDefault(); go(cursor + 1); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); go(cursor - 1); }
  };
  useEffect(() => {
    const on = (e: KeyboardEvent) => keys.current(e);
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);

  const t = d?.trade;
  const now = d ? resultAt(d, cursor) : null;
  return (
    <div ref={leaving} className="overlay fixed inset-0 bg-[#0f172955] backdrop-blur-[3px] z-40 flex items-center justify-center" onClick={close}>
      <div role="dialog" aria-modal="true" aria-label="Повтор сделки" onClick={(e) => e.stopPropagation()}
        className="panel !bg-bg w-[1240px] max-w-[calc(100vw-32px)] h-[min(820px,92dvh)] flex flex-col overflow-hidden max-md:max-w-none max-md:w-full max-md:h-dvh max-md:!rounded-none max-md:!border-0">
        <div className="panel-title flex-wrap !gap-x-3 !gap-y-1 bg-panel">
          <span className="text-[14px] max-md:hidden">Повтор сделки</span>
          {t && <>
            <span className="mono">{t.symbol}</span>
            <span className={`pill ${t.side === "buy" ? "pill-ok" : "pill-no"}`}>{t.side === "buy" ? "LONG" : "SHORT"}</span>
            <span className="chip">{t.strategy ?? "вручную"}</span>
            {t.closed_at
              ? <b className={`mono ${pnlClass(t.net_pnl)}`}>{signed(t.net_pnl)} USDT{t.r !== null && ` · ${rText(Number(t.r))}`}</b>
              : <span className="pill pill-run">открыта</span>}
            <span className="text-dim font-semibold max-md:hidden">{when(t.opened_at)} → {t.closed_at ? when(t.closed_at) : "сейчас"} · {lasted(t.opened_at, t.closed_at)}</span>
          </>}
          <button className="ml-auto text-dim hover:text-text px-1" onClick={close} aria-label="Закрыть">✕</button>
        </div>
        {!d ? <div className="p-6 text-dim">{err ? `не загрузилось: ${err}` : "загрузка…"}</div> : (
          <div className="flex-1 min-h-0 grid grid-cols-[minmax(0,1fr)_380px] max-md:block max-md:overflow-auto">
            <div className="flex flex-col min-h-0 min-w-0 bg-panel border-r border-line max-md:h-[56dvh] max-md:border-r-0 max-md:border-b">
              <div className="relative flex-1 min-h-0">
                {d.candles.length > 0 ? <Chart d={d} cursor={cursor} />
                  : <div className="absolute inset-0 flex items-center justify-center text-dim px-6 text-center">Свечей за время этой сделки в базе нет, поэтому показать её на графике нельзя. Причины и ход сделки справа.</div>}
              </div>
              {d.candles.length > 0 && (
                <div className="border-t border-line px-3 py-2">
                  <input type="range" min={0} max={last} value={cursor} onChange={(e) => go(Number(e.target.value))}
                    className="w-full accent-accent block !p-0" aria-label="Момент сделки" aria-valuetext={local(d.candles[cursor].time)} />
                  <div className="flex items-center gap-1.5 mt-1.5 flex-wrap">
                    <Ctl label="К началу" onClick={() => go(startBar(d))}>⏮</Ctl>
                    <Ctl label="Свеча назад" onClick={() => go(cursor - 1)}>‹</Ctl>
                    <button className="btn bg-accent text-white min-w-[92px]" onClick={play}>{playing ? "❚❚ Пауза" : "▶ Играть"}</button>
                    <Ctl label="Свеча вперёд" onClick={() => go(cursor + 1)}>›</Ctl>
                    <Ctl label="К концу" onClick={() => go(last)}>⏭</Ctl>
                    <Seg items={SPEEDS.map((s) => [s, `${s}×`])} value={speed} onChange={setSpeed} label="Скорость" />
                    <Seg items={d.tfs.map((x) => [x, x])} value={d.tf} onChange={setTf} label="Таймфрейм" />
                    <span className="ml-auto mono text-[11.5px] text-dim">{local(d.candles[cursor].time)}
                      {now ? <b className={`ml-2 ${pnlClass(now.usdt)}`} title="Результат на этот момент, без комиссий">{signed(now.usdt)} USDT{now.r !== null && ` · ${rText(now.r)}`}</b>
                        : <span className="ml-2">до входа</span>}</span>
                  </div>
                  {err && <div className="text-down text-[11px] mt-1">не загрузилось: {err}</div>}
                  {!d.covered && <div className="text-warn text-[11px] mt-1">В базе есть не все свечи этой сделки, на графике могут быть пропуски.</div>}
                </div>
              )}
            </div>
            <Story d={d} cursor={cursor} go={go} />
          </div>
        )}
      </div>
    </div>
  );
}

function Ctl({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return <button className="btn bg-panel2 border border-line !px-2.5" onClick={onClick} aria-label={label} title={label}>{children}</button>;
}

function Seg<T extends string | number>({ items, value, onChange, label }: {
  items: [T, string][]; value: T; onChange: (v: T) => void; label: string;
}) {
  return (
    <div className="flex bg-soft rounded-[8px] p-[2px] text-[11.5px]" role="group" aria-label={label}>
      {items.map(([v, text]) => (
        <button key={String(v)} onClick={() => onChange(v)} aria-pressed={v === value}
          ref={v === value ? slide : undefined} className={`px-2 py-0.5 rounded-[6px] ${v === value ? "seg-on" : "text-dim hover:text-text"}`}>{text}</button>
      ))}
    </div>
  );
}

// ---- right column: why it entered, what happened, why it closed, the note --------------------

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="px-4 py-3 border-b border-line last:border-b-0"><h3 className="font-bold text-[12.5px] mb-1.5">{title}</h3>{children}</section>;
}

function Reasons({ rows }: { rows: ReplayReason[] }) {
  return (
    <ul className="space-y-1.5">
      {rows.map((r) => (
        <li key={r.agent} className="text-[12px] text-ink2 leading-snug">
          <b className="text-text">{AGENT_NAME[r.agent] ?? r.agent}</b> <span className="text-dim mono text-[11px]">{Math.round(r.confidence * 100)}%</span> · {r.rationale}
        </li>
      ))}
    </ul>
  );
}

function Story({ d, cursor, go }: { d: Replay; cursor: number; go: (bar: number) => void }) {
  const openTrace = useStore((s) => s.setOpenDecision);
  const bars = useMemo(() => d.events.map((e) => barOf(e.ts, d.candles)), [d]);
  const x = d.excursion;
  return (
    <div className="overflow-auto min-h-0 bg-panel max-md:overflow-visible">
      {x && (
        <div className="grid grid-cols-2 gap-px bg-line border-b border-line">
          {([["Лучший момент", x.best], ["Худший момент", x.worst]] as const).map(([k, v]) => (
            <div key={k} className="bg-panel2 px-4 py-2.5" title={`цена ${fmtPrice(v.price)}, без комиссий`}>
              <div className="text-dim text-[11px] font-semibold">{k}</div>
              <div className={`mono font-bold text-[13px] ${pnlClass(v.usdt)}`}>{signed(v.usdt)}{v.r !== null && <span className="font-medium"> · {rText(v.r)}</span>}</div>
            </div>
          ))}
        </div>
      )}
      <Block title="Почему вошли">
        {d.entry.summary === null ? <p className="text-[12px] text-dim">Сделку открыли вручную, решения роя по ней нет.</p> : <>
          <p className="text-[12.5px] font-semibold leading-snug mb-2">{d.entry.summary}</p>
          <Reasons rows={d.entry.for} />
          {d.entry.against.length > 0 && <>
            <div className="text-dim text-[11px] font-semibold mt-2.5 mb-1">Были против</div>
            <Reasons rows={d.entry.against} />
          </>}
          {d.trade.decision_id && <button className="mt-2 text-accent font-bold text-[12px] hover:underline"
            onClick={() => openTrace(d.trade.decision_id)}>Весь путь решения →</button>}
        </>}
      </Block>
      <Block title="Ход сделки">
        <ol className="space-y-0.5 -mx-2">
          {d.events.map((e, i) => (
            <li key={i}>
              <button onClick={() => go(bars[i])} disabled={!d.candles.length}
                className={`w-full text-left flex gap-2.5 px-2 py-1 rounded-lg enabled:hover:bg-hover ${bars[i] > cursor ? "opacity-40" : ""}`}>
                <span className={`mt-[5px] w-2 h-2 rounded-full shrink-0 ${DOT[e.kind]}`} />
                <span className="min-w-0 text-[12px] leading-snug">
                  <span className="font-semibold">{e.title}</span> <span className="text-dim mono text-[11px]">{when(e.ts)}</span>
                  {e.text && e.kind !== "exit" && e.kind !== "signal" && <span className="block text-muted">{e.text}</span>}
                </span>
              </button>
            </li>
          ))}
        </ol>
      </Block>
      <Block title={d.exit ? `Почему вышли · ${d.exit.name}` : "Почему вышли"}>
        <p className="text-[12px] text-ink2 leading-snug">{d.exit?.text ?? "Позиция ещё открыта."}</p>
      </Block>
      <Block title="Моя заметка"><NoteEditor id={d.trade.id} /></Block>
    </div>
  );
}

// ---- chart ---------------------------------------------------------------------------------

type Line = ISeriesApi<"Line">;

/** Candles up to the cursor. The later ones are blank slots, so the chart does not jump while it plays. */
function Chart({ d, cursor }: { d: Replay; cursor: number }) {
  const box = useRef<HTMLDivElement>(null);
  const refs = useRef<{ chart: IChartApi; candles: ISeriesApi<"Candlestick">; marks: ISeriesMarkersPluginApi<Time>;
    entry: Line; stop: Line; target: Line } | null>(null);
  const theme = useTheme((s) => s.theme);
  const levels = useMemo(() => levelsByBar(d), [d]);

  useEffect(() => {
    if (!box.current) return;
    const chart = createChart(box.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: C.chart }, textColor: C.dim, fontSize: 10, fontFamily: CHART_FONT, attributionLogo: false },
      grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: C.line, scaleMargins: { top: 0.1, bottom: 0.1 } },
      timeScale: { borderColor: C.line, timeVisible: true, secondsVisible: false,
        tickMarkFormatter: (t: Time) => { const s = local(t as number); return s.endsWith(" 00:00") ? s.slice(0, 5) : s.slice(6); } },
      localization: { timeFormatter: (t: Time) => local(t as number) },
    });
    const tick = Math.min(...d.candles.slice(0, 200).map((c) => c.close));
    const precision = tick >= 1000 ? 1 : tick >= 10 ? 2 : tick >= 1 ? 3 : tick >= 0.01 ? 5 : 7;
    const priceFormat = { type: "price" as const, precision, minMove: 10 ** -precision };
    const candles = chart.addSeries(CandlestickSeries, { upColor: C.up, downColor: C.down, wickUpColor: C.up, wickDownColor: C.down,
      borderVisible: false, priceLineVisible: false, lastValueVisible: false, priceFormat });
    // a level far outside the prices of the trade must not flatten the candles
    const hi = Math.max(...d.candles.map((c) => c.high)), lo = Math.min(...d.candles.map((c) => c.low));
    const near = (v: number | null) => v !== null && v <= hi + (hi - lo) && v >= lo - (hi - lo);
    const line = (color: string, style: LineStyle, title: string, key: "entry" | "stop" | "target") => {
      const inView = levels.every((l) => l[key] === null || near(l[key]));
      return chart.addSeries(LineSeries, { color, lineWidth: 2, lineStyle: style, lineType: LineType.WithSteps, title, priceFormat,
        priceLineVisible: false, crosshairMarkerVisible: false, lastValueVisible: true,
        ...(inView ? {} : { autoscaleInfoProvider: () => null }) });
    };
    refs.current = {
      chart, candles, marks: createSeriesMarkers(candles, []),
      entry: line(C.accent, LineStyle.Dashed, "вход", "entry"), stop: line(C.down, LineStyle.Solid, "стоп", "stop"),
      target: line(C.up, LineStyle.Solid, "тейк", "target"),
    };
    const cancelFont = applyChartFont(chart);
    return () => { cancelFont(); chart.remove(); refs.current = null; };
  }, [d, levels]);

  useEffect(() => {
    const r = refs.current;
    if (!r) return;
    r.chart.applyOptions(chartColors());
    r.candles.applyOptions({ upColor: C.up, downColor: C.down, wickUpColor: C.up, wickDownColor: C.down });
    r.entry.applyOptions({ color: C.accent }); r.stop.applyOptions({ color: C.down }); r.target.applyOptions({ color: C.up });
  }, [theme, d]);

  useEffect(() => {
    const r = refs.current;
    if (!r) return;
    const time = (i: number) => d.candles[i].time as UTCTimestamp;
    // the library scrolls to the newest candle on every change: put the view back where it was
    const scale = r.chart.timeScale(), view = scale.getVisibleLogicalRange();
    r.candles.setData(d.candles.map((c, i) => (i <= cursor ? { ...c, time: time(i) } : { time: time(i) })));
    for (const key of ["entry", "stop", "target"] as const) {
      r[key].setData(levels.flatMap((l, i) => (i <= cursor && l[key] !== null ? [{ time: time(i), value: l[key]! }] : [])));
    }
    const long = d.trade.side === "buy";
    const marks: SeriesMarker<Time>[] = [];
    for (const e of d.events) {
      const i = barOf(e.ts, d.candles);
      if (i > cursor) continue;
      if (e.kind === "entry" || e.kind === "add") marks.push({ time: time(i), position: long ? "belowBar" : "aboveBar",
        shape: long ? "arrowUp" : "arrowDown", color: C.accent, text: e.kind === "entry" ? "Вход" : "Добор" });
      else if (e.kind === "exit" || e.kind === "reduce") marks.push({ time: time(i), position: long ? "aboveBar" : "belowBar",
        shape: "circle", color: e.kind === "reduce" ? C.warn : Number(d.trade.net_pnl) >= 0 ? C.up : C.down,
        text: e.kind === "exit" ? `Выход · ${d.exit?.name ?? ""}` : "Часть" });
    }
    r.marks.setMarkers(marks);
    if (view) scale.setVisibleLogicalRange(view);
  }, [d, cursor, levels, theme]);

  useEffect(() => { refs.current?.chart.timeScale().fitContent(); }, [d]);
  return <div ref={box} className="absolute inset-0" />;
}
