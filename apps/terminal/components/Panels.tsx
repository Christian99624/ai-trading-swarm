"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { num, price as fmtPrice } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { Book } from "@/lib/types";
import { hub } from "@/lib/ws";

export function OrderBookPanel() {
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

  const Row = ({ p, q, side }: { p: string; q: string; side: "ask" | "bid" }) => (
    <div className="relative flex justify-between px-2 tabular-nums text-[11px] leading-[17px]">
      <div className={`absolute inset-y-0 right-0 ${side === "ask" ? "bg-down/15" : "bg-up/15"}`}
        style={{ width: `${(Number(q) / max) * 100}%` }} />
      <span className={`relative ${side === "ask" ? "text-down" : "text-up"}`}>{fmtPrice(p)}</span>
      <span className="relative">{num(q, 3)}</span>
    </div>
  );

  return (
    <div className="panel">
      <div className="panel-title">Стакан · {sel.symbol}</div>
      {!book ? <div className="p-3 text-dim text-[11px]">нет живого стакана</div> : (
        <div className="py-1">
          {asks.map((l) => <Row key={"a" + l.price} p={l.price} q={l.qty} side="ask" />)}
          <div className="text-center text-[10px] text-dim py-0.5 border-y border-line my-0.5">
            спред {spread !== null ? fmtPrice(spread) : "—"}
          </div>
          {bids.map((l) => <Row key={"b" + l.price} p={l.price} q={l.qty} side="bid" />)}
        </div>
      )}
    </div>
  );
}

const AGENTS = [
  ["market_analyst", "Market Analyst"], ["entry", "Entry Agent"], ["scalper", "Scalper Agent"],
  ["hedge", "Hedge Agent"], ["risk", "Risk Manager"], ["exit", "Exit Agent"], ["news", "News Agent"],
  ["strategy", "Strategy Agent"],
] as const;

export function AgentsPanel() {
  const kill = useStore((s) => s.kill);
  return (
    <div className="panel">
      <div className="panel-title">Агенты <span className="ml-auto normal-case tracking-normal">этап 3</span></div>
      <div className="py-1">
        {AGENTS.map(([code, name]) => {
          const isRisk = code === "risk";
          const online = isRisk && !kill?.on;
          return (
            <div key={code} className="flex items-center gap-2 px-2 py-[3px] text-[11px]">
              <span className={`w-1.5 h-1.5 rounded-full ${online ? "bg-up live-dot" : isRisk ? "bg-down" : "bg-line"}`} />
              <span className={online ? "" : "text-dim"}>{name}</span>
              <span className="ml-auto text-[10px] text-dim">
                {isRisk ? (kill?.on ? "kill switch" : "проверяет ордера") : "не развернут"}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function EventLog() {
  const log = useStore((s) => s.log);
  const tone = { up: "text-up", down: "text-down", warn: "text-warn", dim: "text-dim" } as const;
  return (
    <div className="panel flex flex-col min-h-0 flex-1">
      <div className="panel-title">Журнал событий</div>
      <div className="overflow-auto flex-1 min-h-0 py-1">
        {log.length === 0 && <div className="px-2 text-dim text-[11px]">событий пока нет</div>}
        {log.map((e) => (
          <div key={e.id} className="flex gap-2 px-2 text-[11px] leading-[18px]">
            <span className="text-dim tabular-nums">{new Date(e.ts).toLocaleTimeString("en-GB")}</span>
            <span className={`px-1 rounded text-[9px] uppercase self-center ${e.kind === "risk" ? "bg-warn/20 text-warn" : e.kind === "order" ? "bg-accent/20 text-accent" : "bg-line text-dim"}`}>{e.kind}</span>
            <span className={tone[e.tone]}>{e.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
