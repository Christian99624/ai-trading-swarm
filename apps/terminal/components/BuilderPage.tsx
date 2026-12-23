"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  blankSpec, builderApi, op, type BuilderItem, type BuilderMeta, type Cond, type Operand, type Spec,
} from "@/lib/builderApi";
import { slide } from "@/lib/motion";

/** «Конструктор»: the user's own strategies from rule blocks, described in words or assembled by hand,
 *  tested by the lab and put into trading the same way as the lab's strategies. */
export function BuilderPage() {
  const [meta, setMeta] = useState<BuilderMeta | null>(null);
  const [items, setItems] = useState<BuilderItem[]>([]);
  const [cur, setCur] = useState<string | null>(null);
  const [spec, setSpec] = useState<Spec | null>(null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [notes, setNotes] = useState<string[] | null>(null);

  const item = items.find((x) => x.id === cur) ?? null;
  const load = useCallback(async () => {
    const ls = await builderApi.list();
    setItems(ls);
    return ls;
  }, []);

  useEffect(() => {
    builderApi.meta().then((m) => {
      setMeta(m);
      void load().then((ls) => {
        if (ls.length) { setCur(ls[0].id); setSpec(ls[0].spec); } else setSpec(blankSpec(m.symbols.slice(0, 3)));
      });
    }).catch((e) => setErr(String(e.message ?? e)));
  }, [load]);

  // the open strategy with its equity curve (the list leaves it out)
  const stamp = item ? `${item.id}:${item.result?.version ?? ""}:${item.test?.state ?? ""}` : "";
  useEffect(() => {
    if (!item || !item.result || item.result.equity) return;
    builderApi.get(item.id).then((x) => setItems((ls) => ls.map((y) => (y.id === x.id ? x : y)))).catch(() => {});
  }, [stamp]); // eslint-disable-line react-hooks/exhaustive-deps

  // a test in progress: follow it
  const testing = item?.test && (item.test.state === "queued" || item.test.state === "running");
  useEffect(() => {
    if (!testing || !cur) return;
    const t = setInterval(async () => {
      try {
        const x = await builderApi.get(cur);
        setItems((ls) => ls.map((y) => (y.id === x.id ? x : y)));
      } catch { /* next tick */ }
    }, 3000);
    return () => clearInterval(t);
  }, [testing, cur]);

  const edit = (s: Spec) => { setSpec(s); setDirty(true); };
  const run = async (what: string, f: () => Promise<void>) => {
    setBusy(what); setErr(null);
    try { await f(); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(null); }
  };

  async function save(): Promise<BuilderItem> {
    if (!spec) throw new Error("нет правил");
    const x = cur ? await builderApi.update(cur, spec) : await builderApi.create(spec);
    setCur(x.id); setDirty(false);
    await load();
    return x;
  }

  const open = (x: BuilderItem | null) => {
    setErr(null); setNotes(null); setDirty(false);
    if (x) { setCur(x.id); setSpec(x.spec); } else if (meta) { setCur(null); setSpec(blankSpec(meta.symbols.slice(0, 3))); }
  };

  if (!meta || !spec) {
    return <div className="px-6 py-10 text-dim">{err ? `Конструктор недоступен: ${err}` : "Загрузка…"}</div>;
  }
  const live = !!item?.live;
  const res = item?.result_fresh ? item.result : null;

  return (
    <div className="px-6 pb-6 space-y-4 max-md:px-2">
      {/* saved strategies */}
      <div className="flex flex-wrap items-center gap-2">
        <button onClick={() => open(null)} className={`btn border ${cur === null ? "border-accent text-accent bg-tint" : "border-edge bg-panel"}`}>+ Новая</button>
        {items.map((x) => (
          <button key={x.id} onClick={() => open(x)}
            className={`btn border flex items-center gap-2 ${x.id === cur ? "border-accent bg-tint" : "border-edge bg-panel"}`}>
            {x.name}
            {x.live && <span className="pill pill-run">● торгует</span>}
            {x.result && <Verdict v={x.result.verdict} stale={!x.result_fresh} />}
          </button>
        ))}
        <div className="ml-auto flex gap-2 max-md:ml-0">
          <button className="btn border border-edge bg-panel" disabled={!!busy || live || (!dirty && !!cur)}
            onClick={() => run("save", async () => { await save(); })}>{busy === "save" ? "Сохраняю…" : "Сохранить"}</button>
          <button className="btn bg-accent text-white" disabled={!!busy || !!testing || live}
            onClick={() => run("test", async () => {
              const x = dirty || !cur ? await save() : item!;
              await builderApi.test(x.id);
              await load();
            })}>▶ Протестировать</button>
        </div>
      </div>

      {err && <div className="panel px-4 py-2.5 text-down font-semibold">{err}</div>}

      {!meta.llm && (
        <div className="panel px-4 py-3 flex items-start gap-3 border-warn/50 bg-warn/5 max-md:flex-col">
          <span className="text-warn font-extrabold text-[15px] leading-none mt-0.5">!</span>
          <div className="flex-1 text-[12.5px] leading-snug">
            <b>Claude не подключён: «Опиши словами» пока не работает.</b> Нужен ключ Anthropic API: platform.claude.com →
            Billing (пополнить $5–10) → API Keys → Create Key, затем ключ ставится на сервер скрытым скриптом.
            Ключ не присылайте в чат. Остальной конструктор работает: правила можно собрать вручную или из шаблона.
          </div>
          <a href="https://platform.claude.com" target="_blank" rel="noreferrer"
            className="btn border border-warn/50 text-warn bg-panel shrink-0">Открыть консоль</a>
        </div>
      )}

      {/* describe in words */}
      <div className="panel p-4 flex gap-4 items-stretch max-md:flex-col">
        <div className="w-[190px] shrink-0 max-md:w-auto">
          <div className="font-bold text-[13px]">✦ Опиши словами</div>
          <div className="text-dim text-[11.5px] font-semibold mt-1 leading-snug">
            Claude переведёт текст в правила ниже. Ты проверяешь и правишь их перед тестом.</div>
        </div>
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3}
          placeholder="Например: покупай на откате в восходящем тренде: EMA 50 выше EMA 200, RSI опустился ниже 35 и развернулся вверх. Стоп 2 ATR, цель 3R. Шорты зеркально. BTC, ETH и SOL на 15 минутах."
          className="input flex-1 resize-none !font-sans leading-snug" />
        <div className="flex flex-col justify-center gap-1.5 shrink-0">
          <button className="btn bg-accent text-white" disabled={!!busy || live || text.trim().length < 5 || !meta.llm}
            onClick={() => run("draft", async () => {
              const d = await builderApi.draft(text, cur ? spec : null);
              edit(d.spec);
              setNotes([...(d.problem ? [`Проверь: ${d.problem}`] : []), ...d.notes]);
            })}>{busy === "draft" ? "Собираю…" : "✦ Собрать правила"}</button>
          <span className="text-[11px] text-dim font-semibold text-center">
            {meta.llm ? "≈ $0.01–0.05 за описание" : "нужен ключ Claude на сервере"}</span>
        </div>
      </div>
      {notes && notes.length > 0 && (
        <div className="panel px-4 py-3 text-[12px] border-accent/30 bg-tint2">
          <div className="font-bold mb-1">Что Claude предположил или заменил</div>
          <ul className="list-disc pl-5 space-y-0.5">{notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
        </div>
      )}

      <div className="grid grid-cols-[minmax(0,1fr)_380px] gap-4 max-lg:grid-cols-1">
        <fieldset disabled={live} className="panel min-w-0 disabled:opacity-80">
          {live && <div className="px-4 pt-3"><div className="pill pill-run">Стратегия в торговле: чтобы менять правила, сначала уберите её из торговли</div></div>}
          <Step n={1} title="Основа" />
          <div className="px-4 pb-3 flex flex-wrap gap-4 items-end">
            <Field label="Название"><input className="input w-[240px] !font-sans font-semibold" value={spec.name} maxLength={60}
              onChange={(e) => edit({ ...spec, name: e.target.value })} /></Field>
            <Field label="Таймфрейм"><Seg items={meta.timeframes.map((t) => [t, t])} value={spec.timeframe}
              onChange={(v) => edit({ ...spec, timeframe: v })} /></Field>
            <Field label="Направление"><Seg items={[["long", "Лонг"], ["short", "Шорт"], ["both", "Оба"]]} value={spec.sides}
              onChange={(v) => edit({ ...spec, sides: v as Spec["sides"] })} /></Field>
            <Field label="Монеты">
              <div className="flex flex-wrap gap-1">
                {meta.symbols.map((s) => {
                  const on = spec.symbols.includes(s);
                  return <button key={s} onClick={() => edit({ ...spec, symbols: on ? spec.symbols.filter((x) => x !== s) : [...spec.symbols, s] })}
                    className={`chip !text-[11.5px] !font-bold ${on ? "!bg-tint !text-accent !border-accent/40" : ""}`}>{s.replace("USDT", "")}</button>;
                })}
              </div>
            </Field>
          </div>

          <Step n={2} title={spec.sides === "short" && spec.short === null ? "Вход (условия для лонга, шорт зеркально)" : "Вход в лонг"}
            sub="все условия на закрытой свече, вход по рынку на следующей">
            <label className="ml-auto flex items-center gap-2 text-[12px] font-semibold text-accent cursor-pointer">
              <input type="checkbox" checked={spec.short === null}
                onChange={(e) => edit({ ...spec, short: e.target.checked ? null : JSON.parse(JSON.stringify(spec.long)) })} />
              Шорт: зеркально
            </label>
          </Step>
          <div className="px-4 pb-2"><Groups meta={meta} groups={spec.long} onChange={(g) => edit({ ...spec, long: g })} /></div>
          {spec.short !== null && (
            <>
              <Step n={2} title="Вход в шорт" />
              <div className="px-4 pb-2"><Groups meta={meta} groups={spec.short} onChange={(g) => edit({ ...spec, short: g })} /></div>
            </>
          )}
          <label className="mx-4 mb-3 flex items-center gap-2 text-[12px] font-semibold cursor-pointer">
            <input type="checkbox" checked={spec.trend_filter} onChange={(e) => edit({ ...spec, trend_filter: e.target.checked })} />
            Фильтр дневного тренда: лонги только выше дневной SMA 100, шорты только ниже
          </label>

          <Step n={3} title="Выход" />
          <div className="px-4 pb-3 flex flex-wrap gap-4 items-end">
            <Field label="Стоп">
              <div className="flex gap-1.5">
                <select className="input !w-auto !font-sans font-semibold" value={spec.exit.stop_kind}
                  onChange={(e) => edit({ ...spec, exit: { ...spec.exit, stop_kind: e.target.value as Spec["exit"]["stop_kind"],
                    stop_value: { atr: 2, swing: 10, pct: 1.5 }[e.target.value as "atr"] } })}>
                  <option value="atr">ATR 14 ×</option><option value="swing">за экстремумом N свечей</option><option value="pct">в процентах</option>
                </select>
                <Num value={spec.exit.stop_value} onChange={(v) => edit({ ...spec, exit: { ...spec.exit, stop_value: v ?? 0 } })} />
              </div>
            </Field>
            <Field label="Цель, R (пусто: без цели)">
              <Num value={spec.exit.target_r} empty onChange={(v) => edit({ ...spec, exit: { ...spec.exit, target_r: v } })} />
            </Field>
            <Field label="Макс. свечей в сделке">
              <Num value={spec.exit.time_stop_bars} empty int onChange={(v) => edit({ ...spec, exit: { ...spec.exit, time_stop_bars: v } })} />
            </Field>
            <Field label="Риск на сделку">
              <Seg items={meta.risks.map((r) => [String(r), `${r}%`])} value={String(spec.risk_pct)}
                onChange={(v) => edit({ ...spec, risk_pct: Number(v) })} />
            </Field>
          </div>
          <div className="px-4 pb-1 text-[12px] font-bold">Выход по сигналу <span className="text-dim font-semibold">(для лонга; шорт зеркально; необязательно)</span></div>
          <div className="px-4 pb-3"><Groups meta={meta} groups={spec.exit.exit_long} optional
            onChange={(g) => edit({ ...spec, exit: { ...spec.exit, exit_long: g } })} /></div>

          <div className="mx-4 mb-4 p-3 rounded-[10px] bg-tint2 border border-accent/20 text-[12px] flex flex-wrap gap-2 items-center">
            <span className="text-accent font-extrabold">i</span> Шаблоны для старта:
            {meta.templates.map((t) => (
              <button key={t.name} className="chip !text-[11.5px] !font-bold hover:!text-accent"
                onClick={() => edit({ ...blankSpec(spec.symbols), ...(t as Spec), symbols: spec.symbols, short: null, risk_pct: spec.risk_pct })}>{t.name}</button>
            ))}
          </div>
        </fieldset>

        <Check item={item} res={res} dirty={dirty} busy={busy} meta={meta} spec={spec}
          onLive={() => run("live", async () => { await builderApi.live(item!.id, spec.symbols); await load(); })}
          onUnlive={() => run("unlive", async () => { await builderApi.unlive(item!.id); await load(); })}
          onDelete={() => run("delete", async () => {
            await builderApi.remove(item!.id);
            const ls = await load();
            open(ls[0] ?? null);
          })} />
      </div>
    </div>
  );
}

function Check({ item, res, dirty, busy, meta, spec, onLive, onUnlive, onDelete }: {
  item: BuilderItem | null; res: BuilderItem["result"]; dirty: boolean; busy: string | null; meta: BuilderMeta; spec: Spec;
  onLive: () => void; onUnlive: () => void; onDelete: () => void;
}) {
  const t = item?.test;
  const running = t && (t.state === "queued" || t.state === "running");
  const [sure, setSure] = useState(false);
  useEffect(() => setSure(false), [item?.id]);
  return (
    <div className="panel flex flex-col min-w-0">
      <Step n={4} title="Проверка">{res && <span className="ml-auto"><Verdict v={res.verdict} /></span>}</Step>
      {running && (
        <div className="px-4 pb-3">
          <div className="text-[12px] font-semibold mb-1.5">{t.state === "queued" ? "В очереди" : "Идёт тест"} · {t.step}</div>
          <div className="h-1.5 rounded-full bg-soft overflow-hidden"><div className="bar h-full bg-accent" style={{ width: `${t.progress ?? 3}%` }} /></div>
          <div className="text-[11px] text-dim font-semibold mt-1.5">Бэктест на истории Bybit с 2021 года, с комиссиями. Обычно 1–3 минуты.</div>
        </div>
      )}
      {t?.state === "error" && <div className="px-4 pb-3 text-down font-semibold text-[12px]">Тест не удался: {t.error}</div>}
      {!res && !running && (
        <div className="px-4 pb-4 text-dim text-[12px] font-semibold leading-relaxed">
          {item?.result && !item.result_fresh ? "Правила изменились после теста: протестируйте ещё раз." :
            "Ещё не тестировалась. «Протестировать» прогонит стратегию по истории 2021–2023 (обучение) и 2024–2026 (проверка) с комиссиями и выдаст вердикт PASS, WATCH или REJECT."}
        </div>
      )}
      {res && (
        <>
          <div className="px-4 flex items-baseline gap-2">
            <b className={`text-[26px] font-extrabold tracking-[-.6px] ${(res.avg_r ?? 0) >= 0 ? "text-up" : "text-down"}`}>
              {res.avg_r == null ? "—" : `${res.avg_r >= 0 ? "+" : ""}${res.avg_r.toFixed(2)}R`}</b>
            <span className="text-dim font-semibold">на сделку · проверка 2024–26</span>
          </div>
          {item?.result?.equity && <Curve points={item.result.equity} />}
          <div className="py-1">
            {[["Сделок на проверке", res.trades ?? "—"], ["Винрейт", pct(res.win_rate)], ["Profit factor", res.profit_factor?.toFixed(2) ?? "—"],
              ["Доход на проверке", pct(res.return_pct, true)], ["Доход на обучении", pct(res.in_sample_return_pct, true)],
              ["Макс. просадка", pct(res.max_drawdown)], ["Deflated Sharpe", res.dsr?.toFixed(2) ?? "—"],
              ["Walk-forward", res.wf_positive == null ? "—" : `${Math.round(res.wf_positive * 100)}% окон в плюсе`]].map(([k, v]) => (
              <div key={k} className="flex justify-between px-4 py-1 text-[12.5px]"><span className="text-muted font-semibold">{k}</span><b className="mono font-semibold">{v}</b></div>
            ))}
          </div>
          {res.reasons.length > 0 && (
            <div className="px-4 pt-2">
              <div className="text-[12px] font-bold mb-1">{res.verdict === "PASS" ? "Почему PASS" : `Почему ${res.verdict}, а не PASS`}</div>
              {res.reasons.map((r) => <div key={r} className="text-[12px] font-semibold flex gap-2"><span className={res.verdict === "PASS" ? "text-up" : "text-down"}>{res.verdict === "PASS" ? "✓" : "✕"}</span>{r}</div>)}
            </div>
          )}
          {(res.n_trials ?? 0) > 1 && (
            <div className="mx-4 mt-3 p-3 rounded-[10px] border border-warn/40 bg-warn/5 text-[12px]">
              <b className="text-warn">!</b> Это {res.n_trials}-я проверка в конструкторе. Чем больше подгонок под историю, тем строже проверка
              (Deflated Sharpe учитывает число попыток).
            </div>
          )}
        </>
      )}
      <div className="mt-auto p-4 flex flex-wrap gap-2">
        {item?.live ? (
          <>
            <div className="w-full text-[12px] font-semibold"><span className="pill pill-run">● торгует</span>{" "}
              {item.live.symbols.map((s) => s.replace("USDT", "")).join(", ")} · риск {spec.risk_pct}%</div>
            <button className="btn flex-1 border border-edge bg-panel" disabled={!!busy} onClick={onUnlive}>Убрать из торговли</button>
          </>
        ) : (
          <>
            {res?.verdict === "REJECT" && (
              <div className="w-full rounded-[10px] border border-down/40 bg-down/5 text-down text-[12px] font-semibold p-2.5">
                Вердикт REJECT: стратегия не прошла отбор, высок риск, что она будет терять деньги. Включить можно, она будет торговать как остальные.
              </div>
            )}
            <button className={`btn flex-1 text-white ${res?.verdict === "REJECT" ? "bg-down" : "bg-accent"}`}
              disabled={!!busy || !res || dirty} onClick={onLive}>{res?.verdict === "REJECT" ? "+ В торговлю всё равно" : "+ В торговлю"}</button>
          </>
        )}
        {item && (
          <button className={`btn w-full border ${sure ? "bg-down text-white border-down" : "border-down/40 text-down bg-panel"}`}
            disabled={!!busy} onClick={() => (sure ? onDelete() : setSure(true))}>
            {sure ? (item.live ? "Удалить и убрать из торговли? Нажмите ещё раз" : "Точно удалить? Нажмите ещё раз") : "Удалить стратегию"}
          </button>
        )}
        {!meta.llm && <div className="w-full text-[11px] text-dim font-semibold">Подсказка: правила можно собрать вручную или из шаблона.</div>}
      </div>
    </div>
  );
}

function Groups({ meta, groups, onChange, optional = false }: {
  meta: BuilderMeta; groups: Cond[][]; onChange: (g: Cond[][]) => void; optional?: boolean;
}) {
  const fresh = (): Cond => ({ left: op("rsi", 14), op: "gt", right: op("value", null, null, 50), bars: null });
  const set = (gi: number, ci: number, c: Cond | null) => {
    const g = groups.map((x) => [...x]);
    if (c) g[gi][ci] = c; else g[gi].splice(ci, 1);
    onChange(g.filter((x) => x.length));
  };
  let n = 0;
  return (
    <div>
      {groups.map((g, gi) => (
        <div key={gi}>
          {gi > 0 && <div className="my-1.5 text-[11px] font-extrabold text-warn">ИЛИ</div>}
          <div className={groups.length > 1 ? "pl-3 border-l-2 border-line" : ""}>
            {g.map((c, ci) => (
              <div key={ci}>
                {ci > 0 && <span className="ml-7 inline-block text-[11px] font-extrabold text-accent bg-tint rounded-md px-2 py-0.5">И</span>}
                <Row meta={meta} n={++n} c={c} onChange={(x) => set(gi, ci, x)} />
              </div>
            ))}
          </div>
        </div>
      ))}
      {!groups.length && optional && <div className="text-[12px] text-dim font-semibold py-1">нет: сделка закрывается по стопу, цели или времени</div>}
      <div className="text-[12px] font-bold text-accent pt-1.5 flex gap-3">
        <button onClick={() => onChange(groups.length ? groups.map((g, i) => (i === groups.length - 1 ? [...g, fresh()] : g)) : [[fresh()]])}>+ условие</button>
        {groups.length > 0 && <button onClick={() => onChange([...groups, [fresh()]])}>+ группа ИЛИ</button>}
      </div>
    </div>
  );
}

function Row({ meta, n, c, onChange }: { meta: BuilderMeta; n: number; c: Cond; onChange: (c: Cond | null) => void }) {
  const was = c.op === "was_above" || c.op === "was_below";
  return (
    <div className="flex flex-wrap items-center gap-1.5 py-1">
      <span className="w-5 text-right text-dim font-semibold">{n}</span>
      <Op meta={meta} o={c.left} onChange={(o) => onChange({ ...c, left: o })} />
      <select className="input !w-auto !font-sans font-semibold" value={c.op}
        onChange={(e) => onChange({ ...c, op: e.target.value, bars: e.target.value.startsWith("was_") ? c.bars ?? 3 : null })}>
        {meta.ops.map((o) => <option key={o.op} value={o.op}>{o.label.replace(" за N свечей", "")}</option>)}
      </select>
      {was && <><span className="text-dim font-semibold">за</span><Num value={c.bars} int onChange={(v) => onChange({ ...c, bars: v })} /><span className="text-dim font-semibold">свечей</span></>}
      <Op meta={meta} o={c.right} onChange={(o) => onChange({ ...c, right: o })} />
      <button onClick={() => onChange(null)} className="ml-auto text-faint hover:text-down font-extrabold px-1" aria-label="Удалить условие">✕</button>
    </div>
  );
}

function Op({ meta, o, onChange }: { meta: BuilderMeta; o: Operand; onChange: (o: Operand) => void }) {
  const ind = meta.indicators.find((i) => i.kind === o.kind);
  return (
    <span className="inline-flex gap-1">
      <select className="input !w-auto !font-sans font-semibold" value={o.kind}
        onChange={(e) => {
          const i = meta.indicators.find((x) => x.kind === e.target.value)!;
          onChange({ kind: i.kind, period: i.period, mult: i.mult, value: i.kind === "value" ? o.value ?? 50 : null });
        }}>
        {meta.indicators.map((i) => <option key={i.kind} value={i.kind}>{i.label}</option>)}
      </select>
      {ind?.period != null && <Num value={o.period ?? ind.period} int onChange={(v) => onChange({ ...o, period: v })} title="период" />}
      {ind?.mult != null && <Num value={o.mult ?? ind.mult} onChange={(v) => onChange({ ...o, mult: v })} title="множитель" />}
      {o.kind === "value" && <Num value={o.value} wide onChange={(v) => onChange({ ...o, value: v })} />}
    </span>
  );
}

function Num({ value, onChange, empty = false, int = false, wide = false, title }: {
  value: number | null; onChange: (v: number | null) => void; empty?: boolean; int?: boolean; wide?: boolean; title?: string;
}) {
  const [s, setS] = useState(value == null ? "" : String(value));
  useEffect(() => { setS(value == null ? "" : String(value)); }, [value]);
  return (
    <input className={`input !py-1.5 ${wide ? "!w-[96px]" : "!w-[64px]"}`} value={s} title={title} inputMode="decimal"
      onChange={(e) => {
        setS(e.target.value);
        const t = e.target.value.replace(",", ".").trim();
        if (t === "") { if (empty) onChange(null); return; }
        const v = Number(t);
        if (Number.isFinite(v)) onChange(int ? Math.round(v) : v);
      }} />
  );
}

function Seg({ items, value, onChange }: { items: [string, string][]; value: string; onChange: (v: string) => void }) {
  return (
    <div className="flex bg-soft rounded-[9px] p-[3px] font-semibold">
      {items.map(([v, l]) => (
        <button key={v} onClick={() => onChange(v)} ref={value === v ? slide : undefined} className={`px-3 py-1 rounded-[7px] ${value === v ? "seg-on" : "text-muted hover:text-text"}`}>{l}</button>
      ))}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <div><div className="text-[11px] text-dim font-semibold mb-1">{label}</div>{children}</div>;
}

function Step({ n, title, sub, children }: { n: number; title: string; sub?: string; children?: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2 px-4 pt-3.5 pb-2.5 font-bold text-[13px] flex-wrap">
      <span className="w-5 h-5 rounded-full bg-tint text-accent text-[11px] font-extrabold grid place-items-center">{n}</span>
      {title}{sub && <span className="text-dim font-semibold text-[11.5px]">{sub}</span>}{children}
    </div>
  );
}

function Verdict({ v, stale = false }: { v: string; stale?: boolean }) {
  const cls = stale ? "pill-off" : v === "PASS" ? "pill-ok" : v === "WATCH" ? "pill-wait" : "pill-no";
  return <span className={`pill ${cls}`} title={stale ? "правила изменились после теста" : ""}>{v}</span>;
}

function Curve({ points }: { points: [string, number][] }) {
  const path = useMemo(() => {
    const v = points.map((p) => p[1]);
    if (v.length < 2) return null;
    const mn = Math.min(...v), mx = Math.max(...v) || 1;
    const X = (i: number) => (i / (v.length - 1)) * 380, Y = (x: number) => 8 + 94 * (1 - (x - mn) / (mx - mn || 1));
    return v.map((x, i) => `${i ? "L" : "M"}${X(i).toFixed(1)},${Y(x).toFixed(1)}`).join(" ");
  }, [points]);
  if (!path) return null;
  const up = points[points.length - 1][1] >= points[0][1];
  const col = up ? "var(--color-up)" : "var(--color-down)";
  return (
    <svg viewBox="0 0 380 110" preserveAspectRatio="none" className="mx-4 w-[calc(100%-2rem)] h-[110px] my-1.5">
      <path d={`${path} L380,110 L0,110Z`} fill={col} opacity={0.08} />
      <path d={path} fill="none" stroke={col} strokeWidth={2} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function pct(v: number | null | undefined, signed = false): string {
  if (v == null) return "—";
  const x = v * 100;
  return `${signed && x > 0 ? "+" : ""}${x.toFixed(1)}%`;
}
