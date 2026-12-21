"use client";

import { useEffect, useRef } from "react";

/**
 * The gap between two windows, draggable with mouse, finger or arrow keys. `onStart` is called at the press and
 * returns the mover, which gets the distance in px from the press. Double click puts the default size back.
 */
export function Splitter({ dir, label, onStart, onEnd, onReset, className = "", style }: {
  /** "x" = drag left/right, "y" = drag up/down */
  dir: "x" | "y";
  label: string;
  onStart: () => (delta: number) => void;
  onEnd: () => void;
  onReset: () => void;
  className?: string;
  style?: React.CSSProperties;
}) {
  const drag = useRef<{ from: number; move: (d: number) => void; frame: number; at: number } | null>(null);
  const cursor = dir === "x" ? "col-resize" : "row-resize";

  function finish() {
    const d = drag.current;
    if (!d) return;
    drag.current = null;
    cancelAnimationFrame(d.frame);
    if (d.at !== d.from) d.move(d.at - d.from);
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    onEnd();
  }
  const finishRef = useRef(finish);
  finishRef.current = finish;
  useEffect(() => () => finishRef.current(), []);

  return (
    <div role="separator" aria-orientation={dir === "x" ? "vertical" : "horizontal"} aria-label={label} tabIndex={0}
      title={`${label}: потяните. Двойной клик вернёт обычный размер`}
      className={`splitter z-10 ${dir === "x" ? "splitter-x" : "splitter-y"} ${className}`} style={style}
      onPointerDown={(e) => {
        if (e.button !== 0 || drag.current) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        const from = dir === "x" ? e.clientX : e.clientY;
        drag.current = { from, at: from, move: onStart(), frame: 0 };
        document.body.style.cursor = cursor;
        document.body.style.userSelect = "none";
      }}
      onPointerMove={(e) => {
        const d = drag.current;
        if (!d) return;
        d.at = dir === "x" ? e.clientX : e.clientY;
        cancelAnimationFrame(d.frame);
        d.frame = requestAnimationFrame(() => d.move(d.at - d.from));
      }}
      onPointerUp={finish} onPointerCancel={finish} onLostPointerCapture={finish}
      onDoubleClick={onReset}
      onKeyDown={(e) => {
        const step = { x: { ArrowLeft: -20, ArrowRight: 20 }, y: { ArrowUp: -20, ArrowDown: 20 } }[dir] as Record<string, number>;
        if (!(e.key in step)) return;
        e.preventDefault();
        onStart()(step[e.key]);
        onEnd();
      }} />
  );
}
