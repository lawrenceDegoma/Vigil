// Sentences built from incidents and actions. Pure, so they can be tested.

import { clock, duration, listNames, secondsBetween } from "./format";
import type { Action, Incident, Member, Notice } from "./model";
import { ACTION_VERB, byText } from "./model";

export function nameOf(members: Member[], userId: string | null): string {
  if (!userId) return "Someone";
  return members.find((m) => m.userId === userId)?.displayName ?? "A former member";
}

/** "34 s", or null while no end has been reported. */
export function lasted(i: Incident): string | null {
  return i.endedAt ? duration(secondsBetween(i.startedAt, i.endedAt)) : null;
}

/** "Sam, by text", or "Alex" for a portal action. */
export function whoDidIt(a: Action | null, members: Member[]): string | null {
  if (!a) return null;
  const who = nameOf(members, a.actorId);
  return byText(a) ? `${who}, by text` : who;
}

/** Under a handled alert's status: "Sam, by text at 5:54 pm". */
export function handledBy(a: Action, members: Member[], tz: string): string {
  return `${whoDidIt(a, members)} at ${clock(a.createdAt, tz)}`;
}

/** One entry of the record for an action: who in bold, then what. */
export function actionLine(a: Action, members: Member[]): { bold: string; rest: string } {
  const who = nameOf(members, a.actorId);
  if (a.action === "note") return { bold: who, rest: "" };
  if (byText(a) && a.action === "acknowledged") return { bold: `${who} replied 1:`, rest: "checking" };
  if (byText(a) && a.action === "false_positive") return { bold: `${who} replied 2:`, rest: "false alarm" };
  return { bold: who, rest: ACTION_VERB[a.action] };
}

/** The first text: who got it (admins see deliveries; family see a general line). */
export function textedEntry(i: Incident, notices: Notice[], members: Member[]): { at: string; text: string } | null {
  const first = notices.filter((n) => n.kind === "incident_alert" && n.sentAt);
  if (first.length > 0) {
    return {
      at: first.map((n) => n.sentAt!).sort()[0]!,
      text: `Texted ${listNames(first.map((n) => nameOf(members, n.memberUserId)))}`,
    };
  }
  return i.alertedAt ? { at: i.alertedAt, text: "Texted everyone on the list" } : null;
}

/**
 * Reminders are queued only when due (alerted_at + k x interval, k = 1..rounds) while the
 * alert is still open, so the next one is computed from the household settings.
 */
export function nextReminder(
  i: Incident,
  rounds: number,
  intervalSeconds: number,
  now: Date,
): { at: string; round: number; rounds: number } | null {
  if (i.status !== "open" || i.severity !== "urgent" || !i.alertedAt) return null;
  const alerted = new Date(i.alertedAt).getTime();
  for (let k = 1; k <= rounds; k++) {
    const at = new Date(alerted + k * intervalSeconds * 1000);
    if (at > now) return { at: at.toISOString(), round: k, rounds };
  }
  return null;
}
