"use client";

import { useEffect, useMemo, useState } from "react";
import { CoinLink } from "@/components/CoinLink";
import { PageHero } from "@/components/Brand";
import { api } from "@/lib/api";
import { useStore } from "@/lib/store";
import type { NewsFeed } from "@/lib/types";
import { slide } from "@/lib/motion";

/** Words in a headline that point to a coin we trade (base symbol → lower-case keywords). */
const COIN_WORDS: Record<string, string[]> = {
  BTC: ["bitcoin", "btc"], ETH: ["ethereum", "ether", "eth"], SOL: ["solana", "sol"], XRP: ["xrp", "ripple"],
  DOGE: ["dogecoin", "doge"], BNB: ["bnb", "binance coin"], LTC: ["litecoin", "ltc"], ZEC: ["zcash", "zec"],
  LINK: ["chainlink"], TAO: ["bittensor", "tao"], HYPE: ["hyperliquid"], ENA: ["ethena"],
  NEAR: ["near protocol"], WLD: ["worldcoin", "world network", "wld"], "1000PEPE": ["pepe"],
  ADA: ["cardano", "ada"], SUI: ["sui"], AAVE: ["aave"], INJ: ["injective", "inj"], UNI: ["uniswap"],
  AVAX: ["avalanche", "avax"], ONDO: ["ondo"], XLM: ["stellar", "xlm"], FIL: ["filecoin"],
  HBAR: ["hedera", "hbar"], ARB: ["arbitrum"],
};

function coinsIn(title: string, bases: string[]): string[] {
  const t = ` ${title.toLowerCase().replace(/[^a-z0-9]+/g, " ")} `;
  return bases.filter((b) => (COIN_WORDS[b] ?? [b.toLowerCase()]).some((w) => t.includes(` ${w} `)));
}

function ago(ts: string): string {
  const s = Math.max(0, (Date.now() - new Date(ts).getTime()) / 1000);
  if (s < 60) return "сейчас";
  if (s < 3600) return `${Math.floor(s / 60)} мин назад`;
  if (s < 86400) return `${Math.floor(s / 3600)} ч назад`;
  return `${Math.floor(s / 86400)} д назад`;
}

const STANCE: Record<string, [string, string]> = {
  long: ["позитив", "pill-ok"], short: ["негатив", "pill-no"], neutral: ["нейтрально", "pill-off"],
  block: ["блок входов", "pill-no"], info: ["инфо", "pill-off"],
};

/** «Новости»: the RSS feed the News Agent reads, with the coins each headline mentions (click opens the chart). */
export function NewsPage() {
  const [feed, setFeed] = useState<NewsFeed | null>(null);
  const [source, setSource] = useState("all");
  const [coin, setCoin] = useState("all");
  const [query, setQuery] = useState("");
  const instruments = useStore((s) => s.instruments);
  const agent = useStore((s) => s.agents.find((a) => a.code === "news"));

  useEffect(() => {
    const load = () => api.news().then(setFeed).catch(() => {});
    void load();
    const t = setInterval(load, 60_000);
    return () => clearInterval(t);
  }, []);

  const bases = useMemo(() => {
    const fromServer = [...new Set(instruments.filter((i) => i.venue === "bybit").map((i) => i.symbol.replace(/USDT$/, "")))];
    return fromServer.length ? fromServer : Object.keys(COIN_WORDS);
  }, [instruments]);
  const items = useMemo(() => (feed?.items ?? []).map((n) => ({ ...n, coins: coinsIn(n.title, bases) })), [feed, bases]);
  const sources = [...new Set(items.map((n) => n.source))].sort();
  const mentioned = [...new Set(items.flatMap((n) => n.coins))];
  const counts = new Map(mentioned.map((c) => [c, items.filter((n) => n.coins.includes(c)).length]));
  mentioned.sort((a, b) => (counts.get(b) ?? 0) - (counts.get(a) ?? 0));
  const q = query.trim().toLowerCase();
  const rows = items.filter((n) => (source === "all" || n.source === source) && (coin === "all" || n.coins.includes(coin))
    && (!q || n.title.toLowerCase().includes(q)));
  const stance = agent?.last ? STANCE[agent.last.stance] ?? [agent.last.stance, "pill-off"] : null;

  return (
    <div className="flex flex-col min-h-full">
      <PageHero index="V.01" crumb="НОВОСТИ / RSS / NEWS AGENT" title="Новости" tail=" · что читает News Agent" />
      <div className="grid grid-cols-[minmax(0,1fr)_320px] gap-5 px-6 pb-6 items-start max-xl:grid-cols-1 max-md:px-2 max-md:gap-3">
        <section className="panel overflow-hidden min-w-0">
          <div className="flex items-center gap-3 flex-wrap px-4 py-3 border-b border-line max-md:px-2">
            <input className="input !w-64 max-md:!w-full" placeholder="Поиск по заголовкам" value={query}
              onChange={(e) => setQuery(e.target.value)} />
            <div className="flex bg-soft rounded-[9px] p-[3px] text-[12px] font-semibold overflow-x-auto max-w-full">
              {["all", ...sources].map((s) => (
                <button key={s} onClick={() => setSource(s)}
                  ref={s === source ? slide : undefined} className={`px-2.5 py-1 rounded-[7px] whitespace-nowrap ${s === source ? "seg-on" : "text-muted hover:text-text"}`}>
                  {s === "all" ? `Все ${items.length}` : s}
                </button>
              ))}
            </div>
          </div>
          {!feed ? <div className="p-6 text-dim">загрузка…</div> : rows.length === 0 ? (
            <div className="p-8 text-center text-dim">
              {items.length === 0 ? "лент нет: сервис агентов не запущен или источники недоступны" : "по фильтру ничего не найдено"}
            </div>
          ) : (
            <ul>
              {rows.map((n) => (
                <li key={n.url + n.ts} className="px-4 py-3 border-b border-line last:border-0 hover:bg-panel2 max-md:px-2">
                  <div className="flex items-center gap-2 text-[11.5px] text-dim font-semibold">
                    <span className="chip">{n.source}</span>
                    <span>{ago(n.ts)}</span>
                    <span className="tabular-nums">{new Date(n.ts).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}</span>
                  </div>
                  <a href={n.url} target="_blank" rel="noreferrer"
                    className="block mt-1 text-[14px] font-semibold leading-snug hover:text-accent">{n.title}</a>
                  {n.coins.length > 0 && (
                    <div className="flex gap-1.5 mt-1.5 flex-wrap">
                      {n.coins.map((c) => (
                        <CoinLink key={c} symbol={`${c}USDT`} className="chip !font-bold text-accent !no-underline">{c} ↗</CoinLink>
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
        <aside className="space-y-4 min-w-0">
          <div className="panel p-4">
            <div className="text-[14px] font-bold">News Agent</div>
            <div className="text-[12px] text-dim mt-0.5">{agent?.role ?? "Блокирует входы вокруг важных событий и учитывает новостной фон."}</div>
            {agent?.last ? (
              <div className="mt-3 space-y-2">
                <div className="flex items-center gap-2 text-[12px]">
                  {stance && <span className={`pill ${stance[1]}`}>{stance[0]}</span>}
                  <span className="text-dim">{ago(agent.last.ts)}</span>
                </div>
                <div className="text-[12.5px] leading-snug">{agent.last.rationale}</div>
              </div>
            ) : <div className="mt-3 text-[12px] text-dim">ещё не высказывался</div>}
            {agent && !agent.llm_enabled && <div className="mt-3 text-[11.5px] text-warn">без LLM: оценка по ключевым словам</div>}
          </div>
          <div className="panel p-4">
            <div className="text-[14px] font-bold">Монеты в новостях</div>
            <div className="text-[12px] text-dim mt-0.5">клик — фильтр, ↗ — график</div>
            {mentioned.length === 0 ? <div className="mt-3 text-[12px] text-dim">в заголовках нет наших монет</div> : (
              <div className="mt-3 space-y-1">
                <button onClick={() => setCoin("all")}
                  className={`w-full flex justify-between px-2.5 py-1.5 rounded-[8px] text-[12.5px] font-semibold ${coin === "all" ? "bg-tint text-accent" : "hover:bg-panel2"}`}>
                  <span>Все</span><span className="tabular-nums">{items.length}</span>
                </button>
                {mentioned.map((c) => (
                  <div key={c} className={`flex items-center rounded-[8px] ${coin === c ? "bg-tint" : "hover:bg-panel2"}`}>
                    <button onClick={() => setCoin(coin === c ? "all" : c)}
                      className={`flex-1 flex justify-between px-2.5 py-1.5 text-[12.5px] font-semibold ${coin === c ? "text-accent" : ""}`}>
                      <span>{c}</span><span className="tabular-nums text-dim">{counts.get(c)}</span>
                    </button>
                    <CoinLink symbol={`${c}USDT`} className="px-2.5 text-dim !no-underline">↗</CoinLink>
                  </div>
                ))}
              </div>
            )}
          </div>
          {feed && (
            <div className="text-[11.5px] text-dim px-1">
              {feed.ts ? `обновлено ${new Date(feed.ts).toLocaleTimeString("ru-RU")}` : ""}
              {feed.failed.length > 0 && <span className="text-warn"> · недоступны: {feed.failed.join(", ")}</span>}
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
