// Everything the portal reads or changes. Row-level security decides what comes back:
// family members get no text-message records, and only admins may download or keep clips.
// Checks here are for the interface only.

import type {
  Action,
  ActionName,
  Clip,
  Device,
  Health,
  Incident,
  ListItem,
  Me,
  Member,
  Notice,
  Role,
} from "./model";
import { lastStatusAction } from "./model";
import { supabase } from "./supabase";

type Row = Record<string, unknown>;

function check<T>(r: { data: T | null; error: { message: string } | null }): T {
  if (r.error) throw new Error(r.error.message);
  return r.data as T;
}

const s = (v: unknown) => (v == null ? null : String(v));

function toIncident(r: Row): Incident {
  return {
    id: String(r.id),
    deviceId: String(r.device_id),
    signalType: r.signal_type as Incident["signalType"],
    severity: r.severity as Incident["severity"],
    status: r.status as Incident["status"],
    startedAt: String(r.started_at),
    endedAt: s(r.ended_at),
    alertedAt: s(r.alerted_at),
    statusChangedAt: s(r.status_changed_at),
  };
}

function toAction(r: Row): Action {
  return {
    id: Number(r.id),
    incidentId: String(r.incident_id),
    actorId: s(r.actor_id),
    action: r.action as ActionName,
    note: s(r.note),
    createdAt: String(r.created_at),
  };
}

const INCIDENT_COLS =
  "id, device_id, signal_type, severity, status, started_at, ended_at, alerted_at, status_changed_at";
const ACTION_COLS = "id, incident_id, actor_id, action, note, created_at";

/** The signed-in person's membership, or null when they are not on any household. */
export async function loadMe(): Promise<Me | null> {
  const { data: auth } = await supabase.auth.getUser();
  const user = auth.user;
  if (!user) return null;
  const rows = check(
    await supabase
      .from("memberships")
      .select("household_id, role, display_name, households(name, household_settings(timezone, retention_days, reminder_rounds, reminder_interval_seconds))")
      .eq("user_id", user.id)
      .eq("active", true)
      .order("created_at")
      .limit(1),
  ) as Row[];
  const m = rows[0];
  if (!m) return null;
  const hh = (m.households ?? {}) as Row;
  const settingsRaw = hh.household_settings;
  const settings = (Array.isArray(settingsRaw) ? settingsRaw[0] : settingsRaw ?? {}) as Row;
  return {
    userId: user.id,
    email: user.email ?? "",
    householdId: String(m.household_id),
    householdName: String(hh.name ?? "Home"),
    role: m.role as Role,
    displayName: String(m.display_name),
    timezone: String(settings.timezone ?? "UTC"),
    retentionDays: Number(settings.retention_days ?? 30),
    reminderRounds: Number(settings.reminder_rounds ?? 2),
    reminderIntervalSeconds: Number(settings.reminder_interval_seconds ?? 300),
  };
}

export async function loadMembers(householdId: string): Promise<Member[]> {
  const rows = check(
    await supabase
      .from("memberships")
      .select("user_id, display_name, role")
      .eq("household_id", householdId),
  ) as Row[];
  return rows.map((r) => ({
    userId: String(r.user_id),
    displayName: String(r.display_name),
    role: r.role as Role,
  }));
}

export interface MonitorState {
  device: Device | null;
  health: Health | null;
}

export async function loadMonitor(householdId: string): Promise<MonitorState> {
  const devices = check(
    await supabase
      .from("device_status_v")
      .select("id, name, subject_name, status, last_heartbeat_at")
      .eq("household_id", householdId)
      .order("name"),
  ) as Row[];
  const d = devices[0];
  if (!d) return { device: null, health: null };
  const device: Device = {
    id: String(d.id),
    name: String(d.name),
    subjectName: String(d.subject_name),
    status: d.status as Device["status"],
    lastHeartbeatAt: s(d.last_heartbeat_at),
  };
  const hRows = check(
    await supabase
      .from("device_health")
      .select("received_at, camera_ok, detector_ok, maintenance, temperature_c, payload")
      .eq("device_id", device.id)
      .order("received_at", { ascending: false })
      .limit(1),
  ) as Row[];
  const h = hRows[0];
  const payload = (h?.payload ?? {}) as { detector?: { rule_version?: unknown } };
  return {
    device,
    health: h
      ? {
        receivedAt: String(h.received_at),
        cameraOk: Boolean(h.camera_ok),
        detectorOk: Boolean(h.detector_ok),
        maintenance: Boolean(h.maintenance),
        temperatureC: h.temperature_c == null ? null : Number(h.temperature_c),
        ruleVersion: s(payload.detector?.rule_version),
      }
      : null,
  };
}

export const LIST_DAYS = 30;

/** Alerts from the last 30 days, plus any older one still open. Newest first. */
export async function loadList(householdId: string, now: Date): Promise<ListItem[]> {
  const since = new Date(now.getTime() - LIST_DAYS * 86_400_000).toISOString();
  const incidents = (check(
    await supabase
      .from("incidents")
      .select(INCIDENT_COLS)
      .eq("household_id", householdId)
      .or(`started_at.gte.${since},status.eq.open`)
      .order("started_at", { ascending: false })
      .limit(200),
  ) as Row[]).map(toIncident);
  if (incidents.length === 0) return [];
  const ids = incidents.map((i) => i.id);
  const [actions, links] = await Promise.all([
    supabase.from("incident_actions").select(ACTION_COLS).in("incident_id", ids)
      .neq("action", "note").order("created_at"),
    supabase.from("clip_incidents").select("incident_id, clips(uploaded_at)").in("incident_id", ids),
  ]);
  const byIncident = new Map<string, Action[]>();
  for (const a of (check(actions) as Row[]).map(toAction)) {
    byIncident.set(a.incidentId, [...(byIncident.get(a.incidentId) ?? []), a]);
  }
  const withClip = new Set<string>();
  for (const l of check(links) as Row[]) {
    const c = l.clips as Row | Row[] | null;
    const clips = Array.isArray(c) ? c : c ? [c] : [];
    if (clips.some((x) => x.uploaded_at)) withClip.add(String(l.incident_id));
  }
  return incidents.map((incident) => ({
    incident,
    lastStatusAction: lastStatusAction(byIncident.get(incident.id) ?? []),
    hasClip: withClip.has(incident.id),
  }));
}

export interface IncidentDetail {
  incident: Incident;
  actions: Action[];
  clips: Clip[];
  notices: Notice[];
}

export async function loadIncident(id: string): Promise<IncidentDetail | null> {
  const rows = check(await supabase.from("incidents").select(INCIDENT_COLS).eq("id", id)) as Row[];
  if (!rows[0]) return null;
  const [actions, links, notices] = await Promise.all([
    supabase.from("incident_actions").select(ACTION_COLS).eq("incident_id", id).order("created_at"),
    supabase
      .from("clip_incidents")
      .select("clips(id, started_at, ended_at, uploaded_at, expires_at, preserved_at)")
      .eq("incident_id", id),
    supabase
      .from("notifications")
      .select("id, kind, round, status, not_before, sent_at, notification_contacts(memberships(user_id))")
      .eq("incident_id", id)
      .in("kind", ["incident_alert", "incident_reminder"])
      .order("not_before"),
  ]);
  const clips: Clip[] = [];
  for (const l of check(links) as Row[]) {
    const c = l.clips as Row | Row[] | null;
    for (const x of Array.isArray(c) ? c : c ? [c] : []) {
      clips.push({
        id: String(x.id),
        startedAt: String(x.started_at),
        endedAt: String(x.ended_at),
        uploadedAt: s(x.uploaded_at),
        expiresAt: s(x.expires_at),
        preservedAt: s(x.preserved_at),
      });
    }
  }
  clips.sort((a, b) => a.startedAt.localeCompare(b.startedAt));
  return {
    incident: toIncident(rows[0]),
    actions: (check(actions) as Row[]).map(toAction),
    clips,
    notices: (check(notices) as Row[]).map((n) => {
      const contact = n.notification_contacts as Row | null;
      const member = (contact?.memberships ?? null) as Row | null;
      return {
        id: Number(n.id),
        kind: n.kind as Notice["kind"],
        round: Number(n.round),
        status: n.status as Notice["status"],
        notBefore: String(n.not_before),
        sentAt: s(n.sent_at),
        memberUserId: member ? s(member.user_id) : null,
      };
    }),
  };
}

export async function act(incidentId: string, action: ActionName, note?: string): Promise<void> {
  check(
    await supabase.rpc("incident_action", {
      p_incident: incidentId,
      p_action: action,
      p_note: note ?? null,
    }),
  );
}

export async function setPreserved(clipId: string, keep: boolean): Promise<void> {
  check(await supabase.rpc("set_clip_preserved", { p_clip: clipId, p_preserved: keep }));
}

export interface ClipLinks {
  expiresIn: number;
  parts: { index: number; url: string }[];
}

/** Short-lived signed links for a clip's parts (download links: admins only, enforced server-side). */
export async function clipLinks(clipId: string, download = false): Promise<ClipLinks> {
  const { data, error } = await supabase.functions.invoke("clip-url", {
    body: { clip_id: clipId, download },
  });
  if (error) {
    const ctx = (error as { context?: Response }).context;
    const detail = ctx ? await ctx.json().catch(() => null) as { error?: string } | null : null;
    throw new Error(detail?.error ?? error.message);
  }
  const d = data as { expires_in: number; parts: { index: number; url: string }[] };
  return {
    expiresIn: d.expires_in,
    parts: [...d.parts].sort((a, b) => a.index - b.index),
  };
}
