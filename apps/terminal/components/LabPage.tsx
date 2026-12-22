"use client";

import { useState } from "react";
import { PageHero } from "@/components/Brand";
import { LabPanel, Seg } from "@/components/Lab";
import { PropSimulatorPanel } from "@/components/PropSimulator";

/** «Лаборатория»: strategy tests, with the prop challenge simulator one switch away. */
export function LabPage() {
  const [tab, setTab] = useState("lab");
  const tabs = <div className="text-[12px]"><Seg items={[["lab", "Стратегии"], ["prop", "Челлендж"]]} value={tab} onChange={setTab} /></div>;
  if (tab === "prop") return <SimulatorPage>{tabs}</SimulatorPage>;
  return (
    <>
      <PageHero index="III.01" crumb="ЛАБОРАТОРИЯ / БЭКТЕСТЫ / BYBIT" title="Лаборатория" tail=", проверка стратегий на истории">{tabs}</PageHero>
      <div className="px-6 pt-3 pb-6 max-md:px-2"><LabPanel /></div>
    </>
  );
}

/** «Симулятор»: the prop challenge simulator, also opened from the menu. */
export function SimulatorPage({ children }: { children?: React.ReactNode }) {
  return (
    <>
      <PageHero index="III.03" crumb="СИМУЛЯТОР / ПРОП / TWO-STEP" title="Симулятор челленджа" tail=", прошёл бы рой на истории">{children}</PageHero>
      <div className="px-6 pt-3 pb-6 max-md:px-2"><PropSimulatorPanel /></div>
    </>
  );
}
