"use client";

import { Fragment, useEffect, useRef, useState } from "react";
import { useStore } from "@/lib/store";
import { useIsMobile } from "@/lib/useIsMobile";
import { GAP, GRIDS, PANE_MIN, PHONE_MIN, even, isCustom, moveBorder, useLayout } from "@/lib/layout";
import { Splitter } from "./Splitter";
import { ChartPane, DEFAULT_PANES, type PaneConfig } from "./ChartPane";
import { slide } from "@/lib/motion";

/** Phones: panes stack vertically, at most 4, each tall enough to read (default height by count). */
const PHONE_HEIGHTS: Record<number, string> = { 1: "58dvh", 2: "50dvh", 4: "45dvh" };
const KEY = "swarm.panes.v2";
const MOBILE_KEY = "swarm.panes.mobile.v1";

/** The swarm reads Bybit only: a window saved on Binance, or a coin of an old Binance trade, opens on Bybit. */
const onBybit = (p: PaneConfig): PaneConfig => ({ ...p, venue: "bybit" });

/** CSS start and length of window i on an axis split into `shares`, with GAP px between windows. */
const free = (shares: number[]) => `(100% - ${GAP * (shares.length - 1)}px)`;
const at = (shares: number[], i: number) =>
  `calc(${free(shares)} * ${shares.slice(0, i).reduce((a, b) => a + b, 0)} + ${GAP * i}px)`;
const size = (shares: number[], i: number) => `calc(${free(shares)} * ${shares[i]})`;

export function ChartGrid() {
  const [count, setCount] = useState(4);
  const [panes, setPanes] = useState<PaneConfig[]>(DEFAULT_PANES);
  const [active, setActive] = useState(0);
  const select = useStore((s) => s.select);
  const mobile = useIsMobile();
  const [mCount, setMCount] = useState(1);

  // A coin clicked elsewhere (Главная, positions, news) lands on a chart: the one already showing it, else the
  // first. `seen` is the click time already shown, saved with the layout so a reload doesn't repeat it.
  const [seen, setSeen] = useState(0);
  const focus = useStore((s) => s.chartFocus);
  function show(ps: PaneConfig[], n: number, f: NonNullable<typeof focus>): PaneConfig[] {
    const at = ps.findIndex((p, i) => i < n && p.symbol === f.symbol);
    setActive(at >= 0 ? at : 0);
    setSeen(f.n);
    select({ venue: "bybit", symbol: f.symbol });
    return at >= 0 ? ps : ps.map((x, j) => (j === 0 ? { ...x, symbol: f.symbol } : x));
  }
  useEffect(() => {
    let ps = panes, c = count, s = 0;
    try {
      const saved = JSON.parse(localStorage.getItem(KEY) ?? "null");
      if (saved?.panes?.length === 8) { ps = saved.panes.map(onBybit); c = saved.count ?? 4; s = saved.seen ?? 0; }
    } catch { /* ignore */ }
    const f = useStore.getState().chartFocus;
    if (f && f.n > s) ps = show(ps, mobile ? 1 : c, f); else setSeen(s);
    setPanes(ps); setCount(c);
  }, []);
  useEffect(() => {
    if (focus && focus.n > seen) setPanes(show(panes, mobile ? mCount : count, focus));
  }, [focus]);
  useEffect(() => { localStorage.setItem(KEY, JSON.stringify({ panes, count, seen })); }, [panes, count, seen]);
  useEffect(() => {
    const n = Number(localStorage.getItem(MOBILE_KEY));
    if (PHONE_HEIGHTS[n]) setMCount(n);
  }, []);
  useEffect(() => { localStorage.setItem(MOBILE_KEY, String(mCount)); }, [mCount]);

  const layouts = mobile ? PHONE_HEIGHTS : GRIDS;
  const n = mobile ? mCount : count;
  const pick = mobile ? setMCount : setCount;

  // window sizes: shares of the chart area on a computer, own heights on a phone
  const area = useRef<HTMLDivElement>(null);
  const layout = useLayout();
  const [nRows, nCols] = GRIDS[n];
  const rows = layout.rows[n] ?? even(nRows);
  const cols = layout.cols[n] ?? Array.from({ length: nRows }, () => even(nCols));
  const phone = layout.phonePanes[n] ?? [];
  const setCols = (r: number, v: number[]) =>
    layout.set({ cols: { ...useLayout.getState().cols, [n]: cols.map((x, j) => (j === r ? v : x)) } });
  const setPhone = (i: number, h: number | null) =>
    layout.set({ phonePanes: { ...layout.phonePanes, [n]: Array.from({ length: n }, (_, j) => (j === i ? h : phone[j] ?? null)) } });
  const box = (i: number): React.CSSProperties => {
    if (mobile) return { height: phone[i] ?? PHONE_HEIGHTS[n] };
    const r = Math.floor(i / nCols), c = i % nCols;
    return { position: "absolute", left: at(cols[r], c), width: size(cols[r], c), top: at(rows, r), height: size(rows, r) };
  };

  return (
    <div className="flex flex-col min-h-0 h-full gap-2 max-md:h-auto">
      <div className="flex items-center gap-2 text-[12px] font-semibold text-dim px-1 pb-1">
        <span className="text-[14px] font-extrabold text-text mr-2">Графики</span>
        <span>Сетка</span>
        <div className="flex bg-soft rounded-[9px] p-[3px]">
          {Object.keys(layouts).map((k) => (
            <button key={k} onClick={() => pick(Number(k))}
              ref={Number(k) === n ? slide : undefined} className={`px-2.5 py-0.5 rounded-[7px] max-md:px-3 max-md:py-1 ${Number(k) === n ? "seg-on" : "text-muted hover:text-text"}`}>
              {k}
            </button>
          ))}
        </div>
        {isCustom(layout, mobile) && (
          <button className="text-accent hover:underline whitespace-nowrap" onClick={() => layout.reset(mobile)}>Сбросить размеры</button>
        )}
        <span className="ml-auto min-w-0 truncate max-md:hidden">клик по графику выбирает монету для стакана и ордеров</span>
      </div>
      <div ref={area} className="relative flex-1 min-h-0 max-md:flex-none">
        {panes.slice(0, n).map((p, i) => (
          <Fragment key={i}>
            <div className="grid grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)]" style={box(i)}>
              <ChartPane cfg={p} active={i === active}
                onActivate={() => { setActive(i); select({ venue: p.venue, symbol: p.symbol }); }}
                onChange={(c) => setPanes((ps) => ps.map((x, j) => (j === i ? c : x)))} />
            </div>
            {mobile && (
              <Splitter dir="y" label="Высота графика" className="h-6" onEnd={layout.save}
                onReset={() => { setPhone(i, null); layout.save(); }}
                onStart={() => {
                  const h = area.current!.querySelectorAll<HTMLElement>(":scope > .grid")[i].offsetHeight;
                  return (d) => setPhone(i, Math.max(PHONE_MIN.pane, h + d));
                }} />
            )}
          </Fragment>
        ))}
        {!mobile && cols.map((shares, r) => shares.slice(1).map((_, c) => (
          <Splitter key={`c${r}:${c}`} dir="x" label="Ширина графиков" className="absolute" onEnd={layout.save}
            style={{ left: `calc(${at(shares, c + 1)} - ${GAP}px)`, width: GAP, top: at(rows, r), height: size(rows, r) }}
            onReset={() => { setCols(r, even(nCols)); layout.save(); }}
            onStart={() => {
              const w = area.current!.clientWidth - GAP * (nCols - 1);
              return (d) => setCols(r, moveBorder(shares, c, d / w, PANE_MIN.w / w));
            }} />
        )))}
        {!mobile && rows.slice(1).map((_, r) => (
          <Splitter key={`r${r}`} dir="y" label="Высота графиков" className="absolute inset-x-0" onEnd={layout.save}
            style={{ top: `calc(${at(rows, r + 1)} - ${GAP}px)`, height: GAP }}
            onReset={() => { layout.set({ rows: { ...layout.rows, [n]: even(nRows) } }); layout.save(); }}
            onStart={() => {
              const h = area.current!.clientHeight - GAP * (nRows - 1);
              return (d) => layout.set({ rows: { ...layout.rows, [n]: moveBorder(rows, r, d / h, PANE_MIN.h / h) } });
            }} />
        ))}
      </div>
    </div>
  );
}
