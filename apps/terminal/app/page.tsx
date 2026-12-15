"use client";

import { useEffect } from "react";
import { BottomTabs } from "@/components/BottomTabs";
import { ChartGrid } from "@/components/ChartGrid";
import { Header } from "@/components/Header";
import { OrderTicket } from "@/components/OrderTicket";
import { AgentsPanel, EventLog, OrderBookPanel } from "@/components/Panels";
import { api } from "@/lib/api";
import { useStore } from "@/lib/store";
import { hub } from "@/lib/ws";

export default function Terminal() {
  const { setPortfolio, refresh, refreshStatus, onOrderEvent, pushLog, setWs } = useStore.getState();
  const error = useStore((s) => s.error);

  useEffect(() => {
    api.portfolio().then(setPortfolio).catch(() => {});
    void refresh();
    void refreshStatus();
    const status = setInterval(refreshStatus, 3000);
    const offStatus = hub.onStatus(setWs);
    const unsub = hub.subscribe(["portfolio", "orders", "risk"], (ch, data) => {
      if (ch === "portfolio") setPortfolio(data);
      else if (ch === "orders") onOrderEvent(data);
      else if (ch === "risk") {
        pushLog({ kind: "risk", tone: "warn",
          text: data.kind === "kill_switch" ? `KILL SWITCH ${data.on ? "ON" : "OFF"} · ${data.reason}` : `${data.kind} · ${data.reason ?? ""}` });
        void refreshStatus();
      }
    });
    return () => { clearInterval(status); unsub(); offStatus(); };
  }, []);

  return (
    <div className="h-screen flex flex-col">
      <Header />
      {error && <div className="bg-down/20 text-down text-[11px] px-3 py-1">Gateway: {error}</div>}
      <main className="flex-1 min-h-0 grid grid-cols-[1fr_300px] grid-rows-[1fr_220px] gap-1 p-1">
        <ChartGrid />
        <aside className="row-span-2 flex flex-col gap-1 min-h-0 overflow-auto">
          <OrderTicket />
          <OrderBookPanel />
          <AgentsPanel />
          <EventLog />
        </aside>
        <BottomTabs />
      </main>
    </div>
  );
}
