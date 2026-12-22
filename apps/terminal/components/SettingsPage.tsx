"use client";

import { useEffect, useState } from "react";
import { PageHero } from "@/components/Brand";
import { NotifySettings } from "@/components/NotifyBell";
import { PropSettings } from "@/components/PropSettings";
import { ThemeToggle } from "@/components/TopNav";
import { useAccount, useHyroPoll } from "@/lib/account";
import { num } from "@/lib/format";
import { useLayout } from "@/lib/layout";
import { fetchMe, type Me } from "@/lib/siteApi";
import { useStore } from "@/lib/store";

/** «Настройки профиля» of the signed-in owner; opened from the account menu. */
export function SettingsPage() {
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => { void fetchMe().then(setMe); }, []);
  const pf = useStore((s) => s.portfolio);
  const hyro = useAccount((s) => s.hyro);
  useHyroPoll();
  const mini = useLayout((s) => s.navMini);
  const setMini = (navMini: boolean) => { const l = useLayout.getState(); l.set({ navMini }); l.save(); };
  return (
    <>
      <PageHero index="V.01" crumb="ПРОФИЛЬ / НАСТРОЙКИ" title="Настройки профиля" />
      <div className="px-6 pb-6 max-md:px-2 pt-3 grid grid-cols-2 max-lg:grid-cols-1 gap-4 items-start max-w-[1080px]">
        <div className="grid gap-4">
          <Card title="Аккаунт">
            <Line label="Логин"><b>{me?.name ?? "—"}</b></Line>
            <Line label="Роль">{me ? "Владелец" : "—"}</Line>
          </Card>
          <Card title="Торговые счета">
            <Line label={pf?.mode?.includes("demo") ? "Bybit Demo" : "Paper"}><b className="tabular-nums">{pf ? `${num(pf.equity)} USDT` : "—"}</b></Line>
            <Line label="HyroTrader">{hyro?.enabled ? <b className="tabular-nums">{hyro.equity ? `${num(hyro.equity)} USDT` : "—"}</b> : <span className="text-dim">не подключён</span>}</Line>
          </Card>
          <PropSettings />
          <Card title="Оформление">
            <Line label="Тема"><div className="w-[190px]"><ThemeToggle wide /></div></Line>
            <div className="max-md:hidden"><Line label="Левое меню">
              <div className="w-[190px] flex bg-soft rounded-[9px] p-[3px] text-[11.5px] font-bold" role="group" aria-label="Левое меню">
                {([[false, "Полное"], [true, "Значки"]] as const).map(([v, l]) => (
                  <button key={l} aria-pressed={mini === v} onClick={() => setMini(v)}
                    className={`flex-1 py-1 rounded-[7px] ${mini === v ? "seg-on" : "text-muted hover:text-text"}`}>{l}</button>
                ))}
              </div>
            </Line></div>
            <div className="text-[11.5px] text-dim pt-2">Сохраняется в этом браузере.</div>
          </Card>
        </div>
        <Card title="Уведомления"><div className="-mx-3"><NotifySettings /></div></Card>
      </div>
    </>
  );
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="panel p-5"><h2 className="font-extrabold text-[15px] mb-2">{title}</h2>{children}</section>;
}

function Line({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="flex items-center justify-between gap-4 py-2.5 border-t border-line text-[13px]"><span className="text-muted">{label}</span>{children}</div>;
}
