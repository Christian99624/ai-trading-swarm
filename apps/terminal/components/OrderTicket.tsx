"use client";

import { useEffect, useMemo, useState } from "react";
import { followerPosition, refreshFor, useAccount, useShown } from "@/lib/account";
import { api, type OrderInput } from "@/lib/api";
import { num, price as fmtPrice } from "@/lib/format";
import { money } from "@/lib/levels";
import { useStore } from "@/lib/store";
import { offset, plain, plan, type TicketPlan } from "@/lib/ticket";
import type { OrderEvent, Side } from "@/lib/types";

const RISKS = [0.25, 0.5, 1];
const VALID = [[15, "15 мин"], [60, "1 час"], [240, "4 часа"], [1440, "сутки"]] as const;
const STOP_PCT = 1, TAKE_PCT = 2; // suggested levels until the person types their own

interface Draft { order: OrderInput; plan: TicketPlan; validLabel: string | null; prop: boolean }

/** Manual order on the account picked in the header: the main one, or the HyroTrader prop only (market, through its
 *  drawdown guard). The size comes from the chosen risk and the stop; nothing is sent before «Отправить». */
export function OrderTicket({ pick }: { pick: { price: string; side: Side } | null }) {
  const { venue, symbol } = useStore((s) => s.selection);
  const instruments = useStore((s) => s.instruments);
  const portfolio = useStore((s) => s.portfolio);
  const kill = useStore((s) => s.kill);
  const hyro = useAccount((s) => s.hyro);
  const shown = useShown(), onHyro = shown === "hyro";
  const mainPosition = useStore((s) => s.positions.find((p) => p.symbol === symbol));
  const position = onHyro ? followerPosition("hyro", hyro, symbol) : mainPosition;
  const resting = useStore((s) => s.limits.find((o) => o.symbol === symbol));
  const tradeVenue = useStore((s) => s.agentSettings?.venue);
  const refresh = useStore((s) => s.refresh);
  const inst = useMemo(() => instruments.find((i) => i.venue === venue && i.symbol === symbol), [instruments, venue, symbol]);

  const [side, setSide] = useState<Side>(pick?.side ?? "buy");
  const [type, setType] = useState<"market" | "limit">(pick ? "limit" : "market");
  const [px, setPx] = useState(pick?.price ?? "");
  const [stop, setStop] = useState<string | null>(null); // null: follow the suggestion
  const [take, setTake] = useState<string | null>(null);
  const [risk, setRisk] = useState(0.5);
  const [valid, setValid] = useState<number>(60);
  const [mark, setMark] = useState<number | null>(null);
  const [limits, setLimits] = useState<{ risk: number; leverage: number } | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [result, setResult] = useState<{ tone: string; text: string } | null>(null);

  useEffect(() => {
    let alive = true;
    const tick = () => api.book(venue, symbol).then((b) => {
      if (alive) setMark(b.bids.length && b.asks.length ? (Number(b.bids[0].price) + Number(b.asks[0].price)) / 2 : null);
    }).catch(() => { if (alive) setMark(null); });
    void tick();
    const t = setInterval(tick, 2000);
    return () => { alive = false; clearInterval(t); };
  }, [venue, symbol]);

  useEffect(() => {
    api.limits().then((l) => {
      const max = Number(l.risk_per_trade) * 100;
      setLimits({ risk: max, leverage: Number(l.max_leverage) });
      setRisk((r) => Math.min(r, max));
    }).catch(() => {});
  }, []);

  // the prop account: its own equity, only market orders, its notional cap and per-trade risk cap
  const propEq = Number(hyro?.equity ?? 0);
  const propLev = onHyro && propEq > 0 ? Number(hyro?.rules?.max_notional ?? 0) / propEq : null;
  const propRisk = onHyro ? Number(hyro?.rules?.risk_cap ?? 0.01) * 100 : null;
  useEffect(() => { if (onHyro) setType("market"); }, [onHyro]);

  const coin = symbol.replace(/USDT$/, "");
  const long = side === "buy";
  const tick = inst?.tick_size ?? "0.01";
  const base = type === "limit" && Number(px) > 0 ? Number(px) : mark;
  const sl = stop ?? (base ? offset(base, long ? -STOP_PCT : STOP_PCT, tick) : "");
  const tp = take ?? (base ? offset(base, long ? TAKE_PCT : -TAKE_PCT, tick) : "");
  const p = plan({
    side, type, price: px, stop: sl, take: tp, riskPct: risk, mark, equity: onHyro ? propEq : Number(portfolio?.equity ?? 0),
    maxLeverage: propLev != null ? Math.min(propLev, limits?.leverage ?? propLev) : limits?.leverage ?? 1, lot: inst?.lot_size ?? "0", minQty: Number(inst?.min_qty ?? 0),
    feeTaker: Number(inst?.fee_taker ?? 0), feeMaker: Number(inst?.fee_maker ?? 0),
  });
  const cap = propRisk ?? limits?.risk ?? null;
  const risks = cap != null ? [...RISKS.filter((r) => r < cap), Math.min(cap, 1)] : RISKS;
  useEffect(() => { if (cap != null) setRisk((r) => Math.min(r, cap)); }, [cap]);

  const blocked = kill?.on ? "Торговля остановлена. Сначала нажмите «Возобновить» вверху."
    : shown === "hl" ? "На Hyperliquid сделки открывает только рой. Чтобы открыть сделку на демо или пропе, выберите этот счёт вверху."
    : onHyro && venue !== "bybit" ? "Проп-счёт HyroTrader на Bybit: выберите Bybit на графике."
    : onHyro && hyro?.dry_run ? "Проп-счёт в режиме проверки: ордера на него не отправляются."
    : onHyro && hyro?.halt ? `Проп остановлен защитой просадки: ${hyro.halt.reason}.`
    : onHyro && position ? `На пропе по ${coin} уже открыта позиция. Стоп, тейк и закрытие: вкладка «Позиции» внизу.`
    : onHyro ? (!inst || !limits || !propEq ? "Загружаю проп-счёт…" : null)
    : tradeVenue && venue !== tradeVenue ? `Ордера идут на ${tradeVenue === "bybit" ? "Bybit" : "Binance"}: выберите эту биржу на графике.`
    : position ? `По ${coin} уже открыта позиция ${position.side === "buy" ? "LONG" : "SHORT"}. Стоп, тейк и закрытие: вкладка «Позиции» внизу.`
    : !inst || !portfolio || !limits ? "Загружаю счёт и лимиты риска…" : null;

  // choosing the other side starts again from suggested levels: the old stop would be on the wrong side
  const flip = (s: Side) => { if (s !== side) { setSide(s); setStop(null); setTake(null); } };

  function review() {
    setResult(null);
    setDraft({ prop: onHyro,
      plan: p, validLabel: type === "limit" ? VALID.find(([m]) => m === valid)![1] : null,
      order: { venue, symbol, side, type, qty: p.qty, price: type === "limit" ? plain(px) : undefined, stop_loss: plain(sl),
        take_profit: tp.trim() ? plain(tp) : undefined, valid_minutes: type === "limit" ? valid : undefined },
    });
  }

  function done(r: OrderEvent | null, error?: string) {
    setDraft(null);
    if (!r) {
      setResult({ tone: "text-warn", text: `Ответа нет (${error}). Ордер мог уйти: проверьте «Ордера» и «Позиции», прежде чем повторять.` });
    } else if (r.status === "rejected") {
      setResult({ tone: "text-down", text: `Ордер отклонён: ${r.reason ?? "без причины"}` });
    } else if (r.status === "filled") {
      setResult({ tone: "text-up", text: `Исполнено: ${r.filled_qty} ${coin} по ${fmtPrice(r.avg_price)}` });
    } else {
      setResult({ tone: "text-warn", text: "Ордер принят. Статус виден внизу во вкладке «Ордера»." });
    }
    void refreshFor({ id: onHyro ? "hyro:" : "" }, refresh);
  }

  const seg = (on: boolean) => `flex-1 py-1 text-[11.5px] ${on ? "seg-on" : "text-muted"}`;
  const Line = ({ k, v, cls = "" }: { k: string; v: string; cls?: string }) => (
    <div className="flex justify-between gap-2"><span className="text-muted">{k}</span><b className={`tabular-nums ${cls}`}>{v}</b></div>
  );

  return (
    <div className="panel">
      <div className="panel-title">{symbol}
        <span className="ml-auto text-[11px] font-normal text-dim tabular-nums">{mark ? fmtPrice(mark) : "нет цены"}</span>
      </div>
      <div className="p-3 space-y-2.5 text-[11.5px]">
        {blocked && <div className="rounded-lg bg-soft text-ink2 p-2.5">{blocked}</div>}
        <div className="grid grid-cols-2 gap-2">
          <button className={`btn ${long ? "bg-up text-white" : "bg-soft text-dim"}`} aria-pressed={long} onClick={() => flip("buy")}>LONG</button>
          <button className={`btn ${long ? "bg-soft text-dim" : "bg-down text-white"}`} aria-pressed={!long} onClick={() => flip("sell")}>SHORT</button>
        </div>
        {onHyro && <div className="rounded-lg bg-tint text-accent p-2 text-[11px]">Счёт HyroTrader: сделка откроется только на пропе,
          по рынку. Демо её не повторяет и не закрывает, защита просадки может уменьшить объём.</div>}
        <div className={`flex p-0.5 rounded-lg bg-soft ${onHyro ? "hidden" : ""}`}>
          <button className={seg(type === "market")} aria-pressed={type === "market"} onClick={() => setType("market")}>Рынок</button>
          <button className={seg(type === "limit")} aria-pressed={type === "limit"}
            onClick={() => { setType("limit"); if (!px && mark) setPx(offset(mark, 0, tick)); }}>Лимит</button>
        </div>
        {type === "limit" && <>
          <label className="block text-dim text-[11px]">Цена лимита
            <input className="input mt-0.5" inputMode="decimal" value={px} onChange={(e) => setPx(e.target.value)} /></label>
          <div>
            <div className="text-dim text-[11px] mb-0.5">Ждать исполнения</div>
            <div className="flex p-0.5 rounded-lg bg-soft">
              {VALID.map(([m, l]) => <button key={m} className={seg(valid === m)} aria-pressed={valid === m} onClick={() => setValid(m)}>{l}</button>)}
            </div>
          </div>
        </>}
        <div className="grid grid-cols-2 gap-2">
          <label className="block text-dim text-[11px]">Стоп
            <input className="input mt-0.5" inputMode="decimal" value={sl} onChange={(e) => setStop(e.target.value)} /></label>
          <label className="block text-dim text-[11px]">Тейк
            <input className="input mt-0.5" inputMode="decimal" value={tp} placeholder="без тейка" onChange={(e) => setTake(e.target.value)} /></label>
        </div>
        <div>
          <div className="text-dim text-[11px] mb-0.5">Риск на сделку, от счёта</div>
          <div className="flex p-0.5 rounded-lg bg-soft">
            {risks.map((r) => <button key={r} className={seg(risk === r)} aria-pressed={risk === r} onClick={() => setRisk(r)}>{r}%</button>)}
          </div>
        </div>
        {p.error ? (!blocked && <div className="text-warn">{p.error[0].toUpperCase() + p.error.slice(1)}</div>) : (
          <div className="space-y-1">
            <Line k="Количество" v={`${p.qty} ${coin}`} />
            <Line k="Объём" v={`${num(p.notional, 0)} USDT`} />
            <Line k="Если стоп" v={`${money(p.loss!)} USDT`} cls="text-down" />
            {p.gain !== null && <Line k="Если тейк" v={`${money(p.gain)} USDT`} cls={p.gain > 0 ? "text-up" : "text-down"} />}
            {p.rr !== null && <Line k="Тейк к стопу" v={p.rr.toFixed(1)} />}
            {p.capped && <div className="text-dim text-[10.5px]">Объём ограничен максимальным плечом, поэтому риск меньше выбранного.</div>}
          </div>
        )}
        <button className={`btn w-full py-2 text-white ${long ? "bg-up" : "bg-down"}`} disabled={!!blocked || !!p.error} onClick={review}>
          {type === "limit" ? "Поставить лимит" : "Открыть"} {long ? "LONG" : "SHORT"}
        </button>
        {result && <div className={result.tone} role="status">{result.text}</div>}
        <div className="text-[10.5px] text-dim leading-snug">Суммы с комиссиями. Перед отправкой будет подтверждение, затем ордер проверит {onHyro
          ? "защита просадки HyroTrader" : "Risk Engine"}: он может уменьшить объём или отказать.</div>
      </div>
      {draft && <ConfirmOrder draft={draft} coin={coin} replaces={type === "limit" && !!resting} onCancel={() => setDraft(null)} onDone={done} />}
    </div>
  );
}

function ConfirmOrder({ draft: { order: o, plan: p, validLabel, prop }, coin, replaces, onCancel, onDone }: {
  draft: Draft; coin: string; replaces: boolean; onCancel: () => void; onDone: (r: OrderEvent | null, error?: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const hyro = useAccount((s) => s.hyro);
  const copied = !prop && !!hyro?.enabled && !hyro.paused && !hyro.dry_run && !hyro.halt;
  const mode = useStore((s) => s.portfolio?.mode);
  const long = o.side === "buy";
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !busy) onCancel(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onCancel]);

  async function send() {
    setBusy(true);
    try {
      if (!prop) { onDone(await api.placeOrder(o)); return; }
      const r = await api.hyroOrder({ symbol: o.symbol, side: o.side, qty: o.qty, stop_loss: o.stop_loss!, take_profit: o.take_profit });
      onDone({ status: "filled", filled_qty: r.filled_qty, avg_price: r.avg_price, reason: r.reduced ?? null } as OrderEvent);
    } catch (e) {
      const msg = (e as Error).message;
      // the prop service refused it (guard, stop side…): nothing was sent
      onDone(prop && /^4\d\d/.test(msg) ? ({ status: "rejected", reason: msg.replace(/^\d+\s*/, "") } as OrderEvent) : null, msg);
    }
  }
  const row = (k: string, v: string, cls = "") => (
    <div className="flex justify-between gap-3"><span className="text-dim">{k}</span><span className={`tabular-nums text-right ${cls}`}>{v}</span></div>
  );
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={() => !busy && onCancel()}>
      <div className="w-[380px] max-w-full p-5 space-y-4 rounded-[14px] border border-line bg-panel shadow-2xl" role="dialog" aria-modal
        aria-label="Подтверждение ордера" onClick={(e) => e.stopPropagation()}>
        <div>
          <div className="text-[18px] font-extrabold tracking-[-0.02em]">{o.type === "limit" ? "Поставить лимит" : "Открыть"}{" "}
            <span className={long ? "text-up" : "text-down"}>{long ? "LONG" : "SHORT"}</span> {coin}?</div>
          <div className={`text-[12px] mt-0.5 ${prop ? "text-accent font-semibold" : "text-dim"}`}>{prop ? "Только проп HyroTrader · по рынку"
            : `Основной счёт · ${mode === "paper" ? "бумажная торговля" : "Bybit demo"}`}</div>
        </div>
        <div className="text-[13px] space-y-1.5">
          {row(o.type === "limit" ? "Цена лимита" : "Цена сейчас", fmtPrice(p.entry))}
          {row("Количество", `${o.qty} ${coin} · ${num(p.notional, 0)} USDT`)}
          {row("Стоп", `${fmtPrice(o.stop_loss)} · ${money(p.loss!)} USDT`, "text-down")}
          {row("Тейк", o.take_profit ? `${fmtPrice(o.take_profit)} · ${money(p.gain!)} USDT` : "нет", o.take_profit ? "text-up" : "")}
          {validLabel && row("Ждать исполнения", validLabel)}
        </div>
        {copied && <div className="text-[12px] text-warn">Когда позиция откроется, проп-счёт HyroTrader повторит её по своим лимитам.</div>}
        {prop && <div className="text-[12px] text-dim">Демо-счёт не затрагивается. Защита просадки может уменьшить объём или отказать.</div>}
        {replaces && <div className="text-[12px] text-warn">По {coin} уже ждёт лимитный ордер. На счёте Bybit новый его заменит.</div>}
        <div className="grid grid-cols-2 gap-2">
          <button className="btn border border-line bg-panel py-2" disabled={busy} onClick={onCancel}>Отмена</button>
          <button className={`btn py-2 text-white ${long ? "bg-up" : "bg-down"}`} disabled={busy} onClick={send}>{busy ? "Отправляю…" : "Отправить"}</button>
        </div>
      </div>
    </div>
  );
}
