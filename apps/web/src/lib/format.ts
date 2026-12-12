// Time and wording helpers. Pure functions (the clock is passed in) so they can be tested.
// All times are shown in the household's time zone, not the viewer's.

export interface ClockFace {
  time: string; // "8:51"
  suffix: string; // "am"
}

function parts(d: Date, tz: string, opts: Intl.DateTimeFormatOptions): Record<string, string> {
  const out: Record<string, string> = {};
  for (const p of new Intl.DateTimeFormat("en-US", { timeZone: tz, ...opts }).formatToParts(d)) {
    out[p.type] = p.value;
  }
  return out;
}

/** "8:51" + "am" in the household time zone. */
export function clockFace(iso: string, tz: string): ClockFace {
  const p = parts(new Date(iso), tz, { hour: "numeric", minute: "2-digit", hour12: true });
  return { time: `${p.hour}:${p.minute}`, suffix: (p.dayPeriod ?? "").toLowerCase() };
}

/** "8:51 am" */
export function clock(iso: string, tz: string): string {
  const c = clockFace(iso, tz);
  return `${c.time} ${c.suffix}`;
}

function dayKey(d: Date, tz: string): string {
  const p = parts(d, tz, { year: "numeric", month: "2-digit", day: "2-digit" });
  return `${p.year}-${p.month}-${p.day}`;
}

/** "today", "yesterday", "Thu 10" (within a week), "Nov 25" (older), "Nov 25, 2025" (other year). */
export function dayLabel(iso: string, tz: string, now: Date): string {
  const d = new Date(iso);
  const key = dayKey(d, tz);
  if (key === dayKey(now, tz)) return "today";
  if (key === dayKey(new Date(now.getTime() - 86_400_000), tz)) return "yesterday";
  const ageDays = (now.getTime() - d.getTime()) / 86_400_000;
  if (ageDays < 6.5) {
    const p = parts(d, tz, { weekday: "short", day: "numeric" });
    return `${p.weekday} ${p.day}`;
  }
  const sameYear = dayKey(d, tz).slice(0, 4) === dayKey(now, tz).slice(0, 4);
  const p = parts(d, tz, { month: "short", day: "numeric", year: "numeric" });
  return sameYear ? `${p.month} ${p.day}` : `${p.month} ${p.day}, ${p.year}`;
}

/** "Today", "Yesterday", "Thu Dec 10", "Nov 25" — for headings. */
export function dayHeading(iso: string, tz: string, now: Date): string {
  const label = dayLabel(iso, tz, now);
  if (label === "today") return "Today";
  if (label === "yesterday") return "Yesterday";
  if ((now.getTime() - new Date(iso).getTime()) / 86_400_000 < 6.5) {
    const p = parts(new Date(iso), tz, { weekday: "short", month: "short", day: "numeric" });
    return `${p.weekday} ${p.month} ${p.day}`;
  }
  return label;
}

/** "Jan 10" (or "Jan 10, 2027" when not this year). */
export function shortDate(iso: string, tz: string, now = new Date()): string {
  const d = new Date(iso);
  const p = parts(d, tz, { month: "short", day: "numeric", year: "numeric" });
  const thisYear = parts(now, tz, { year: "numeric" }).year;
  return p.year === thisYear ? `${p.month} ${p.day}` : `${p.month} ${p.day}, ${p.year}`;
}

/** "34 s", "2 min 41 s", "1 h 5 min". */
export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) {
    const m = Math.floor(s / 60);
    const r = s % 60;
    return r ? `${m} min ${r} s` : `${m} min`;
  }
  const h = Math.floor(s / 3600);
  const m = Math.round((s % 3600) / 60);
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** Video-style length: "2:41". */
export function mediaLength(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function secondsBetween(fromIso: string, toIso: string): number {
  return (new Date(toIso).getTime() - new Date(fromIso).getTime()) / 1000;
}

/** "just now", "3 min ago", "2 h ago", "3 days ago". */
export function ago(iso: string, now: Date): string {
  const s = (now.getTime() - new Date(iso).getTime()) / 1000;
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86_400) return `${Math.round(s / 3600)} h ago`;
  const d = Math.round(s / 86_400);
  return d === 1 ? "1 day ago" : `${d} days ago`;
}

/** "in 3 min", "in under a minute", "now". */
export function until(iso: string, now: Date): string {
  const s = (new Date(iso).getTime() - now.getTime()) / 1000;
  if (s <= 0) return "now";
  if (s < 60) return "in under a minute";
  return `in ${Math.round(s / 60)} min`;
}

/** "Alex", "Alex and Sam", "Alex, Sam and Kim". */
export function listNames(names: string[]): string {
  const u = [...new Set(names)];
  if (u.length <= 1) return u[0] ?? "";
  return `${u.slice(0, -1).join(", ")} and ${u[u.length - 1]}`;
}
