"use client";

import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { floorToLot, num, price as fmtPrice, riskSize } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { OrderEvent, Side } from "@/lib/types";

export function OrderTicket() {
  const sel = useStore((s) => s.selection);
  const instruments = useStore((s) => s.instruments);
  const portfolio = useStore((s) => s.portfolio);
  const kill = useStore((s) => s.kill);
  const [side, setSide] = useState<Side>("buy");
  const [type, setType] = useState<"market" | "limit">("market");
  const [qty, setQty] = useState("");
  const [px, setPx] = useState("");
  const [sl, setSl] = useState("");
  const [tp, setTp] = useState("");
  const [riskPct, setRiskPct] = useState("1");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<OrderEvent | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [ref, setRef] = useState<number | null>(null);

  const inst = useMemo(
    () => instruments.find((i) => i.venue === sel.venue && i.symbol === sel.symbol),
    [instruments, sel.venue, sel.symbol],
  );

  useEffect(() => {
    if (sel.side) setSide(sel.side);
    if (sel.price) setRef(sel.price);
    setResult(null);
  }, [sel]);

  // keep a live reference price from the book for sizing
  useEffect(() => {
    let alive = true;
    const tick = () => api.book(sel.venue, sel.symbol)
      .then((b) => {
        if (!alive || !b.bids.length || !b.asks.length) return;
        setRef((Number(b.bids[0].price) + Number(b.asks[0].price)) / 2);
      }).catch(() => {});
    tick();
    const t = setInterval(tick, 2000);
    return () => { alive = false; clearInterval(t); };
  }, [sel.venue, sel.symbol]);

  const entry = type === "limit" && px ? Number(px) : ref ?? 0;
  const equity = Number(portfolio?.equity ?? 0);
  const suggested = sl && inst && entry ? riskSize(equity, Number(riskPct) / 100, entry, Number(sl), inst.lot_size) : null;
  const notional = Number(qty || 0) * entry;
  const lossAtSl = sl && qty ? Math.abs(entry - Number(sl)) * Number(qty) : null;
  const rr = sl && tp && entry ? Math.abs(Number(tp) - entry) / Math.abs(entry - Number(sl)) : null;
  const fee = inst ? notional * Number(type === "market" ? inst.fee_taker : inst.fee_maker) : 0;

  async function submit() {
    setBusy(true); setErr(null); setResult(null);
    try {
      const r = await api.placeOrder({
        venue: sel.venue, symbol: sel.symbol, side, type,
        qty: inst ? floorToLot(Number(qty), inst.lot_size) : qty,
        price: type === "limit" ? px : undefined, stop_loss: sl || undefined, take_profit: tp || undefined,
      });
      setResult(r);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="panel">
      <div className="panel-title">Ордер · {sel.venue.toUpperCase()} {sel.symbol}</div>
      <div className="p-2 space-y-2">
        <div className="grid grid-cols-2 gap-1">
          <button className={`btn ${side === "buy" ? "bg-up text-black" : "bg-panel2 text-dim"}`} onClick={() => setSide("buy")}>BUY / LONG</button>
          <button className={`btn ${side === "sell" ? "bg-down text-white" : "bg-panel2 text-dim"}`} onClick={() => setSide("sell")}>SELL / SHORT</button>
        </div>
        <div className="flex gap-2 text-[11px]">
          {(["market", "limit"] as const).map((t) => (
            <button key={t} className={`tab !px-1 ${type === t ? "" : ""}`} data-active={type === t} onClick={() => setType(t)}>
              {t.toUpperCase()}
            </button>
          ))}
          <span className="ml-auto text-dim self-center">ref {fmtPrice(ref)}</span>
        </div>
        {type === "limit" && (
          <label className="block"><span className="text-dim text-[10px]">ЦЕНА</span>
            <input className="input" value={px} onChange={(e) => setPx(e.target.value)} placeholder={fmtPrice(ref)} /></label>
        )}
        <div className="grid grid-cols-2 gap-1">
          <label><span className="text-dim text-[10px]">STOP LOSS</span>
            <input className="input" value={sl} onChange={(e) => setSl(e.target.value)} /></label>
          <label><span className="text-dim text-[10px]">TAKE PROFIT</span>
            <input className="input" value={tp} onChange={(e) => setTp(e.target.value)} /></label>
        </div>
        <div className="grid grid-cols-[1fr_auto] gap-1 items-end">
          <label><span className="text-dim text-[10px]">КОЛИЧЕСТВО {inst ? `(лот ${inst.lot_size})` : ""}</span>
            <input className="input" value={qty} onChange={(e) => setQty(e.target.value)} /></label>
          <div className="flex items-center gap-1">
            <input className="input !w-10 text-center" value={riskPct} onChange={(e) => setRiskPct(e.target.value)} />
            <button className="btn bg-panel2 border border-line text-[10px]" disabled={!suggested || suggested === "0"}
              onClick={() => suggested && setQty(suggested)} title="Размер позиции по риску до стопа">
              % риска
            </button>
          </div>
        </div>
        <div className="grid grid-cols-2 gap-x-2 text-[10px] text-dim">
          <span>Объём</span><span className="text-right text-text">{num(notional)} USDT</span>
          <span>Комиссия (оценка)</span><span className="text-right text-text">{num(fee, 4)}</span>
          <span>Убыток на SL</span><span className="text-right text-down">{lossAtSl !== null ? num(lossAtSl) : "—"}</span>
          <span>R/R</span><span className="text-right text-text">{rr !== null ? rr.toFixed(2) : "—"}</span>
        </div>
        <button className={`btn w-full ${side === "buy" ? "bg-up text-black" : "bg-down text-white"}`}
          disabled={busy || !qty || kill?.on} onClick={submit}>
          {kill?.on ? "KILL SWITCH ВКЛЮЧЁН" : busy ? "Проверка риска…" : `${side === "buy" ? "КУПИТЬ" : "ПРОДАТЬ"} ${qty || ""}`}
        </button>
        {err && <div className="text-down text-[11px]">{err}</div>}
        {result && (
          <div className={`text-[11px] ${result.status === "filled" ? "text-up" : result.status === "rejected" ? "text-down" : "text-warn"}`}>
            {result.status.toUpperCase()}
            {result.avg_price ? ` · ${result.filled_qty} @ ${fmtPrice(result.avg_price)}` : ""}
            {result.reason ? ` · ${result.reason}` : ""}
          </div>
        )}
        <div className="text-[10px] text-dim leading-snug">
          Каждый ордер проходит Risk Engine. Без стоп-лосса новая позиция не откроется.
        </div>
      </div>
    </div>
  );
}
