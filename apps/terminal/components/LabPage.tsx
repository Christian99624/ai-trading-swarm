"use client";

import { useState } from "react";
import { PageHero } from "@/components/Brand";
import { LabPanel, Seg } from "@/components/Lab";
import { PropSimulatorPanel } from "@/components/PropSimulator";

/** «Лаборатория»: strategy tests and the prop challenge simulator. */
export function LabPage() {
  const [tab, setTab] = useState("lab");
  const prop = tab === "prop";
  return (
    <>
      <PageHero index="III.01" crumb={prop ? "ЛАБОРАТОРИЯ / ПРОП / TWO-STEP" : "ЛАБОРАТОРИЯ / БЭКТЕСТЫ / BYBIT"}
        title={prop ? "Симулятор челленджа" : "Лаборатория"}
        tail={prop ? ", прошёл бы рой на истории" : ", проверка стратегий на истории"}>
        <div className="text-[12px]"><Seg items={[["lab", "Стратегии"], ["prop", "Челлендж"]]} value={tab} onChange={setTab} /></div>
      </PageHero>
      <div className="px-6 pt-3 pb-6 max-md:px-2">{prop ? <PropSimulatorPanel /> : <LabPanel />}</div>
    </>
  );
}
