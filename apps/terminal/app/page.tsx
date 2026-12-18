"use client";

import { useEffect } from "react";
import { BottomTabs } from "@/components/BottomTabs";
import { ChartGrid } from "@/components/ChartGrid";
import { Header } from "@/components/Header";
import { PageHero } from "@/components/Brand";
import { AnalysisPage } from "@/components/AnalysisPage";
import { HomePage } from "@/components/HomePage";
import { LabPanel } from "@/components/Lab";
import { TestPage } from "@/components/TestPage";
import { SideNav, TEST_TFS, TopNav, useViews } from "@/components/TopNav";
import { AgentsPanel, DecisionTrace, ProposalsPanel } from "@/components/Agents";
import { EventLog, OrderBookPanel } from "@/components/Panels";
import { api } from "@/lib/api";
import { useStore } from "@/lib/store";
import { hub } from "@/lib/ws";

export default function Terminal() {
  const { setPortfolio, refresh, refreshStatus, refreshAgents, onAgentAction, onOrderEvent, pushLog, setWs } =
    useStore.getState();
  const error = useStore((s) => s.error);
  const nav = useViews();

  useEffect(() => {
    api.portfolio().then(setPortfolio).catch(() => {});
    void refresh();
    void refreshStatus();
    void refreshAgents();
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
      <Header />
      {error && <div className="bg-down/20 text-down text-[11px] px-3 py-1">Gateway: {error}</div>}
      <TopNav {...nav} />
      {nav.view === "home" && <div className="flex-1 min-h-0 overflow-auto"><HomePage /></div>}
      {nav.view === "terminal" && (
        <main className="flex-1 min-h-0 grid grid-cols-[minmax(0,1fr)_300px] grid-rows-[minmax(0,1fr)_220px] gap-3 p-3
          max-md:flex max-md:flex-col max-md:flex-none">
          <ChartGrid />
          <aside className="row-span-2 flex flex-col gap-3 min-h-0 overflow-auto max-md:order-last max-md:overflow-visible">
            <ProposalsPanel />
            <OrderBookPanel />
            <AgentsPanel />
            <EventLog />
          </aside>
          <BottomTabs />
        </main>
      )}
      {nav.view === "analysis" && (
        <div className="flex-1 min-h-0 overflow-auto">
          <PageHero index="II.01" crumb="АНАЛИЗ / СЧЁТ / РЕШЕНИЯ РОЯ" title="Анализ" tail=", счёт и решения роя" />
          <div className="px-4 pb-6 max-md:px-0"><AnalysisPage /></div>
        </div>
      )}
      {nav.view === "lab" && (
        <div className="flex-1 min-h-0 overflow-auto">
          <PageHero index="III.01" crumb="ЛАБОРАТОРИЯ / БЭКТЕСТЫ / BYBIT" title="Лаборатория" tail=", проверка стратегий на истории" />
          <div className="px-4 pb-6 max-md:px-0"><LabPanel /></div>
        </div>
      )}
      {nav.view.startsWith("test:") && (
        <div className="flex-1 min-h-0 overflow-auto">
          <PageHero index={`IV.${String(TEST_TFS.indexOf(nav.view.slice(5) as never) + 1).padStart(2, "0")}`}
            crumb={`ТЕСТЫ / ТАЙМФРЕЙМ ${nav.view.slice(5).toUpperCase()}`} title={`Тест ${nav.view.slice(5)}`}
            tail=", все стратегии на одном таймфрейме" />
          <div className="px-4 pb-6 max-md:px-0"><TestPage tf={nav.view.slice(5)} /></div>
        </div>
      )}
      </div>
      <DecisionTrace />
    </div>
  );
}
