"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { num, price as fmtPrice } from "@/lib/format";
import { LOG_FILTERS, inFilter, type LogFilter } from "@/lib/logFilter";
import { useStore } from "@/lib/store";
import type { Book, Side } from "@/lib/types";
import { hub } from "@/lib/ws";
import { CoinVerdictCard } from "./CoinVerdictCard";
import { MarketPulsePanel, TradeTape } from "./MarketTape";
import { OrderTicket } from "./OrderTicket";
import { slide } from "@/lib/motion";

/** `onPick`: a click on a price opens the order form with it (a bid suggests LONG, an ask SHORT). */
export function OrderBookPanel({ onPick }: { onPick: (price: string, side: Side) => void }) {
  const sel = useStore((s) => s.selection);
  const [book, setBook] = useState<Book | null>(null);
  useEffect(() => {
    setBook(null);
    api.book(sel.venue, sel.symbol).then(setBook).catch(() => {});
    return hub.subscribe([`market.book.${sel.venue}:${sel.symbol}`], (_c, b) => setBook(b));
  }, [sel.venue, sel.symbol]);

  const rows = 10;
  const asks = (book?.asks ?? []).slice(0, rows).reverse();
  const bids = (book?.bids ?? []).slice(0, rows);
  const max = Math.max(1, ...[...asks, ...bids].map((l) => Number(l.qty)));
  const spread = book?.asks[0] && book?.bids[0] ? Number(book.asks[0].price) - Number(book.bids[0].price) : null;

  // plain functions, not components made on every render: those would be rebuilt with each book update
  const row = (p: string, q: string, side: "ask" | "bid") => (
    <button key={side + p} type="button" title="Поставить лимит по этой цене" onClick={() => onPick(p, side === "ask" ? "sell" : "buy")}
      className="relative flex w-full justify-between px-2 tabular-nums text-[11px] leading-[17px] hover:bg-hover">
      <div className={`book-bar absolute inset-0 ${side === "ask" ? "bg-down/15" : "bg-up/15"}`}
        style={{ transform: `scaleX(${Number(q) / max})` }} />
      <span className={`relative ${side === "ask" ? "text-down" : "text-up"}`}>{fmtPrice(p)}</span>
      <span className="relative">{num(q, 3)}</span>
    </button>
  );

  return (
    <div className="panel">
      <div className="panel-title">Стакан · {sel.symbol}</div>
      {!book ? <div className="p-3 text-dim text-[11px]">нет живого стакана</div> : (
        <div className="py-1">
          {asks.map((l) => row(l.price, l.qty, "ask"))}
          <div className="text-center text-[10px] text-dim py-0.5 border-y border-line my-0.5">
            спред {spread !== null ? fmtPrice(spread) : "—"}
          </div>
          {bids.map((l) => row(l.price, l.qty, "bid"))}
        </div>
      )}
    </div>
  );
}

const FILTER_KEY = "swarm.journal.filter";

export function EventLog({ under }: { under?: boolean } = {}) {
  const log = useStore((s) => s.log);
  const [filter, setFilter] = useState<LogFilter>("all");
  useEffect(() => {
    const saved = localStorage.getItem(FILTER_KEY);
    if (LOG_FILTERS.some(([k]) => k === saved)) setFilter(saved as LogFilter);
  }, []);
  const choose = (f: LogFilter) => { localStorage.setItem(FILTER_KEY, f); setFilter(f); };
  const rows = log.filter((e) => inFilter(e, filter));
  const tone = { up: "text-up", down: "text-down", warn: "text-warn", dim: "text-dim" } as const;
  return (
    <div className={`panel flex flex-col min-h-0 flex-1 max-md:flex-none max-md:h-80${under ? " min-h-[220px] border-t border-line" : ""}`}>
      <div className="panel-title">
        Журнал событий
        {under && <span className="ml-auto normal-case tracking-normal text-[10px] text-dim">{rows.length}</span>}
      </div>
      <div className="flex mx-2 mt-2 mb-1 p-0.5 rounded-lg bg-soft shrink-0" role="group" aria-label="Фильтр журнала">
        {LOG_FILTERS.map(([k, l]) => (
          <button key={k} aria-pressed={filter === k} onClick={() => choose(k)}
            ref={filter === k ? slide : undefined} className={`flex-1 py-0.5 text-[11px] ${filter === k ? "seg-on" : "text-muted"}`}>{l}</button>
        ))}
      </div>
      <div className="overflow-auto flex-1 min-h-0 py-1">
        {rows.length === 0 && <div className="px-2 text-dim text-[11px]">{log.length ? "таких событий пока нет" : "событий пока нет"}</div>}
        {rows.map((e) => (
          <div key={e.id} className="fade-in flex gap-2 px-2 text-[11px] leading-[18px]">
            <span className="text-dim tabular-nums">{new Date(e.ts).toLocaleTimeString("en-GB")}</span>
            <span className={`px-1 rounded text-[9px] uppercase self-center ${e.kind === "risk" ? "bg-warn/20 text-warn" : e.kind === "order" ? "bg-accent/20 text-accent" : e.kind === "agent" ? "bg-up/15 text-up" : e.kind === "bot" ? "bg-accent/10 text-dim" : "bg-line text-dim"}`}>{e.kind}</span>
            <span className={tone[e.tone]}>{e.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

const TABS = [["agents", "Агенты"], ["book", "Стакан"], ["order", "Ордер"]] as const;

/** Terminal side rail: the selected coin's verdict, agents and the event log; order book with the market's pulse and
 *  tape; a manual order. Proposals stay on top. */
export function SideRail({ agents, proposals, log }: { agents: React.ReactNode; proposals: React.ReactNode; log: React.ReactNode }) {
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("agents");
  const sel = useStore((s) => s.selection);
  const coin = `${sel.venue}:${sel.symbol}`;
  const [pick, setPick] = useState<{ coin: string; price: string; side: Side } | null>(null);
  return (
    <div className="flex flex-col gap-3 min-h-0 h-full max-md:h-auto">
      {proposals}
      <div className="panel flex flex-col min-h-0 flex-1 overflow-hidden max-md:flex-none">
        <div className="flex border-b border-line px-2 shrink-0">
          {TABS.map(([k, l]) => (
            <button key={k} ref={tab === k ? slide : undefined} className="tab flex items-center gap-1.5" data-active={tab === k} onClick={() => { setPick(null); setTab(k); }}>{l}</button>
          ))}
        </div>
        <div key={tab} className="fade-in embed flex-1 min-h-0 overflow-auto flex flex-col">
          {tab === "agents" && <><div className="shrink-0"><CoinVerdictCard />{agents}</div>{log}</>}
          {tab === "book" && <div key={coin}>
            <OrderBookPanel onPick={(price, side) => { setPick({ coin, price, side }); setTab("order"); }} />
            <MarketPulsePanel />
            <TradeTape />
          </div>}
          {/* keyed by coin: levels typed for one coin must never carry over to another */}
          {tab === "order" && <OrderTicket key={coin} pick={pick?.coin === coin ? pick : null} />}
        </div>
      </div>
    </div>
  );
}
