"use client";

import { useEffect, useState } from "react";
import { AccountMenu } from "./AccountMenu";
import { SwarmMark } from "./Brand";
import { useStore } from "@/lib/store";
import { api } from "@/lib/api";
import { useTheme } from "@/lib/theme";
import { useLayout } from "@/lib/layout";
import { slide } from "@/lib/motion";

/** Per-timeframe test summary for the menu: verdict counts, strategies trading on it, when it was computed. */
export interface TfStat { tf: string; pass: number; watch: number; total: number; live: number; at: string | null }
let tfCache: { at: number; p: Promise<Record<string, TfStat>> } | null = null;
function fetchTfStats(): Promise<Record<string, TfStat>> {
  if (tfCache && Date.now() - tfCache.at < 240_000) return tfCache.p;
  const p = Promise.all(TEST_TFS.map((tf) => api.labResults(tf).then((r) => {
    const c = (v: string) => r.strategies.filter((s) => s.verdict === v).length;
    const live = Object.values(r.live?.entries ?? {}).filter((e) => e.timeframe === tf).length;
    return { tf, pass: c("PASS"), watch: c("WATCH"), total: r.strategies.length, live, at: r.generated_at } as TfStat;
  }).catch(() => ({ tf, pass: 0, watch: 0, total: 0, live: 0, at: null }))))
    .then((ls) => Object.fromEntries(ls.map((x) => [x.tf, x])));
  tfCache = { at: Date.now(), p };
  return p;
}
export function useTfStats(): Record<string, TfStat> {
  const [stats, setStats] = useState<Record<string, TfStat>>({});
  useEffect(() => {
    const load = () => { void fetchTfStats().then(setStats); };
    load();
    const t = setInterval(load, 300_000);
    return () => clearInterval(t);
  }, []);
  return stats;
}

export const TEST_TFS = ["3m", "5m", "15m", "30m", "1h", "4h"] as const;
export type View = "home" | "accounts" | "terminal" | "analysis" | "lab" | "simulator" | "builder" | "news" | "settings" | `test:${string}`;

const KEY = "swarm.view.v2";
const OLD_KEY = "swarm.view.v1";

/** Top-level page and the open timeframe-test tabs, kept across reloads. */
export function useViews() {
  const [view, setView] = useState<View>("home");
  const [tests, setTests] = useState<string[]>(["15m"]);
  // false until the page of the last visit is known, so that «Главная» does not flash before it
  const [ready, setReady] = useState(false);
  useEffect(() => {
    try {
      // v2 added "Главная" as the start page: carry the open test tabs over, start on the new page once
      const s = JSON.parse(localStorage.getItem(KEY) ?? "null") ?? { tests: JSON.parse(localStorage.getItem(OLD_KEY) ?? "null")?.tests };
      // «Сегодня» was removed: a browser that last had it open starts on «Главная»
      if (s?.view && s.view !== "today") setView(s.view);
      if (Array.isArray(s?.tests)) setTests(s.tests.filter((t: string) => (TEST_TFS as readonly string[]).includes(t)));
    } catch { /* first visit */ }
    setReady(true);
  }, []);
  useEffect(() => { if (ready) localStorage.setItem(KEY, JSON.stringify({ view, tests })); }, [view, tests, ready]);

  function open(tf: string) {
    setTests((t) => [tf, ...t.filter((x) => x !== tf)]);
    setView(`test:${tf}`);
  }
  return { view, setView, tests, open, ready };
}

export function TopNav({ view, setView, tests, open }: ReturnType<typeof useViews>) {
  // plain functions, not components made on every render: those would be rebuilt each time and could not animate
  const tab = (v: View, label: string) => (
    <button ref={view === v ? slide : undefined} onClick={() => setView(v)} data-active={view === v}
      className="topnav-tab shrink-0">{label}</button>
  );
  return (
    <nav className="hidden max-md:flex items-stretch h-10 border-b border-line bg-panel text-[12px]">
      <div className="flex items-stretch min-w-0 overflow-x-auto no-scrollbar">
        {tab("home", "Главная")}
        {tab("accounts", "Счета")}
        {tab("terminal", "Терминал")}
        {tab("analysis", "Анализ")}
        {tab("lab", "Лаборатория")}
        {tab("simulator", "Симулятор")}
        {tab("builder", "Конструктор")}
        {tab("news", "Новости")}
        <button ref={view.startsWith("test:") ? slide : undefined} onClick={() => open(last(tests))} data-active={view.startsWith("test:")} className="topnav-tab shrink-0">Тесты</button>
      </div>
      <div className="ml-auto shrink-0 flex items-stretch border-l border-line">
        <AccountMenu onSettings={() => setView("settings")} compact className="pl-3" />
        <ThemeToggle className="px-3" />
      </div>
    </nav>
  );
}

/** Desktop navigation: a light sidebar with the pages, the open timeframe tests and the connection status. */
export function SideNav({ view, setView, tests, open }: ReturnType<typeof useViews>) {
  const venues = useStore((s) => s.venues);
  const ws = useStore((s) => s.wsConnected);
  const mini = useLayout((s) => s.navMini);
  const toggle = () => { const l = useLayout.getState(); l.set({ navMini: !mini }); l.save(); };
  const item = (v: View, icon: string, label: string) => (
    <button ref={view === v ? slide : undefined} onClick={() => setView(v)} data-active={view === v} className="nav-item" title={mini ? label : undefined} aria-label={label}>
      <span className="ic" aria-hidden>{icon}</span>{!mini && label}
    </button>
  );
  const up = venues.filter((v) => v.connected).length;
  const allUp = up === venues.length && ws;
  const conn = `${venues.length ? `Биржи ${up}/${venues.length}` : "Биржи —"} · WS ${ws ? "ok" : "нет"}`;
  return (
    <aside className={`${mini ? "nav-mini w-[64px] px-2.5" : "nav-full w-[232px] px-3.5"} shrink-0 bg-nav border-r border-line flex flex-col py-4 overflow-y-auto max-md:hidden`}>
      <div className={`flex items-center gap-2.5 py-2 rounded-[10px] bg-panel border border-line ${mini ? "justify-center" : "px-2.5"}`}>
        <span className="w-[26px] h-[26px] rounded-[8px] grid place-items-center text-white bg-[linear-gradient(135deg,var(--color-accent),#6b93ff)]">
          <SwarmMark size={15} />
        </span>
        {!mini && <div className="leading-tight">
          <div className="font-extrabold text-[13.5px]">Swarm Trading</div>
          <div className="text-[10.5px] text-dim font-semibold">terminal beta</div>
        </div>}
        {!mini && <NavToggle mini={mini} onClick={toggle} className="ml-auto" />}
      </div>
      {mini ? <NavToggle mini={mini} onClick={toggle} className="self-center my-2" />
        : <div className="nav-group">Рабочее пространство</div>}
      {item("home", "▦", "Главная")}
      {item("accounts", "≡", "Счета")}
      {item("terminal", "◫", "Терминал")}
      {item("analysis", "∿", "Анализ")}
      {item("lab", "⚗", "Лаборатория")}
      {item("simulator", "◎", "Симулятор")}
      {item("builder", "✦", "Конструктор")}
      {item("news", "✉", "Новости")}
      <TestsMenu view={view} tests={tests} open={open} mini={mini} />
      <div className="mt-auto pt-4 space-y-2">
        {mini ? <>
          <AccountMenu onSettings={() => setView("settings")} compact className="w-full" />
          <ThemeToggle className="block w-full py-1.5" />
          <div className="py-3 grid place-items-center rounded-xl bg-panel border border-line" title={conn}>
            <span className={`w-[9px] h-[9px] rounded-full ${allUp ? "bg-up" : "bg-warn"}`} role="img" aria-label={conn} />
          </div>
        </> : <>
        <AccountMenu onSettings={() => setView("settings")} />
        <ThemeToggle wide />
        <div className="p-3 rounded-xl bg-panel border border-line">
          <div className="text-[11px] text-dim font-semibold">Соединение</div>
          <div className="font-bold mt-1 flex items-center gap-1.5">
            <span className={`w-[7px] h-[7px] rounded-full ${allUp ? "bg-up" : "bg-warn"}`} />
            {conn}
          </div>
        </div>
        </>}
      </div>
    </aside>
  );
}

function NavToggle({ mini, onClick, className }: { mini: boolean; onClick: () => void; className: string }) {
  const label = mini ? "Развернуть меню" : "Свернуть меню";
  return (
    <button onClick={onClick} title={label} aria-label={label} aria-expanded={!mini}
      className={`w-6 h-6 rounded-[7px] text-[15px] leading-none text-dim hover:text-text hover:bg-soft ${className}`}>{mini ? "»" : "«"}</button>
  );
}

/** Tests in the sidebar: one item, with the timeframe switch under it (a dot marks a timeframe with a PASS or a live strategy). */
function TestsMenu({ view, tests, open, mini }: Pick<ReturnType<typeof useViews>, "view" | "tests" | "open"> & { mini: boolean }) {
  const stats = useTfStats();
  const cur = view.startsWith("test:") ? view.slice(5) : null;
  if (mini) {
    return (
      <button ref={cur ? slide : undefined} onClick={() => open(cur ?? last(tests))} data-active={!!cur} className="nav-item" title="Тесты по ТФ" aria-label="Тесты по ТФ">
        <span className="ic" aria-hidden>◷</span>
      </button>
    );
  }
  return (
    <>
      <div className="nav-group">Тесты</div>
      <button ref={cur ? slide : undefined} onClick={() => open(cur ?? last(tests))} data-active={!!cur} className="nav-item">
        <span className="ic" aria-hidden>◷</span>Тесты по ТФ
        {cur && <span className="ml-auto text-[11px] font-bold text-accent">{cur}</span>}
      </button>
      <div className="mx-2.5 mt-1 flex gap-0.5 bg-soft rounded-[9px] p-[3px] text-[11px] font-bold">
        {TEST_TFS.map((tf) => {
          const st = stats[tf];
          return (
            <button key={tf} onClick={() => open(tf)} title={st ? `PASS ${st.pass} · WATCH ${st.watch}` : ""}
              ref={cur === tf ? slide : undefined} className={`relative flex-1 py-1 rounded-[7px] ${cur === tf ? "seg-on text-accent" : "text-muted hover:text-text"}`}>
              {tf}
              {st && (st.pass > 0 || st.live > 0) && <span className="absolute top-0.5 right-0.5 w-1.5 h-1.5 rounded-full bg-up" />}
            </button>
          );
        })}
      </div>
      <div className="px-2.5 mt-1.5 text-[10.5px] text-dim font-semibold"><span className="text-up">●</span> есть PASS или стратегия в торговле</div>
    </>
  );
}

/** The timeframe test opened last (kept first in `tests`), 15m by default. */
const last = (tests: string[]) => tests[0] ?? "15m";

/** The timeframe switch at the top of a test page. */
export function TfSwitch({ tf, open }: { tf: string; open: (tf: string) => void }) {
  const stats = useTfStats();
  return (
    <div className="flex bg-soft rounded-[9px] p-[3px] text-[12.5px] font-bold">
      {TEST_TFS.map((t) => {
        const st = stats[t];
        return (
          <button key={t} onClick={() => open(t)} title={st ? `PASS ${st.pass} · WATCH ${st.watch} · в торговле ${st.live}` : ""}
            ref={t === tf ? slide : undefined} className={`relative px-3 py-1 rounded-[7px] ${t === tf ? "seg-on text-accent" : "text-muted hover:text-text"}`}>
            {t}
            {st && (st.pass > 0 || st.live > 0) && <span className="absolute top-0.5 right-0.5 w-1.5 h-1.5 rounded-full bg-up" />}
          </button>
        );
      })}
    </div>
  );
}

/** Light / dark switch. The choice is kept in this browser; until then the device setting decides. */
export function ThemeToggle({ wide = false, className = "" }: { wide?: boolean; className?: string }) {
  const theme = useTheme((s) => s.theme);
  const setTheme = useTheme((s) => s.setTheme);
  if (!wide) {
    return (
      <button onClick={() => setTheme(theme === "dark" ? "light" : "dark")} className={`text-[15px] text-dim hover:text-text ${className}`}
        title={theme === "dark" ? "Светлая тема" : "Тёмная тема"} aria-label="Сменить тему">{theme === "dark" ? "☀" : "☾"}</button>
    );
  }
  return (
    <div className="flex bg-soft rounded-[9px] p-[3px] text-[11.5px] font-bold" role="group" aria-label="Тема">
      {([["light", "☀ Светлая"], ["dark", "☾ Тёмная"]] as const).map(([t, l]) => (
        <button key={t} onClick={() => setTheme(t)} ref={theme === t ? slide : undefined} className={`flex-1 py-1 rounded-[7px] ${theme === t ? "seg-on" : "text-muted hover:text-text"}`}>{l}</button>
      ))}
    </div>
  );
}
