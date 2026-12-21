"use client";

import { useEffect, useRef, useState } from "react";
import { fetchMe, type Me, site } from "@/lib/siteApi";

const WIDTH = 204;
const LEAVE_MS = 250; // time to cross the gap between the icon and the panel

/** The signed-in account: hovering it shows «Настройки профиля» and «Выйти», a click keeps them open.
 *  `compact` shows the letter only. */
export function AccountMenu({ onSettings, compact = false, className = "" }: { onSettings: () => void; compact?: boolean; className?: string }) {
  const [me, setMe] = useState<Me | null>(null);
  // fixed position: the sidebar scrolls and would cut the panel off
  const [at, setAt] = useState<React.CSSProperties | null>(null);
  const [pinned, setPinned] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const first = useRef<HTMLButtonElement>(null);
  const leaving = useRef<ReturnType<typeof setTimeout>>(undefined);
  const close = () => { clearTimeout(leaving.current); setAt(null); setPinned(false); };
  useEffect(() => { void fetchMe().then(setMe); return () => clearTimeout(leaving.current); }, []);
  useEffect(() => {
    if (!at) return;
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { close(); if (pinned) button.current?.focus(); } };
    window.addEventListener("keydown", key);
    window.addEventListener("resize", close);
    return () => { window.removeEventListener("keydown", key); window.removeEventListener("resize", close); };
  }, [at, pinned]);
  // hovering must not take the keyboard away from what the person is typing in
  useEffect(() => { if (pinned) first.current?.focus(); }, [pinned]);
  if (!me) return null;

  const role = me.role === "owner" ? "Владелец" : "Пользователь";
  function open() {
    const r = button.current!.getBoundingClientRect();
    const left = Math.max(8, Math.min(r.left, window.innerWidth - WIDTH - 8));
    setError(null);
    setAt(r.top > window.innerHeight / 2 ? { left, bottom: window.innerHeight - r.top + 6 } : { left, top: r.bottom + 6 });
  }
  const enter = (e: React.PointerEvent) => {
    clearTimeout(leaving.current);
    if (e.pointerType === "mouse" && !at) open();
  };
  const leave = (e: React.PointerEvent) => {
    if (e.pointerType === "mouse" && !pinned) leaving.current = setTimeout(close, LEAVE_MS);
  };
  async function logout() {
    try { await site.logout(); window.location.assign("/welcome"); } catch (e) { setError((e as Error).message); }
  }
  const item = "block w-full text-left px-2.5 py-2 rounded-[8px] font-bold hover:bg-soft";
  return (
    <>
      <button ref={button} onPointerEnter={enter} onPointerLeave={leave}
        onClick={() => { if (pinned) close(); else { if (!at) open(); setPinned(true); } }}
        aria-haspopup="menu" aria-expanded={!!at} aria-label={`Аккаунт ${me.name}`}
        className={`flex items-center gap-2.5 text-left ${compact ? "justify-center" : "w-full p-2.5 rounded-xl bg-panel border border-line hover:border-edge"} ${className}`}>
        <span className="w-[28px] h-[28px] shrink-0 rounded-[8px] bg-accent text-white grid place-items-center text-[12.5px] font-extrabold" aria-hidden>
          {me.name.slice(0, 1).toUpperCase()}
        </span>
        {!compact && <>
          <span className="min-w-0 leading-tight">
            <span className="block font-bold truncate">{me.name}</span>
            <span className="block text-[11px] text-dim font-semibold">{role}</span>
          </span>
          <span className="ml-auto text-dim" aria-hidden>⋯</span>
        </>}
      </button>
      {at && <>
        {pinned && <div className="fixed inset-0 z-[90]" onClick={close} />}
        <div role="menu" aria-label="Аккаунт" style={{ ...at, width: WIDTH }} onPointerEnter={enter} onPointerLeave={leave}
          className="fixed z-[91] p-1.5 rounded-xl bg-panel border border-edge shadow-lg text-[12.5px]">
          {compact && <div className="px-2.5 pt-1.5 pb-2 leading-tight">
            <div className="font-bold truncate">{me.name}</div>
            <div className="text-[11px] text-dim font-semibold">{role}</div>
          </div>}
          <button ref={first} role="menuitem" onClick={() => { close(); onSettings(); }} className={item}>Настройки профиля</button>
          <button role="menuitem" onClick={logout} className={item}>Выйти</button>
          {error && <div role="alert" className="px-2.5 py-1.5 text-down font-semibold">{error}</div>}
        </div>
      </>}
    </>
  );
}
