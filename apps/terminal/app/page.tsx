"use client";

import { useDeferredValue, useEffect } from "react";
import { Header } from "@/components/Header";
import { PageHero } from "@/components/Brand";
import { AnalysisPage } from "@/components/AnalysisPage";
import { AccountsPage } from "@/components/AccountsPage";
import { HomePage } from "@/components/HomePage";
import { initTheme } from "@/lib/theme";
import { LabPage, SimulatorPage } from "@/components/LabPage";
import { BuilderPage } from "@/components/BuilderPage";
import { NewsPage } from "@/components/NewsPage";
import { TestPage } from "@/components/TestPage";
import { SettingsPage } from "@/components/SettingsPage";
import { SideNav, TEST_TFS, TfSwitch, TopNav, useViews } from "@/components/TopNav";
import { DecisionTrace } from "@/components/Agents";
import { TradeReplay } from "@/components/TradeReplay";
import { TerminalView } from "@/components/TerminalView";
import { api } from "@/lib/api";
import { useLayout } from "@/lib/layout";
import { useNotes } from "@/lib/notes";
import { useStore } from "@/lib/store";
import { hub } from "@/lib/ws";

export default function Terminal() {
  const { setPortfolio, refresh, refreshStatus, refreshAgents, onAgentAction, onOrderEvent, pushLog, setWs } =
    useStore.getState();
  const error = useStore((s) => s.error);
  const nav = useViews();
  // the menu answers a press at once; the page itself, which may be heavy, is prepared behind the old one
  const page = useDeferredValue(nav.ready ? nav.view : null);
  const focus = useStore((s) => s.chartFocus);
  useEffect(() => { if (focus) nav.setView("terminal"); }, [focus]);
  const weekFocus = useStore((s) => s.weekFocus);
  useEffect(() => { if (weekFocus) nav.setView("analysis"); }, [weekFocus]);
  useEffect(() => {
    // a tapped weekly push opens /?week=YYYY-MM-DD; the address is cleaned so that a reload does not reopen it
    const week = new URLSearchParams(window.location.search).get("week");
    if (!week) return;
    window.history.replaceState(null, "", window.location.pathname);
    if (/^\d{4}-\d{2}-\d{2}$/.test(week)) useStore.getState().setWeekFocus(week);
  }, []);

  useEffect(() => {
    initTheme();
    useLayout.getState().load();
    api.portfolio().then(setPortfolio).catch(() => {});
    void refresh();
    void refreshStatus();
    void refreshAgents();
    void useNotes.getState().load();
    const status = setInterval(refreshStatus, 3000);
    const agentsTimer = setInterval(refreshAgents, 15000);
    const offStatus = hub.onStatus(setWs);
    const unsub = hub.subscribe(["portfolio", "orders", "risk", "agents.actions"], (ch, data, kind) => {
      if (ch === "portfolio") setPortfolio(data);
      else if (ch === "agents.actions") onAgentAction(kind, data);
      else if (ch === "orders") onOrderEvent(data);
      else if (ch === "risk") {
        pushLog({ kind: "risk", tone: "warn",
          text: data.kind === "kill_switch" ? `KILL SWITCH ${data.on ? "ON" : "OFF"} · ${data.reason}` : `${data.kind} · ${data.reason ?? ""}` });
        void refreshStatus();
      }
    });
    return () => { clearInterval(status); clearInterval(agentsTimer); unsub(); offStatus(); };
  }, []);

  return (
    <div className="h-dvh flex max-md:h-auto max-md:min-h-dvh">
      <SideNav {...nav} />
      <div className="flex-1 min-w-0 flex flex-col">
      <Header openAccounts={() => nav.setView("accounts")} />
      {error && <div className="bg-down/20 text-down text-[11px] px-3 py-1">Gateway: {error}</div>}
      <TopNav {...nav} />
      {page === "home" && <div className="page-in flex-1 min-h-0 overflow-auto"><HomePage /></div>}
      {page === "accounts" && <div className="page-in flex-1 min-h-0 overflow-auto"><AccountsPage openHome={() => nav.setView("home")} /></div>}
      {page === "news" && <div className="page-in flex-1 min-h-0 overflow-auto"><NewsPage /></div>}
      {page === "settings" && <div className="page-in flex-1 min-h-0 overflow-auto"><SettingsPage open={nav.setView} /></div>}
      {page === "terminal" && (
        <TerminalView />
      )}
      {page === "analysis" && (
        <div className="page-in flex-1 min-h-0 overflow-auto">
          <AnalysisPage />
        </div>
      )}
      {page === "lab" && (
        <div className="page-in flex-1 min-h-0 overflow-auto">
          <LabPage />
        </div>
      )}
      {page === "simulator" && <div className="page-in flex-1 min-h-0 overflow-auto"><SimulatorPage /></div>}
      {page === "builder" && (
        <div className="page-in flex-1 min-h-0 overflow-auto">
          <PageHero index="III.02" crumb="КОНСТРУКТОР / МОИ СТРАТЕГИИ" title="Конструктор стратегий" tail=" · без кода" />
          <div className="pt-3"><BuilderPage /></div>
        </div>
      )}
      {page?.startsWith("test:") && (
        <div className="page-in flex-1 min-h-0 overflow-auto">
          <PageHero index={`IV.${String(TEST_TFS.indexOf(page.slice(5) as never) + 1).padStart(2, "0")}`}
            crumb={`ТЕСТЫ / ТАЙМФРЕЙМ ${page.slice(5).toUpperCase()}`} title={`Тест ${page.slice(5)}`}
            tail=", все стратегии на одном таймфрейме"><TfSwitch tf={page.slice(5)} open={nav.open} /></PageHero>
          <div className="px-6 pb-6 max-md:px-2"><TestPage tf={page.slice(5)} /></div>
        </div>
      )}
      </div>
      <TradeReplay />
      <DecisionTrace />
    </div>
  );
}
