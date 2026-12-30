"use client";

import { CoinLink } from "@/components/CoinLink";
import { noLink, refreshFor, useAccount, useShown } from "@/lib/account";
import { FollowerPositionsTable } from "./Hyro";
import { useEffect, useState } from "react";
import { ConfirmDialog, LevelChanges, PositionLine, type LevelChange } from "./ConfirmChange";
import { PositionActions } from "./PositionActions";
import { DecisionLog, NewsTable, StrategiesTable } from "@/components/Agents";
import { api } from "@/lib/api";
import { num, pnlClass, price as fmtPrice, signed, time } from "@/lib/format";
import { useNotes } from "@/lib/notes";
import { useStore } from "@/lib/store";
import { NoteCell } from "./TradeNote";
import type { FollowerTrade, Order, Position, RiskOverview } from "@/lib/types";
import { slide } from "@/lib/motion";

const TABS = ["Позиции", "Ордера", "История сделок", "Решения AI", "Стратегии", "Новости", "Риск"] as const;

/** `sized`: the person set its height, so on a phone it fills the wrapper instead of growing with its rows. */
export function BottomTabs({ sized = false }: { sized?: boolean }) {
  const [tab, setTab] = useState<(typeof TABS)[number]>("Позиции");
  const shown = useShown();
  const own = useAccount((s) => (shown === "hyro" ? s.hyro : shown === "hl" ? s.hl : null)); // a copying account
  const positions = useStore((s) => s.positions);
  const openOrders = useStore((s) => s.limits);
  const trades = useStore((s) => s.trades);
  const count: Record<string, number> = {
    "Позиции": own ? (own.positions ?? []).length : positions.length + openOrders.length, "Ордера": openOrders.length };

  return (
    <div className={`panel flex flex-col min-h-0 h-full ${sized ? "" : "max-md:h-auto max-md:min-h-[180px] max-md:max-h-[70dvh]"}`}>
      <div className="flex border-b border-line px-2 overflow-x-auto no-scrollbar shrink-0 whitespace-nowrap">
        {TABS.map((t) => (
          <button key={t} ref={tab === t ? slide : undefined} className="tab flex items-center gap-1.5" data-active={tab === t} onClick={() => setTab(t)}>
            {t}{count[t] ? <span className={`text-[10.5px] rounded-full px-1.5 ${tab === t ? "bg-tint text-accent" : "bg-soft text-dim"}`}>{count[t]}</span> : null}
          </button>
        ))}
      </div>
      <div key={tab} className="fade-in overflow-auto flex-1 min-h-0">
        {tab === "Позиции" && own && shown !== "main" && <>
          <div className="px-2 pt-2 pb-1 text-[11px] text-dim">{shown === "hl" ? "Счёт Hyperliquid, реальные деньги · новые сделки роя повторяются сюда со своим риском."
            : "Счёт HyroTrader · сделки роя повторяются сюда с лимитами просадки."}
            Если поменять стоп, тейк или закрыть часть здесь, позиция дальше живёт отдельно от демо: демо её больше не
            двигает и не закрывает. {shown === "hl" ? "Общий лимит убытка" : "Защита просадки HyroTrader"} продолжает работать.</div>
          <FollowerPositionsTable account={shown} rows={own.positions ?? []} lost={noLink(shown, own)} actions={(p) => (
            <span className="inline-flex gap-2 items-center"><Protect p={p} /><PositionActions p={p} /></span>)} />
        </>}
        {tab === "Позиции" && !own && <>
          <PositionsTable rows={positions} hasLimits={openOrders.length > 0} />
          <PendingLimits rows={openOrders} />
        </>}
        {tab === "Ордера" && <>
          <PendingLimits rows={openOrders} empty className="" />
          <OrdersTable />
        </>}
        {tab === "История сделок" && (shown === "main" ? <TradesTable rows={trades} /> : <FollowerTrades key={shown} account={shown} />)}
        {tab === "Решения AI" && <DecisionLog />}
        {tab === "Стратегии" && <StrategiesTable />}
        {tab === "Новости" && <NewsTable />}
        {tab === "Риск" && <LimitsForm />}
      </div>
    </div>
  );
}

function Protect({ p }: { p: Position }) {
  const [sl, setSl] = useState(p.stop_loss ?? "");
  const [tp, setTp] = useState(p.take_profit ?? "");
  const [ask, setAsk] = useState<LevelChange[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const refresh = useStore((s) => s.refresh);
  // a stop/take dragged on the chart (or moved by the Exit agent) shows up here too
  useEffect(() => { setSl(p.stop_loss ?? ""); }, [p.stop_loss]);
  useEffect(() => { setTp(p.take_profit ?? ""); }, [p.take_profit]);
  // «OK» only opens the confirmation; nothing is sent until «Применить»
  function review() {
    const num = (v: string) => (v.trim() === "" ? null : Number(v.replace(",", ".")));
    const changes: LevelChange[] = [];
    const nsl = num(sl), ntp = num(tp);
    if ((nsl !== null && !Number.isFinite(nsl)) || (ntp !== null && !Number.isFinite(ntp))) { setErr("не число"); return; }
    const osl = p.stop_loss != null ? Number(p.stop_loss) : null, otp = p.take_profit != null ? Number(p.take_profit) : null;
    if (nsl !== null && nsl !== osl) changes.push({ kind: "sl", before: osl, after: nsl });
    if (ntp !== null && ntp !== otp) changes.push({ kind: "tp", before: otp, after: ntp });
    setErr(null);
    if (changes.length) setAsk(changes);
  }
  async function apply(changes: LevelChange[]) {
    const body: { stop_loss?: string; take_profit?: string } = {};
    for (const c of changes) if (c.after != null) body[c.kind === "sl" ? "stop_loss" : "take_profit"] = String(c.after);
    await api.protect(p.id, body);
    setAsk(null);
    await refreshFor(p, refresh);
  }
  return (
    <span className="inline-flex gap-1 items-center">
      <input className="input !w-24 !py-0.5" value={sl} onChange={(e) => setSl(e.target.value)} placeholder="SL"
        onKeyDown={(e) => e.key === "Enter" && review()} />
      <input className="input !w-24 !py-0.5" value={tp} onChange={(e) => setTp(e.target.value)} placeholder="TP"
        onKeyDown={(e) => e.key === "Enter" && review()} />
      <button className="btn bg-panel2 border border-line !py-0.5" onClick={review}>OK</button>
      {err && <span className="text-down" title={err}>!</span>}
      {ask && (
        <ConfirmDialog title={ask.length > 1 ? "Изменить стоп и тейк?" : ask[0].kind === "sl" ? "Изменить стоп?" : "Изменить тейк?"}
          subtitle={<PositionLine p={p} />} onOk={() => apply(ask)}
          onCancel={() => { setAsk(null); setSl(p.stop_loss ?? ""); setTp(p.take_profit ?? ""); }}>
          <LevelChanges p={p} changes={ask} />
        </ConfirmDialog>
      )}
    </span>
  );
}

function PositionsTable({ rows, hasLimits }: { rows: Position[]; hasLimits: boolean }) {
  if (!rows.length) return <Empty text={hasLimits ? "открытых позиций нет, ниже лимитные ордера, которые ждут исполнения"
    : "открытых позиций нет, лимитных ордеров в ожидании тоже нет"} />;
  return (
    <table className="grid-table">
      <thead><tr><th>Инструмент</th><th>Сторона</th><th>Объём</th><th>Вход</th><th>Mark</th><th>Unrealized</th>
        <th>SL / TP</th><th>Источник</th><th>Открыта</th><th /></tr></thead>
      <tbody>
        {rows.map((p) => (
          <tr key={p.id}>
            <td><CoinLink symbol={p.symbol} venue={p.venue} /> <span className="text-dim">{p.venue}</span></td>
            <td><span className={`pill ${p.side === "buy" ? "pill-ok" : "pill-no"}`}>{p.side === "buy" ? "LONG" : "SHORT"}</span></td>
            <td className="tabular-nums">{p.qty}</td>
            <td className="tabular-nums">{fmtPrice(p.avg_entry)}</td>
            <td className="tabular-nums">{fmtPrice(p.mark)}</td>
            <td className={`tabular-nums ${pnlClass(p.unrealized_pnl)}`}>{signed(p.unrealized_pnl)}</td>
            <td><Protect p={p} /></td>
            <td className="text-dim">{p.source}</td>
            <td className="text-dim">{time(p.opened_at)}</td>
            <td><PositionActions p={p} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Resting limit orders (lab strategies enter at their own price): they become positions once filled. */
export function PendingLimits({ rows, empty = false, title = true, compact = false, className = "border-t border-line" }:
  { rows: Order[]; empty?: boolean; title?: boolean; compact?: boolean; className?: string }) {
  const refresh = useStore((s) => s.refresh);
  if (!rows.length) return empty ? <Empty text="лимитных ордеров в ожидании нет" /> : null;
  return (
    <div className={className}>
      {title && <div className="px-2 pt-2 pb-1 text-[11px] text-dim">Лимитные ордера · ждут исполнения ({rows.length})</div>}
      <table className="grid-table">
        <thead><tr><th>Инструмент</th><th>Сторона</th>{!compact && <th>Объём</th>}<th>Цена лимита</th><th>SL / TP</th>
          <th>Стратегия</th>{!compact && <th>Выставлен</th>}<th>Действует до</th>{!compact && <th>Статус</th>}<th /></tr></thead>
        <tbody>
          {rows.map((o) => (
            <tr key={o.id}>
              <td><CoinLink symbol={o.symbol} venue={o.venue} /> <span className="text-dim">{o.venue}</span></td>
              <td><span className={`pill ${o.side === "buy" ? "pill-ok" : "pill-no"}`}>{o.side === "buy" ? "LONG" : "SHORT"}</span></td>
              {!compact && <td className="tabular-nums">{Number(o.filled_qty) > 0 ? `${o.filled_qty} / ${o.qty}` : o.qty}</td>}
              <td className="tabular-nums">{fmtPrice(o.price)}</td>
              <td className="tabular-nums text-dim">{fmtPrice(o.stop_loss)} / {fmtPrice(o.take_profit)}</td>
              <td className="text-dim">{o.strategy || o.source}</td>
              {!compact && <td className="text-dim">{time(o.created_at)}</td>}
              <td className="text-dim">{o.valid_until ? time(o.valid_until) : "до отмены"}</td>
              {!compact && <td className="text-warn">{o.status === "partially_filled" ? "частично" : "ждёт цену"}</td>}
              <td><button className="btn bg-panel2 border border-line !py-0.5"
                onClick={async () => { await api.cancelOrder(o.client_order_id); setTimeout(refresh, 300); }}>Отменить</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function OrdersTable() {
  const orders = useStore((s) => s.orders);
  const refresh = useStore((s) => s.refresh);
  if (!orders.length) return <Empty text="ордеров пока нет" />;
  return (
    <div className="border-t border-line">
    <div className="px-2 pt-2 pb-1 text-[11px] text-dim">Все ордера · последние {orders.length}</div>
    <table className="grid-table">
      <thead><tr><th>Время</th><th>Инструмент</th><th>Сторона</th><th>Тип</th><th>Запрошено</th><th>Одобрено</th>
        <th>Исполнено</th><th>Цена</th><th>Статус</th><th>Причина</th><th /></tr></thead>
      <tbody>
        {orders.map((o) => (
          <tr key={o.id}>
            <td className="text-dim">{time(o.created_at)}</td>
            <td><CoinLink symbol={o.symbol} venue={o.venue} className="!font-normal" /> <span className="text-dim">{o.venue}</span></td>
            <td className={o.side === "buy" ? "text-up" : "text-down"}>{o.side.toUpperCase()}</td>
            <td>{o.type}</td>
            <td className="tabular-nums">{o.requested_qty}</td>
            <td className="tabular-nums">{o.qty}</td>
            <td className="tabular-nums">{o.filled_qty}</td>
            <td className="tabular-nums">{fmtPrice(o.avg_price ?? o.price)}</td>
            <td className={o.status === "filled" ? "text-up" : o.status === "rejected" ? "text-down" : "text-warn"}>{o.status}</td>
            <td className="text-dim max-w-72 truncate" title={o.reason ?? ""}>{o.reason}</td>
            <td>{o.type === "limit" && ["new", "partially_filled"].includes(o.status) && (
              <button className="btn bg-panel2 border border-line !py-0.5"
                onClick={async () => { await api.cancelOrder(o.client_order_id); setTimeout(refresh, 300); }}>Отменить</button>)}</td>
          </tr>
        ))}
      </tbody>
    </table>
    </div>
  );
}

function TradesTable({ rows }: { rows: Position[] }) {
  const openReplay = useNotes((s) => s.openReplay);
  if (!rows.length) return <Empty text="закрытых сделок пока нет" />;
  return (
    <table className="grid-table">
      <thead><tr><th>Закрыта</th><th>Инструмент</th><th>Сторона</th><th>Объём</th><th>Вход</th><th>Выход</th>
        <th>PnL</th><th>Комиссии</th><th>Net</th><th>Причина</th><th>Источник</th><th>Заметка</th><th /></tr></thead>
      <tbody>
        {rows.map((p) => (
          <tr key={p.id} className="cursor-pointer" onClick={() => openReplay(p.id)}>
            <td className="text-dim">{p.closed_at ? time(p.closed_at) : ""}</td>
            <td><CoinLink symbol={p.symbol} venue={p.venue} /> <span className="text-dim">{p.venue}</span></td>
            <td><span className={`pill ${p.side === "buy" ? "pill-ok" : "pill-no"}`}>{p.side === "buy" ? "LONG" : "SHORT"}</span></td>
            <td className="tabular-nums">{p.qty}</td>
            <td className="tabular-nums">{fmtPrice(p.avg_entry)}</td>
            <td className="tabular-nums">{fmtPrice(p.exit_price)}</td>
            <td className={`tabular-nums ${pnlClass(p.realized_pnl)}`}>{signed(p.realized_pnl)}</td>
            <td className="tabular-nums text-dim">{num(p.fees, 4)}</td>
            <td className={`tabular-nums ${pnlClass(p.net_pnl)}`}>{signed(p.net_pnl)}</td>
            <td>{p.close_reason}</td>
            <td className="text-dim">{p.source}</td>
            <td><NoteCell id={p.id} /></td>
            <td><button className="text-accent font-bold" aria-label={`Повтор сделки ${p.symbol}`}>▶ Повтор</button></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Closed trades of the prop or Hyperliquid: only that account's own, result after its fees. */
function FollowerTrades({ account }: { account: "hyro" | "hl" }) {
  const [rows, setRows] = useState<FollowerTrade[] | null>(null);
  useEffect(() => {
    const load = () => (account === "hl" ? api.hyperliquidTrades(200) : api.hyroTrades(200)).then((t) => setRows(t.closed), () => {});
    void load();
    const t = setInterval(load, 15_000);
    return () => clearInterval(t);
  }, [account]);
  if (!rows?.length) return <Empty text={rows ? "на этом счёте закрытых сделок пока нет" : "загрузка…"} />;
  return (
    <table className="grid-table">
      <thead><tr><th>Закрыта</th><th>Инструмент</th><th>Сторона</th><th>Объём</th><th>Вход</th><th>Выход</th><th>Net</th><th>Источник</th></tr></thead>
      <tbody>
        {rows.map((t, i) => (
          <tr key={`${t.symbol}:${t.closed_at}:${i}`}>
            <td className="text-dim">{t.closed_at ? time(t.closed_at) : ""}</td>
            <td><CoinLink symbol={t.symbol} venue="bybit" /></td>
            <td><span className={`pill ${t.side === "buy" ? "pill-ok" : "pill-no"}`}>{t.side === "buy" ? "LONG" : "SHORT"}</span></td>
            <td className="tabular-nums">{t.qty}</td>
            <td className="tabular-nums">{fmtPrice(t.entry)}</td>
            <td className="tabular-nums">{fmtPrice(t.exit_price)}</td>
            <td className={`tabular-nums ${pnlClass(t.pnl)}`}>{t.pnl != null ? signed(t.pnl) : "—"}</td>
            <td className="text-dim">{t.strategy ?? "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const LIMIT_LABELS: Record<string, string> = {
  risk_per_trade: "Риск на сделку (доля)", daily_loss_limit: "Дневной лимит убытка", max_drawdown: "Макс. просадка",
  max_open_positions: "Макс. открытых позиций", max_exposure: "Макс. экспозиция (x equity)",
  max_leverage: "Макс. плечо на позицию", max_consecutive_losses: "Макс. убытков подряд",
  weekly_loss_limit: "Недельный лимит убытка", max_net_exposure: "Макс. нетто-экспозиция (x equity)",
  loss_cooldown_minutes: "Пауза после серии убытков, мин", max_orders_per_minute: "Макс. ордеров в минуту",
  max_spread_bps: "Макс. спред для рыночного входа, bps",
};

const GAUGE_LABELS: Record<string, string> = {
  daily_loss: "Дневной убыток", weekly_loss: "Недельный убыток", drawdown: "Просадка от пика",
  gross_exposure: "Валовая экспозиция", net_exposure: "Нетто-экспозиция", open_positions: "Открытые позиции",
  consecutive_losses: "Убытков подряд", order_rate: "Ордеров за минуту",
};
const PCT = new Set(["daily_loss", "weekly_loss", "drawdown"]);

function RiskGauges() {
  const [o, setO] = useState<RiskOverview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    const load = () => api.riskOverview().then((x) => { setO(x); setErr(null); }).catch((e) => setErr(e.message));
    void load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, []);
  if (!o) return <Empty text={err ?? "загрузка…"} />;
  const fmt = (n: string, name: string) => PCT.has(name) ? `${(Number(n) * 100).toFixed(2)}%`
    : ["gross_exposure", "net_exposure"].includes(name) ? `${Number(n).toFixed(2)}x` : n;
  return (
    <div className="p-2 grid grid-cols-[1fr_260px] gap-4 max-w-5xl max-md:grid-cols-1">
      <div className="grid grid-cols-2 gap-x-6 gap-y-1.5 max-md:grid-cols-1">
        {o.gauges.map((g) => {
          const u = Math.min(1, g.utilisation);
          const color = u >= 1 ? "bg-down" : u >= 0.7 ? "bg-warn" : "bg-up";
          return (
            <div key={g.name} className="text-[11px]">
              <div className="flex justify-between">
                <span className="text-dim">{GAUGE_LABELS[g.name] ?? g.name}{g.kills && <span title="при достижении включается Kill Switch"> ⏻</span>}</span>
                <span className="tabular-nums">{fmt(g.value, g.name)} / {fmt(g.limit, g.name)}</span>
              </div>
              <div className="h-1.5 bg-panel2 rounded"><div className={`bar h-1.5 rounded ${color}`} style={{ width: `${u * 100}%` }} /></div>
            </div>
          );
        })}
      </div>
      <div className="text-[11px] space-y-1">
        <div className="text-dim text-[10.5px]">Данные бирж</div>
        {o.feeds.map((f) => {
          const bad = f.age_s === null || f.age_s > o.feed_stale_alert_s;
          return (
            <div key={f.venue} className="flex justify-between">
              <span className={bad ? "text-down" : "text-up"}>● {f.venue}</span>
              <span className="tabular-nums text-dim">{f.age_s === null ? "нет данных" : `${f.age_s.toFixed(0)}с назад`}</span>
            </div>
          );
        })}
        <div className="text-dim text-[10px] pt-1">
          Без данных {o.feed_stale_alert_s}с при открытой позиции: тревога; {o.feed_stale_kill_s}с: Kill Switch.
        </div>
        {o.cooldown_minutes_left !== null && (
          <div className="text-warn">Пауза после серии убытков: ещё {o.cooldown_minutes_left} мин</div>
        )}
      </div>
    </div>
  );
}

function LimitsForm() {
  const [limits, setLimits] = useState<Record<string, string> | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => { api.limits().then(setLimits).catch((e) => setMsg(e.message)); }, []);
  if (!limits) return <Empty text={msg ?? "загрузка…"} />;
  return (
    <div>
    <RiskGauges />
    <div className="p-2 grid grid-cols-4 gap-2 max-w-4xl border-t border-line max-md:grid-cols-2">
      {Object.keys(LIMIT_LABELS).map((k) => (
        <label key={k}><span className="text-dim text-[10px]">{LIMIT_LABELS[k]}</span>
          <input className="input" value={limits[k] ?? ""} onChange={(e) => setLimits({ ...limits, [k]: e.target.value })} /></label>
      ))}
      <div className="col-span-4 flex items-center gap-2 max-md:col-span-2 max-md:flex-wrap">
        <button className="btn bg-accent text-white" onClick={async () => {
          try { setLimits(await api.putLimits(limits)); setMsg("сохранено, записано в аудит"); }
          catch (e) { setMsg((e as Error).message); }
        }}>Сохранить лимиты</button>
        {msg && <span className="text-dim">{msg}</span>}
      </div>
    </div>
    </div>
  );
}

function Empty({ text }: { text: string }) {
  return <div className="p-3 text-dim text-[11px]">{text}</div>;
}
