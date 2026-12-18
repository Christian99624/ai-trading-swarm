"use client";

import { useEffect, useState } from "react";

export const TEST_TFS = ["3m", "5m", "15m", "30m", "1h", "4h"] as const;
export type View = "home" | "terminal" | "analysis" | "lab" | `test:${string}`;

const KEY = "swarm.view.v2";
const OLD_KEY = "swarm.view.v1";

/** Top-level page and the open timeframe-test tabs, kept across reloads. */
export function useViews() {
  const [view, setView] = useState<View>("home");
  const [tests, setTests] = useState<string[]>([...TEST_TFS]);
  useEffect(() => {
    try {
      // v2 added "Главная" as the start page: carry the open test tabs over, start on the new page once
      const s = JSON.parse(localStorage.getItem(KEY) ?? "null") ?? { tests: JSON.parse(localStorage.getItem(OLD_KEY) ?? "null")?.tests };
      if (s?.view) setView(s.view);
      if (Array.isArray(s?.tests)) setTests(s.tests.filter((t: string) => (TEST_TFS as readonly string[]).includes(t)));
    } catch { /* first visit */ }
  }, []);
  useEffect(() => { localStorage.setItem(KEY, JSON.stringify({ view, tests })); }, [view, tests]);

  function open(tf: string) {
    setTests((t) => (t.includes(tf) ? t : TEST_TFS.filter((x) => x === tf || t.includes(x))));
    setView(`test:${tf}`);
  }
  function close(tf: string) {
    setTests((t) => t.filter((x) => x !== tf));
    if (view === `test:${tf}`) setView("analysis");
  }
  return { view, setView, tests, open, close };
}

export function TopNav({ view, setView, tests, open, close }: ReturnType<typeof useViews>) {
  const [menu, setMenu] = useState(false);
  const closed = TEST_TFS.filter((t) => !tests.includes(t));
  const Tab = ({ v, children }: { v: View; children: React.ReactNode }) => (
    <button onClick={() => setView(v)} data-active={view === v}
      className="topnav-tab shrink-0">{children}</button>
  );
  return (
    <nav className="flex items-stretch h-10 border-b border-line bg-bg text-[11px] px-2 max-md:h-10 max-md:text-[12px] max-md:px-0">
      <div className="flex items-stretch min-w-0 overflow-x-auto no-scrollbar">
        <Tab v="home">Главная</Tab>
        <Tab v="terminal">Терминал</Tab>
        <Tab v="analysis">Анализ</Tab>
        <Tab v="lab">Лаборатория</Tab>
        <span className="w-px bg-line my-2.5 mx-2 shrink-0" />
        {tests.map((tf) => (
          <span key={tf} className="flex items-stretch shrink-0">
            <Tab v={`test:${tf}`}>Тест {tf}</Tab>
            <button title="закрыть вкладку" onClick={() => close(tf)}
              className="px-1 -ml-2 text-[#3d3d3d] hover:text-text max-md:px-2 max-md:-ml-1">×</button>
          </span>
        ))}
      </div>
      <div className="relative flex items-stretch shrink-0 max-md:border-l max-md:border-line">
        <button className="px-3 mono uppercase tracking-[.06em] text-dim hover:text-text disabled:opacity-40 whitespace-nowrap" disabled={!closed.length} onClick={() => setMenu((m) => !m)}>
          + тест
        </button>
        {menu && closed.length > 0 && (
          <div className="absolute top-10 left-0 z-30 panel p-1 flex gap-1 max-md:top-10 max-md:left-auto max-md:right-0 max-md:flex-wrap max-md:w-max max-md:max-w-[90vw]">
            {closed.map((tf) => (
              <button key={tf} className="btn bg-panel2 border border-line" onClick={() => { open(tf); setMenu(false); }}>
                {tf}
              </button>
            ))}
          </div>
        )}
      </div>
    </nav>
  );
}
