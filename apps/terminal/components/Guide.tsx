"use client";

import { useTheme } from "@/lib/theme";

/** `at`: where the letter sits on the picture, in % of its width and height. */
interface Point { at: [number, number]; text: string }
export interface GuideStep {
  /** public/site/guide/<pic>-light.webp and -dark.webp, taken from the real pages with sample data */
  pic: string; size: [number, number]; title: string; text: string; points: Point[];
  action?: { label: string; run: () => void };
}

const LETTERS = ["А", "Б", "В", "Г", "Д"];

/** How to use the service: one card per page, a picture with letters on it and what each letter means. */
export function Guide({ intro, steps }: { intro: string; steps: GuideStep[] }) {
  const theme = useTheme((s) => s.theme);
  return (
    <div className="grid gap-4">
      <p className="text-[14px] leading-relaxed text-ink2 max-w-[720px]">{intro}</p>
      {steps.map((s, n) => (
        <section key={s.pic} className="panel p-6 max-md:p-4 grid grid-cols-[minmax(0,1.65fr)_minmax(0,1fr)] max-lg:grid-cols-1 gap-7 max-lg:gap-5 items-start">
          {/* a phone shows the picture at a legible size and lets it scroll sideways */}
          <div className="overflow-x-auto rounded-[12px] border border-line bg-bg max-lg:order-last" tabIndex={0} role="group" aria-label={`Картинка: ${s.title}`}>
            <div className={`relative ${s.size[0] > 700 ? "max-md:w-[720px]" : "max-w-[460px] mx-auto"}`}>
              <img src={`/site/guide/${s.pic}-${theme}.webp`} width={s.size[0]} height={s.size[1]} loading="lazy" alt="" className="block w-full h-auto" />
              {s.points.map((p, i) => <Letter key={i} i={i} className="absolute -translate-x-1/2 -translate-y-1/2 ring-2 ring-white" style={{ left: `${p.at[0]}%`, top: `${p.at[1]}%` }} />)}
            </div>
          </div>
          <div>
            <h2 className="!text-[19px] font-extrabold tracking-[-0.02em] leading-tight">{n + 1}. {s.title}</h2>
            <p className="mt-2 text-[14px] leading-relaxed text-muted">{s.text}</p>
            <ul className="mt-4 grid gap-3 text-[13.5px] leading-snug">
              {s.points.map((p, i) => <li key={i} className="flex gap-3"><Letter i={i} /><span className="pt-[3px]">{p.text}</span></li>)}
            </ul>
            {s.action && <button className="btn border border-edge bg-panel mt-5 text-[13px]" onClick={s.action.run}>{s.action.label}</button>}
          </div>
        </section>
      ))}
      <p className="text-[12px] text-dim">Цифры на картинках взяты для примера.</p>
    </div>
  );
}

function Letter({ i, className = "", style }: { i: number; className?: string; style?: React.CSSProperties }) {
  return <span style={style} className={`w-6 h-6 shrink-0 rounded-full bg-accent text-white grid place-items-center text-[12px] font-extrabold ${className}`}>{LETTERS[i]}</span>;
}
