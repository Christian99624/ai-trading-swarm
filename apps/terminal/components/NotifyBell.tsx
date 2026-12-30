"use client";

import { useCallback, useEffect, useState } from "react";
import {
  currentSubscription, daysWord, disablePush, enablePush, healthState, isIOS, isStandalone, lostExchanges, notifyApi, pushSupported,
  type Category, type HealthInfo, type HealthKey, type HealthRow, type HealthState, type NotifyConfig, type NotifyItem, type Summary,
} from "@/lib/notify";
import { useStore } from "@/lib/store";
import { leaving, slide } from "@/lib/motion";

const SEEN_KEY = "notify:seen";
const CAT_ICON: Record<string, string> = { entries: "↗", exits: "↘", pauses: "⏸", failures: "!", keys: "⚿", summary: "☀", weekly: "7", test: "✓" };
const CAT_CLS: Record<string, string> = {
  entries: "pill-run", exits: "pill-off", pauses: "pill-wait", failures: "pill-no", keys: "pill-wait", summary: "pill-ok", weekly: "pill-ok", test: "pill-ok",
};

function when(ts: string): string {
  const d = new Date(ts);
  const today = new Date().toDateString() === d.toDateString();
  return today ? d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function money(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  const s = Math.abs(v).toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return (v > 0 ? "+" : v < 0 ? "−" : "") + s;
}
const pnl = (v: number | null | undefined) => (v === null || v === undefined || v === 0 ? "" : v > 0 ? "text-up" : "text-down");

/** Bell in the header: the notification feed, phone push settings and the morning summary. */
export function NotifyBell() {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"feed" | "health" | "settings">("feed");
  const [items, setItems] = useState<NotifyItem[]>([]);
  const [seen, setSeen] = useState("");
  const [summaryOpen, setSummaryOpen] = useState(false);
  const [health, setHealth] = useState<HealthInfo | null>(null);

  const load = useCallback(async () => {
    notifyApi.health().then((h) => { setHealth(h); useStore.getState().setLostExchanges(lostExchanges(h)); }).catch(() => undefined);
    try { setItems(await notifyApi.history()); } catch { /* gateway without notifier: keep quiet */ }
  }, []);

  useEffect(() => {
    setSeen(localStorage.getItem(SEEN_KEY) ?? "");
    load();
    const t = setInterval(load, 30_000);
    // a tapped summary push opens /?summary=1
    if (new URLSearchParams(window.location.search).get("summary")) setSummaryOpen(true);
    // a tapped push about a failure or a key opens /?health=1; the bell is in the page twice (wide and narrow header)
    if (new URLSearchParams(window.location.search).get("health")) { setTab("health"); setOpen(true); }
    if (pushSupported()) navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => undefined);
    return () => clearInterval(t);
  }, [load]);

  const state = healthState(health);
  const unread = items.filter((i) => i.ts > seen).length;

  function toggle() {
    if (!open && items[0]) { localStorage.setItem(SEEN_KEY, items[0].ts); setSeen(items[0].ts); }
    setOpen((o) => !o);
  }

  return (
    <div className="relative">
      <button onClick={toggle} aria-label="Уведомления" title="Уведомления"
        className="btn relative border border-line bg-panel text-[14px] leading-none px-2.5 max-md:px-2">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
          <path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
        </svg>
        {unread > 0 && <span className="absolute -top-1 -right-1 min-w-4 h-4 px-1 rounded-full bg-down text-white text-[10px] font-bold flex items-center justify-center">
          {unread > 9 ? "9+" : unread}</span>}
        {state !== "ok" && <span className={`absolute -bottom-0.5 -right-0.5 w-2.5 h-2.5 rounded-full border-2 border-panel ${DOT[state]}`} />}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-30" onClick={() => setOpen(false)} />
          <div ref={leaving} className="pop absolute right-0 top-11 z-40 panel w-[380px] shadow-xl overflow-hidden
            max-md:fixed max-md:left-2 max-md:right-2 max-md:top-14 max-md:w-auto">
            <div className="flex items-center border-b border-line px-2">
              <button ref={tab === "feed" ? slide : undefined} className="tab" data-active={tab === "feed"} onClick={() => setTab("feed")}>Лента</button>
              <button ref={tab === "health" ? slide : undefined} className="tab flex items-center gap-1.5" data-active={tab === "health"} onClick={() => setTab("health")}>Связь
                {state !== "ok" && <span className={`w-1.5 h-1.5 rounded-full ${DOT[state]}`} />}</button>
              <button ref={tab === "settings" ? slide : undefined} className="tab" data-active={tab === "settings"} onClick={() => setTab("settings")}>Настройки</button>
              <button className="ml-auto btn text-accent text-[12px] !px-1.5" onClick={() => { useStore.getState().setWeekFocus("last"); setOpen(false); }}>Неделя</button>
              <button className="btn text-accent text-[12px] !px-1.5 whitespace-nowrap" onClick={() => { setSummaryOpen(true); setOpen(false); }}>Сводка</button>
            </div>
            {tab === "feed" ? <Feed items={items} /> : tab === "health" ? <Health h={health} /> : <div className="fade-in max-h-[70vh] overflow-auto"><NotifySettings /></div>}
          </div>
        </>
      )}
      {summaryOpen && <SummaryModal onClose={() => setSummaryOpen(false)} />}
    </div>
  );
}

function Feed({ items }: { items: NotifyItem[] }) {
  if (!items.length) return <div className="p-5 text-[13px] text-dim">Пока пусто. Здесь появятся входы, выходы, автопаузы и сбои.</div>;
  return (
    <div className="max-h-[60vh] overflow-auto divide-y divide-[var(--color-line)]">
      {items.map((i) => (
        <div key={i.ts + i.title} className="px-3 py-2.5 flex gap-2.5">
          <span className={`pill ${CAT_CLS[i.category] ?? "pill-off"} w-6 h-6 justify-center shrink-0`}>{CAT_ICON[i.category] ?? "•"}</span>
          <div className="min-w-0 flex-1">
            <div className="flex gap-2 items-baseline">
              <div className="text-[13px] font-bold leading-snug flex-1">{i.title}</div>
              <div className="text-[11px] text-dim tabular-nums shrink-0">{when(i.ts)}</div>
            </div>
            {i.body && <div className="text-[12px] text-dim leading-snug mt-0.5 break-words">{i.body}</div>}
          </div>
        </div>
      ))}
    </div>
  );
}

const DOT: Record<HealthState, string> = { ok: "bg-up", warn: "bg-warn", down: "bg-down" };
const WORD: Record<HealthState, string> = { ok: "работает", warn: "проверяем", down: "сбой" };
const TEXT: Record<HealthState, string> = { ok: "text-dim", warn: "text-warn", down: "text-down" };

/** «Связь»: do the exchanges and our services answer, and until when the API keys are valid. */
function Health({ h }: { h: HealthInfo | null }) {
  if (!h) return <div className="p-5 text-[13px] text-dim">Загружаю…</div>;
  if (!h.ts) return <div className="p-5 text-[13px] text-dim">Проверок ещё не было. Первая будет через минуту после запуска.</div>;
  const badServices = h.services.filter((s) => s.state !== "ok");
  return (
    <div className="fade-in max-h-[70vh] overflow-auto p-3 space-y-3 text-[13px]">
      {h.stale && <div className="rounded-xl bg-panel2 p-3 text-down font-semibold leading-snug">
        Сервис уведомлений молчит с {when(h.ts)}: пуши о сбоях сейчас не придут, а данные ниже устарели.</div>}
      <HealthGroup title="Биржи">{h.exchanges.length ? h.exchanges.map((r) => <HealthLine key={r.id} r={r} />)
        : <div className="text-dim">Счета не подключены</div>}</HealthGroup>
      <HealthGroup title="Сервисы">
        {badServices.map((r) => <HealthLine key={r.id} r={r} />)}
        {badServices.length < h.services.length && <div className="flex items-center gap-2">
          <span className={`w-2 h-2 rounded-full shrink-0 ${DOT.ok}`} />
          <span className="flex-1">{badServices.length ? "Остальные" : "Все сервисы"}: {h.services.length - badServices.length}</span>
          <span className="text-dim text-[12px]">работают</span></div>}
      </HealthGroup>
      {h.keys.length > 0 && <HealthGroup title="Ключи">{h.keys.map((k) => <KeyLine key={k.id} k={k} />)}</HealthGroup>}
      <div className="text-[11px] text-dim">Проверено {when(h.ts)}, проверка раз в 30 секунд.</div>
    </div>
  );
}

function HealthGroup({ title, children }: { title: string; children: React.ReactNode }) {
  return <section><div className="font-bold mb-1.5">{title}</div><div className="rounded-xl bg-panel2 px-3 py-2.5 space-y-2">{children}</div></section>;
}

function HealthLine({ r }: { r: HealthRow }) {
  return (
    <div>
      <div className="flex items-center gap-2">
        <span className={`w-2 h-2 rounded-full shrink-0 ${DOT[r.state]}`} />
        <span className="flex-1 font-semibold">{r.name}</span>
        <span className={`text-[12px] tabular-nums ${TEXT[r.state]}`}>
          {r.state === "down" && r.since ? `сбой с ${when(r.since)}` : WORD[r.state]}</span>
      </div>
      {r.detail && <div className="pl-4 text-[12px] text-dim leading-snug">{r.detail}</div>}
    </div>
  );
}

function KeyLine({ k }: { k: HealthKey }) {
  const over = k.state === "down";
  return (
    <div className="flex items-center gap-2">
      <span className={`w-2 h-2 rounded-full shrink-0 ${DOT[k.state]}`} />
      <span className="flex-1 font-semibold">{k.name}</span>
      <span className={`text-[12px] tabular-nums ${TEXT[k.state]}`}>
        {!k.until ? "без срока" : over ? `истёк ${new Date(k.until).toLocaleDateString("ru-RU")}`
          : `до ${new Date(k.until).toLocaleDateString("ru-RU")}, ${k.days ? daysWord(k.days) : "меньше суток"}`}</span>
    </div>
  );
}

/** Phone push and what to send: in the bell and in «Настройки профиля». */
export function NotifySettings() {
  const [cfg, setCfg] = useState<NotifyConfig | null>(null);
  const [subscribed, setSubscribed] = useState<boolean | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try { setCfg(await notifyApi.config()); } catch (e) { setMsg(String((e as Error).message)); }
    try { setSubscribed(!!(await currentSubscription())); } catch { setSubscribed(false); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const iosNeedsInstall = isIOS() && !isStandalone();

  async function enable() {
    if (!cfg) return;
    setBusy(true); setMsg("");
    try { await enablePush(cfg.public_key); setMsg("Готово: это устройство будет получать уведомления."); }
    catch (e) { setMsg(String((e as Error).message)); }
    setBusy(false); load();
  }
  async function disable() {
    setBusy(true); await disablePush().catch(() => undefined); setBusy(false); setMsg(""); load();
  }
  async function test() {
    setMsg("");
    try { await notifyApi.test(); setMsg("Отправлено. Уведомление придёт на все подключённые устройства через несколько секунд."); }
    catch (e) { setMsg(String((e as Error).message)); }
  }
  async function setPref(p: Partial<NotifyConfig["prefs"]>) {
    if (!cfg) return;
    setCfg({ ...cfg, prefs: { ...cfg.prefs, ...p } });
    try { const prefs = await notifyApi.prefs(p); setCfg((c) => (c ? { ...c, prefs } : c)); }
    catch (e) { setMsg(String((e as Error).message)); load(); }
  }

  return (
    <div className="p-3 space-y-3 text-[13px]">
      <div className="rounded-xl bg-panel2 p-3 space-y-2">
        <div className="font-bold">Это устройство</div>
        {!pushSupported() && !iosNeedsInstall && <div className="text-dim">Этот браузер не поддерживает push-уведомления.</div>}
        {iosNeedsInstall && (
          <div className="text-dim leading-snug">
            На iPhone уведомления работают только из приложения на экране «Домой»:
            нажмите <b className="text-text">Поделиться</b> → <b className="text-text">На экран «Домой»</b>,
            откройте Swarm с иконки, войдите и включите уведомления здесь.
          </div>
        )}
        {pushSupported() && (subscribed
          ? <div className="flex items-center gap-2"><span className="pill pill-ok">включены</span>
              <button className="btn text-dim text-[12px] ml-auto" disabled={busy} onClick={disable}>Отключить</button></div>
          : <button className="btn bg-accent text-white w-full" disabled={busy || !cfg} onClick={enable}>
              {busy ? "Подключаю…" : "Включить уведомления на этом устройстве"}</button>)}
        {msg && <div className="text-[12px] leading-snug">{msg}</div>}
      </div>

      {cfg && (
        <>
          <div className="space-y-1">
            <div className="font-bold mb-1">Что присылать</div>
            {(Object.keys(cfg.categories) as Category[]).map((k) => (
              <label key={k} className="flex items-center gap-2 py-1 cursor-pointer">
                <input type="checkbox" className="accent-[var(--color-accent)] w-4 h-4" checked={!!cfg.prefs[k]}
                  onChange={(e) => setPref({ [k]: e.target.checked })} />
                <span className="flex-1">{cfg.categories[k]}</span>
                {k === "summary" && (
                  <select className="input py-0.5 text-[12px] !w-auto shrink-0" value={cfg.prefs.summary_hour}
                    onChange={(e) => setPref({ summary_hour: Number(e.target.value) })}>
                    {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}
                  </select>
                )}
              </label>
            ))}
            <div className="text-[11px] text-dim">Недельный отчёт приходит в час сводки. Часовой пояс: {cfg.prefs.tz}</div>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-dim text-[12px] flex-1">Устройств подключено: {cfg.devices.length}</span>
            <button className="btn border border-line bg-panel text-[12px]" disabled={!cfg.devices.length} onClick={test}>Проверить</button>
          </div>
          {cfg.devices.length > 0 && (
            <ul className="text-[11px] text-dim space-y-0.5">
              {cfg.devices.map((d) => <li key={d.endpoint}>{d.device || "устройство"}{d.created_at ? ` · с ${when(d.created_at)}` : ""}</li>)}
            </ul>
          )}
        </>
      )}
    </div>
  );
}

function SummaryModal({ onClose }: { onClose: () => void }) {
  const [s, setS] = useState<Summary | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");

  useEffect(() => {
    notifyApi.summary().then((x) => setS("label" in x ? (x as Summary) : null)).catch((e) => setErr(String(e.message)))
      .finally(() => setLoading(false));
  }, []);

  async function rebuild() {
    setLoading(true); setErr("");
    try { setS(await notifyApi.runSummary()); } catch (e) { setErr(String((e as Error).message)); }
    setLoading(false);
  }

  return (
    <div ref={leaving} className="overlay fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 max-md:p-0 max-md:items-stretch" onClick={onClose}>
      <div className="panel w-[560px] max-w-full max-h-[90vh] overflow-auto p-5 space-y-4 shadow-2xl max-md:max-h-full max-md:rounded-none"
        onClick={(e) => e.stopPropagation()} role="dialog" aria-modal>
        <div className="flex items-start gap-3">
          <div className="flex-1">
            <div className="text-[11px] text-dim font-semibold">утренняя сводка · последние 24 часа</div>
            <div className="text-[22px] font-extrabold tracking-[-0.03em]">{s ? `Сводка ${s.label}` : "Сводка"}</div>
            {s && <div className="text-[11px] text-dim">собрана {when(s.created_at)}</div>}
          </div>
          <button className="btn border border-line bg-panel text-[12px]" disabled={loading} onClick={rebuild}>{loading ? "…" : "Собрать сейчас"}</button>
          <button className="btn text-dim text-[16px] leading-none" onClick={onClose} aria-label="Закрыть">✕</button>
        </div>
        {err && <div className="text-down text-[12px]">{err}</div>}
        {!s && !loading && !err && <div className="text-dim text-[13px]">Сводки ещё не было. Нажмите «Собрать сейчас».</div>}
        {s && (
          <>
            <div className="grid grid-cols-3 gap-2 max-md:grid-cols-3">
              <Kpi label="Итог, USDT" value={money(s.net)} cls={pnl(s.net)} />
              <Kpi label="Сделок / в плюс" value={`${s.trades} / ${s.wins}`} />
              <Kpi label="Капитал" value={money(s.equity_change)} cls={pnl(s.equity_change)}
                sub={s.equity_end !== null ? s.equity_end.toLocaleString("ru-RU", { maximumFractionDigits: 0 }) : undefined} />
            </div>

            <section>
              <div className="font-bold text-[13px] mb-1.5">{s.problems.length ? `Что не так (${s.problems.length})` : "Что не так"}</div>
              {s.problems.length ? (
                <ul className="space-y-1">
                  {s.problems.map((p) => <li key={p} className="flex gap-2 text-[12.5px] leading-snug"><span className="text-down font-bold">!</span>{p}</li>)}
                </ul>
              ) : <div className="text-[12.5px] text-up font-semibold">Проблем не найдено</div>}
            </section>

            {s.strategies.length > 0 && (
              <section>
                <div className="font-bold text-[13px] mb-1.5">По стратегиям</div>
                <table className="w-full text-[12.5px] tabular-nums">
                  <thead><tr className="text-dim text-left text-[11px]"><th className="font-semibold py-1">Стратегия</th>
                    <th className="font-semibold text-right">Сделки</th><th className="font-semibold text-right">В плюс</th>
                    <th className="font-semibold text-right">Ср. R</th><th className="font-semibold text-right">USDT</th></tr></thead>
                  <tbody>{[...s.strategies].reverse().map((r) => (
                    <tr key={r.strategy} className="border-t border-line">
                      <td className="py-1 font-sans font-semibold">{r.strategy}</td><td className="text-right">{r.trades}</td>
                      <td className="text-right">{r.wins}</td><td className="text-right">{r.avg_r === null ? "—" : r.avg_r.toFixed(2)}</td>
                      <td className={`text-right font-semibold ${pnl(r.net)}`}>{money(r.net)}</td></tr>))}</tbody>
                </table>
              </section>
            )}

            {s.trade_list.length > 0 && (
              <section>
                <div className="font-bold text-[13px] mb-1.5">Сделки</div>
                <ul className="text-[12px] space-y-1 tabular-nums">
                  {s.trade_list.map((t) => (
                    <li key={t.closed_at + t.symbol} className="flex gap-2">
                      <span className="text-dim w-11">{when(t.closed_at).slice(-5)}</span>
                      <span className="font-semibold w-24 truncate">{t.symbol.replace("USDT", "")} {t.side.toUpperCase()}</span>
                      <span className="text-dim flex-1 truncate font-sans">{t.strategy} · {t.reason}</span>
                      <span className={`font-semibold ${pnl(t.net)}`}>{money(t.net)}</span>
                    </li>))}
                </ul>
              </section>
            )}

            <section>
              <div className="font-bold text-[13px] mb-1.5">Открыто сейчас</div>
              {s.open_positions.length ? (
                <div className="flex flex-wrap gap-1.5">
                  {s.open_positions.map((p) => <span key={p.symbol} className="chip border border-line">{p.symbol.replace("USDT", "")} {p.side.toUpperCase()} · {p.strategy}</span>)}
                </div>
              ) : <div className="text-[12.5px] text-dim">Нет открытых позиций</div>}
            </section>
          </>
        )}
      </div>
    </div>
  );
}

function Kpi({ label, value, cls = "", sub }: { label: string; value: string; cls?: string; sub?: string }) {
  return (
    <div className="rounded-xl bg-panel2 px-3 py-2.5">
      <div className="text-[11px] text-dim font-semibold">{label}</div>
      <div className={`text-[17px] font-extrabold tabular-nums max-md:text-[15px] ${cls}`}>{value}</div>
      {sub && <div className="text-[11px] text-dim tabular-nums">{sub}</div>}
    </div>
  );
}
