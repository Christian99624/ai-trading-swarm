"use client";

import { useEffect, useState } from "react";
import { HyperliquidLimits } from "@/components/HyperliquidLimits";
import { ConfirmDialog } from "@/components/ConfirmChange";
import { api } from "@/lib/api";
import { num } from "@/lib/format";
import type { HlStatus } from "@/lib/types";

const clean = (e: unknown) => (e as Error).message.replace(/^\d{3}: /, "");

/** «Hyperliquid» in «Настройки профиля»: wallet address and API-wallet key. The key goes one way: it is never shown again. */
export function HyperliquidSettings() {
  const [st, setSt] = useState<HlStatus | null>(null);
  const [address, setAddress] = useState("");
  const [key, setKey] = useState("");
  const [edit, setEdit] = useState(false);
  const [busy, setBusy] = useState(false);
  const [ask, setAsk] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => {
    const load = () => api.hyperliquid().then(setSt).catch(() => {});
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);
  const connected = !!st?.address;
  const live = !!st?.live;
  const form = edit || !connected;

  async function run(f: () => Promise<string>) {
    setBusy(true); setMsg(null);
    try { setMsg({ ok: true, text: await f() }); } catch (e) { setMsg({ ok: false, text: clean(e) }); } finally { setBusy(false); }
  }
  const save = () => run(async () => {
    await api.hyperliquidConnect(address.trim(), key.trim());
    setKey(""); setEdit(false);
    return "Сохранено. Через несколько секунд здесь появится баланс.";
  });
  const remove = () => run(async () => { await api.hyperliquidDisconnect(); return "Ключ удалён с сервера."; });

  async function setLive(on: boolean) {
    await api.hyperliquidLive(on);
    setSt((s) => (s ? { ...s, live: on } : s));
    setAsk(false);
  }

  return (
    <section className="panel p-5">
      <div className="flex items-center justify-between mb-2 gap-2">
        <h2 className="font-extrabold text-[15px]">Hyperliquid</h2>
        <span className={`text-[11.5px] font-semibold ${connected ? (st?.ok ? "text-up" : "text-warn") : "text-dim"}`}>
          {connected ? (st?.live ? "подключён · реальные деньги" : "подключён · проверка без ордеров") : "не подключён"}</span>
      </div>
      {connected && st && (
        <div className="text-[13px]">
          <Line label="Кошелёк"><span className="tabular-nums" title={st.address ?? ""}>{st.address?.slice(0, 6)}…{st.address?.slice(-4)}</span></Line>
          <Line label="Капитал"><b className="tabular-nums">{st.ok && st.equity ? `${num(st.equity)} USDC` : "—"}</b></Line>
          {st.agent_until && <Line label="Ключ действует до">{new Date(st.agent_until).toLocaleDateString("ru-RU")}</Line>}
        </div>
      )}
      {connected && st && (
        <div className="flex items-center justify-between gap-4 py-2.5 border-t border-line text-[13px]">
          <div>
            <div className="text-muted">Реальные ордера</div>
            <div className="text-[11.5px] text-dim leading-snug">{live
              ? "Рой сам открывает и закрывает сделки на этом счёте."
              : "Выключены: рой только показывает, что открыл бы."}</div>
          </div>
          <button type="button" role="switch" aria-checked={live} aria-label="Реальные ордера на Hyperliquid"
            disabled={!live && !st.ok} onClick={() => setAsk(true)}
            className={`shrink-0 w-11 h-6 rounded-full p-0.5 transition-colors disabled:opacity-50 ${live ? "bg-up" : "bg-edge"}`}>
            <span className={`block w-5 h-5 rounded-full bg-white transition-transform ${live ? "translate-x-5" : ""}`} />
          </button>
        </div>
      )}
      {connected && st?.ok && st.max_positions != null && <HyperliquidLimits st={st} />}
      {ask && st && (live ? (
        <ConfirmDialog title="Выключить реальные ордера?" okText="Выключить" note="Включить снова можно здесь же."
          onOk={() => setLive(false)} onCancel={() => setAsk(false)}>
          <p>Новых сделок на Hyperliquid не будет. Уже открытые рой доведёт до закрытия.</p>
        </ConfirmDialog>
      ) : (
        <ConfirmDialog title="Включить реальные ордера?" okText="Включить" danger
          note="Сработает через несколько секунд, со следующей новой сделки роя."
          onOk={() => setLive(true)} onCancel={() => setAsk(false)}>
          <p>Рой будет сам открывать и закрывать сделки на ваши деньги{st.equity ? `: на счёте ${num(st.equity)} USDC` : ""}.</p>
          <p className="text-muted">Риск {num(st.risk_pct ?? 0, 1)}% на сделку. Новых сделок не будет ниже {num(st.day?.floor ?? 0)} USDC
            за день, а ниже {num(st.floor ?? 0)} USDC рой закроет свои сделки и остановится. При резком движении цены убыток может быть больше.</p>
        </ConfirmDialog>
      ))}
      {st?.enabled && st.error && <div className="text-warn text-[12px] py-2 break-words">{st.error}</div>}
      {form && (
        <form className="grid gap-3 pt-2" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <label className="grid gap-1 text-[12px] text-muted">Адрес основного кошелька, где лежат USDC (не API-кошелька)
            <input className="input w-full" placeholder="0x…" autoComplete="off" spellCheck={false} autoCapitalize="off"
              value={address} onChange={(e) => setAddress(e.target.value)} /></label>
          <label className="grid gap-1 text-[12px] text-muted">Приватный ключ API-кошелька
            <input className="input w-full" type="password" placeholder="64 символа" autoComplete="new-password" spellCheck={false}
              value={key} onChange={(e) => setKey(e.target.value)} /></label>
          <p className="text-[11.5px] text-dim leading-snug">
            Ключ создаётся на <a className="text-accent underline" href="https://app.hyperliquid.xyz/API" target="_blank" rel="noreferrer">app.hyperliquid.xyz/API</a>.
            Сид-фразу и ключ основного кошелька сюда не вводите. Ключ хранится на сервере в зашифрованном виде, увидеть его снова нельзя, только заменить.</p>
          <div className="flex items-center gap-3">
            <button type="submit" disabled={busy || !address || !key}
              className="btn bg-accent text-white px-4 h-9 rounded-[9px] font-bold disabled:opacity-50">{busy ? "Сохраняю…" : "Подключить"}</button>
            {edit && <button type="button" className="text-[12px] text-dim underline" onClick={() => { setEdit(false); setKey(""); setMsg(null); }}>отменить</button>}
          </div>
        </form>
      )}
      {!form && (
        <div className="flex items-center gap-4 pt-3 border-t border-line text-[12px]">
          <button className="text-accent font-semibold" onClick={() => { setAddress(st?.address ?? ""); setEdit(true); setMsg(null); }}>Заменить ключ</button>
          <button className="text-dim underline" disabled={busy} onClick={remove}>Удалить</button>
        </div>
      )}
      {msg && <div role="status" className={`text-[12px] pt-2 ${msg.ok ? "text-up" : "text-down"}`}>{msg.text}</div>}
    </section>
  );
}

function Line({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="flex items-center justify-between gap-4 py-2.5 border-t border-line"><span className="text-muted">{label}</span>{children}</div>;
}
