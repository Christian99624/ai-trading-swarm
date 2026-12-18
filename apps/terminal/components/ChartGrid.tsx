"use client";

import { useEffect, useState } from "react";
import { useStore } from "@/lib/store";
import { useIsMobile } from "@/lib/useIsMobile";
import { ChartPane, DEFAULT_PANES, type PaneConfig } from "./ChartPane";

const LAYOUTS: Record<number, string> = {
  1: "grid-cols-1 grid-rows-1",
  2: "grid-cols-2 grid-rows-1",
  4: "grid-cols-2 grid-rows-2",
  6: "grid-cols-3 grid-rows-2",
  8: "grid-cols-4 grid-rows-2",
};
/** Phones: panes stack vertically, at most 4, each tall enough to read. */
const MOBILE_LAYOUTS: Record<number, string> = {
  1: "grid-cols-1 grid-rows-1 h-[58dvh]",
  2: "grid-cols-1 grid-rows-2 h-[100dvh]",
  4: "grid-cols-1 grid-rows-4 h-[180dvh]",
};
const KEY = "swarm.panes.v2";
const MOBILE_KEY = "swarm.panes.mobile.v1";

export function ChartGrid() {
  const [count, setCount] = useState(4);
  const [panes, setPanes] = useState<PaneConfig[]>(DEFAULT_PANES);
  const [active, setActive] = useState(0);
  const select = useStore((s) => s.select);
  const mobile = useIsMobile();
  const [mCount, setMCount] = useState(1);

  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(KEY) ?? "null");
      if (saved?.panes?.length === 8) { setPanes(saved.panes); setCount(saved.count ?? 4); }
    } catch { /* ignore */ }
  }, []);
  useEffect(() => { localStorage.setItem(KEY, JSON.stringify({ panes, count })); }, [panes, count]);
  useEffect(() => {
    const n = Number(localStorage.getItem(MOBILE_KEY));
    if (MOBILE_LAYOUTS[n]) setMCount(n);
  }, []);
  useEffect(() => { localStorage.setItem(MOBILE_KEY, String(mCount)); }, [mCount]);

  const layouts = mobile ? MOBILE_LAYOUTS : LAYOUTS;
  const n = mobile ? mCount : count;
  const pick = mobile ? setMCount : setCount;

  return (
    <div className="flex flex-col min-h-0 h-full gap-2 max-md:h-auto">
      <div className="flex items-center gap-2 text-[12px] font-semibold text-dim px-1 pb-1">
        <span className="text-[14px] font-extrabold text-text mr-2">Графики</span>
        <span>Сетка</span>
        <div className="flex bg-[#f2f4f8] rounded-[9px] p-[3px]">
          {Object.keys(layouts).map((k) => (
            <button key={k} onClick={() => pick(Number(k))}
              className={`px-2.5 py-0.5 rounded-[7px] max-md:px-3 max-md:py-1 ${Number(k) === n ? "seg-on" : "text-[#6b7488] hover:text-text"}`}>
              {k}
            </button>
          ))}
        </div>
        <span className="ml-auto max-md:hidden">клик по графику выбирает монету для стакана и ордеров</span>
      </div>
      <div className={`grid gap-3 flex-1 min-h-0 max-md:flex-none ${layouts[n]}`}>
        {panes.slice(0, n).map((p, i) => (
          <ChartPane key={i} cfg={p} active={i === active}
            onActivate={() => { setActive(i); select({ venue: p.venue, symbol: p.symbol }); }}
            onChange={(c) => setPanes((ps) => ps.map((x, j) => (j === i ? c : x)))} />
        ))}
      </div>
    </div>
  );
}
