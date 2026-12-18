"use client";

import { useEffect } from "react";
import { BottomTabs } from "@/components/BottomTabs";
import { ChartGrid } from "@/components/ChartGrid";
import { Header } from "@/components/Header";
import { AnalysisPage } from "@/components/AnalysisPage";
import { LabPanel } from "@/components/Lab";
import { TestPage } from "@/components/TestPage";
import { TopNav, useViews } from "@/components/TopNav";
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
    <div className="h-dvh flex flex-col max-md:h-auto max-md:min-h-dvh">
      <Header />
      {error && <div className="bg-down/20 text-down text-[11px] px-3 py-1">Gateway: {error}</div>}
      <TopNav {...nav} />
      {nav.view === "terminal" && (
        <main className="flex-1 min-h-0 grid grid-cols-[minmax(0,1fr)_300px] grid-rows-[minmax(0,1fr)_220px] gap-1 p-1
          max-md:flex max-md:flex-col max-md:flex-none">
          <ChartGrid />
          <aside className="row-span-2 flex flex-col gap-1 min-h-0 overflow-auto max-md:order-last max-md:overflow-visible">
            <ProposalsPanel />
            <OrderBookPanel />
            <AgentsPanel />
            <EventLog />
          </aside>
          <BottomTabs />
        </main>
      )}
      {nav.view === "analysis" && <div className="flex-1 min-h-0 overflow-auto"><AnalysisPage /></div>}
      {nav.view === "lab" && <div className="flex-1 min-h-0 overflow-auto"><LabPanel /></div>}
      {nav.view.startsWith("test:") && (
        <div className="flex-1 min-h-0 overflow-auto"><TestPage tf={nav.view.slice(5)} /></div>
      )}
      <DecisionTrace />
    </div>
  );
}
