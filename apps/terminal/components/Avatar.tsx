"use client";

import { useState } from "react";
import { useMe } from "@/lib/me";
import type { AvatarColor, AvatarIcon, AvatarLook, Me } from "@/lib/siteApi";
import { SwarmMark } from "./Brand";

/** All dark enough for a white letter in both themes. Names are checked by services/accounts (AvatarIn). */
const COLORS: Record<AvatarColor, [hex: string, name: string]> = {
  blue: ["#2f66f5", "Синий"], violet: ["#7a4fe0", "Фиолетовый"], pink: ["#c93d84", "Розовый"], red: ["#d13a3d", "Красный"],
  orange: ["#c25a10", "Оранжевый"], green: ["#14834c", "Зелёный"], teal: ["#0f7f8c", "Бирюзовый"], slate: ["#55617a", "Серый"],
};
const ICONS: Record<AvatarIcon, [name: string, paths: string[]]> = {
  letter: ["Буква", []],
  swarm: ["Рой", []],
  trend: ["График", ["M3 17l6-6 4 4 8-9", "M15 6h6v6"]],
  candles: ["Свечи", ["M7 3v3M7 15v4M4.5 6h5v9h-5zM17 5v4M17 17v4M14.5 9h5v8h-5z"]],
  bolt: ["Молния", ["M13 2L5 14h6l-1 8 9-13h-6z"]],
  shield: ["Щит", ["M12 3l8 3v6c0 5-3.4 8-8 9.5C7.4 20 4 17 4 12V6z", "M8.5 12l2.5 2.5 4.5-5"]],
  target: ["Цель", ["M12 3a9 9 0 100 18 9 9 0 000-18z", "M12 7.5a4.5 4.5 0 100 9 4.5 4.5 0 000-9z", "M12 11.9v.2"]],
  star: ["Звезда", ["M12 3l2.8 5.8 6.2.8-4.6 4.4 1.2 6.3L12 17.2l-5.6 3.1 1.2-6.3L3 9.6l6.2-.8z"]],
  diamond: ["Кристалл", ["M7 4h10l4 6-9 11L3 10z", "M3 10h18M12 21L8.5 10 12 4l3.5 6z"]],
  moon: ["Луна", ["M20 14.5A8.5 8.5 0 0110 4a8.5 8.5 0 1010 10.5z"]],
};
const DEFAULT: AvatarLook = { color: "blue", icon: "letter" };

export function Avatar({ me, size = 28, look = me.avatar ?? DEFAULT }: { me: Me; size?: number; look?: AvatarLook }) {
  const px = Math.round(size * 0.6);
  return (
    <span aria-hidden className="shrink-0 grid place-items-center text-white font-extrabold leading-none"
      style={{ width: size, height: size, borderRadius: size * 0.29, fontSize: size * 0.45, background: (COLORS[look.color] ?? COLORS.blue)[0] }}>
      {look.icon === "swarm" ? <SwarmMark size={px} /> : look.icon === "letter" || !ICONS[look.icon] ? me.name.slice(0, 1).toUpperCase() : (
        <svg width={px} height={px} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round">
          {ICONS[look.icon][1].map((d) => <path key={d} d={d} />)}
        </svg>
      )}
    </span>
  );
}

/** Colour and icon of the avatar. Every pick is saved at once, on the server, so all devices show the same one. */
export function AvatarPicker({ me }: { me: Me }) {
  const save = useMe((s) => s.saveAvatar);
  const [pending, setPending] = useState<AvatarLook | null>(null);
  const [error, setError] = useState<string | null>(null);
  const look = pending ?? me.avatar ?? DEFAULT;
  async function pick(part: Partial<AvatarLook>) {
    const next = { ...look, ...part };
    setPending(next); setError(null);
    try { await save(next); } catch (e) { setError((e as Error).message); }
    setPending(null);
  }
  const ring = (on: boolean) => `rounded-[10px] cursor-pointer outline-offset-2 disabled:cursor-default ${on ? "outline-2 outline-accent" : "hover:outline-2 hover:outline-edge"}`;
  return (
    <div className="flex items-start gap-4 pb-4">
      <Avatar me={me} look={look} size={64} />
      <div className="min-w-0 grid gap-3">
        <div className="flex flex-wrap gap-2.5" role="group" aria-label="Цвет аватара">
          {(Object.keys(COLORS) as AvatarColor[]).map((c) => (
            <button key={c} type="button" disabled={!!pending} aria-pressed={look.color === c} aria-label={COLORS[c][1]} title={COLORS[c][1]}
              onClick={() => pick({ color: c })} className={`w-7 h-7 ${ring(look.color === c)}`} style={{ background: COLORS[c][0] }} />
          ))}
        </div>
        <div className="flex flex-wrap gap-2.5" role="group" aria-label="Иконка аватара">
          {(Object.keys(ICONS) as AvatarIcon[]).map((i) => (
            <button key={i} type="button" disabled={!!pending} aria-pressed={look.icon === i} aria-label={ICONS[i][0]} title={ICONS[i][0]}
              onClick={() => pick({ icon: i })} className={ring(look.icon === i)}><Avatar me={me} look={{ color: look.color, icon: i }} size={28} /></button>
          ))}
        </div>
        {error && <div role="alert" className="text-down font-semibold text-[13px]">{error}</div>}
      </div>
    </div>
  );
}
