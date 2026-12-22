"use client";

import { create } from "zustand";
import { api } from "./api";
import type { TradeNote } from "./types";

interface NotesState {
  notes: Record<string, TradeNote>;
  presets: string[];
  /** Until the notes have arrived nothing may be edited: an empty form would overwrite a saved note. */
  loaded: boolean;
  error: string | null;
  /** Position id of the trade whose replay is open. */
  replay: string | null;
  openReplay: (id: string | null) => void;
  load: () => Promise<void>;
  save: (id: string, note: string, tags: string[]) => Promise<void>;
}

export const useNotes = create<NotesState>((set, get) => ({
  notes: {}, presets: [], loaded: false, error: null, replay: null,
  openReplay: (replay) => {
    set({ replay });
    if (replay && !get().loaded) void get().load();
  },
  load: async () => {
    try { set({ ...(await api.tradeNotes()), loaded: true, error: null }); }
    catch (e) { set({ error: (e as Error).message }); }
  },
  save: async (id, note, tags) => {
    const saved = await api.saveTradeNote(id, { note, tags });
    set((s) => {
      const notes = { ...s.notes };
      if (saved.note || saved.tags.length) notes[id] = saved; else delete notes[id];
      return { notes };
    });
  },
}));

/** Every tag in use, most frequent first. */
export function usedTags(notes: Record<string, TradeNote>): string[] {
  const n = new Map<string, number>();
  for (const x of Object.values(notes)) for (const t of x.tags) n.set(t, (n.get(t) ?? 0) + 1);
  return [...n].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([t]) => t);
}
