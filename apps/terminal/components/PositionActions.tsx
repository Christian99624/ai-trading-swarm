"use client";

/**
 * Buttons on an open position: close 25/50/75/100% by market, stop to breakeven now, or automatically once the
 * profit reaches a set amount. Every action opens a confirmation pop-up first; nothing reaches the exchange before
 * «Применить» / «Закрыть».
 */
import { useState } from "react";
import { api } from "@/lib/api";
import { refreshFor } from "@/lib/account";
import { breakevenStop, money, pnlAt, priceForPnl } from "@/lib/levels";
import { price as fmtPrice, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { Position } from "@/lib/types";
import { ConfirmDialog, LevelChanges, PositionLine } from "./ConfirmChange";

type Ask = { kind: "close"; fraction: number } | { kind: "be" } | { kind: "auto" } | null;

const SHARES = [0.25, 0.5, 0.75] as const;

export function PositionActions({ p, compact = false }: { p: Position; compact?: boolean }) {
  const [ask, setAsk] = useState<Ask>(null);
  const refresh = useStore((s) => s.refresh);
  const inst = useStore((s) => s.instruments.find((i) => i.venue === p.venue && i.symbol === p.symbol));
  const fee = Number(inst?.fee_taker ?? 0.00055);
  const tick = inst?.tick_size ?? "0";
  const long = p.side === "buy";
  const mark = p.mark != null ? Number(p.mark) : null;
  const be = breakevenStop(p, fee, tick);
  const sl = p.stop_loss != null ? Number(p.stop_loss) : null;
  // breakeven now is possible only when the price is already past it and it tightens the stop
  const beReady = mark != null && (long ? mark > be : mark < be);
  const beTighter = sl == null || (long ? be > sl : be < sl);
  const btn = `btn bg-panel2 border border-line ${compact ? "!px-1.5 !py-0 text-[10px]" : "!py-0.5"}`;
  const done = async () => { setAsk(null); await refreshFor(p, refresh); };

  return (
    <span className={`inline-flex items-center ${compact ? "flex-wrap gap-1" : "gap-1.5 whitespace-nowrap"}`}>
      {SHARES.map((f) => (
        <button key={f} className={btn} title={`Закрыть ${f * 100}% позиции по рынку`}
          onClick={() => setAsk({ kind: "close", fraction: f })}>{f * 100}%</button>
      ))}
      <button className={btn} onClick={() => setAsk({ kind: "close", fraction: 1 })}>Закрыть</button>
      <button className={btn} disabled={!beTighter} title={!beTighter ? "стоп уже не хуже безубытка"
        : `Стоп в безубыток с учётом комиссий: ${fmtPrice(be)}`} onClick={() => setAsk({ kind: "be" })}>БУ</button>
      {!p.id.startsWith("hl:") && <button className={`${btn} ${p.auto_breakeven ? "!border-accent text-accent" : ""}`}
        title={p.auto_breakeven ? `Авто-БУ: стоп на ${fmtPrice(p.auto_breakeven.stop)} при цене ${fmtPrice(p.auto_breakeven.trigger)}`
          : "Перенести стоп в безубыток автоматически при заданной прибыли"}
        onClick={() => setAsk({ kind: "auto" })}>
        {p.auto_breakeven ? `Авто-БУ ${fmtPrice(p.auto_breakeven.trigger)}` : "Авто-БУ"}
      </button>}

      {ask?.kind === "close" && (
        <CloseDialog p={p} fraction={ask.fraction} onDone={done} onCancel={() => setAsk(null)} />
      )}
      {ask?.kind === "be" && (
        <ConfirmDialog title="Стоп в безубыток?" subtitle={<PositionLine p={p} />} onCancel={() => setAsk(null)}
          onOk={async () => {
            if (!beReady) throw new Error(`цена ${fmtPrice(mark)} ещё не ушла за безубыток ${fmtPrice(be)}`);
            await api.protect(p.id, { stop_loss: String(be) });
            await done();
          }}>
          <LevelChanges p={p} changes={[{ kind: "sl", before: sl, after: be }]} />
          <div className="text-dim">Безубыток считается с комиссией за вход и выход и проскальзыванием, поэтому стоп чуть
            {long ? " выше" : " ниже"} входа.</div>
          {!beReady && <div className="text-down">Цена {fmtPrice(mark)} ещё не ушла за {fmtPrice(be)}: такой стоп
            сработал бы сразу.{p.id.startsWith("hl:") ? "" : " Поставьте «Авто-БУ»."}</div>}
        </ConfirmDialog>
      )}
      {ask?.kind === "auto" && (
        <AutoBeDialog p={p} be={be} onDone={done} onCancel={() => setAsk(null)} />
      )}
    </span>
  );
}

function CloseDialog({ p, fraction, onDone, onCancel }: {
  p: Position; fraction: number; onDone: () => Promise<void>; onCancel: () => void;
}) {
  const inst = useStore((s) => s.instruments.find((i) => i.venue === p.venue && i.symbol === p.symbol));
  // Hyperliquid has its own lots: the size's own decimals are the closest guess here, the service rounds for real
  const bybit = !p.id.startsWith("hl:") && inst ? inst.lot_size : null;
  const decimals = ((bybit ?? p.qty).split(".")[1] ?? "").replace(/0+$/, "").length;
  const lot = bybit ? Number(bybit) : 10 ** -decimals;
  const qty = Math.abs(Number(p.qty));
  const part = fraction >= 1 ? qty : lot > 0 ? Math.floor((qty * fraction) / lot + 1e-9) * lot : qty * fraction;
  const upnl = Number(p.unrealized_pnl ?? 0) * (part / (qty || 1));
  const full = fraction >= 1;
  // closing a swarm trade by hand pauses the coin; a prop position doesn't say who opened it
  const pause = p.id.startsWith("hyro:") ? "Если сделку открыл рой, сам он эту монету на пропе 4 часа не откроет."
    : p.id.startsWith("hl:") ? "Сам рой эту монету на Hyperliquid 4 часа не откроет."
    : p.decision_id ? "Сам рой эту монету 4 часа не откроет." : null;
  return (
    <ConfirmDialog title={full ? "Закрыть позицию по рынку?" : `Закрыть ${fraction * 100}% позиции?`}
      subtitle={<PositionLine p={p} />} okText="Закрыть" danger onCancel={onCancel}
      onOk={async () => {
        const r = await api.closeAny(p, fraction);
        if (r.status === "rejected") throw new Error(r.reason ?? "отклонено");
        await onDone();
      }}>
      <div className="border border-line rounded px-2.5 py-1.5 tabular-nums space-y-0.5">
        <div className="flex justify-between"><span className="text-dim">Закрываю</span>
          <b>{part.toFixed(decimals)} из {p.qty}</b></div>
        {!full && <div className="flex justify-between"><span className="text-dim">Останется</span>
          <span>{(qty - part).toFixed(decimals)}</span></div>}
        <div className="flex justify-between"><span className="text-dim">Сейчас по цене {fmtPrice(p.mark)}</span>
          <span className={`font-semibold ${pnlClass(upnl)}`}>{signed(upnl)} USDT</span></div>
      </div>
      <div className="text-dim">{full ? "Стоп и тейк снимутся вместе с позицией." : "Стоп и тейк остаются на оставшейся части."}
        {" "}Итог может немного отличаться из-за проскальзывания и комиссии.</div>
      {full && pause && <div className="text-dim">{pause}</div>}
    </ConfirmDialog>
  );
}

const R_PRESETS = [0.5, 1, 2] as const;

function AutoBeDialog({ p, be, onDone, onCancel }: {
  p: Position; be: number; onDone: () => Promise<void>; onCancel: () => void;
}) {
  const entry = Number(p.avg_entry);
  const sl = p.stop_loss != null ? Number(p.stop_loss) : null;
  const riskUsd = sl != null ? Math.abs(pnlAt(p, sl)) : null;
  const current = p.auto_breakeven ? pnlAt(p, Number(p.auto_breakeven.trigger)) : null;
  const [usd, setUsd] = useState<string>(String(Math.round(current ?? riskUsd ?? entry * Math.abs(Number(p.qty)) * 0.01)));
  const n = Number(usd.replace(",", "."));
  const trigger = Number.isFinite(n) && n > 0 ? priceForPnl(p, n) : null;
  const valid = trigger != null && (p.side === "buy" ? trigger > be : trigger < be);
  return (
    <ConfirmDialog title="Безубыток автоматически" subtitle={<PositionLine p={p} />} okText="Включить"
      note="Правило хранится на сервере и работает, даже когда терминал закрыт." onCancel={onCancel}
      onOk={async () => {
        if (!valid || trigger == null) throw new Error("прибыль должна быть больше комиссий");
        await api.setAutoBreakeven(p.id, String(trigger));
        await onDone();
      }}>
      <label className="block">
        <span className="text-dim">Когда прибыль дойдёт до, USDT</span>
        <input className="input mt-1 w-full tabular-nums" value={usd} inputMode="decimal"
          onChange={(e) => setUsd(e.target.value)} />
      </label>
      {riskUsd != null && (
        <div className="flex gap-1.5 flex-wrap">
          {R_PRESETS.map((r) => (
            <button key={r} className="btn bg-panel2 border border-line !py-0.5"
              onClick={() => setUsd(String(Math.round(riskUsd * r)))}>{r}R = {money(riskUsd * r)}</button>
          ))}
        </div>
      )}
      {trigger != null && (
        <div className="border border-line rounded px-2.5 py-1.5 tabular-nums">
          При цене <b>{fmtPrice(trigger)}</b> стоп перейдёт на <b>{fmtPrice(be)}</b> (безубыток с комиссиями).
        </div>
      )}
      {trigger != null && !valid && <div className="text-down">Это меньше комиссий: безубыток {fmtPrice(be)}.</div>}
      {p.auto_breakeven && (
        <button className="text-dim underline" onClick={async () => { await api.clearAutoBreakeven(p.id); await onDone(); }}>
          выключить авто-БУ (сейчас при {fmtPrice(p.auto_breakeven.trigger)})
        </button>
      )}
      <div className="text-dim">Сработает один раз и только если стоп от этого станет ближе. Агент выхода может двигать стоп и сам.</div>
    </ConfirmDialog>
  );
}
