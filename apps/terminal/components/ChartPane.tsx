"use client";

import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { CHART_FONT, applyChartFont } from "@/lib/chartFont";
import { price as fmtPrice, signed, pnlClass } from "@/lib/format";
import { useStore } from "@/lib/store";
import { TIMEFRAMES, type AgentMarker, type Timeframe, type Venue } from "@/lib/types";
import { hub } from "@/lib/ws";
import { C } from "@/lib/theme";

const UP = C.up;
const DOWN = C.down;
const ACCENT = C.accent;

const MAJORS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"];
const rank = (s: string) => (MAJORS.includes(s) ? MAJORS.indexOf(s) : MAJORS.length);

export interface PaneConfig { venue: Venue; symbol: string; tf: Timeframe }

export function ChartPane({ cfg, onChange, active, onActivate }: {
  cfg: PaneConfig; onChange: (c: PaneConfig) => void; active: boolean; onActivate: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const linesRef = useRef<IPriceLine[]>([]);
  const [last, setLast] = useState<{ close: number; open: number } | null>(null);
  const [status, setStatus] = useState<"loading" | "ok" | "empty" | "error">("loading");
  const instruments = useStore((s) => s.instruments);
  const positions = useStore((s) => s.positions);
  const trades = useStore((s) => s.trades);

  const symbols = useMemo(
    // all coins the platform trades (SYMBOLS on the server), majors first, the rest A–Z
    () => [...new Set(instruments.filter((i) => i.venue === cfg.venue).map((i) => i.symbol))]
      .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b)),
    [instruments, cfg.venue],
  );
  const position = positions.find((p) => p.venue === cfg.venue && p.symbol === cfg.symbol);

  // create chart once
  useEffect(() => {
    if (!box.current) return;
    const chart = createChart(box.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: C.chart }, textColor: C.dim, fontSize: 10,
        fontFamily: CHART_FONT, attributionLogo: false },
      grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: C.line },
      timeScale: { borderColor: C.line, timeVisible: true, secondsVisible: false },
    });
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: UP, downColor: DOWN, wickUpColor: UP, wickDownColor: DOWN, borderVisible: false,
    });
    const vol = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol" });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    chartRef.current = chart;
    candleRef.current = candles;
    volRef.current = vol;
    markersRef.current = createSeriesMarkers(candles, []);
    const cancelFont = applyChartFont(chart);
    return () => {
      cancelFont();
      chart.remove();
      chartRef.current = null;
    };
  }, []);

  // load history + live updates whenever the pane's instrument/timeframe changes
  useEffect(() => {
    let alive = true;
    setStatus("loading");
    api.candles(cfg.venue, cfg.symbol, cfg.tf, 1000).then((rows) => {
      if (!alive || !candleRef.current || !volRef.current) return;
      candleRef.current.setData(rows.map((c) => ({ ...c, time: c.time as UTCTimestamp })));
      volRef.current.setData(rows.map((c) => ({
        time: c.time as UTCTimestamp, value: c.volume, color: c.close >= c.open ? C.upVol : C.downVol })));
      chartRef.current?.timeScale().scrollToRealTime();
      const l = rows.at(-1);
      setLast(l ? { close: l.close, open: l.open } : null);
      setStatus(rows.length ? "ok" : "empty");
    }).catch(() => alive && setStatus("error"));

    const unsub = hub.subscribe([`market.candles.${cfg.venue}:${cfg.symbol}.${cfg.tf}`], (_ch, c) => {
      if (!candleRef.current || !volRef.current) return;
      const t = Math.floor(new Date(c.ts).getTime() / 1000) as UTCTimestamp;
      const bar = { time: t, open: +c.open, high: +c.high, low: +c.low, close: +c.close };
      try {
        candleRef.current.update(bar);
        volRef.current.update({ time: t, value: +c.volume, color: bar.close >= bar.open ? C.upVol : C.downVol });
      } catch { /* out-of-order update after reconnect: ignore */ }
      setLast({ close: bar.close, open: bar.open });
      setStatus("ok");
    });
    return () => { alive = false; unsub(); };
  }, [cfg.venue, cfg.symbol, cfg.tf]);

  // position lines: entry / SL / TP
  useEffect(() => {
    const s = candleRef.current;
    if (!s) return;
    linesRef.current.forEach((l) => s.removePriceLine(l));
    linesRef.current = [];
    if (!position) return;
    const add = (p: string | null, color: string, title: string, style = LineStyle.Dashed) => {
      if (!p) return;
      linesRef.current.push(s.createPriceLine({ price: Number(p), color, lineWidth: 1, lineStyle: style,
        axisLabelVisible: true, title }));
    };
    add(position.avg_entry, ACCENT, `${position.side === "buy" ? "LONG" : "SHORT"} ${position.qty}`, LineStyle.Solid);
    add(position.stop_loss, DOWN, "SL");
    add(position.take_profit, UP, "TP");
  }, [position?.id, position?.avg_entry, position?.stop_loss, position?.take_profit, position?.qty]);

  // agent entry/exit markers (from the decision log) and manual trades
  const markersVersion = useStore((s) => s.markersVersion);
  const [agentMarks, setAgentMarks] = useState<AgentMarker[]>([]);
  useEffect(() => {
    api.markers(cfg.venue, cfg.symbol).then(setAgentMarks).catch(() => setAgentMarks([]));
  }, [cfg.venue, cfg.symbol, markersVersion]);
  useEffect(() => {
    if (!markersRef.current) return;
    const mine = [...trades, ...positions].filter((p) => p.venue === cfg.venue && p.symbol === cfg.symbol
      && !p.source.startsWith("agent:"));
    const m: SeriesMarker<Time>[] = [];
    for (const a of agentMarks) {
      const t = Math.floor(new Date(a.ts).getTime() / 1000) as UTCTimestamp;
      const long = a.side === "long";
      if (a.kind === "entry") {
        m.push({ time: t, position: long ? "belowBar" : "aboveBar", color: long ? UP : DOWN,
          shape: long ? "arrowUp" : "arrowDown", text: `AI ${a.strategy ?? ""}`.trim() });
      } else {
        const r = Number(a.r_multiple ?? 0);
        m.push({ time: t, position: long ? "aboveBar" : "belowBar", color: r >= 0 ? UP : DOWN, shape: "circle",
          text: `${(a.reason ?? "exit").replace("_", " ")} ${r >= 0 ? "+" : ""}${r.toFixed(2)}R` });
      }
    }
    for (const p of mine) {
      const label = p.source.startsWith("agent:") ? p.source.slice(6) : "manual";
      m.push({ time: Math.floor(new Date(p.opened_at).getTime() / 1000) as UTCTimestamp,
        position: p.side === "buy" ? "belowBar" : "aboveBar", color: p.side === "buy" ? UP : DOWN,
        shape: p.side === "buy" ? "arrowUp" : "arrowDown", text: label });
      if (p.closed_at) {
        m.push({ time: Math.floor(new Date(p.closed_at).getTime() / 1000) as UTCTimestamp, position: "inBar",
          color: ACCENT, shape: "circle", text: (p.close_reason ?? "exit").replace("_", " ") });
      }
    }
    m.sort((a, b) => (a.time as number) - (b.time as number));
    markersRef.current.setMarkers(m);
  }, [trades, positions, agentMarks, cfg.venue, cfg.symbol]);

  const change = last ? ((last.close - last.open) / last.open) * 100 : null;

  return (
    <div className={`panel flex flex-col min-h-0 ${active ? "!border-accent/50" : ""}`} onMouseDown={onActivate}>
      <div className="flex items-center gap-2 px-2.5 py-1.5 border-b border-line text-[11px] max-md:flex-wrap max-md:gap-x-2 max-md:gap-y-1">
        <span className={`w-1.5 h-1.5 rounded-full ${status === "ok" ? "bg-up live-dot" : "bg-dim"}`} />
        <select className="bg-transparent text-dim text-[10.5px] tracking-[.06em]" value={cfg.venue}
          onChange={(e) => onChange({ ...cfg, venue: e.target.value as Venue })}>
          <option value="binance">BINANCE</option>
          <option value="bybit">BYBIT</option>
        </select>
        <select className="bg-transparent font-medium" value={cfg.symbol}
          onChange={(e) => onChange({ ...cfg, symbol: e.target.value })}>
          {(symbols.includes(cfg.symbol) ? symbols : [cfg.symbol, ...symbols]).map((s) => <option key={s} value={s}>{s.replace(/USDT$/, "")}</option>)}
        </select>
        <div className="flex gap-0.5 bg-[#f2f4f8] rounded-[8px] p-[2px]">
          {TIMEFRAMES.map((tf) => (
            <button key={tf} onClick={() => onChange({ ...cfg, tf })}
              className={`px-1.5 rounded-[6px] max-md:px-2 max-md:py-0.5 ${tf === cfg.tf ? "seg-on" : "text-dim hover:text-text"}`}>
              {tf}
            </button>
          ))}
        </div>
        <span className="ml-auto tabular-nums">{last ? fmtPrice(last.close) : "—"}</span>
        {change !== null && <span className={`tabular-nums ${pnlClass(change)}`}>{signed(change)}%</span>}
      </div>
      <div className="relative flex-1 min-h-0">
        <div ref={box} className="absolute inset-0" />
        {status !== "ok" && (
          <div className="absolute inset-0 z-10 flex items-center justify-center text-dim pointer-events-none text-[11px]">
            {status === "loading" ? "загрузка…" : status === "empty"
              ? "нет данных: запустите market-data и дождитесь загрузки истории"
              : "gateway недоступен"}
          </div>
        )}
        {position && (
          <div className="absolute left-2 top-2 text-[10px] bg-panel/90 px-1.5 py-0.5 rounded border border-line">
            <span className={position.side === "buy" ? "text-up" : "text-down"}>
              {position.side === "buy" ? "LONG" : "SHORT"} {position.qty}
            </span>{" "}
            <span className={pnlClass(position.unrealized_pnl)}>{signed(position.unrealized_pnl)} USDT</span>
          </div>
        )}
      </div>
    </div>
  );
}

export const DEFAULT_PANES: PaneConfig[] = [
  { venue: "bybit", symbol: "BTCUSDT", tf: "15m" },
  { venue: "bybit", symbol: "ETHUSDT", tf: "15m" },
  { venue: "bybit", symbol: "SOLUSDT", tf: "15m" },
  { venue: "bybit", symbol: "XRPUSDT", tf: "15m" },
  { venue: "bybit", symbol: "DOGEUSDT", tf: "5m" },
  { venue: "bybit", symbol: "BNBUSDT", tf: "5m" },
  { venue: "bybit", symbol: "BTCUSDT", tf: "1h" },
  { venue: "bybit", symbol: "ETHUSDT", tf: "1h" },
];
