// Shapes the portal reads from Supabase, and the wording rules for them.
// Wording follows CLAUDE.md: "possible ...", never a diagnosis.

export type Role = "admin" | "family";
export type IncidentStatus =
  | "open"
  | "acknowledged"
  | "responding"
  | "checked"
  | "resolved"
  | "false_positive"
  | "needs_review";
export type DeviceStatus = "online" | "degraded" | "offline" | "maintenance" | "unknown";
export type SignalType = "convulsion" | "vomiting" | "fall" | "prolonged_inactivity";
export type Severity = "warning" | "urgent";
export type ActionName = Exclude<IncidentStatus, "open"> | "note";

export interface Me {
  userId: string;
  email: string;
  householdId: string;
  householdName: string;
  role: Role;
  displayName: string;
  timezone: string;
  retentionDays: number;
  reminderRounds: number;
  reminderIntervalSeconds: number;
}

export interface Member {
  userId: string;
  displayName: string;
  role: Role;
}

export interface Device {
  id: string;
  name: string;
  subjectName: string;
  status: DeviceStatus;
  lastHeartbeatAt: string | null;
}

export interface Health {
  receivedAt: string;
  cameraOk: boolean;
  detectorOk: boolean;
  maintenance: boolean;
  temperatureC: number | null;
  ruleVersion: string | null;
}

export interface Incident {
  id: string;
  deviceId: string;
  signalType: SignalType;
  severity: Severity;
  status: IncidentStatus;
  startedAt: string;
  endedAt: string | null;
  alertedAt: string | null;
  statusChangedAt: string | null;
}

export interface Action {
  id: number;
  incidentId: string;
  actorId: string | null;
  action: ActionName;
  note: string | null;
  createdAt: string;
}

export interface Clip {
  id: string;
  startedAt: string;
  endedAt: string;
  uploadedAt: string | null;
  expiresAt: string | null;
  preservedAt: string | null;
}

/** Text messages about an incident (admins only; RLS returns none to family). */
export interface Notice {
  id: number;
  kind: "incident_alert" | "incident_reminder";
  round: number;
  status: "pending" | "sending" | "sent" | "failed" | "cancelled";
  notBefore: string;
  sentAt: string | null;
  memberUserId: string | null;
}

export interface ListItem {
  incident: Incident;
  lastStatusAction: Action | null;
  hasClip: boolean;
}

// The note sms-reply stores on actions taken by a text reply (ADR-024).
export const TEXT_REPLY_NOTE = "By text reply";

export const STATUS_LABEL: Record<IncidentStatus, string> = {
  open: "Open",
  acknowledged: "Checking",
  responding: "Responding",
  checked: "Checked",
  resolved: "Resolved",
  false_positive: "False alarm",
  needs_review: "Needs review",
};

/** Past-tense line for the timeline: "Sam replied 2: false alarm." etc. */
export const ACTION_VERB: Record<Exclude<ActionName, "note">, string> = {
  acknowledged: "is checking",
  responding: "is responding",
  checked: "checked",
  resolved: "marked it resolved",
  false_positive: "marked it a false alarm",
  needs_review: "marked it for review",
};

export function signalLabel(signal: SignalType): string {
  switch (signal) {
    case "convulsion":
      return "Possible seizure-like movement";
    case "vomiting":
      return "Possible vomiting";
    case "fall":
      return "Possible fall";
    case "prolonged_inactivity":
      return "Possibly still for a long time";
  }
}

/** Vomiting detection is experimental (ADR-005); say so wherever it appears. */
export function isExperimental(signal: SignalType): boolean {
  return signal === "vomiting";
}

export function byText(a: Action): boolean {
  return a.note === TEXT_REPLY_NOTE;
}

/** Notes worth showing: note actions, and any note on a status change other than the text marker. */
export function visibleNotes(actions: Action[]): Action[] {
  return actions.filter((a) => a.note && a.note !== TEXT_REPLY_NOTE);
}

export function lastStatusAction(actions: Action[]): Action | null {
  let last: Action | null = null;
  for (const a of actions) {
    if (a.action !== "note" && (!last || a.createdAt >= last.createdAt)) last = a;
  }
  return last;
}

export const DEVICE_LABEL: Record<DeviceStatus, string> = {
  online: "Online",
  degraded: "Degraded",
  offline: "Offline",
  maintenance: "Paused",
  unknown: "Unknown",
};

export const DEVICE_MEANING: Record<DeviceStatus, string> = {
  online: "Checking in; camera and detector ok.",
  degraded: "Checking in, but the camera or detector isn’t ok. Alerts may be missed.",
  offline: "No recent check-in. Alerts aren’t working.",
  maintenance: "Paused on purpose. Nothing is watched and no alerts are sent.",
  unknown: "No check-in received yet, so Vigil can’t tell.",
};

/** Degraded and offline are the states that deserve attention (amber). */
export function deviceAlarming(s: DeviceStatus): boolean {
  return s === "degraded" || s === "offline";
}

export function temperatureWord(c: number): string {
  if (c < 55) return "cool";
  if (c < 70) return "warm";
  if (c < 80) return "hot";
  return "too hot";
}

export function temperatureNote(c: number): string {
  if (c < 55) return "Comfortable.";
  if (c < 70) return "Usual for this Pi (about 60–68 °C). It slows itself a little when warm; a small fan would help.";
  if (c < 80) return "Hotter than usual. Check that air can reach it.";
  return "Too hot: it is slowing down hard and may miss frames. Check airflow now.";
}

/** A heartbeat older than this is too old to vouch for the camera or detector. */
export const FRESH_HEALTH_SECONDS = 10 * 60;

export function healthIsFresh(h: Health | null, now: Date): boolean {
  return !!h && (now.getTime() - new Date(h.receivedAt).getTime()) / 1000 <= FRESH_HEALTH_SECONDS;
}
