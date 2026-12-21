"use client";

/**
 * Draggable stop-loss / take-profit lines on a candlestick chart.
 *
 * lightweight-charts has no draggable price lines, so the pane catches mouse/touch presses near the SL or TP
 * line in the capture phase (before the chart pans) and moves the line with the pointer. On release the new level
 * waits for «Подтвердить» (or Enter; «Отмена» / Esc puts the line back); only then it is saved through
 * PATCH /positions/{id} and the execution service moves the stop/take on Bybit.
 */
import { LineStyle, type IChartApi, type IPriceLine, type ISeriesApi } from "lightweight-charts";
import { useEffect, useRef, useState, type RefObject } from "react";
import { api } from "@/lib/api";
import { clampLevel, levelTitle, toTick, type LevelKind } from "@/lib/levels";
import { useStore } from "@/lib/store";
import { C } from "@/lib/theme";
import type { Position } from "@/lib/types";

export interface DragState { kind: LevelKind; price: number; y: number }
/** A moved or added level that waits for confirmation; `before` is null for a newly added one. */
export interface PendingLevel { kind: LevelKind; price: number; before: number | null }

const HIT_MOUSE = 7;
const HIT_TOUCH = 18;

export function useLevelDrag({ box, chart, series, position, mark, tick, theme }: {
  box: RefObject<HTMLDivElement | null>;
  chart: RefObject<IChartApi | null>;
  series: RefObject<ISeriesApi<"Candlestick"> | null>;
  position: Position | undefined;
  mark: number | null;
  tick: string | undefined;
  theme: string;
}) {
  const refresh = useStore((s) => s.refresh);
  const lines = useRef<{ entry?: IPriceLine; sl?: IPriceLine; tp?: IPriceLine }>({});
  // levels as shown (a saved drag shows its new price until the next refresh confirms it)
  const shown = useRef<{ sl: number | null; tp: number | null }>({ sl: null, tp: null });
  const drag = useRef<DragState | null>(null);
  const [dragView, setDragView] = useState<DragState | null>(null);
  const [pending, setPendingState] = useState<PendingLevel | null>(null);
  const pendingRef = useRef<PendingLevel | null>(null);
  const setPending = (v: PendingLevel | null) => { pendingRef.current = v; setPendingState(v); };
  const [saving, setSaving] = useState<LevelKind | null>(null);
  const [error, setError] = useState<string | null>(null);
  // levels the price scale must keep in view (frozen while dragging, so the scale doesn't run away)
  const fit = useRef<number[]>([]);
  // latest values for the DOM listeners, which are attached once
  const live = useRef({ position, mark, tick });
  live.current = { position, mark, tick };

  // (re)draw the entry / SL / TP lines
  useEffect(() => {
    const s = series.current;
    if (!s) return;
    for (const l of Object.values(lines.current)) if (l) s.removePriceLine(l);
    lines.current = {};
    shown.current = { sl: null, tp: null };
    // the position changed under an unconfirmed edit (Exit agent moved the stop, position closed): drop the edit
    setPending(null);
    if (!position) return;
    const sl = position.stop_loss != null ? Number(position.stop_loss) : null;
    const tp = position.take_profit != null ? Number(position.take_profit) : null;
    shown.current = { sl, tp };
    fit.current = [Number(position.avg_entry), sl, tp].filter((v): v is number => v != null);
    lines.current.entry = s.createPriceLine({ price: Number(position.avg_entry), color: C.accent, lineWidth: 1,
      lineStyle: LineStyle.Solid, axisLabelVisible: true,
      title: `${position.side === "buy" ? "LONG" : "SHORT"} ${position.qty}` });
    const mk = (kind: LevelKind, price: number) => s.createPriceLine({ price, color: kind === "sl" ? C.down : C.up,
      lineWidth: 2, lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: levelTitle(kind, position, price) });
    if (sl != null) lines.current.sl = mk("sl", sl);
    if (tp != null) lines.current.tp = mk("tp", tp);
  }, [series, theme, position?.id, position?.avg_entry, position?.stop_loss, position?.take_profit, position?.qty,
    position?.side]);

  // keep entry / SL / TP inside the auto-scaled price range when they are reasonably close
  useEffect(() => {
    const s = series.current;
    if (!s) return;
    s.applyOptions({
      autoscaleInfoProvider: (orig: () => { priceRange: { minValue: number; maxValue: number } | null } | null) => {
        const r = orig();
        const lv = fit.current;
        if (!r?.priceRange || !lv.length) return r;
        // grow the range at most by its own height each way: a far-away level (e.g. a take-profit 85% off)
        // must not squash the candles into a line; it stays in the position box instead
        const { minValue: lo, maxValue: hi } = r.priceRange;
        const span = Math.max(hi - lo, hi * 0.002);
        return { ...r, priceRange: { minValue: Math.max(Math.min(lo, ...lv), lo - span),
          maxValue: Math.min(Math.max(hi, ...lv), hi + span) } };
      },
    });
  }, [series]);

  const moveLine = (kind: LevelKind, price: number) => {
    const p = live.current.position;
    const l = lines.current[kind];
    if (l && p) l.applyOptions({ price, title: levelTitle(kind, p, price) });
  };

  const save = async (kind: LevelKind, price: number, before: number | null) => {
    const p = live.current.position;
    if (!p) return;
    setSaving(kind);
    setError(null);
    try {
      await api.protect(p.id, kind === "sl" ? { stop_loss: String(price) } : { take_profit: String(price) });
      await refresh();
    } catch (e) {
      shown.current[kind] = before;
      const s = series.current, l = lines.current[kind];
      if (before != null) moveLine(kind, before);
      else if (s && l) { s.removePriceLine(l); delete lines.current[kind]; }
      setError(`${kind === "sl" ? "Стоп" : "Тейк"} не сохранён: ${(e as Error).message}`);
    } finally {
      setSaving(null);
    }
  };

  /** Put a pending level back where it was (or remove a newly added line). */
  const cancel = () => {
    const pd = pendingRef.current, s = series.current;
    if (!pd) return;
    setPending(null);
    shown.current[pd.kind] = pd.before;
    fit.current = fit.current.filter((v) => v !== pd.price);
    if (pd.before != null) { moveLine(pd.kind, pd.before); fit.current.push(pd.before); }
    else if (s && lines.current[pd.kind]) { s.removePriceLine(lines.current[pd.kind]!); delete lines.current[pd.kind]; }
  };

  const confirm = () => {
    const pd = pendingRef.current;
    if (!pd) return;
    setPending(null);
    void save(pd.kind, pd.price, pd.before);
  };

  // Enter confirms, Esc cancels while an edit waits
  useEffect(() => {
    if (!pending) return;
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      // a focused field or button handles its own keys (Enter on «Отмена» must cancel, not confirm)
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return;
      if (t?.tagName === "BUTTON" && e.key === "Enter") return;
      if (e.key === "Escape") cancel();
      else if (e.key === "Enter") confirm();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  /** Add a missing SL or TP at `price` (button in the pane); waits for confirmation like a drag. */
  const addLevel = (kind: LevelKind, price: number) => {
    const p = live.current.position;
    const s = series.current;
    if (!p || !s) return;
    const px = toTick(clampLevel(kind, p.side, price, live.current.mark ?? 0), live.current.tick);
    lines.current[kind] = s.createPriceLine({ price: px, color: kind === "sl" ? C.down : C.up, lineWidth: 2,
      lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: levelTitle(kind, p, px) });
    shown.current[kind] = px;
    if (pendingRef.current && pendingRef.current.kind !== kind) cancel();
    setPending({ kind, price: px, before: null });
  };

  // pointer handling
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const yOf = (clientY: number) => clientY - el.getBoundingClientRect().top;
    const hit = (y: number, tol: number): LevelKind | null => {
      const s = series.current;
      if (!s || !live.current.position) return null;
      let best: LevelKind | null = null, bd = tol;
      for (const k of ["sl", "tp"] as LevelKind[]) {
        const v = shown.current[k];
        if (v == null) continue;
        const c = s.priceToCoordinate(v);
        if (c == null) continue;
        const d = Math.abs(c - y);
        if (d < bd) { bd = d; best = k; }
      }
      return best;
    };
    let before: number | null = null;

    const start = (kind: LevelKind, y: number) => {
      const pd = pendingRef.current;
      // dragging the other line drops the first unconfirmed edit; re-dragging the same one keeps its old level
      if (pd && pd.kind !== kind) cancel();
      const same = pendingRef.current?.kind === kind ? pendingRef.current : null;
      before = same ? same.before : shown.current[kind];
      drag.current = { kind, price: shown.current[kind] ?? 0, y };
      setDragView(drag.current);
      setError(null);
      chart.current?.applyOptions({ handleScroll: false, handleScale: false });
    };
    const move = (clientY: number) => {
      const d = drag.current, s = series.current, p = live.current.position;
      if (!d || !s || !p) return;
      const y = yOf(clientY);
      const raw = s.coordinateToPrice(y);
      if (raw == null) return;
      const price = toTick(clampLevel(d.kind, p.side, Number(raw), live.current.mark ?? 0), live.current.tick);
      drag.current = { ...d, price, y: s.priceToCoordinate(price) ?? y };
      shown.current[d.kind] = price;
      moveLine(d.kind, price);
      setDragView(drag.current);
    };
    const end = () => {
      const d = drag.current;
      drag.current = null;
      setDragView(null);
      chart.current?.applyOptions({ handleScroll: true, handleScale: true });
      window.removeEventListener("mousemove", onWinMouse);
      window.removeEventListener("mouseup", end);
      window.removeEventListener("touchmove", onWinTouch);
      window.removeEventListener("touchend", end);
      window.removeEventListener("touchcancel", end);
      if (!d) return;
      const was = pendingRef.current?.kind === d.kind ? pendingRef.current.price : before;
      if (d.price === before && before != null) { if (pendingRef.current?.kind === d.kind) cancel(); return; }
      if (d.price === was && pendingRef.current) return; // a tap without moving
      fit.current = [...fit.current.filter((v) => v !== was), d.price];
      setPending({ kind: d.kind, price: d.price, before });
    };
    const onWinMouse = (e: MouseEvent) => move(e.clientY);
    const onWinTouch = (e: TouchEvent) => { if (e.touches[0]) { e.preventDefault(); move(e.touches[0].clientY); } };

    const onMouseDown = (e: MouseEvent) => {
      if (e.button !== 0) return;
      const k = hit(yOf(e.clientY), HIT_MOUSE);
      if (!k) return;
      e.preventDefault(); e.stopPropagation();
      start(k, yOf(e.clientY));
      window.addEventListener("mousemove", onWinMouse);
      window.addEventListener("mouseup", end);
    };
    const onTouchStart = (e: TouchEvent) => {
      if (e.touches.length !== 1) return;
      const k = hit(yOf(e.touches[0].clientY), HIT_TOUCH);
      if (!k) return;
      e.preventDefault(); e.stopPropagation();
      start(k, yOf(e.touches[0].clientY));
      window.addEventListener("touchmove", onWinTouch, { passive: false });
      window.addEventListener("touchend", end);
      window.addEventListener("touchcancel", end);
    };
    const onHover = (e: MouseEvent) => {
      if (drag.current) return;
      // on the wrapper: the chart pane resets the box's own cursor on every crosshair move
      const wrap = el.parentElement;
      if (wrap) wrap.style.cursor = hit(yOf(e.clientY), HIT_MOUSE) ? "ns-resize" : "";
    };
    el.addEventListener("mousedown", onMouseDown, true);
    el.addEventListener("touchstart", onTouchStart, { capture: true, passive: false });
    el.addEventListener("mousemove", onHover, true);
    return () => {
      el.removeEventListener("mousedown", onMouseDown, true);
      el.removeEventListener("touchstart", onTouchStart, true);
      el.removeEventListener("mousemove", onHover, true);
      if (drag.current) end();
    };
  }, [box, chart, series]);

  return { dragView, pending, confirm, cancel, saving, error, clearError: () => setError(null), addLevel };
}
