// Sentences built from incidents and actions. Pure, so they can be tested.

import { clock, duration, listNames, secondsBetween, until } from "./format";
import type { Action, Incident, Member, Notice } from "./model";
import { ACTION_VERB, byText, STATUS_LABEL } from "./model";

export function nameOf(members: Member[], userId: string | null): string {
  if (!userId) return "Someone";
  return members.find((m) => m.userId === userId)?.displayName ?? "A former member";
}

/** "34 s", or null while no end has been reported. */
export function lasted(i: Incident): string | null {
  return i.endedAt ? duration(secondsBetween(i.startedAt, i.endedAt)) : null;
}

/** List subtitle after the status word: "Sam, by text". */
export function whoDidIt(a: Action | null, members: Member[]): string | null {
  if (!a) return null;
  const who = nameOf(members, a.actorId);
  return byText(a) ? `${who}, by text` : who;
}

/** The headline under a handled alert: who did what, and when. */
export function outcome(
  a: Action,
  members: Member[],
  tz: string,
): { line: string; sub: string | null } {
  const who = nameOf(members, a.actorId);
  const at = clock(a.createdAt, tz);
  if (a.action === "note") return { line: `${who} added a note at ${at}.`, sub: null };
  if (byText(a) && (a.action === "acknowledged" || a.action === "false_positive")) {
    const digit = a.action === "acknowledged" ? "1" : "2";
    return {
      line: `${who} replied ${digit} by text at ${at}.`,
      sub: a.action === "acknowledged"
        ? "That told everyone they were checking and stopped the reminders."
        : "That marked it a false alarm and stopped the reminders.",
    };
  }
  if (a.action === "acknowledged" || a.action === "responding") {
    return { line: `${who} ${ACTION_VERB[a.action]}.`, sub: `Since ${at}. Reminders stopped.` };
  }
  return { line: `${who} ${ACTION_VERB[a.action]} at ${at}.`, sub: null };
}

/** Timeline text for one action. */
export function actionLine(a: Action, members: Member[]): { bold: string; rest: string } {
  const who = nameOf(members, a.actorId);
  if (a.action === "note") return { bold: "", rest: `${who} added a note` };
  if (byText(a) && a.action === "acknowledged") return { bold: `${who} replied 1: checking.`, rest: "" };
  if (byText(a) && a.action === "false_positive") return { bold: `${who} replied 2: false alarm.`, rest: "" };
  return { bold: `${who}: ${STATUS_LABEL[a.action].toLowerCase()}.`, rest: "" };
}

/** Who was texted the first alert, and when (admins see names; others a general line). */
export function textedLine(i: Incident, notices: Notice[], members: Member[], tz: string): string | null {
  const first = notices.filter((n) => n.kind === "incident_alert" && n.sentAt);
  if (first.length > 0) {
    const names = listNames(first.map((n) => nameOf(members, n.memberUserId)));
    const at = first.map((n) => n.sentAt!).sort()[0]!;
    return `${names} ${first.length === 1 ? "was" : "were"} texted at ${clock(at, tz)}.`;
  }
  return i.alertedAt ? `Everyone on the alert list was texted at ${clock(i.alertedAt, tz)}.` : null;
}

/**
 * Reminders are queued only when due (alerted_at + k x interval, k = 1..rounds) while the
 * alert is still open, so the next one is computed from the household settings.
 */
export function reminderLine(
  i: Incident,
  rounds: number,
  intervalSeconds: number,
  now: Date,
): string | null {
  if (i.status !== "open" || i.severity !== "urgent" || !i.alertedAt) return null;
  const alerted = new Date(i.alertedAt).getTime();
  for (let k = 1; k <= rounds; k++) {
    const at = new Date(alerted + k * intervalSeconds * 1000);
    if (at > now) return `Next reminder ${until(at.toISOString(), now)} (${k} of ${rounds}).`;
  }
  return rounds === 1 ? "The reminder has been sent." : `All ${rounds} reminders have been sent.`;
}
