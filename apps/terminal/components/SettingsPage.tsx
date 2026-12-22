"use client";

import { useEffect, useState } from "react";
import { AvatarPicker } from "@/components/Avatar";
import { PageHero } from "@/components/Brand";
import { DayCard } from "@/components/DayCard";
import { DemoRisk } from "@/components/DemoRisk";
import { HyperliquidSettings } from "@/components/HyperliquidSettings";
import { NotifySettings } from "@/components/NotifyBell";
import { OwnerGuide } from "@/components/OwnerGuide";
import { PropSettings } from "@/components/PropSettings";
import { ThemeToggle, type View } from "@/components/TopNav";
import { useAccount, useAccountPoll } from "@/lib/account";
import { num } from "@/lib/format";
import { useLayout } from "@/lib/layout";
import { useMe } from "@/lib/me";
import { useStore } from "@/lib/store";
import { slide } from "@/lib/motion";

const TABS = [["settings", "Настройки"], ["guide", "Как пользоваться"]] as const;

/** «Настройки профиля» of the signed-in owner; opened from the account menu. */
export function SettingsPage({ open }: { open: (v: View) => void }) {
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("settings");
  const me = useMe((s) => s.me);
  useEffect(() => { void useMe.getState().load(); }, []);
  const pf = useStore((s) => s.portfolio);
  const hyro = useAccount((s) => s.hyro), hl = useAccount((s) => s.hl);
  useAccountPoll();
  const mini = useLayout((s) => s.navMini);
  const setMini = (navMini: boolean) => { const l = useLayout.getState(); l.set({ navMini }); l.save(); };
  return (
    <>
      <PageHero index="V.01" crumb="ПРОФИЛЬ / НАСТРОЙКИ" title="Настройки профиля">
        <div className="flex bg-soft rounded-[9px] p-[3px] text-[12.5px] font-bold" role="group" aria-label="Раздел профиля">
          {TABS.map(([k, l]) => (
            <button key={k} aria-pressed={tab === k} onClick={() => setTab(k)}
              ref={tab === k ? slide : undefined} className={`px-3 py-1 rounded-[7px] ${tab === k ? "seg-on text-accent" : "text-muted hover:text-text"}`}>{l}</button>
          ))}
        </div>
      </PageHero>
      {tab === "guide" && <div className="page-in px-6 pb-6 max-md:px-2 pt-3 max-w-[1180px]"><OwnerGuide open={open} /></div>}
      {tab === "settings" && <div className="page-in px-6 pb-6 max-md:px-2 pt-3 max-w-[1180px] grid gap-4">
      <DayCard />
      <div className="grid grid-cols-2 max-lg:grid-cols-1 gap-4 items-start">
        <div className="grid gap-4">
          <Card title="Аккаунт">
            {me && <div className="pt-2"><AvatarPicker me={me} /></div>}
            <Line label="Логин"><b>{me?.name ?? "—"}</b></Line>
            <Line label="Роль">{me ? "Владелец" : "—"}</Line>
          </Card>
          <Card title="Торговые счета">
            <Line label={pf?.mode?.includes("demo") ? "Bybit Demo" : "Paper"}><b className="tabular-nums">{pf ? `${num(pf.equity)} USDT` : "—"}</b></Line>
            <Line label="HyroTrader">{hyro?.enabled ? <b className="tabular-nums">{hyro.equity ? `${num(hyro.equity)} USDT` : "—"}</b> : <span className="text-dim">не подключён</span>}</Line>
            <Line label="Hyperliquid">{hl?.enabled && hl.address ? <b className="tabular-nums">{hl.ok && hl.equity ? `${num(hl.equity)} USDC` : "—"}</b> : <span className="text-dim">не подключён</span>}</Line>
          </Card>
          <DemoRisk />
          <PropSettings />
          <HyperliquidSettings />
          <Card title="Оформление">
            <Line label="Тема"><div className="w-[190px]"><ThemeToggle wide /></div></Line>
            <div className="max-md:hidden"><Line label="Левое меню">
              <div className="w-[190px] flex bg-soft rounded-[9px] p-[3px] text-[11.5px] font-bold" role="group" aria-label="Левое меню">
                {([[false, "Полное"], [true, "Значки"]] as const).map(([v, l]) => (
                  <button key={l} aria-pressed={mini === v} onClick={() => setMini(v)}
                    ref={mini === v ? slide : undefined} className={`flex-1 py-1 rounded-[7px] ${mini === v ? "seg-on" : "text-muted hover:text-text"}`}>{l}</button>
                ))}
              </div>
            </Line></div>
            <div className="text-[11.5px] text-dim pt-2">Сохраняется в этом браузере.</div>
          </Card>
        </div>
        <Card title="Уведомления"><div className="-mx-3"><NotifySettings /></div></Card>
      </div>
      </div>}
    </>
  );
}

export function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="panel p-5"><h2 className="font-extrabold text-[15px] mb-2">{title}</h2>{children}</section>;
}

export function Line({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="flex items-center justify-between gap-4 py-2.5 border-t border-line text-[13px]"><span className="text-muted">{label}</span>{children}</div>;
}
