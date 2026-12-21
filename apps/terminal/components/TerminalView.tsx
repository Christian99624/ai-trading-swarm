"use client";

import { useEffect, useRef } from "react";
import { AgentsPanel, ProposalsPanel } from "@/components/Agents";
import { BottomTabs } from "@/components/BottomTabs";
import { ChartGrid } from "@/components/ChartGrid";
import { EventLog, SideRail } from "@/components/Panels";
import { BOTTOM, CHARTS_MIN, GAP, PHONE_MIN, SIDE, clamp, useLayout } from "@/lib/layout";
import { useIsMobile } from "@/lib/useIsMobile";
import { Splitter } from "./Splitter";

/** «Терминал»: charts, positions under them and the side rail, with draggable borders between the windows. */
export function TerminalView() {
  const mobile = useIsMobile();
  const { side, bottom, phoneBottom, load, set, save } = useLayout();
  const rail = useRef<HTMLElement>(null);
  const tabs = useRef<HTMLDivElement>(null);
  useEffect(load, []);

  // The room the windows share is measured at the press, so a size saved on a bigger screen drags from what is seen.
  const room = (axis: "w" | "h") => {
    const m = tabs.current!.parentElement!, s = getComputedStyle(m);
    return (axis === "w" ? m.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight)
      : m.clientHeight - parseFloat(s.paddingTop) - parseFloat(s.paddingBottom)) - GAP - CHARTS_MIN[axis];
  };
  const track = (v: number, min: number, charts: number) => `max(${min}px, min(${v}px, 100% - ${charts + GAP}px))`;

  return (
    <main className="flex-1 min-h-0 grid gap-3 px-6 py-4 max-md:flex max-md:flex-col max-md:flex-none"
      style={{
        gridTemplateColumns: `minmax(0,1fr) ${track(side ?? SIDE.def, SIDE.min, CHARTS_MIN.w)}`,
        gridTemplateRows: `minmax(0,1fr) ${track(bottom ?? BOTTOM.def, BOTTOM.min, CHARTS_MIN.h)}`,
      }}>
      <ChartGrid />
      <aside ref={rail} className="relative row-span-2 min-h-0 max-md:order-last">
        {!mobile && (
          <Splitter dir="x" label="Ширина правой панели" className="absolute inset-y-0 -left-3 w-3" onEnd={save}
            onReset={() => { set({ side: null }); save(); }}
            onStart={() => {
              const w = rail.current!.offsetWidth, max = room("w");
              return (d) => set({ side: clamp(w - d, SIDE.min, max) });
            }} />
        )}
        <SideRail proposals={<ProposalsPanel />} agents={<AgentsPanel />} log={<EventLog under />} />
      </aside>
      <div ref={tabs} className="relative min-h-0 min-w-0 max-md:shrink-0" style={mobile && phoneBottom ? { height: phoneBottom } : undefined}>
        {!mobile && (
          <Splitter dir="y" label="Высота панели позиций" className="absolute inset-x-0 -top-3 h-3" onEnd={save}
            onReset={() => { set({ bottom: null }); save(); }}
            onStart={() => {
              const h = tabs.current!.offsetHeight, max = room("h");
              return (d) => set({ bottom: clamp(h - d, BOTTOM.min, max) });
            }} />
        )}
        <BottomTabs sized={mobile && phoneBottom !== null} />
      </div>
      {mobile && (
        <Splitter dir="y" label="Высота панели позиций" className="h-6 -my-3 shrink-0" onEnd={save}
          onReset={() => { set({ phoneBottom: null }); save(); }}
          onStart={() => {
            const h = tabs.current!.offsetHeight;
            return (d) => set({ phoneBottom: Math.max(PHONE_MIN.bottom, h + d) });
          }} />
      )}
    </main>
  );
}
