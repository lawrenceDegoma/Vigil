import { describe, expect, it } from "vitest";
import type { Action, Incident, Member, Notice } from "../src/lib/model";
import { lastStatusAction, signalLabel, TEXT_REPLY_NOTE, visibleNotes } from "../src/lib/model";
import { actionLine, handledBy, nextReminder, textedEntry, whoDidIt } from "../src/lib/words";

const LA = "America/Los_Angeles";
const members: Member[] = [
  { userId: "u-alex", displayName: "Alex", role: "admin" },
  { userId: "u-sam", displayName: "Sam", role: "family" },
];
const incident: Incident = {
  id: "i1",
  deviceId: "d1",
  signalType: "convulsion",
  severity: "urgent",
  status: "open",
  startedAt: "2026-12-11T16:50:30Z",
  endedAt: "2026-12-11T16:51:04Z",
  alertedAt: "2026-12-11T16:51:00Z",
  statusChangedAt: null,
};
const action = (over: Partial<Action>): Action => ({
  id: 1,
  incidentId: "i1",
  actorId: "u-sam",
  action: "false_positive",
  note: null,
  createdAt: "2026-12-11T16:53:00Z",
  ...over,
});

describe("wording never diagnoses", () => {
  it("says possible", () => {
    for (const s of ["convulsion", "vomiting", "fall"] as const) {
      expect(signalLabel(s)).toMatch(/^Possibl/);
    }
    expect(signalLabel("convulsion")).not.toMatch(/seizure$/i);
  });
});

describe("who handled it", () => {
  it("credits text replies", () => {
    const a = action({ note: TEXT_REPLY_NOTE });
    expect(whoDidIt(a, members)).toBe("Sam, by text");
    expect(handledBy(a, members, LA)).toBe("Sam, by text at 8:53 am");
    expect(actionLine(action({ action: "acknowledged", note: TEXT_REPLY_NOTE }), members))
      .toEqual({ bold: "Sam replied 1:", rest: "checking" });
  });
  it("credits portal actions without a channel", () => {
    const a = action({ actorId: "u-alex" });
    expect(whoDidIt(a, members)).toBe("Alex");
    expect(handledBy(a, members, LA)).toBe("Alex at 8:53 am");
    expect(actionLine(a, members)).toEqual({ bold: "Alex", rest: "marked it a false alarm" });
    expect(actionLine(action({ action: "acknowledged" }), members)).toEqual({ bold: "Sam", rest: "is checking" });
  });
  it("copes with removed members and system actions", () => {
    expect(whoDidIt(action({ actorId: "gone" }), members)).toBe("A former member");
    expect(whoDidIt(action({ actorId: null }), members)).toBe("Someone");
  });
  it("latest status change wins; notes do not count", () => {
    const list = [
      action({ id: 1, action: "acknowledged", createdAt: "2026-12-11T16:52:00Z" }),
      action({ id: 2, action: "false_positive", createdAt: "2026-12-11T16:53:00Z" }),
      action({ id: 3, action: "note", note: "scratching", createdAt: "2026-12-11T16:54:00Z" }),
    ];
    expect(lastStatusAction(list)?.id).toBe(2);
    expect(visibleNotes([...list, action({ id: 4, note: TEXT_REPLY_NOTE })]).map((a) => a.id)).toEqual([3]);
  });
});

describe("texts and reminders", () => {
  const notice = (over: Partial<Notice>): Notice => ({
    id: 1,
    kind: "incident_alert",
    round: 1,
    status: "sent",
    notBefore: "2026-12-11T16:51:00Z",
    sentAt: "2026-12-11T16:51:02Z",
    memberUserId: "u-alex",
    ...over,
  });
  it("names who was texted when the admin can see deliveries", () => {
    const n = [notice({}), notice({ id: 2, memberUserId: "u-sam", sentAt: "2026-12-11T16:51:03Z" })];
    expect(textedEntry(incident, n, members)).toEqual({ at: "2026-12-11T16:51:02Z", text: "Texted Alex and Sam" });
  });
  it("falls back to a general line for family members", () => {
    expect(textedEntry(incident, [], members)).toEqual({ at: incident.alertedAt, text: "Texted everyone on the list" });
    expect(textedEntry({ ...incident, alertedAt: null }, [], members)).toBeNull();
  });
  it("computes the next reminder from the settings", () => {
    const at = (s: string) => new Date(s);
    expect(nextReminder(incident, 2, 300, at("2026-12-11T16:53:00Z")))
      .toEqual({ at: "2026-12-11T16:56:00.000Z", round: 1, rounds: 2 });
    expect(nextReminder(incident, 2, 300, at("2026-12-11T16:57:00Z")))
      .toEqual({ at: "2026-12-11T17:01:00.000Z", round: 2, rounds: 2 });
    expect(nextReminder(incident, 2, 300, at("2026-12-11T17:05:00Z"))).toBeNull();
    expect(nextReminder({ ...incident, status: "acknowledged" }, 2, 300, at("2026-12-11T16:53:00Z"))).toBeNull();
    expect(nextReminder({ ...incident, severity: "warning" }, 2, 300, at("2026-12-11T16:53:00Z"))).toBeNull();
  });
});
