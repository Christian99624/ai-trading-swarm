// Dates and labels of the weekly report. Weeks are plain calendar dates (YYYY-MM-DD), so all date maths is in UTC.

export function shiftWeek(week: string, n: number): string {
  const d = new Date(`${week}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + 7 * n);
  return d.toISOString().slice(0, 10);
}

/** «14–20 декабря 2026», «28 декабря – 3 января 2027». */
export function weekTitle(first: string, last: string): string {
  const [a, b] = [first, last].map((x) => new Date(`${x}T00:00:00Z`));
  const dayMonth = (d: Date) => d.toLocaleDateString("ru-RU", { day: "numeric", month: "long", timeZone: "UTC" });
  const same = a.getUTCMonth() === b.getUTCMonth();
  return `${same ? `${a.getUTCDate()}–` : `${dayMonth(a)} – `}${dayMonth(b)} ${b.getUTCFullYear()}`;
}

export function hourLabel(h: number): string {
  const p = (x: number) => String(x).padStart(2, "0");
  return `${p(h)}:00–${p((h + 1) % 24)}:00`;
}

export function plural(n: number, one: string, few: string, many: string): string {
  const d = n % 10, h = n % 100;
  if (d === 1 && h !== 11) return one;
  return d >= 2 && d <= 4 && (h < 12 || h > 14) ? few : many;
}
