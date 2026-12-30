"use client";

import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type SeriesMarkerBar,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { CHART_FONT, applyChartFont } from "@/lib/chartFont";
import { price as fmtPrice, signed, pnlClass } from "@/lib/format";
import { followerOrders, followerPosition, useAccount, useShown } from "@/lib/account";
import { useStore } from "@/lib/store";
import { TIMEFRAMES, type AgentMarker, type BybitDemoAction, type Timeframe, type Venue } from "@/lib/types";
import { hub } from "@/lib/ws";
import { C, chartColors, useTheme } from "@/lib/theme";
import { TradeMarkCard, type MarkInfo } from "./TradeMark";
import { LevelOverlay } from "./LevelOverlay";
import { useLevelDrag } from "./useLevelDrag";
import { slide } from "@/lib/motion";

const TF_SEC: Record<Timeframe, number> = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400 };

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
  const [last, setLast] = useState<{ close: number; open: number } | null>(null);
  const [status, setStatus] = useState<"loading" | "ok" | "empty" | "error">("loading");
  const instruments = useStore((s) => s.instruments);
  const positions = useStore((s) => s.positions);
  const trades = useStore((s) => s.trades);
  const theme = useTheme((s) => s.theme);
  // trade marks by id, and the one whose card is open (clicked)
  const marksRef = useRef(new Map<string, { info: MarkInfo; time: number }>());
  const [card, setCard] = useState<{ info: MarkInfo; x: number; y: number } | null>(null);
  // volume bars as drawn, so a theme change can recolour them
  const volData = useRef<{ time: UTCTimestamp; value: number; up: boolean }[]>([]);

  const symbols = useMemo(
    // all coins the platform trades (SYMBOLS on the server), majors first, the rest A–Z
    () => [...new Set(instruments.filter((i) => i.venue === cfg.venue).map((i) => i.symbol))]
      .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b)),
    [instruments, cfg.venue],
  );
  // the account picked in the header: its position, levels and trades are the ones drawn
  const shown = useShown();
  const follower = useAccount((s) => (shown === "hyro" ? s.hyro : shown === "hl" ? s.hl : null));
  const position = shown !== "main" ? (cfg.venue === "bybit" ? followerPosition(shown, follower, cfg.symbol) : undefined)
    : positions.find((p) => p.venue === cfg.venue && p.symbol === cfg.symbol);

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
      upColor: C.up, downColor: C.down, wickUpColor: C.up, wickDownColor: C.down, borderVisible: false,
    });
    const vol = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol" });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    chartRef.current = chart;
    candleRef.current = candles;
    volRef.current = vol;
    markersRef.current = createSeriesMarkers(candles, []);
    const cancelFont = applyChartFont(chart);
    // A click on a trade mark (or on its bar, for fingers) opens the card with the reason for the trade.
    const pick = (id: unknown, time: unknown) => {
      const byId = typeof id === "string" ? marksRef.current.get(id) : undefined;
      if (byId) return byId;
      if (typeof time !== "number") return undefined;
      let best: { info: MarkInfo; time: number } | undefined;
      for (const m of marksRef.current.values()) if (m.time === time) { best = m; if (m.info.type === "agent") break; }
      return best;
    };
    chart.subscribeClick((p) => {
      const hit = p.point ? pick(p.hoveredObjectId, p.time) : undefined;
      setCard(hit && p.point ? { info: hit.info, x: p.point.x, y: p.point.y } : null);
    });
    chart.subscribeCrosshairMove((p) => {
      if (box.current) box.current.style.cursor = typeof p.hoveredObjectId === "string" && marksRef.current.has(p.hoveredObjectId) ? "pointer" : "";
    });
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
      volData.current = rows.map((c) => ({ time: c.time as UTCTimestamp, value: c.volume, up: c.close >= c.open }));
      volRef.current.setData(volData.current.map((v) => ({ time: v.time, value: v.value, color: v.up ? C.upVol : C.downVol })));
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
        const vd = volData.current, v = { time: t, value: +c.volume, up: bar.close >= bar.open };
        if (vd.length && vd[vd.length - 1].time === t) vd[vd.length - 1] = v; else if (!vd.length || vd[vd.length - 1].time < t) vd.push(v);
      } catch { /* out-of-order update after reconnect: ignore */ }
      setLast({ close: bar.close, open: bar.open });
      setStatus("ok");
    });
    setCard(null);
    return () => { alive = false; unsub(); };
  }, [cfg.venue, cfg.symbol, cfg.tf]);

  // theme switch: recolour the chart in place (no reload)
  useEffect(() => {
    chartRef.current?.applyOptions(chartColors());
    candleRef.current?.applyOptions({ upColor: C.up, downColor: C.down, wickUpColor: C.up, wickDownColor: C.down });
    volRef.current?.setData(volData.current.map((v) => ({ time: v.time, value: v.value, color: v.up ? C.upVol : C.downVol })));
  }, [theme]);

  // position lines: entry + draggable SL / TP (saved to the position, execution moves them on Bybit)
  const inst = instruments.find((i) => i.venue === cfg.venue && i.symbol === cfg.symbol);
  const markNow = position?.mark ? Number(position.mark) : last?.close ?? null;
  // on Hyperliquid only the trades the swarm opened can be changed from here
  const readOnly = shown === "hl" && !follower?.positions?.find((p) => p.symbol === cfg.symbol)?.managed;
  const lv = useLevelDrag({ box, chart: chartRef, series: candleRef, position, mark: markNow,
    tick: inst?.tick_size, theme, readOnly });
  const feeTaker = Number(inst?.fee_taker ?? 0.00055);

  // agent entry/exit markers (from the decision log) and manual trades
  const markersVersion = useStore((s) => s.markersVersion);
  const [agentMarks, setAgentMarks] = useState<AgentMarker[]>([]);
  useEffect(() => {
    api.markers(cfg.venue, cfg.symbol).then(setAgentMarks).catch(() => setAgentMarks([]));
  }, [cfg.venue, cfg.symbol, markersVersion]);
  // a string, so that the 5 s account poll redraws the marks only when there is something new
  const copied = shown !== "main" && cfg.venue === "bybit" ? JSON.stringify(followerOrders(follower, cfg.symbol)) : "[]";
  useEffect(() => { setCard(null); }, [shown]);
  useEffect(() => {
    if (!markersRef.current) return;
    const mine = [...trades, ...positions].filter((p) => p.venue === cfg.venue && p.symbol === cfg.symbol
      && !p.source.startsWith("agent:"));
    // marks sit on the bar they happened in, each with an id so a click can find it
    const step = TF_SEC[cfg.tf];
    const bar = (iso: string) => (Math.floor(new Date(iso).getTime() / 1000 / step) * step) as UTCTimestamp;
    const m: SeriesMarker<Time>[] = [];
    const map = new Map<string, { info: MarkInfo; time: number }>();
    if (shown !== "main") {
      for (const a of JSON.parse(copied) as BybitDemoAction[]) {
        const buy = a.side === "Buy", entry = a.kind === "open" || a.kind === "add";
        m.push({ time: bar(a.ts), position: buy ? "belowBar" : "aboveBar",
          color: entry ? (buy ? C.up : C.down) : C.accent, shape: entry ? (buy ? "arrowUp" : "arrowDown") : "circle",
          text: `${shown === "hl" ? "HL" : "проп"} ${{ open: "вход", add: "добор", reduce: "часть", close: "выход" }[a.kind] ?? a.kind}` });
      }
      marksRef.current = map;
      markersRef.current.setMarkers(m.sort((x, y) => (x.time as number) - (y.time as number)));
      return;
    }
    const put = (id: string, info: MarkInfo, mk: SeriesMarkerBar<Time>) => {
      m.push({ ...mk, id });
      map.set(id, { info, time: mk.time as number });
    };
    for (const a of agentMarks) {
      const t = bar(a.ts);
      const long = a.side === "long";
      if (a.kind === "entry") {
        put(`a:${a.decision_id}:in`, { type: "agent", mark: a }, { time: t, position: long ? "belowBar" : "aboveBar",
          color: long ? C.up : C.down, shape: long ? "arrowUp" : "arrowDown", text: `AI ${a.strategy ?? ""}`.trim() });
      } else {
        const r = Number(a.r_multiple ?? 0);
        put(`a:${a.decision_id}:out`, { type: "agent", mark: a }, { time: t, position: long ? "aboveBar" : "belowBar",
          color: r >= 0 ? C.up : C.down, shape: "circle",
          text: `${(a.reason ?? "exit").replace("_", " ")} ${r >= 0 ? "+" : ""}${r.toFixed(2)}R` });
      }
    }
    for (const p of mine) {
      const label = p.source.startsWith("agent:") ? p.source.slice(6) : "manual";
      put(`p:${p.id}:in`, { type: "position", pos: p, kind: "entry" }, { time: bar(p.opened_at),
        position: p.side === "buy" ? "belowBar" : "aboveBar", color: p.side === "buy" ? C.up : C.down,
        shape: p.side === "buy" ? "arrowUp" : "arrowDown", text: label });
      if (p.closed_at) {
        put(`p:${p.id}:out`, { type: "position", pos: p, kind: "exit" }, { time: bar(p.closed_at), position: "inBar",
          color: C.accent, shape: "circle", text: (p.close_reason ?? "exit").replace("_", " ") });
      }
    }
    m.sort((a, b) => (a.time as number) - (b.time as number));
    marksRef.current = map;
    markersRef.current.setMarkers(m);
  }, [trades, positions, agentMarks, shown, copied, cfg.venue, cfg.symbol, cfg.tf, theme]);

  const change = last ? ((last.close - last.open) / last.open) * 100 : null;

  return (
    <div className={`panel flex flex-col min-h-0 ${active ? "!border-accent/50" : ""}`} onMouseDown={onActivate}>
      {/* narrow window: timeframes fold into a list, then the exchange, the change and the price give way */}
      <div className="@container flex items-center gap-2 px-2.5 py-1.5 border-b border-line text-[11px] max-md:flex-wrap max-md:gap-x-2 max-md:gap-y-1">
        <span className={`w-1.5 h-1.5 rounded-full ${status === "ok" ? "bg-up live-dot" : "bg-dim"}`} />
        <span className="min-w-0 text-dim text-[10.5px] tracking-[.06em] md:@max-[330px]:hidden">{cfg.venue.toUpperCase()}</span>
        <select className="bg-transparent font-medium" value={cfg.symbol}
          onChange={(e) => onChange({ ...cfg, symbol: e.target.value })}>
          {(symbols.includes(cfg.symbol) ? symbols : [cfg.symbol, ...symbols]).map((s) => <option key={s} value={s}>{s.replace(/USDT$/, "")}</option>)}
        </select>
        <select className="hidden md:@max-[370px]:block bg-transparent" aria-label="Таймфрейм" value={cfg.tf}
          onChange={(e) => onChange({ ...cfg, tf: e.target.value as Timeframe })}>
          {TIMEFRAMES.map((tf) => <option key={tf} value={tf}>{tf}</option>)}
        </select>
        <div className="flex gap-0.5 bg-soft rounded-[8px] p-[2px] md:@max-[370px]:hidden">
          {TIMEFRAMES.map((tf) => (
            <button key={tf} onClick={() => onChange({ ...cfg, tf })}
              ref={tf === cfg.tf ? slide : undefined} className={`px-1.5 rounded-[6px] max-md:px-2 max-md:py-0.5 ${tf === cfg.tf ? "seg-on" : "text-dim hover:text-text"}`}>
              {tf}
            </button>
          ))}
        </div>
        <span className="ml-auto tabular-nums md:@max-[180px]:hidden">{last ? fmtPrice(last.close) : "—"}</span>
        {change !== null && <span className={`tabular-nums md:@max-[230px]:hidden ${pnlClass(change)}`}>{signed(change)}%</span>}
      </div>
      <div className="relative flex-1 min-h-0">
        <div ref={box} className={`absolute inset-0 transition-opacity duration-200 ${status === "loading" ? "opacity-30" : ""}`} />
        {card && <TradeMarkCard info={card.info} x={card.x} y={card.y} onClose={() => setCard(null)} />}
        {status !== "ok" && (
          <div className="absolute inset-0 z-10 flex items-center justify-center text-dim pointer-events-none text-[11px]">
            {status === "loading" ? "загрузка…" : status === "empty"
              ? "нет данных: запустите market-data и дождитесь загрузки истории"
              : "gateway недоступен"}
          </div>
        )}
        {position && <LevelOverlay readOnly={readOnly} position={position} mark={markNow} feeTaker={feeTaker} {...lv} />}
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
