"use client";

import { useEffect, useState } from "react";
import { type Demo, type DemoAccount as Account, site } from "@/lib/siteApi";
import { Field, Message, PasswordField, useAction } from "./Form";
import { StrategiesCard } from "./StrategiesCard";
import { money, TradingCard } from "./TradingCard";

const day = (iso: string) => new Date(iso).toLocaleDateString("ru-RU");

/** The user's own Bybit demo account: connect with an API key, replace the key, disconnect. */
export function DemoAccount({ children }: { children: React.ReactNode }) {
  const [demo, setDemo] = useState<Demo | null>(null);
  const [replacing, setReplacing] = useState(false);
  const [offline, setOffline] = useState(false);
  const { error, run } = useAction();
  useEffect(() => { void run(async () => setDemo(await site.demo())); }, []);
  const t = demo?.account?.trading;
  const live = !!t && (t.on || t.stopping || t.active > 0);
  useEffect(() => {
    if (!live) return;
    // an answer that was under way when the user pressed a button must not undo what the button showed
    let current = true;
    const timer = setInterval(() => { void site.demo().then((d) => { if (current) { setDemo(d); setOffline(false); } }, () => setOffline(true)); }, 5000);
    return () => { current = false; clearInterval(timer); };
  }, [live, demo]);
  if (!demo) return <><section className="site-card"><h3>Демо-счёт Bybit</h3><Message error={error} /></section>{children}</>;
  if (!demo.available && !demo.account) {
    return <>
      <section className="site-card"><h3>Демо-счёт Bybit</h3><p>Подключение счетов пока закрыто. Ничего делать не нужно.</p></section>
      {children}
    </>;
  }
  const acc = demo.account;
  const trading = acc && <TradingCard t={acc.trading} offline={offline && live} onChange={setDemo} />;
  if (acc && !replacing) {
    return (
      <>
        <div className="stack">
          <Connected acc={acc} canReplace={demo.available} onReplace={() => setReplacing(true)} onGone={setDemo} />
          {trading}
        </div>
        <div className="stack">
          <StrategiesCard t={acc.trading} onChange={setDemo} />
          {children}
        </div>
      </>
    );
  }
  return (
    <>
      <div className="stack">
        <Connect acc={acc} onDone={(d) => { setDemo(d); setReplacing(false); }} onCancel={acc ? () => setReplacing(false) : undefined} />
        {live && trading}
      </div>
      <div className="stack">
        <HowTo ip={demo.server_ip} />
        {children}
      </div>
    </>
  );
}

function Connect({ acc, onDone, onCancel }: { acc: Account | null; onDone: (d: Demo) => void; onCancel?: () => void }) {
  const [name, setName] = useState(acc?.name ?? "Мой демо-счёт");
  const [key, setKey] = useState("");
  const [secret, setSecret] = useState("");
  const { busy, error, run } = useAction();
  return (
    <section className="site-card">
      <h3>{acc ? "Заменить ключ" : "Подключить демо-счёт Bybit"}</h3>
      <p>{acc ? "Старый ключ работает, пока новый не пройдёт проверку." : "Мы проверим ключ на Bybit. Само подключение сделок не открывает."}</p>
      <form className="mt-5" autoComplete="off" onSubmit={(e) => { e.preventDefault(); void run(async () => onDone(await site.connectDemo(name, key, secret))); }}>
        <Field label="Название" value={name} onChange={(e) => setName(e.target.value)} maxLength={40} />
        <Field label="API Key" value={key} onChange={(e) => setKey(e.target.value)} required maxLength={100} autoComplete="off" autoCapitalize="none" spellCheck={false} />
        <PasswordField label="API Secret" value={secret} onChange={setSecret} secret />
        <Message error={error} />
        <button className="site-btn w-full" disabled={busy}>{busy ? "Проверяем на Bybit…" : "Проверить и подключить"}</button>
        {onCancel && <button type="button" className="site-link block mx-auto mt-4" onClick={onCancel}>Отмена</button>}
      </form>
      <p className="site-cap">Подходит только ключ, созданный в Demo Trading. Ключ и секрет хранятся в зашифрованном виде.</p>
    </section>
  );
}

function HowTo({ ip }: { ip: string | null }) {
  const [copied, setCopied] = useState(false);
  const steps: [string, React.ReactNode][] = [
    ["Включите Demo Trading", "На сайте Bybit наведите на аватар и выберите Demo Trading."],
    ["Создайте API-ключ", "Там же откройте раздел API. Доступ: чтение и запись. Права: контракты, ордера и позиции."],
    ...(ip ? [["Привяжите IP платформы", <>
      <span className="font-mono text-text">{ip}</span>{" "}
      <button type="button" className="site-link" onClick={() => void navigator.clipboard?.writeText(ip).then(() => setCopied(true), () => {})}>{copied ? "Скопировано" : "Скопировать"}</button>
      <br />Без привязки ключ со временем истечёт.</>] as [string, React.ReactNode]] : []),
    ["Вставьте ключ и секрет в форму", "Секрет Bybit показывает один раз."],
  ];
  return (
    <section className="site-card">
      <h3 className="mb-4">Где взять ключ</h3>
      <ol>
        {steps.map(([title, text], i) => (
          <li key={title} className="howto"><span className="step-n" aria-hidden>{i + 1}</span><div><b>{title}</b><p>{text}</p></div></li>
        ))}
      </ol>
    </section>
  );
}

function Connected({ acc, canReplace, onReplace, onGone }: { acc: Account; canReplace: boolean; onReplace: () => void; onGone: (d: Demo) => void }) {
  const [asking, setAsking] = useState(false);
  const { busy, error, run } = useAction();
  return (
    <section className="site-card">
      <div className="flex items-center justify-between gap-4">
        <h3 className="min-w-0 truncate">{acc.name}</h3><span className="pill pill-ok">Подключён</span>
      </div>
      <div className="demo-sum">{money(acc.trading.equity ?? acc.equity)} <small>USDT</small></div>
      <div className="site-cap !mt-0 mb-4">{acc.trading.equity ? "Баланс с открытыми сделками" : `Баланс на момент проверки ключа, ${day(acc.checked_at)}`}</div>
      <div className="kv"><span>Ключ</span><b className="font-mono">{acc.key_hint}</b></div>
      <div className="kv"><span>Сервер</span><span>Bybit Demo Trading</span></div>
      <div className="kv"><span>Права</span><span>Контракты: ордера и позиции</span></div>
      <div className="kv"><span>Срок ключа</span><span>{acc.ip_bound ? "Не истекает, привязан к IP" : acc.key_expires_at ? `До ${day(acc.key_expires_at)}` : "Без привязки к IP"}</span></div>
      <Message error={error} />
      {asking ? (
        <div className="pt-4 border-t border-line">
          <p className="text-[14px] mb-3">{acc.trading.active > 0 && <b className="block mb-2 text-down">Сделки роя ещё открыты. После отключения рой их не закроет, на Bybit останутся только стопы. Сначала нажмите «Стоп всё».</b>}Ключ удалится с платформы. Сам ключ на Bybit останется, его можно удалить там.</p>
          <div className="flex gap-3">
            <button className="site-btn small danger" disabled={busy} onClick={() => run(async () => onGone(await site.disconnectDemo()))}>Отключить счёт</button>
            <button className="site-btn small ghost" onClick={() => setAsking(false)}>Отмена</button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap gap-3 pt-4 border-t border-line">
          {canReplace && <button className="site-btn small ghost" onClick={onReplace}>Заменить ключ</button>}
          <button className="site-btn small danger" onClick={() => setAsking(true)}>Отключить счёт</button>
        </div>
      )}
    </section>
  );
}
