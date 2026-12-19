import type { Activity } from "./types";

export interface ActivityLine { ts: number; kind: "agent"; tone: "up" | "down" | "warn" | "dim"; text: string }

const plural = (n: number, one: string, few: string, many: string) => {
  const m10 = n % 10, m100 = n % 100;
  return `${n} ${m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many}`;
};

const LAB_WHAT: Record<string, string> = {
  hold: "ждут сетапа", signal: "сигнал", skip_ml_filter: "отсечено ML-фильтром", skip_limit_far: "лимит далеко от цены",
  skip_drifted: "цена ушла", already_fired: "уже сработали на этой свече", no_history: "нет истории свечей",
  no_history_5m: "нет 5m-истории", failed: "ошибка",
};

const side = (s: string | null) => (s === "long" ? "лонг" : s === "short" ? "шорт" : "");
const short = (code: string) => code.replace(/^(lab|agents):/, "");

/** Journal lines for one activity record: the summary of a 5m check, then one line per setup the bots found. */
export function activityLines(a: Activity): ActivityLine[] {
  const ts = Date.parse(a.ts) || Date.now();
  if (a.kind === "scan") {
    const parts = [`БОТЫ · проверено ${plural(a.checked, "монета", "монеты", "монет")} из ${a.coins}`];
    if (a.no_setup) parts.push(`без сетапа ${a.no_setup}`);
    if (a.in_position) parts.push(`в позиции ${a.in_position}`);
    const asked = a.lab?.asked ?? 0;
    if (asked) {
      const rest = Object.entries(a.lab).filter(([k, v]) => k !== "asked" && v > 0)
        .map(([k, v]) => `${LAB_WHAT[k] ?? k} ${v}`);
      parts.push(`лаборатория: ${plural(asked, "проверка", "проверки", "проверок")}${rest.length ? ` (${rest.join(", ")})` : ""}`);
    }
    parts.push(`${a.seconds.toFixed(0)} с`);
    const lines: ActivityLine[] = [{ ts, kind: "agent", tone: "dim", text: parts.join(" · ") }];
    for (const s of a.setups ?? []) {
      const taken = s.status === "proposed";
      lines.push({ ts, kind: "agent", tone: taken ? "up" : "warn",
        text: `${s.symbol.replace(/USDT$/, "")} ${short(s.setup)} ${side(s.side)} → ${taken ? "ВХОД" : "пропуск"}: ${s.why}` });
    }
    return lines;
  }
  const per = Object.entries(a.strategies ?? {}).map(([code, c]) => {
    const asked = c.asked ?? 0, sig = c.signal ?? 0;
    const skips = Object.entries(c).filter(([k, v]) => !["asked", "hold", "signal"].includes(k) && v > 0)
      .map(([k, v]) => `${LAB_WHAT[k] ?? k} ${v}`);
    return `${short(code)}: ${asked} пров., ${sig ? `сигналов ${sig}` : "ждёт сетапа"}${skips.length ? `, ${skips.join(", ")}` : ""}`;
  });
  return [{ ts, kind: "agent", tone: "dim", text: `ЛАБОРАТОРИЯ ЗА ЧАС · ${per.length ? per.join(" · ") : "стратегий в торговле нет"}` }];
}
