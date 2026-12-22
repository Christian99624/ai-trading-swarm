"use client";

import { useEffect, useRef, useState } from "react";
import { usedTags, useNotes } from "@/lib/notes";

const MAX_TAGS = 10;

/** Note and tags of one trade. Saves by itself: after a pause in typing, on every tag, and when it is closed. */
export function NoteEditor({ id }: { id: string }) {
  const loaded = useNotes((s) => s.loaded);
  const error = useNotes((s) => s.error);
  const load = useNotes((s) => s.load);
  if (!loaded) return (
    <div className="text-dim text-[12px]">
      {error ? <>заметки не загрузились: {error} <button className="text-accent font-bold" onClick={() => void load()}>Повторить</button></> : "загрузка…"}
    </div>
  );
  return <Editor key={id} id={id} />;
}

function Editor({ id }: { id: string }) {
  const notes = useNotes((s) => s.notes);
  const presets = useNotes((s) => s.presets);
  const [note, setNote] = useState(notes[id]?.note ?? "");
  const [tags, setTags] = useState(notes[id]?.tags ?? []);
  const [own, setOwn] = useState("");
  const [state, setState] = useState<"idle" | "saving" | "saved" | string>("idle");
  const latest = useRef({ note, tags });
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const chain = useRef<Promise<void>>(Promise.resolve());

  const flush = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    setState("saving");
    // one request at a time, so an older text never lands after a newer one
    chain.current = chain.current.then(async () => {
      const v = latest.current;
      try {
        await useNotes.getState().save(id, v.note, v.tags);
        setState((s) => (v === latest.current ? "saved" : s));
      } catch (e) { setState((e as Error).message); }
    });
  };
  const change = (next: { note?: string; tags?: string[] }, wait: number) => {
    latest.current = { ...latest.current, ...next };
    if (next.note !== undefined) setNote(next.note);
    if (next.tags) setTags(next.tags);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(flush, wait);
  };
  useEffect(() => () => { if (timer.current) flush(); }, []);

  const has = (t: string) => tags.some((x) => x.toLowerCase() === t.toLowerCase());
  const toggle = (t: string) => {
    if (has(t)) change({ tags: tags.filter((x) => x.toLowerCase() !== t.toLowerCase()) }, 0);
    else if (tags.length < MAX_TAGS) change({ tags: [...tags, t] }, 0);
  };
  const offered = [...new Set([...usedTags(notes).slice(0, 12), ...presets])].filter((t) => !has(t));

  return (
    <div>
      <div className="flex flex-wrap gap-1.5">
        {tags.map((t) => (
          <button key={t} className="pill pill-run" onClick={() => toggle(t)} title="Убрать тег">{t} <span aria-hidden>✕</span></button>
        ))}
        {offered.map((t) => (
          <button key={t} className="chip !text-muted hover:!text-text" onClick={() => toggle(t)} title="Добавить тег">+ {t}</button>
        ))}
      </div>
      <form className="mt-2" onSubmit={(e) => { e.preventDefault(); const t = own.replace(/^#/, "").trim(); if (t && !has(t)) toggle(t); setOwn(""); }}>
        <input className="input !font-sans" maxLength={32} value={own} onChange={(e) => setOwn(e.target.value)}
          placeholder={tags.length >= MAX_TAGS ? `не больше ${MAX_TAGS} тегов` : "Свой тег и Enter"} disabled={tags.length >= MAX_TAGS} aria-label="Свой тег" />
      </form>
      <textarea className="input mt-2 min-h-[84px] resize-y" maxLength={2000} value={note} aria-label="Заметка к сделке"
        placeholder="Что было хорошо, что повторять не стоит" onChange={(e) => change({ note: e.target.value }, 800)}
        onBlur={() => { if (timer.current) flush(); }} />
      <div className="h-4 text-[11px] text-dim" aria-live="polite">
        {state === "saving" ? "сохраняю…" : state === "saved" ? "сохранено" : state === "idle" ? "" : (
          <span className="text-down">не сохранилось: {state} <button className="font-bold underline" onClick={flush}>Повторить</button></span>
        )}
      </div>
    </div>
  );
}

/** Tags and note of a trade inside a table row; a trade without any shows a quiet pencil. */
export function NoteCell({ id }: { id: string }) {
  const n = useNotes((s) => s.notes[id]);
  if (!n) return <span className="text-faint" title="Добавить заметку">✎</span>;
  return (
    <span className="inline-flex items-center gap-1 max-w-[260px]" title={n.note || undefined}>
      {n.tags.slice(0, 2).map((t) => <span key={t} className="chip !bg-tint !border-transparent !text-accent">{t}</span>)}
      {n.tags.length > 2 && <span className="text-dim text-[11px]">+{n.tags.length - 2}</span>}
      {n.note && <span className="truncate text-muted">{n.note}</span>}
    </span>
  );
}
