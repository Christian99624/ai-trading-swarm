"use client";

import { useStore } from "@/lib/store";
import type { Venue } from "@/lib/types";

/** A coin name that opens its chart in «Терминал» when clicked. */
export function CoinLink({ symbol, venue = "bybit", className = "", children }: {
  symbol: string; venue?: Venue; className?: string; children?: React.ReactNode;
}) {
  const openChart = useStore((s) => s.openChart);
  return (
    <button type="button" title={`Открыть график ${symbol}`}
      className={`font-bold hover:text-accent hover:underline underline-offset-2 text-left ${className}`}
      onClick={(e) => { e.stopPropagation(); openChart(venue, symbol); }}>
      {children ?? symbol}
    </button>
  );
}
