import type { ReactNode } from "react";
import { clock } from "../lib/format";

/**
 * One alert's record, oldest first. System entries have an outlined node, people a solid
 * one, and what hasn't happened yet (the next reminder) a dashed one.
 */
export interface RailEntry {
  key: string;
  at: string | null;
  kind: "system" | "person" | "future";
  bold?: string;
  text?: string;
  note?: string;
  children?: ReactNode;
}

export function Rail({ entries, tz, label = "What happened" }: { entries: RailEntry[]; tz: string; label?: string }) {
  return (
    <ol className="rail" aria-label={label}>
      {entries.map((e, n) => {
        const next = entries[n + 1];
        const cls = [
          e.kind === "person" ? "person" : e.kind === "future" ? "future" : "",
          next?.kind === "future" ? "next-future" : "",
        ].filter(Boolean).join(" ");
        return (
          <li key={e.key} className={cls || undefined}>
            <span className="t">{e.at ? clock(e.at, tz) : ""}</span>
            <span className="n" aria-hidden="true" />
            <div className="c">
              {(e.bold || e.text) && (
                <span>
                  {e.bold && <b>{e.bold}</b>}
                  {e.bold && e.text ? " " : ""}
                  {e.text}
                </span>
              )}
              {e.note && <span className="note">{e.note}</span>}
              {e.children && <div className="more">{e.children}</div>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** Sort by time; entries without a time and future ones go last. */
export function byTime(entries: RailEntry[]): RailEntry[] {
  const rank = (e: RailEntry) => (e.kind === "future" ? 2 : e.at ? 0 : 1);
  return [...entries].sort((a, b) => rank(a) - rank(b) || (a.at ?? "").localeCompare(b.at ?? ""));
}
