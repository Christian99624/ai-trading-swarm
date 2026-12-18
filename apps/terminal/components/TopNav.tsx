"use client";

import { useEffect, useState } from "react";
import { SwarmMark } from "./Brand";
import { useStore } from "@/lib/store";

export const TEST_TFS = ["3m", "5m", "15m", "30m", "1h", "4h"] as const;
export type View = "home" | "terminal" | "analysis" | "lab" | "news" | `test:${string}`;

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
    <nav className="hidden max-md:flex items-stretch h-10 border-b border-line bg-panel text-[12px]">
      <div className="flex items-stretch min-w-0 overflow-x-auto no-scrollbar">
        <Tab v="home">Главная</Tab>
        <Tab v="terminal">Терминал</Tab>
        <Tab v="analysis">Анализ</Tab>
        <Tab v="lab">Лаборатория</Tab>
        <Tab v="news">Новости</Tab>
        <span className="w-px bg-line my-2.5 mx-2 shrink-0" />
        {tests.map((tf) => (
          <span key={tf} className="flex items-stretch shrink-0">
            <Tab v={`test:${tf}`}>Тест {tf}</Tab>
            <button title="закрыть вкладку" onClick={() => close(tf)}
              className="px-1 -ml-2 text-[#b5bccb] hover:text-text max-md:px-2 max-md:-ml-1">×</button>
          </span>
        ))}
      </div>
      <div className="relative flex items-stretch shrink-0 max-md:border-l max-md:border-line">
        <button className="px-3 font-semibold text-dim hover:text-text disabled:opacity-40 whitespace-nowrap" disabled={!closed.length} onClick={() => setMenu((m) => !m)}>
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

/** Desktop navigation: a light sidebar with the pages, the open timeframe tests and the connection status. */
export function SideNav({ view, setView, tests, open, close }: ReturnType<typeof useViews>) {
  const venues = useStore((s) => s.venues);
  const ws = useStore((s) => s.wsConnected);
  const closed = TEST_TFS.filter((t) => !tests.includes(t));
  const Item = ({ v, icon, children }: { v: View; icon: string; children: React.ReactNode }) => (
    <button onClick={() => setView(v)} data-active={view === v} className="nav-item">
      <span className="ic" aria-hidden>{icon}</span>{children}
    </button>
  );
  const up = venues.filter((v) => v.connected).length;
  return (
    <aside className="w-[232px] shrink-0 bg-[#f7f8fb] border-r border-line flex flex-col px-3.5 py-4 overflow-y-auto max-md:hidden">
      <div className="flex items-center gap-2.5 px-2.5 py-2 rounded-[10px] bg-panel border border-line">
        <span className="w-[26px] h-[26px] rounded-[8px] grid place-items-center text-white bg-[linear-gradient(135deg,#1f5cff,#6b93ff)]">
          <SwarmMark size={15} />
        </span>
        <div className="leading-tight">
          <div className="font-extrabold text-[13.5px]">Swarm Trading</div>
          <div className="text-[10.5px] text-dim font-semibold">terminal beta</div>
        </div>
      </div>
      <div className="nav-group">Рабочее пространство</div>
      <Item v="home" icon="▦">Главная</Item>
      <Item v="terminal" icon="◫">Терминал</Item>
      <Item v="analysis" icon="∿">Анализ</Item>
      <Item v="lab" icon="⚗">Лаборатория</Item>
      <Item v="news" icon="✉">Новости</Item>
      <div className="nav-group">Тесты по таймфреймам</div>
      {tests.map((tf) => (
        <div key={tf} className="group relative">
          <Item v={`test:${tf}`} icon="◷">Тест {tf}</Item>
          <button title="закрыть вкладку" onClick={() => close(tf)}
            className="absolute right-2 top-1/2 -translate-y-1/2 px-1 text-[#b5bccb] hover:text-text opacity-0 group-hover:opacity-100">×</button>
        </div>
      ))}
      {closed.length > 0 && (
        <div className="flex flex-wrap gap-1 px-2.5 mt-1">
          {closed.map((tf) => (
            <button key={tf} onClick={() => open(tf)} className="chip hover:border-accent hover:text-accent">+ {tf}</button>
          ))}
        </div>
      )}
      <div className="mt-auto pt-4">
        <div className="p-3 rounded-xl bg-panel border border-line">
          <div className="text-[11px] text-dim font-semibold">Соединение</div>
          <div className="font-bold mt-1 flex items-center gap-1.5">
            <span className={`w-[7px] h-[7px] rounded-full ${up === venues.length && ws ? "bg-up" : "bg-warn"}`} />
            {venues.length ? `Биржи ${up}/${venues.length}` : "Биржи —"} · WS {ws ? "ok" : "нет"}
          </div>
        </div>
      </div>
    </aside>
  );
}
